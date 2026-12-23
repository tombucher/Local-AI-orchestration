"""
Orchestrateur unifié - Dispatch des tâches vers les modules appropriés

Gère tous les types de tâches :
- CODE_GENERATION → OllamaClient (génération de code)
- VEILLE_* → WebResearch + Analyzer
- DOCUMENT_WRITING → DocumentGenerator
- FUNDING_SEARCH → WebResearch + Analyzer + DocumentGenerator
- RESEARCH → LLM (plan de recherche structuré)
- ADMINISTRATIVE → LLM (checklist détaillée)
"""
import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_
from sqlalchemy.orm import aliased

from app.models.task import Task, TaskStatus, TaskType, task_dependencies
from app.models.task_log import TaskLog, TaskEventType
from app.models.veille_topic import VeilleTopic, VeilleScope
from app.models.rss_feed import RssFeed
from app.models.veille_result import VeilleResult, VeilleResultType, VeilleResultStatus
from app.models.user_settings import UserSettings
from app.models.project import Project
from app.services.llm_client import OllamaClient
from app.services.modules.web_research import WebResearchModule
from app.services.modules.analyzer import AnalyzerModule
from app.services.modules.document_generator import DocumentGeneratorModule
from app.services.web_search_service import WebSearchService
from app.core.config import settings as app_settings
from app.services.model_registry import resolve_model, supports_vision, think_kwargs
from app.services.project_workspace import build_workspace_context, bundle_step_context
from app.services.code_cleanup import (
    extraire_en_ligne, fichier_plausible, join_multi_file, retirer_preambule, split_multi_file,
)
from app.services.code_language import effective_path, file_slug
from app.services.code_extendscript import NOTE_EXTENDSCRIPT, est_extendscript
from app.services.project_memory import build_project_memory, score_against_memory
from app.services.task_progress import clear_progress, set_progress, task_finished, task_started
from app.services.project_documents import build_document_context
from app.services import boite_projets
from app.services.project_state import ACTIVE_STATUSES
from app.services.livrables import date_du_jour, parser_requetes, prompt_requetes, prompt_synthese
from app.services.task_chain import brief_without_checklist, build_upstream_context, checklist_items
from app.services.visual_scoring import score_images_with_vision, titre_illisible

logger = logging.getLogger(__name__)


# Mots trop courants dans les fonds d'images pour valider à eux seuls un résultat :
# « Aesthetic Function in Space » n'est pas une référence glitch.
GENERIC_VISUAL_TERMS = {
    'art', 'arts', 'design', 'digital', 'image', 'images', 'photo', 'photography',
    'picture', 'visual', 'modern', 'contemporary', 'abstract', 'high', 'new',
    'style', 'aesthetic', 'aesthetics', 'colour', 'color', 'colors', 'work', 'print',
    # Trop courants aussi dans les titres d'articles (filtrage RSS)
    'graphics', 'graphic', 'inspiration', 'page', 'site', 'web', 'internet',
    'online', 'project', 'research', 'creative', 'coding', 'mise',
}


def _merge_queries(*groups: List[str], limit: int = 4) -> List[str]:
    """Fusionne des listes de requêtes en gardant l'ordre et en dédoublonnant."""
    merged: List[str] = []
    for group in groups:
        for query in group:
            query = (query or '').strip()
            if query and query.casefold() not in {m.casefold() for m in merged}:
                merged.append(query)
    return merged[:limit]


def _query_terms(queries: List[str]) -> List[List[str]]:
    """Termes distinctifs de chaque requête, requête par requête.

    Le regroupement compte : la notation mesure la couverture d'UNE requête, donc
    croiser tous les mots de « haiku poster » vaut plus que croiser le seul « light ».
    Les mots génériques sont écartés — ils reviennent dans la moitié des fonds
    d'images et feraient passer n'importe quoi pour pertinent.
    """
    per_query: List[List[str]] = []
    for query in queries:
        words = re.findall(r"[a-zà-öø-ÿ0-9][\w'’-]{2,}", query.casefold())
        distinctive = [w for w in dict.fromkeys(words) if w not in GENERIC_VISUAL_TERMS]
        if distinctive:
            per_query.append(distinctive)
    return per_query


class UnifiedOrchestrator:
    """
    Orchestrateur unifié qui dispatche les tâches vers les modules appropriés

    Workflow:
    1. Récupère les tâches READY
    2. Selon le task_type, utilise le bon module
    3. Sauvegarde les résultats
    4. Log les événements
    """

    def __init__(self, db: AsyncSession):
        """
        Initialise l'orchestrateur avec tous les modules

        Args:
            db: Session de base de données async
        """
        self.db = db
        self.llm_client = OllamaClient()
        self.analyzer = AnalyzerModule()
        self.doc_generator = DocumentGeneratorModule()

    # Types de tâches traités automatiquement par le scheduler (sans intervention humaine)
    AUTO_PROCESS_TYPES = {
        TaskType.VEILLE,
        TaskType.VEILLE_TECH,
        TaskType.VEILLE_CULTURAL,
        TaskType.VEILLE_EVENTS,
        TaskType.RESEARCH,
        TaskType.ADMINISTRATIVE,
    }

    # Types nécessitant une validation manuelle avant d'être lancés
    MANUAL_TYPES = {
        TaskType.CODE_GENERATION,
        TaskType.DOCUMENT_WRITING,
        TaskType.FUNDING_SEARCH,
    }

    async def process_task_queue(self, batch_size: int = 5) -> int:
        """
        Job scheduler toutes les N minutes :
        1. Traite automatiquement les tâches READY de type autonome (veille, research, admin)
        2. Remet en READY les tâches FAILED éligibles au retry

        Les tâches CODE_GENERATION et DOCUMENT_WRITING restent en attente d'un déclenchement
        manuel par l'utilisateur via "Générer maintenant".

        Returns:
            Nombre de tâches traitées + retried
        """
        logger.info("⏰ Scheduler: processing task queue...")
        total = 0

        # 1. Traitement automatique des tâches READY de type autonome
        auto_processed = await self._process_auto_tasks(batch_size)
        if auto_processed > 0:
            logger.info(f"🚀 Auto-processed {auto_processed} tasks (veille/research/admin)")
            total += auto_processed

        # 2. Retry automatique des tâches FAILED éligibles
        retried = await self._retry_failed_tasks()
        if retried and retried > 0:
            logger.info(f"🔄 Retried {retried} failed tasks")
            total += retried
        elif auto_processed == 0:
            logger.info("✅ No tasks to process")

        await self.db.commit()
        return total

    async def _process_auto_tasks(self, batch_size: int) -> int:
        """Traite automatiquement les tâches READY de type autonome (veille, research, admin).

        Un seul gros travail à la fois : si une génération tourne (lancée par
        l'utilisateur, ou une veille du tick précédent), on attend le tick suivant.
        """
        from app.services.occupation import generation_en_cours
        en_cours = await generation_en_cours(self.db)
        if en_cours:
            logger.info(f"⏸️ Travail de fond reporté : la tâche {en_cours.id} est en génération")
            return 0

        stmt = (
            select(Task)
            .filter(Task.status == TaskStatus.READY)
            # projet en pause ou en sommeil : ses tâches attendent
            .join(Project, Project.id == Task.project_id)
            .filter(Project.status.in_(ACTIVE_STATUSES))
            .filter(Task.task_type.in_([t.value for t in self.AUTO_PROCESS_TYPES]))
            .order_by(Task.created_at.asc())
            .limit(batch_size)
        )
        result = await self.db.execute(stmt)
        tasks = result.scalars().all()

        if not tasks:
            return 0

        processed = 0
        for task in tasks:
            # Une génération lancée entre deux veilles du lot : la suite attend
            if processed and (en_cours := await generation_en_cours(self.db)):
                logger.info(f"⏸️ Suite du lot reportée : la tâche {en_cours.id} est en génération")
                break
            try:
                logger.info(f"🤖 Auto-processing task {task.id} ({task.task_type.value}): {task.title}")
                await self.handle_task(task)
                await self.db.flush()
                processed += 1
            except Exception as e:
                logger.error(f"❌ Auto-processing failed for task {task.id}: {e}", exc_info=True)
                await self.handle_failure(task, e)
                await self.db.flush()

        return processed

    async def handle_task(self, task: Task) -> None:
        """
        Dispatche la tâche vers le bon module selon son type

        Args:
            task: Tâche à traiter
        """
        # Signale au chien de garde que la tâche vit dans ce processus
        task_started(task.id)
        try:
            await self._handle_task(task)
        finally:
            task_finished(task.id)

    async def _handle_task(self, task: Task) -> None:
        logger.info(f"🚀 Handling task {task.id}: {task.title} (type: {task.task_type})")
        set_progress(task.id, "starting", "Démarrage…")

        # Health check Ollama avant de lancer la génération
        if not await self.llm_client.health_check():
            raise RuntimeError("Ollama is not available — aborting task generation")

        # Update status
        task.status = TaskStatus.GENERATING
        task.started_at = datetime.utcnow()

        # Log start
        await self._log_event(
            task_id=task.id,
            event_type=TaskEventType.CODE_GENERATION_STARTED,
            details={'task_type': task.task_type.value}
        )
        # Validé tout de suite : lancée par le planificateur, la tâche restait
        # affichée « prête » pendant tout son traitement (un quart d'heure pour
        # une veille), le lot n'étant validé qu'à la fin — elle semblait bloquée.
        await self.db.commit()

        # Dispatch selon le type
        if task.task_type == TaskType.CODE_GENERATION:
            await self._handle_code_generation(task)

        elif task.task_type in [TaskType.VEILLE, TaskType.VEILLE_TECH, TaskType.VEILLE_CULTURAL, TaskType.VEILLE_EVENTS]:
            await self._handle_veille(task)

        elif task.task_type == TaskType.DOCUMENT_WRITING:
            await self._handle_document_writing(task)

        elif task.task_type == TaskType.FUNDING_SEARCH:
            await self._handle_funding_search(task)

        elif task.task_type == TaskType.RESEARCH:
            await self._handle_research(task)

        elif task.task_type == TaskType.ADMINISTRATIVE:
            await self._handle_administrative(task)

        else:
            # Gérer gracieusement les types non implémentés au lieu de crasher la queue
            logger.warning(f"⚠️ Task type {task.task_type} not yet implemented, marking as FAILED")
            task.status = TaskStatus.FAILED
            task.validation_notes = f"Task type {task.task_type} not yet implemented"
            await self._log_event(
                task_id=task.id,
                event_type=TaskEventType.GENERATION_FAILED,
                details={'error': f"Task type {task.task_type} not yet implemented", 'error_type': 'NotImplementedError'}
            )
            return

        # Une tâche qui n'a RIEN produit ne doit pas être déclarée terminée.
        # C'est ainsi qu'un projet affichait « toutes les tâches faites » sans le
        # moindre fichier : la génération échouait en silence et le statut passait
        # quand même à COMPLETED. On la marque en échec, ce qui la rend visible et
        # relançable au lieu de mentir sur l'avancement.
        a_produit = bool((task.generated_code or '').strip()) or bool(task.radar_report)
        if not a_produit:
            task.status = TaskStatus.FAILED
            task.last_failed_at = datetime.utcnow()
            task.retry_count = (task.retry_count or 0) + 1
            clear_progress(task.id)
            await self._log_event(
                task_id=task.id,
                event_type=TaskEventType.GENERATION_FAILED,
                details={
                    'error': "La génération s'est terminée sans produire de contenu",
                    'task_type': task.task_type.value,
                    'retry_count': task.retry_count,
                },
            )
            logger.error(
                f"❌ Task {task.id} ({task.task_type.value}) n'a produit aucun contenu → FAILED"
            )
            return

        # Transition vers le bon statut selon le type de tâche :
        # - CODE_GENERATION → MANUAL_REVIEW (le code doit être validé par un humain)
        # - Tous les autres types → COMPLETED (contenu informatif, pas de validation)
        if task.task_type == TaskType.CODE_GENERATION:
            task.status = TaskStatus.MANUAL_REVIEW
            next_status = "MANUAL_REVIEW"
        else:
            task.status = TaskStatus.COMPLETED
            task.completed_at = datetime.utcnow()
            next_status = "COMPLETED"

        await self._start_veille_recurrence(task)

        await self._log_event(
            task_id=task.id,
            event_type=TaskEventType.CODE_GENERATED,
            details={
                'result_length': len(task.generated_code or ''),
                'next_status': next_status,
            }
        )

        # État terminal atteint : plus rien à afficher côté avancement
        clear_progress(task.id)
        logger.info(f"✅ Task {task.id} ({task.task_type.value}) → {next_status}")

    async def _start_veille_recurrence(self, task: Task) -> None:
        """Une veille récurrente démarre son rythme après sa première exécution.

        Les veilles proposées par l'analyse ou écrites dans une fiche naissent
        en attente, sans date de passage : c'est l'utilisateur qui lance la
        première, et la récurrence suit.
        """
        if not task.veille_topic_id:
            return
        topic = (await self.db.execute(
            select(VeilleTopic).where(VeilleTopic.id == task.veille_topic_id))).scalar_one_or_none()
        if topic is None:
            return
        topic.last_scan = datetime.now(timezone.utc)
        if topic.next_scan is None and (topic.scan_frequency or 'once') not in ('once', 'manual'):
            topic.next_scan = topic.calculate_next_scan()

    async def _handle_code_generation(self, task: Task) -> None:
        """Gère la génération de code, en partageant le contexte des autres tâches du projet"""
        logger.info(f"💻 Generating code for task {task.id}")

        project = await self._get_project(task.project_id)
        model = await self._get_task_model(project.user_id)

        # Les tâches d'un même projet se répartissent les fichiers (HTML / CSS / JS…) :
        # sans ce contexte chacune génère dans son coin et rien ne se relie.
        set_progress(task.id, "context", "Lecture du contexte du projet…")
        workspace = await build_workspace_context(self.db, task, project)

        # Documents déposés par l'utilisateur : ils font autorité sur les
        # suppositions du modèle. Les images ne partent que vers un modèle vision.
        documents = await build_document_context(
            self.db, project.id,
            objective=f"{task.title} {task.description or ''}",
            include_images=supports_vision(model),
        )

        # Textes rédigés en amont (contenus de page, note d'intention…) : le code
        # des dépendances arrive déjà par le plan de fichiers.
        upstream = await build_upstream_context(self.db, task, skip_code=True, max_chars=6000)
        # Le fichier qu'elle corrige est déjà montré en entier par le workspace
        fichiers = await self._fichiers_du_projet(task, project, avec_code=False,
                                                  deja=[workspace.a_corriger] if workspace.a_corriger else [])
        reference = "\n\n".join(part for part in (upstream, documents.text, fichiers) if part)

        # Correction ciblée d'un seul fichier d'une page (« Ajuster » → style.css) :
        # les deux autres restent tels quels, le modèle ne réécrit que celui-là
        # La cible n'est retirée qu'une fois le fichier réécrit : si le modèle
        # échoue, la relance corrige toujours ce seul fichier
        metadata = dict(task.task_metadata or {})
        cible = metadata.get('fichier_a_ajuster')
        fichiers_page = list(metadata.get('artifact_files') or [])
        existants = split_multi_file(task.generated_code) if cible else {}
        if cible and len(fichiers_page) == 3 and cible in existants:
            await self._ajuster_un_fichier(task, model, workspace.text, fichiers_page, existants, cible,
                                           reference, documents.images)
            return
        # Tâche à un seul fichier : le workspace montre sa version actuelle au
        # modèle, qui la corrige (avant : code effacé, réécrit de zéro)
        corrige_le_sien = bool(cible) and not workspace.bundle and cible == workspace.a_corriger
        if cible and not corrige_le_sien:
            metadata.pop('fichier_a_ajuster', None)
            task.task_metadata = metadata  # cible introuvable : on régénère tout

        if workspace.bundle:
            await self._generer_page(task, model, workspace.text, workspace.bundle, reference, documents.images)
            return

        # Script Adobe (.jsx) : les pièges d'ExtendScript, dits au modèle puis corrigés
        chemin_vise = workspace.own_path or (task.task_metadata or {}).get('artifact_path')
        adobe = est_extendscript(chemin_vise, "") and bool(re.search(
            r"indesign|illustrator|photoshop|extendscript|after effects|adobe",
            f"{task.title} {task.description or ''} {project.name}", re.IGNORECASE))
        set_progress(task.id, "generation", f"Génération du code par {model}…")
        code = await self.llm_client.generate_code(
            task, model_override=model,
            workspace_context=(workspace.text or "") + (NOTE_EXTENDSCRIPT if adobe else ""),
            document_context=reference or None,
            images=documents.images or None,
        )
        code = retirer_preambule(code, workspace.own_path)
        # Relecture d'un script Adobe : corrections sûres, puis le modèle corrige,
        # lignes numérotées, les erreurs certaines qui restent (14/12)
        reste = []
        if est_extendscript(chemin_vise, code):
            from app.services.correction_fichier import relire_et_corriger
            set_progress(task.id, "relecture", "Relecture du script par l'outil…")
            code, corrections, reste = await relire_et_corriger(chemin_vise, code, model)
        else:
            corrections = []
        if corrections or reste:
            logger.info(f"🩹 Tâche {task.id} : {' ; '.join(corrections)} — reste {len(reste)}")
        task.generated_code = code
        # Sortie coupée par la limite de longueur : dit à l'écran de validation
        metadata = dict(task.task_metadata or {})
        if corrections:
            metadata['corrections_auto'] = corrections
        else:
            metadata.pop('corrections_auto', None)
        if reste:
            metadata['a_verifier'] = [str(p) for p in reste]
        else:
            metadata.pop('a_verifier', None)
        if getattr(self.llm_client, 'derniere_sortie_tronquee', False):
            metadata['fichiers_tronques'] = list(split_multi_file(code)) or [workspace.own_path or 'le résultat']
        else:
            metadata.pop('fichiers_tronques', None)
        metadata.pop('fichier_a_ajuster', None)  # corrigé : la prochaine relance repart du résultat
        task.task_metadata = metadata

        # Figer le fichier attribué par le plan : les tâches suivantes s'y réfèrent
        if workspace.own_path:
            # Le contenu fait foi sur le nom prévu : un module Python écrit pour
            # « index.html » devient un .py (sinon l'aperçu affiche du Python)
            chemin = effective_path(workspace.own_path, code, file_slug(task.title))
            if chemin != workspace.own_path:
                logger.info(f"📄 Tâche {task.id} : contenu {chemin.rsplit('.', 1)[-1]}, "
                            f"rangé sous {chemin} au lieu de {workspace.own_path}")
            metadata = dict(task.task_metadata or {})
            if metadata.get('artifact_path') != chemin:
                metadata['artifact_path'] = chemin
                task.task_metadata = metadata

    SEUIL_EXTRAIT = 200  # en dessous, ce qui a été écrit dans la page ne remplace pas un vrai fichier

    async def _generer_page(self, task: Task, model: str, contexte: str, bundle: List[str],
                            reference: str, images: Optional[list]) -> None:
        """Une page en trois fichiers (HTML, puis CSS, puis JS), un appel au modèle chacun.

        Chaque appel voit les fichiers déjà écrits : le CSS stylise les classes
        réelles du HTML, le JS branche ses vrais boutons. Trois sorties courtes
        au lieu d'une longue : plus de page coupée par la limite de sortie.
        """
        html_p, css_p, js_p = bundle
        fichiers: Dict[str, str] = {}
        prefixes: Dict[str, str] = {}
        tronques: List[str] = []
        for rang, chemin in enumerate(bundle, 1):
            if chemin in fichiers:
                continue  # déjà sorti de la page par extraire_en_ligne
            set_progress(task.id, "generation", f"Fichier {rang}/3 : {chemin}, par {model}…")
            code, tronque = await self._ecrire_fichier(
                task, model, bundle_step_context(contexte, bundle, chemin, fichiers), chemin, reference,
                (images or None) if chemin != js_p else None)
            if tronque:
                tronques.append(chemin)
            if chemin == html_p:
                # Le modèle a quand même écrit styles ou script dans la page :
                # on les sort vers leurs fichiers plutôt que de les perdre
                page, css, js = extraire_en_ligne(code, css_p, js_p)
                fichiers[html_p] = page
                for extrait, cible in ((css, css_p), (js, js_p)):
                    if len(extrait) >= self.SEUIL_EXTRAIT:
                        fichiers[cible] = extrait
                    elif extrait:
                        prefixes[cible] = extrait
            else:
                fichiers[chemin] = f"{prefixes[chemin]}\n\n{code}" if chemin in prefixes else code

        task.generated_code = join_multi_file({p: fichiers[p] for p in bundle if p in fichiers})
        metadata = dict(task.task_metadata or {})
        metadata.pop('fichier_a_ajuster', None)
        metadata['artifact_path'] = html_p
        metadata['artifact_files'] = [p for p in bundle if p in fichiers]
        # Fichier coupé par la limite de sortie : dit à l'écran de validation
        if tronques:
            metadata['fichiers_tronques'] = tronques
        else:
            metadata.pop('fichiers_tronques', None)
        task.task_metadata = metadata
        logger.info(f"📄 Tâche {task.id} : page en {len(fichiers)} fichiers ({', '.join(fichiers)})")

    async def _ecrire_fichier(self, task: Task, model: str, contexte: str, chemin: str,
                              reference: str, images: Optional[list]) -> tuple:
        """Un fichier de la page, redemandé une fois si la réponse n'en est pas un.

        Renvoie (contenu, coupé par la limite de longueur ?).
        """
        for essai in (1, 2):
            code = await self.llm_client.generate_code(
                task, model_override=model, workspace_context=contexte,
                document_context=reference or None, images=images,
            )
            code = retirer_preambule(code, chemin)
            tronque = bool(getattr(self.llm_client, 'derniere_sortie_tronquee', False))
            if fichier_plausible(code, chemin):
                return code, tronque
            logger.warning(f"⚠️ Tâche {task.id} : réponse sans le contenu de {chemin} "
                           f"(essai {essai}) : {code.strip()[:80]!r}")
            contexte += (f"\n\nATTENTION : ta réponse précédente n'était pas le contenu de `{chemin}` "
                         f"(« {code.strip()[:60]} »). Écris maintenant le fichier complet.")
        raise ValueError(f"Le modèle n'a pas écrit {chemin} : sa réponse était « {code.strip()[:80]} ». "
                         "Relance la tâche.")

    async def _ajuster_un_fichier(self, task: Task, model: str, contexte: str, bundle: List[str],
                                  fichiers: Dict[str, str], cible: str,
                                  reference: str, images: Optional[list]) -> None:
        """Réécrit un seul fichier de la page d'après le feedback (validation_notes)."""
        html_p, css_p, js_p = bundle
        set_progress(task.id, "generation", f"Correction de {cible} par {model}…")
        code, tronque = await self._ecrire_fichier(
            task, model, bundle_step_context(contexte, bundle, cible, fichiers, ajustement=True), cible,
            reference, (images or None) if cible != js_p else None)
        metadata = dict(task.task_metadata or {})
        tronques = [p for p in metadata.get('fichiers_tronques', []) if p != cible]
        if tronque:
            tronques.append(cible)
        if tronques:
            metadata['fichiers_tronques'] = tronques
        else:
            metadata.pop('fichiers_tronques', None)
        metadata.pop('fichier_a_ajuster', None)
        task.task_metadata = metadata
        fichiers = dict(fichiers)
        if cible == html_p:
            page, css, js = extraire_en_ligne(code, css_p, js_p)
            fichiers[html_p] = page
            for extrait, autre in ((css, css_p), (js, js_p)):
                if extrait:
                    fichiers[autre] = f"{fichiers.get(autre, '').rstrip()}\n\n/* Sorti de {html_p} */\n{extrait}\n"
        else:
            fichiers[cible] = code
        task.generated_code = join_multi_file({p: fichiers[p] for p in bundle if p in fichiers})
        logger.info(f"📄 Tâche {task.id} : {cible} corrigé, les autres fichiers inchangés")

    async def _handle_veille(self, task: Task) -> None:
        """Gère les tâches de veille — type unifié

        Recherche web via DuckDuckGo, guidée par les keywords et le contexte du projet.
        Produit un Rapport Radar structuré (pépites + stats + affinage).
        """
        logger.info(f"🔍 Running unified veille for task {task.id}")

        project = await self._get_project(task.project_id)
        model = await self._get_task_model(project.user_id)

        # Extraire keywords et exclusions
        keywords = self._extract_keywords(task)
        excluded_keywords = []

        # Portée demandée par l'utilisateur dans le formulaire. Elle était
        # enregistrée dans les metadata de la tâche mais jamais relue : choisir
        # « Visuelle » n'avait donc aucun effet, et toute veille repartait en
        # « actualités ». C'est la portée qui décide du pipeline, pas le titre.
        scope_demande = None
        libelle_scope = ((task.task_metadata or {}).get('scope') or '').strip().lower()
        if libelle_scope:
            try:
                scope_demande = VeilleScope(libelle_scope)
            except ValueError:
                logger.warning(f"Portée de veille inconnue '{libelle_scope}' sur la tâche {task.id}")

        # Si lié à un VeilleTopic, récupérer les exclusions et keywords affinés
        veille_topic = None
        if task.veille_topic_id:
            stmt = select(VeilleTopic).where(VeilleTopic.id == task.veille_topic_id)
            result = await self.db.execute(stmt)
            veille_topic = result.scalar_one_or_none()
            if veille_topic:
                # Utiliser les keywords du topic si disponibles (affinés au fil du temps)
                if veille_topic.keywords:
                    keywords = veille_topic.keywords
                excluded_keywords = veille_topic.excluded_keywords or []

        # Le sujet rattaché ne correspond pas à la portée demandée : c'est le
        # symptôme du bug ci-dessus, un sujet « actualités » ayant été créé par
        # défaut. Le choix explicite de l'utilisateur prime.
        if scope_demande and veille_topic and veille_topic.scope != scope_demande:
            logger.info(
                f"↻ Tâche {task.id} : portée demandée « {scope_demande.value} » ≠ sujet "
                f"« {veille_topic.scope.value} » — bascule vers un sujet {scope_demande.value}"
            )
            veille_topic = await self._get_or_create_veille_topic(
                project_id=project.id, scope=scope_demande, keywords=keywords
            )
            task.veille_topic_id = veille_topic.id
            if veille_topic.keywords:
                keywords = veille_topic.keywords
            excluded_keywords = veille_topic.excluded_keywords or []

        # Veille visuelle (moodboard) : pipeline images dédié
        if veille_topic and veille_topic.scope == VeilleScope.VISUAL:
            await self._handle_visual_veille(task, veille_topic, project, model)
            return
        if not veille_topic and scope_demande == VeilleScope.VISUAL:
            veille_topic = await self._get_or_create_veille_topic(
                project_id=project.id, scope=VeilleScope.VISUAL, keywords=keywords
            )
            task.veille_topic_id = veille_topic.id
            await self._handle_visual_veille(task, veille_topic, project, model)
            return

        # Générer des requêtes DuckDuckGo ciblées via LLM (fallback basique si LLM off)
        # Carnet du projet : sans lui la veille ne voit que le titre de sa tâche
        set_progress(task.id, "queries", "Préparation des requêtes de recherche…")
        memory = await build_project_memory(self.db, project, veille_topic)
        queries = await self._generate_veille_queries(task, model, veille_topic, memory)
        web_search = WebSearchService()

        # Phase 1 : Recherche web via DuckDuckGo (parallélisée avec asyncio.gather)
        async def _search_one(query: str) -> list:
            try:
                ddg_results = await web_search.search_text(query, max_results=7)
                results = [
                    {
                        'title': r.get('title', 'Sans titre'),
                        'url': r.get('href', ''),
                        'description': r.get('body', ''),
                        'source_platform': 'DuckDuckGo',
                        # Vignette fournie par le moteur quand il en a une
                        'image': r.get('image'),
                    }
                    for r in ddg_results
                ]
                logger.info(f"🔎 DDG query '{query}' → {len(results)} résultats")
                return results
            except Exception as e:
                logger.warning(f"DuckDuckGo search failed for '{query}': {e}")
                return []

        set_progress(task.id, "search", f"Recherche web · {len(queries)} requêtes")
        search_results = await asyncio.gather(*[_search_one(q) for q in queries])
        raw_results = [r for batch in search_results for r in batch]

        # Phase 1 bis : flux RSS. Source gratuite et fiable là où DuckDuckGo répond
        # souvent 403 et où Brave est payant. Les flux du topic priment sur les
        # listes par défaut ; `task_metadata['rss_feeds']` reste accepté.
        feed_urls = [
            str(src) for src in (
                (task.task_metadata or {}).get('rss_feeds')
                or (veille_topic.sources if veille_topic else None)
                or []
            ) if str(src).startswith('http')
        ]
        scope_name = veille_topic.scope.value if veille_topic else 'news'

        # Anti-doublon persistant : les URLs déjà vues pour ce sujet sont écartées,
        # pour que chaque scan ne ramène que du neuf (équivalent en base du fichier
        # d'historique de l'outil OpenWebUI, mais par sujet et sans fichier à gérer).
        seen_before: set = set()
        if veille_topic:
            seen_before = set((await self.db.execute(
                select(VeilleResult.url).where(
                    VeilleResult.topic_id == veille_topic.id,
                    VeilleResult.url.isnot(None),
                )
            )).scalars().all())

        # Termes de filtrage : mots-clés du sujet, vocabulaire du projet, et surtout
        # les termes des requêtes générées — elles comptent 2 formulations FR et 2 EN,
        # ce qui fait le pont vers les flux anglophones.
        # Uniquement des termes DISTINCTIFS : le vocabulaire en prose du projet
        # (« page », « site », « interactive ») faisait passer n'importe quel article.
        feed_terms = [k for k in keywords if k.casefold() not in GENERIC_VISUAL_TERMS]
        for group in _query_terms(queries):
            feed_terms += group

        # Bibliothèque personnelle de l'utilisateur : les sources qu'il a ajoutées
        # au fil de ses recherches priment sur le catalogue intégré.
        user_feeds = [
            {"url": f.url, "tags": f.tags or []}
            for f in (await self.db.execute(
                select(RssFeed).where(RssFeed.user_id == project.user_id, RssFeed.enabled.is_(True))
            )).scalars().all()
        ]

        set_progress(task.id, "rss", "Lecture des flux RSS…")
        async with WebResearchModule() as research:
            rss_results = await research.search_rss_articles(
                terms=feed_terms,
                feeds=feed_urls or None,
                scope=scope_name,
                exclude_urls=seen_before,
                user_feeds=user_feeds,
            )
        raw_results += rss_results
        logger.info(f"📰 RSS : {len(rss_results)} articles neufs ajoutés "
                    f"({len(seen_before)} déjà vus ignorés, {len(user_feeds)} flux perso disponibles)")

        # Dédoublonner par URL
        seen_urls = set()
        unique_results = []
        for r in raw_results:
            url = r.get('url', '')
            if url and url not in seen_urls:
                seen_urls.add(url)
                unique_results.append(r)
            elif not url:
                unique_results.append(r)

        total_scanned = len(unique_results)
        logger.info(f"📊 Total brut : {total_scanned} résultats uniques avant analyse")

        # Phase 2 : Analyse de pertinence
        analyzed_results = []
        # Réutilise le topic déjà lié à la tâche, sinon récupère/crée par scope
        if veille_topic is not None:
            topic = veille_topic
        else:
            topic = await self._get_or_create_veille_topic(
                project_id=project.id,
                # La portée choisie par l'utilisateur, « actualités » à défaut
                scope=scope_demande or VeilleScope.NEWS,
                keywords=keywords
            )

        # Lier la tâche au topic si pas déjà fait
        if not task.veille_topic_id:
            task.veille_topic_id = topic.id
            veille_topic = topic

        # Phase 2+3 dans un savepoint transactionnel : si l'analyse ou le radar
        # échoue, on rollback les VeilleResult insérés au lieu de laisser des orphelins.
        savepoint = await self.db.begin_nested()
        try:
            # Objectif précis de cette tâche de veille (titre + description)
            task_objective = task.description.strip() if task.description else task.title
            # Noter 20 articles un par un et les résumer : travail court et
            # structuré, pour le modèle rapide. Sur le modèle principal, ces
            # ~15 appels de 20-40 s retardaient les générations lancées à la main.
            modele_rapide = self.analyzer._FAST_FALLBACK_MODEL

            to_analyse = unique_results[:20]
            for index, result in enumerate(to_analyse, start=1):
                set_progress(
                    task.id, "analysis",
                    "Analyse de pertinence par l'IA",
                    current=index, total=len(to_analyse),
                )
                analysis = await self.analyzer.analyze_relevance(
                    content=result,
                    project_context={
                        'name': project.name,
                        'description': project.description,
                        'type': project.type.value,
                        'excluded_keywords': excluded_keywords,
                        'task_objective': task_objective,
                    },
                    keywords=keywords,
                    model=modele_rapide
                )

                # Sauvegarder si pertinent (score >= 0.5)
                if analysis['relevance_score'] >= 0.5:
                    ai_summary = await self.analyzer.generate_summary(
                        result.get('description', '')[:2000],
                        model=modele_rapide
                    )

                    veille_result = VeilleResult(
                        topic_id=topic.id,
                        task_id=task.id,
                        result_type=VeilleResultType.NEWS_ARTICLE,
                        title=result.get('title', 'Sans titre'),
                        url=result.get('url'),
                        description=result.get('description', ''),
                        source_platform=result.get('source_platform', ''),
                        # Illustration de l'article, déjà fournie par le moteur ou
                        # le flux : elle rend le radar lisible d'un coup d'œil et
                        # permet d'envoyer la trouvaille au moodboard.
                        image_url=result.get('image'),
                        thumbnail_url=result.get('image'),
                        ai_summary=ai_summary,
                        relevance_score=analysis['relevance_score'] * 100,
                        key_points=analysis['key_points'],
                        relevance_reason=analysis['reason'],
                        status=VeilleResultStatus.NEW
                    )
                    self.db.add(veille_result)
                    await self.db.flush()

                    # Accumuler pour le Radar
                    analyzed_results.append({
                        'title': result.get('title', 'Sans titre'),
                        'url': result.get('url', ''),
                        'description': result.get('description', ''),
                        'relevance_score': analysis['relevance_score'],
                        'reason': analysis['reason'],
                        'key_points': analysis['key_points'],
                        'ai_summary': ai_summary,
                        'source_platform': result.get('source_platform', ''),
                        'result_id': veille_result.id,
                    })

            logger.info(f"✅ {len(analyzed_results)} résultats pertinents sauvegardés")

            set_progress(task.id, "radar", "Rédaction du rapport…")
            # Phase 3 : Générer le Rapport Radar
            radar = await self.analyzer.generate_radar_report(
                analyzed_results=analyzed_results,
                project_context={
                    'name': project.name,
                    'description': project.description,
                    'type': project.type.value,
                    'excluded_keywords': excluded_keywords,
                },
                keywords=keywords,
                total_scanned=total_scanned,
                model=model
            )

            task.radar_report = radar
            await savepoint.commit()
        except Exception as e:
            await savepoint.rollback()
            logger.error(f"❌ Veille analysis/radar failed for task {task.id}, rolled back VeilleResults: {e}")
            raise
        # Fallback texte pour l'affichage classique
        task.generated_code = (
            f"🔍 Rapport Radar — {len(analyzed_results)} pépites trouvées sur {total_scanned} résultats scannés.\n\n"
            + "\n".join(
                f"• [{r.get('relevance_score', 0)*100:.0f}%] {r.get('title', '')}\n  {r.get('url', '')}"
                for r in analyzed_results[:10]
            )
        )

    async def _handle_visual_veille(self, task: Task, topic, project, model: str) -> None:
        """Veille visuelle : collecte de références d'images libres (moodboard).

        Sources sans clé API (Openverse, Art Institute of Chicago, Met Museum,
        Wikimedia Commons) + flux RSS design (ceux de topic.sources, sinon défaut).
        Filtrage léger par métadonnées — pas de scoring LLM image par image
        (trop lent en local).
        """
        logger.info(f"🖼 Running visual veille for task {task.id} (topic {topic.id})")

        keywords = topic.keywords or self._extract_keywords(task)
        excluded = [k.casefold() for k in (topic.excluded_keywords or [])]

        # Sans le carnet du projet, un topic sans mots-clés cherchait littéralement
        # « veille visuelle » et ramenait des avions de ligne et des vierges à l'enfant.
        set_progress(task.id, "queries", "Préparation des requêtes d'images…")
        memory = await build_project_memory(self.db, project, topic)

        # Requêtes anglaises courtes (les APIs d'images répondent mieux en anglais).
        # Les mots-clés saisis par l'utilisateur passent en premier : ils expriment
        # son intention explicite, là où le LLM varie d'une exécution à l'autre.
        queries = _merge_queries(
            [' '.join(str(k).split()[:3]) for k in (topic.keywords or [])],
            await self._generate_visual_queries(task, keywords, memory),
        )

        # Le carnet est en français, les banques d'images indexent en anglais :
        # les requêtes traduites servent de pont pour la notation lexicale.
        strong_terms = _query_terms(queries)
        flat_terms = [t for group in strong_terms for t in group]
        memory.extend_vocabulary(*queries, *(keywords or []))

        # Les flux RSS ne sont pas interrogeables : ils sont filtrés sur des termes.
        # Leur passer `keywords` était inutile quand le topic n'en a pas — d'où zéro
        # résultat design alors que ce sont les meilleures sources pour ce projet.
        feed_terms = [k for k in (keywords or []) if k.casefold() != task.title.casefold()]

        set_progress(task.id, "images", f"Collecte d'images · {len(queries)} requêtes")
        async with WebResearchModule() as research:
            images = await research.search_visual_references(
                queries,
                keywords=(feed_terms + flat_terms) or None,
                feeds=[src for src in (topic.sources or []) if str(src).startswith("http")] or None,
            )

        # Filtrage par exclusions (titre/description)
        if excluded:
            images = [
                img for img in images
                if not any(
                    exc in f"{img.get('title', '')} {img.get('description', '')}".casefold()
                    for exc in excluded
                )
            ]

        # Notation par recouvrement avec le vocabulaire du projet, puis coupe.
        # Les APIs musée (Met, AIC) répondent par du repli classique dès que la
        # requête sort de leur fonds : sans ce tri le moodboard est du bruit.
        set_progress(task.id, "scoring", f"Tri de {len(images)} références…")
        total_found = len(images)

        # 1er tri, lexical et instantané : il sert surtout à choisir quelles
        # images valent le coût d'un regard du modèle.
        if memory.is_thin() and not strong_terms:
            for img in images:
                img['relevance_score'] = 50.0
        else:
            for img in images:
                img['relevance_score'] = score_against_memory(img, memory, strong_terms)
        images.sort(key=lambda i: i['relevance_score'], reverse=True)

        # 2e tri, par la vision : les sources nomment leurs images « IMG_8531.JPG »
        # et une image intitulée « Brutalist Design » s'est révélée être un tracteur.
        # Seul un modèle qui regarde peut trancher (~0,7 s par vignette).
        recherche = " ; ".join(queries) or (project.description or project.name)
        set_progress(task.id, "vision", f"Examen des images par l'IA · {min(len(images), 24)}")
        images = await score_images_with_vision(images[:32], recherche)
        images.sort(key=lambda i: i.get('relevance_score', 0), reverse=True)
        images = [img for img in images if img.get('relevance_score', 0) >= 55.0][:24]
        logger.info(f"🖼 Pertinence : {len(images)}/{total_found} références retenues")

        for img in images:
            self.db.add(VeilleResult(
                topic_id=topic.id,
                task_id=task.id,
                result_type=VeilleResultType.VISUAL_REFERENCE,
                # « IMG_8531.JPG » ne dit rien : préférer ce que le modèle a vu
                title=(img['vision_description']
                       if img.get('vision_description') and titre_illisible(img.get('title', ''))
                       else img.get('title', 'Sans titre'))[:500],
                url=img.get('url'),
                description=img.get('description', ''),
                ai_summary=img.get('vision_description'),
                image_url=img.get('image_url'),
                thumbnail_url=img.get('thumbnail_url'),
                license=img.get('license'),
                source_platform=img.get('source_platform'),
                # Score lexical (pas de LLM par image : trop lent en local)
                relevance_score=img.get('relevance_score', 50.0),
                status=VeilleResultStatus.NEW,
            ))

        await self.db.flush()
        sources = ', '.join(sorted(set(i.get('source_platform', '') for i in images))) or '—'
        report = [
            f"Veille visuelle : {len(images)} références retenues sur {total_found} trouvées ({sources}).",
            f"Requêtes utilisées : {' ; '.join(queries)}",
        ]
        if not images:
            report.append(
                "Aucune image ne correspondait vraiment au projet : mieux vaut un moodboard vide "
                "qu'un moodboard au hasard. Précise les mots-clés de la veille, ou ajoute des flux "
                "RSS adaptés dans les sources du topic."
            )
        elif len(images) < total_found / 4:
            report.append(
                "Peu de résultats pertinents : les sources interrogées couvrent mal ce sujet. "
                "Des mots-clés plus précis sur le topic amélioreront nettement la récolte."
            )
        task.generated_code = "\n".join(report)
        logger.info(f"🖼 Visual veille done: {len(images)} references saved")

    async def _generate_visual_queries(self, task: Task, keywords: List[str], memory=None) -> List[str]:
        """Génère 2-3 requêtes anglaises courtes pour les APIs d'images.

        Les requêtes sortent du carnet du projet, pas du titre de la tâche : « Veille
        visuelle » ne décrit rien et produisait des résultats aléatoires.
        """
        base = ", ".join(keywords[:5]) if keywords else task.title
        brief = getattr(memory, 'brief', '') or ''
        avoid = getattr(memory, 'disliked', []) or []

        context_block = f"PROJECT BRIEF (source of truth):\n{brief}\n\n" if brief else ""
        avoid_block = (
            "AVOID anything resembling: " + " ; ".join(f'"{t}"' for t in avoid[:4]) + "\n"
        ) if avoid else ""

        # Openverse / AIC / Met / Commons font de la recherche par MOTS-CLES, pas
        # semantique : mesure du 20/09/2026 — « glitch » rend 20 images de glitch,
        # « glitch art brutalist aesthetic » en rend zero. D'ou des requetes tres courtes.
        prompt = f"""{context_block}Write 3 very short English image-search queries to find VISUAL references for the moodboard of this project. Focus on what the images should LOOK LIKE: medium, technique, material, aesthetic.

Keywords given by the user: {base}
{avoid_block}
RULES:
- English only, ONE or TWO words per query - three at the very most
- These are keyword image databases, NOT semantic search: long queries return NOTHING
- Use the single most distinctive visual term, e.g. "glitch", "typography", "light installation", "generative art"
- Never describe the research activity ("visual watch", "moodboard", "inspiration" are FORBIDDEN)
- Three different angles on the project, one query per line, no numbering, no quotes"""
        try:
            response = await self.analyzer._generate_text_async(
                prompt, model=self.analyzer._FAST_FALLBACK_MODEL
            )
            BANNED = ('visual watch', 'visual monitoring', 'veille', 'moodboard',
                      'mood board', 'inspiration board', 'image search', 'references')
            queries = [
                line.strip().lstrip('-•*0123456789.) ').strip('"\'« »')
                for line in response.strip().split('\n')
                if 2 < len(line.strip()) < 60
            ]
            queries = [q for q in queries if not any(b in q.casefold() for b in BANNED)]
            # Filet : le modele rallonge souvent malgre la consigne, et au-dela
            # de trois mots ces APIs ne renvoient plus rien du tout
            # Deux mots maximum : mesuré, « ascii art » rend 8 résultats sur
            # Internet Archive quand « ASCII typography brutalist » en rend 0.
            queries = [' '.join(q.split()[:2]) for q in queries][:3]
            if queries:
                logger.info(f"🖼 Visual queries: {queries}")
                return queries
        except Exception as e:
            logger.warning(f"Visual query generation failed: {e}")
        if keywords:
            return [" ".join(keywords[:3])]
        vocabulary = getattr(memory, 'vocabulary', []) or []
        if vocabulary:
            return [" ".join(vocabulary[:3])]
        return [task.title]

    async def _fichiers_du_projet(self, task: Task, project: Project, avec_code: bool = True,
                                  deja: Optional[List[str]] = None, avec_date: bool = True) -> str:
        """La boîte Projets : les fichiers du projet, notés au journal (13/12),
        précédés de la date du jour (15/12). Rédaction, recherche et administratif
        la reçoivent tout en haut de leur consigne (noyée entre 44 000 caractères
        de documents, le modèle n'en tenait pas compte) : avec_date=False."""
        aujourd_hui = date_du_jour() if avec_date else ""
        try:
            texte, lus = await boite_projets.fichiers_pour_une_tache(self.db, task, project, avec_code=avec_code,
                                                                     deja=deja or [])
        except Exception as e:  # lire le dossier ne doit jamais faire échouer la tâche
            logger.warning(f"📦 Task {task.id}: fichiers du projet illisibles : {e}")
            return aujourd_hui
        boite_projets.noter(project, f"la tâche « {task.title[:60]} »", "a lu", lus)
        return "\n\n".join(p for p in (aujourd_hui, texte) if p)

    async def _handle_document_writing(self, task: Task) -> None:
        """Gère la rédaction de documents"""
        logger.info(f"📄 Generating document for task {task.id}")

        project = await self._get_project(task.project_id)
        model = await self._get_text_model(project.user_id)

        metadata = task.task_metadata or {}
        # Les sous-tâches cochables deviennent le plan du document
        items = checklist_items(task.description)
        sections = metadata.get('sections') or (
            [{"name": item, "max_words": 250} for item in items] if len(items) >= 2 else [
                {"name": "Introduction", "max_words": 200},
                {"name": "Contenu principal", "max_words": 500},
                {"name": "Conclusion", "max_words": 150}
            ]
        )

        set_progress(task.id, "context", "Lecture des résultats des tâches précédentes…")
        upstream = await build_upstream_context(self.db, task)
        documents = await build_document_context(
            self.db, project.id,
            objective=f"{task.title} {task.description or ''}",
            include_images=False,
        )

        set_progress(task.id, "generation", f"Rédaction par {model}…")
        # Le brief : la consigne de l'analyse (llm_prompt) si elle existe, sinon la
        # description. Les sections explicites (metadata) ou les sous-tâches font le plan.
        consigne = (task.llm_prompt or '').strip()
        brief = "\n\n".join(p for p in (f"{task.title}", brief_without_checklist(task.description), consigne) if p)
        plan = [s['name'] for s in sections] if (metadata.get('sections') or len(items) >= 2) else []
        suivi: dict = {}
        # De quoi vérifier ce que le texte explique : ses fichiers en entier et ses mots.
        # Sans fichier à lui, rien à quoi comparer ; un contrat ou un devis fixe des
        # règles, il n'explique pas des faits : pas de relecture.
        from app.services.affirmations import SES_MOTS, rend_compte
        from app.services.boite_projets import textes_deposes
        ses_fichiers = "\n\n".join(p for p in (textes_deposes(project), documents.text) if p)
        ses_mots = "\n\n".join(p for p in (brief, task.validation_notes, task.user_notes, project.description, upstream) if p)
        document = await self.doc_generator.write_deliverable(
            suivi=suivi,
            sources=f"{ses_fichiers}{SES_MOTS}{ses_mots}" if ses_fichiers.strip() and rend_compte(task.title) else None,
            project_name=project.name,
            project_description=project.description,
            brief=brief,
            plan=plan,
            documents="\n\n".join(p for p in (documents.text, await self._fichiers_du_projet(task, project, avec_date=False)) if p),
            upstream=upstream,
            model=model,
            feedback="\n\n".join(p for p in (task.validation_notes, task.user_notes) if p and p.strip()) or None,
            precedente=(task.task_metadata or {}).get("version_precedente"),
        )

        if not (document or '').strip():
            raise RuntimeError(
                "Le modèle n'a produit aucun document. Essaie un autre modèle dans "
                "Paramètres, ou précise la description de la tâche."
            )
        task.generated_code = document
        # Les additions encore fausses se montrent (page de la tâche, café) ; les
        # autres documents qu'il demande dans sa réponse ont chacun leur tâche
        from app.services import compta
        provisoires = compta.chiffres_provisoires(document, compta.fiches_du_projet(project), f"{brief} {task.user_notes or ''}")
        task.task_metadata = {**(task.task_metadata or {}), "controles": [*(suivi.get("erreurs") or []), *provisoires],
                              "retires": suivi.get("retires") or [], "a_verifier": suivi.get("a_verifier") or []}
        if suivi.get("a_part"):
            from app.services import documents_a_part
            crees = await documents_a_part.creer(self.db, task, suivi["a_part"], task.user_notes)
            logger.info(f"📄 Task {task.id}: {len(crees)} document(s) à rédiger à part")

    async def _handle_funding_search(self, task: Task) -> None:
        """Gère la recherche de financements (appels à projets, résidences, subventions).

        Recherche via DuckDuckGo avec des requêtes orientées appels à projets —
        search_data_gouv() ne renvoyait que des datasets, hors-sujet ici.
        """
        logger.info(f"💰 Searching funding for task {task.id}")

        project = await self._get_project(task.project_id)
        model = await self._get_task_model(project.user_id)

        keywords = self._extract_keywords(task)

        # Recherche web orientée financements
        funding_memory = await build_project_memory(self.db, project)
        queries = await self._generate_funding_queries(task, funding_memory)
        web_search = WebSearchService()

        async def _search_one(query: str) -> list:
            try:
                ddg_results = await web_search.search_text(query, max_results=7)
                logger.info(f"💰 DDG funding query '{query}' → {len(ddg_results)} résultats")
                return [
                    {
                        'title': r.get('title', 'Sans titre'),
                        'url': r.get('href', ''),
                        'description': r.get('body', ''),
                        'source_platform': 'DuckDuckGo',
                    }
                    for r in ddg_results
                ]
            except Exception as e:
                logger.warning(f"DuckDuckGo funding search failed for '{query}': {e}")
                return []

        search_results = await asyncio.gather(*[_search_one(q) for q in queries])
        results = [r for batch in search_results for r in batch]

        # Source structurée : Aides-Territoires (deadlines fiables), si clé configurée
        async with WebResearchModule() as research:
            at_results = await research.search_aides_territoires(
                keywords=keywords or [task.title],
                api_key=app_settings.AIDES_TERRITOIRES_API_KEY or None,
            )
        results = at_results + results

        # Dédoublonner par URL
        seen_urls = set()
        unique_results = []
        for r in results:
            url = r.get('url', '')
            if url and url not in seen_urls:
                seen_urls.add(url)
                unique_results.append(r)
        results = unique_results

        # Analyse et filtrage
        filtered_count = 0
        deadlines_found = 0
        # Notation et résumés sur le modèle rapide (voir _handle_veille)
        modele_rapide = self.analyzer._FAST_FALLBACK_MODEL
        async with WebResearchModule() as research:
            for result in results[:10]:
                analysis = await self.analyzer.analyze_relevance(
                    content=result,
                    project_context={
                        'name': project.name,
                        'description': project.description,
                        'type': project.type.value
                    },
                    keywords=keywords,
                    model=modele_rapide
                )

                if analysis['relevance_score'] < 0.7:
                    continue

                # Extraction des détails depuis la PAGE (le snippet DDG ne
                # contient presque jamais la deadline) — sauf si la source
                # structurée (Aides-Territoires) la fournit déjà
                deadline_dt = self._parse_deadline(result.get('deadline'))
                page_text = ""
                if result.get('url') and not deadline_dt:
                    page_text = await research.fetch_page_text(result['url'])

                funding_details = await self.analyzer.extract_key_information(
                    content=page_text or result.get('description', ''),
                    info_type='funding_details',
                    model=model
                )
                if not deadline_dt:
                    deadline_dt = self._parse_deadline(funding_details.get('deadline'))
                if deadline_dt:
                    deadlines_found += 1

                topic = await self._get_or_create_veille_topic(
                    project_id=project.id,
                    scope=VeilleScope.FUNDING,
                    keywords=keywords
                )

                veille_result = VeilleResult(
                    topic_id=topic.id,
                    task_id=task.id,
                    result_type=VeilleResultType.CALL_FOR_PROPOSALS,
                    title=result.get('title', 'Sans titre'),
                    url=result.get('url'),
                    description=result.get('description', ''),
                    ai_summary=await self.analyzer.generate_summary(
                        (page_text or result.get('description', ''))[:2000],
                        model=modele_rapide
                    ),
                    relevance_score=analysis['relevance_score'] * 100,
                    key_points=analysis['key_points'],
                    relevance_reason=analysis['reason'],
                    result_metadata=funding_details,
                    deadline=deadline_dt,
                    status=VeilleResultStatus.ACTIONABLE
                )
                self.db.add(veille_result)
                filtered_count += 1

        await self.db.flush()

        # Résumé
        summary = (
            f"Recherche de financements : {filtered_count} opportunités trouvées"
            f"{f', {deadlines_found} avec date limite identifiée' if deadlines_found else ''}."
        )
        task.generated_code = summary

    @staticmethod
    def _parse_deadline(value) -> Optional[datetime]:
        """Parse une deadline 'YYYY-MM-DD' (ou ISO) renvoyée par le LLM ou une API.
        Retourne None pour 'non spécifié' et les dates passées de plus d'un an."""
        if not value or not isinstance(value, str):
            return None
        value = value.strip()[:10]
        try:
            dt = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
        if dt < datetime.now(timezone.utc) - timedelta(days=365):
            return None
        return dt

    async def _handle_research(self, task: Task) -> None:
        """Recherche réelle : requêtes web, pages lues, synthèse sourcée.

        Avant, ce handler rendait un « plan de recherche » — la liste des sites
        qu'il faudrait consulter. Un plan n'est pas un résultat : l'utilisateur
        se retrouvait avec le travail entier à faire. SearXNG tourne à côté, le
        module de veille sait lire une page : on cherche vraiment.
        """
        logger.info(f"🔬 Research for task {task.id}")

        project = await self._get_project(task.project_id)
        model = await self._get_text_model(project.user_id)
        brief = "\n\n".join(p for p in (
            task.title, brief_without_checklist(task.description), (task.llm_prompt or '').strip()) if p)

        set_progress(task.id, "context", "Lecture du contexte du projet…")
        upstream = await build_upstream_context(self.db, task)
        documents = await build_document_context(
            self.db, project.id,
            objective=f"{task.title} {task.description or ''}", include_images=False,
        )

        set_progress(task.id, "queries", "Choix des requêtes…")
        requetes = await self._generate_research_queries(task, project)
        sources = await self._collect_sources(task, requetes) if requetes else []
        logger.info(f"🔬 Task {task.id}: {len(requetes)} requêtes, {len(sources)} sources lues")

        set_progress(task.id, "generation", f"Synthèse par {model}…")
        original_prompt = task.llm_prompt
        task.llm_prompt = prompt_synthese(
            project_name=project.name, project_description=project.description,
            brief=brief, requetes=requetes, sources=sources,
            documents="\n\n".join(p for p in (documents.text, await self._fichiers_du_projet(task, project, avec_date=False)) if p),
            upstream=upstream,
        )
        try:
            result = await self.llm_client.generate_text(task, model_override=model)
        finally:
            task.llm_prompt = original_prompt
        task.generated_code = result if result and result.strip() else f"[Recherche à effectuer]\n\n{brief}"

    async def _generate_research_queries(self, task: Task, project: Project) -> List[str]:
        """3 à 5 requêtes web pour une tâche de recherche, par le modèle rapide."""
        try:
            reponse = await self.analyzer._generate_text_async(
                prompt_requetes(project.name, project.description, task.title,
                                brief_without_checklist(task.description) or task.llm_prompt),
                model=self.analyzer._FAST_FALLBACK_MODEL,
            )
            requetes = parser_requetes(reponse)
        except Exception as e:
            logger.warning(f"🔬 Task {task.id}: requêtes impossibles ({e}), repli sur le titre")
            requetes = []
        return requetes or [task.title]

    async def _collect_sources(self, task: Task, requetes: List[str], max_pages: int = 8) -> List[dict]:
        """Cherche chaque requête, lit les premières pages, rend des sources numérotables."""
        trouves: List[dict] = []
        vus = set()
        web_search = WebSearchService()
        for i, requete in enumerate(requetes, 1):
            set_progress(task.id, "search", f"Recherche web : « {requete} »", i, len(requetes))
            try:
                resultats = await web_search.search_text(requete, max_results=6)
            except Exception as e:
                logger.warning(f"🔬 Recherche « {requete} » en échec : {e}")
                continue
            for r in resultats:
                url = r.get('href') or r.get('url')
                if url and url not in vus:
                    vus.add(url)
                    trouves.append({'title': r.get('title', ''), 'url': url, 'text': r.get('body', '')})

        sources: List[dict] = []
        async with WebResearchModule() as research:
            for i, s in enumerate(trouves[:max_pages], 1):
                set_progress(task.id, "read", f"Lecture : {s['title'][:60] or s['url']}", i, min(len(trouves), max_pages))
                texte = await research.fetch_page_text(s['url'], max_chars=3500)
                # Page illisible (PDF, blocage, vide) : l'extrait du moteur vaut mieux que rien
                s['text'] = texte if len(texte) >= 300 else (s.get('text') or '')
                if s['text']:
                    sources.append(s)
        return sources

    async def _handle_administrative(self, task: Task) -> None:
        """Génère une checklist administrative détaillée via LLM"""
        logger.info(f"📋 Generating administrative checklist for task {task.id}")

        project = await self._get_project(task.project_id)
        model = await self._get_text_model(project.user_id)

        original_prompt = task.llm_prompt or task.description or task.title
        upstream = await build_upstream_context(self.db, task)
        fichiers = await self._fichiers_du_projet(task, project, avec_date=False)
        task.llm_prompt = f"""{date_du_jour()}

{original_prompt}
{chr(10) + upstream + chr(10) if upstream else ''}{chr(10) + fichiers + chr(10) if fichiers else ''}
INSTRUCTIONS SUPPLÉMENTAIRES:
Génère une checklist administrative détaillée avec:
1. Résumé de la tâche (une phrase)
2. Étapes concrètes numérotées (avec sous-étapes si nécessaire)
3. Outils/ressources recommandés
4. Points d'attention (risques, délais, pièges)
5. Critères de complétion
6. Estimation de temps par étape
Sois concret et directement applicable. Format Markdown."""

        result = await self.llm_client.generate_text(task, model_override=model)
        task.llm_prompt = original_prompt  # Restaure le prompt original
        task.generated_code = result if result and result.strip() else f"[Tâche administrative]\n\n{original_prompt}"

    async def _get_task_model(self, user_id: int) -> str:
        """Récupère le modèle préféré de l'utilisateur pour le code"""
        user_settings = await self._get_user_settings(user_id)
        preferred = user_settings.ollama_model_code if user_settings else app_settings.OLLAMA_MODEL_CODE
        return resolve_model(preferred, "code")

    async def _get_text_model(self, user_id: int) -> str:
        """Récupère le modèle préféré de l'utilisateur pour la génération de texte.
        Utilise ollama_model_text si défini, sinon fallback sur ollama_model_code."""
        user_settings = await self._get_user_settings(user_id)
        if not user_settings:
            preferred = app_settings.OLLAMA_MODEL_CODE
        elif user_settings.ollama_model_text:
            preferred = user_settings.ollama_model_text
        else:
            preferred = user_settings.ollama_model_code
        return resolve_model(preferred, "texte")

    async def handle_failure(self, task: Task, error: Exception) -> None:
        """Gestion de l'échec avec tracking du retry"""
        task.retry_count = (task.retry_count or 0) + 1
        task.last_failed_at = datetime.utcnow()
        task.status = TaskStatus.FAILED
        # Rendre l'erreur visible dans l'UI (TaskDetail affiche validation_notes)
        task.validation_notes = f"Échec ({task.retry_count}/3) : {str(error)[:500]}"

        logger.error(f"❌ Task {task.id} failed (attempt {task.retry_count}/3): {error}")

        await self._log_event(
            task_id=task.id,
            event_type=TaskEventType.GENERATION_FAILED,
            details={
                'error': str(error),
                'error_type': type(error).__name__,
                'retry_count': task.retry_count
            }
        )
        await self.db.flush()

    @staticmethod
    def _get_retry_cooldown_minutes(retry_count: int) -> int:
        """Backoff exponentiel : 1min → 5min → 15min selon le nombre de retries"""
        cooldowns = {0: 1, 1: 5, 2: 15}
        return cooldowns.get(retry_count, 15)

    async def _retry_failed_tasks(self, max_retries: int = 3) -> int:
        """Remet en READY les tâches FAILED éligibles au retry (batch configurable).

        Utilise un backoff exponentiel : cooldown croissant selon retry_count.
        """
        # En UTC avec fuseau : la base renvoie des dates avec fuseau, et la
        # comparaison avec utcnow() (sans fuseau) faisait échouer tout le cycle
        # de la file dès qu'une tâche en échec attendait sa relance.
        now = datetime.now(timezone.utc)
        batch_size = app_settings.ORCHESTRATOR_BATCH_SIZE

        # Récupérer les tâches FAILED candidates (retry_count < max et last_failed_at défini)
        stmt = (
            select(Task)
            .filter(Task.status == TaskStatus.FAILED)
            .join(Project, Project.id == Task.project_id)
            .filter(Project.status.in_(ACTIVE_STATUSES))
            .filter(Task.retry_count < max_retries)
            .filter(Task.last_failed_at != None)  # noqa: E711
            .order_by(Task.last_failed_at.asc())
            .limit(batch_size * 2)  # Marge pour filtrer par cooldown
        )
        result = await self.db.execute(stmt)
        candidates = result.scalars().all()

        retried = 0
        for task in candidates:
            if retried >= batch_size:
                break

            # Backoff exponentiel par tâche
            cooldown = self._get_retry_cooldown_minutes(task.retry_count)
            cutoff = now - timedelta(minutes=cooldown)

            failed_at = task.last_failed_at
            if failed_at.tzinfo is None:
                failed_at = failed_at.replace(tzinfo=timezone.utc)
            if failed_at > cutoff:
                continue  # Cooldown pas encore écoulé

            task.status = TaskStatus.READY
            retried += 1
            logger.info(
                f"🔄 Task {task.id} reset to READY "
                f"(retry {task.retry_count}/{max_retries}, cooldown was {cooldown}min)"
            )
            await self._log_event(
                task_id=task.id,
                event_type=TaskEventType.CODE_GENERATION_STARTED,
                details={'action': 'auto_retry', 'retry_count': task.retry_count, 'cooldown_minutes': cooldown}
            )

        if retried > 0:
            await self.db.flush()

        return retried

    # Helper methods

    async def _get_project(self, project_id: int) -> Project:
        """Récupère un projet"""
        stmt = select(Project).where(Project.id == project_id)
        result = await self.db.execute(stmt)
        return result.scalar_one()

    async def _get_user_settings(self, user_id: int) -> Optional[UserSettings]:
        """Récupère les settings utilisateur"""
        stmt = select(UserSettings).where(UserSettings.user_id == user_id)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def _get_or_create_veille_topic(
        self,
        project_id: int,
        scope: VeilleScope,
        keywords: List[str]
    ) -> VeilleTopic:
        """Récupère ou crée un topic de veille"""
        # Cherche un topic existant — first() et non scalar_one_or_none() :
        # plusieurs topics peuvent partager le même scope sur un projet
        stmt = (
            select(VeilleTopic)
            .where(VeilleTopic.project_id == project_id)
            .where(VeilleTopic.scope == scope)
            .order_by(VeilleTopic.created_at.desc())
            .limit(1)
        )
        result = await self.db.execute(stmt)
        topic = result.scalars().first()

        if not topic:
            # Crée un nouveau topic
            topic = VeilleTopic(
                project_id=project_id,
                name=f"Veille {scope.value}",
                scope=scope,
                keywords=keywords,
                scan_frequency="manual",
                enabled=True
            )
            self.db.add(topic)
            await self.db.flush()

        return topic

    def _extract_keywords(self, task: Task) -> List[str]:
        """Extrait les keywords d'une tâche"""
        if task.task_metadata and task.task_metadata.get('keywords'):
            return task.task_metadata['keywords']

        # Sinon, extrait des mots-clés basiques depuis la description
        if task.description:
            words = task.description.split()
            return [w for w in words if len(w) > 4][:10]

        return [task.title]

    async def _generate_funding_queries(self, task: Task, memory=None) -> List[str]:
        """Génère des requêtes DDG orientées appels à projets / résidences / subventions."""
        description = (task.description or "").strip()
        title = (task.title or "").strip()
        objective = f"{title}\n{description}" if description and description != title else title
        year = datetime.now(timezone.utc).year

        brief = getattr(memory, 'brief', '') or ''
        project_block = f"{brief}\n\n" if brief else ""

        prompt = f"""Tu es un expert en recherche de financements pour des projets artistiques et technologiques en France. Génère 4 requêtes de recherche DuckDuckGo pour trouver des appels à projets, résidences, subventions ou bourses correspondant au projet ci-dessous.

PROJET :
{project_block}{objective}

EXEMPLES DE BONNES REQUÊTES :
- appel à projets art numérique {year}
- résidence artiste installation lumière {year}
- subvention DRAC création numérique
- bourse fondation art technologie {year}

RÈGLES :
- Toutes en français (les financeurs visés sont français/européens)
- Inclure des termes comme : appel à projets, résidence, subvention, bourse, aide
- Court et naturel (4-8 mots par requête)
- Une requête par ligne, SANS tiret, SANS numérotation, SANS guillemets

Requêtes :"""

        try:
            query_model = self.analyzer._FAST_FALLBACK_MODEL
            response = await self.analyzer._generate_text_async(prompt, model=query_model)
            lines = []
            for line in response.strip().split('\n'):
                line = line.strip().lstrip('-•*0123456789.) ').strip('"\'« »')
                if line and 5 < len(line) < 120:
                    lines.append(line)
            if lines:
                logger.info(f"💰 Requêtes funding LLM générées : {lines[:4]}")
                return lines[:4]
        except Exception as e:
            logger.warning(f"Funding query generation failed, using fallback: {e}")

        keywords = self._extract_keywords(task)
        base = " ".join(keywords[:4]) if keywords else title
        return [
            f"appel à projets {base} {year}",
            f"résidence {base}",
            f"subvention {base} culture",
        ]

    def _build_veille_queries_fallback(self, keywords: List[str], task: Task) -> List[str]:
        """Fallback : construit des requêtes basiques si le LLM est indisponible"""
        base_kw = " ".join(keywords[:5])
        queries = [base_kw]
        if task.title and len(task.title) > 5:
            queries.append(task.title)
        if len(keywords) >= 2:
            queries.append(f"{' '.join(keywords[:3])} 2025 2026")
        return queries[:3]

    async def _generate_veille_queries(self, task: Task, model: str, veille_topic=None, memory=None) -> List[str]:
        """
        Génère 4 requêtes de recherche ciblées via LLM.
        Utilise le titre ET la description de la tâche, plus l'historique
        d'affinage utilisateur et les résultats écartés (exemples négatifs).
        Fallback sur _build_veille_queries_fallback si le LLM échoue.
        """
        description = (task.description or "").strip()
        title = (task.title or "").strip()
        objective = f"{title}\n{description}" if description and description != title else title

        # Contexte d'affinage : derniers ajustements utilisateur + résultats écartés
        refinement_context = ""
        if veille_topic is not None:
            parts = []
            history = list(veille_topic.refinement_history or [])[-3:]
            for h in history:
                if h.get("add_keywords"):
                    parts.append(f"l'utilisateur a AJOUTÉ les mots-clés : {', '.join(h['add_keywords'])}")
                if h.get("remove_keywords"):
                    parts.append(f"l'utilisateur a RETIRÉ les mots-clés : {', '.join(h['remove_keywords'])}")
                if h.get("add_excluded"):
                    parts.append(f"l'utilisateur veut EXCLURE : {', '.join(h['add_excluded'])}")
                if h.get("user_notes"):
                    parts.append(f"note utilisateur : {h['user_notes']}")
            if veille_topic.excluded_keywords:
                parts.append(f"termes à éviter absolument : {', '.join(veille_topic.excluded_keywords)}")

            # Titres des résultats écartés récents = exemples de hors-sujet
            dismissed_stmt = (
                select(VeilleResult.title, VeilleResult.user_notes)
                .where(
                    VeilleResult.topic_id == veille_topic.id,
                    VeilleResult.status == VeilleResultStatus.DISMISSED,
                )
                .order_by(VeilleResult.updated_at.desc())
                .limit(5)
            )
            dismissed = (await self.db.execute(dismissed_stmt)).all()
            if dismissed:
                # Avec sa raison quand il l'a donnée (« Pas utile » au café)
                parts.append(
                    "exemples de résultats JUGÉS HORS-SUJET par l'utilisateur : "
                    + " ; ".join(f"« {t} »" + (f" (sa raison : {n})" if n else "") for t, n in dismissed)
                )
            if parts:
                refinement_context = (
                    "\nAFFINAGE UTILISATEUR (à respecter impérativement) :\n- "
                    + "\n- ".join(parts) + "\n"
                )

        brief = getattr(memory, 'brief', '') or ''
        project_block = f"CONTEXTE DU PROJET :\n{brief}\n\n" if brief else ""

        prompt = f"""Tu es un expert en veille et recherche sur internet. Génère 4 requêtes de recherche DuckDuckGo efficaces pour trouver ce qui est demandé ci-dessous.

{project_block}OBJECTIF :
{objective}
{refinement_context}
EXEMPLES DE BONNES REQUÊTES (style naturel, courtes, qui fonctionnent bien sur DDG) :
- "open source sans-serif fonts GitHub free"
- "best free geometric sans serif typeface 2025"
- "Google Fonts sans-serif bold high impact"
- "polices gratuites sans empattement contemporaines"

RÈGLES :
- 2 requêtes en anglais, 2 en français
- Court et naturel (4-7 mots max par requête)
- Termes concrets : noms de sites (GitHub, Google Fonts, Behance), formats (.otf, .ttf), critères
- ÉVITER : "guide", "tutoriel", "définition", "actualité", "formation"
- Une requête par ligne, SANS tiret, SANS numérotation, SANS guillemets

Requêtes :"""

        try:
            # Utilise le modèle rapide (mistral) pour les requêtes — tâche courte et structurée,
            # pas besoin d'un gros modèle thinking. L'AnalyzerModule a le bon fallback intégré.
            query_model = self.analyzer._FAST_FALLBACK_MODEL
            response = await self.analyzer._generate_text_async(prompt, model=query_model)
            import re as _re
            lines = []
            for line in response.strip().split('\n'):
                line = line.strip().lstrip('-•*0123456789.) ').strip('"\'« »')
                # Supprimer les labels de langue ajoutés par le LLM (ex: " - English", " - Français")
                line = _re.sub(r'\s*[-–—]\s*(English|French|Anglais|Fran[çc]ais)\s*$', '', line, flags=_re.IGNORECASE).strip()
                if line and len(line) > 5:
                    lines.append(line)
            # Filtrer les lignes qui ressemblent à des explications (trop longues)
            queries = [l for l in lines if len(l) < 120][:4]
            if queries:
                logger.info(f"🧠 Requêtes veille LLM générées : {queries}")
                return queries
            else:
                logger.warning(f"LLM query generation returned empty/unparseable response (model={model}): {repr(response[:200])}")
        except Exception as e:
            logger.warning(f"LLM query generation failed, using fallback: {e}")

        keywords = self._extract_keywords(task)
        fallback = self._build_veille_queries_fallback(keywords, task)
        logger.info(f"🔙 Fallback veille queries: {fallback}")
        return fallback

    async def _log_event(self, task_id: int, event_type: TaskEventType, details: dict) -> None:
        """Log un événement"""
        log = TaskLog(
            task_id=task_id,
            event_type=event_type,
            details=details
        )
        self.db.add(log)
        await self.db.flush()
