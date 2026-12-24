"""
Module de génération de documents

Responsabilités :
- Rédaction de documents structurés
- Génération de budgets
- Création de rapports
- Adaptation du contenu selon le type de document
"""
import asyncio
import logging
import re
from typing import Dict, Any, List, Optional
import ollama
from app.services.model_registry import (
    resolve_model, think_kwargs, llm_limits, estimer_tokens, log_llm_call,
)
from app.services.modules.prompt_generator import PromptGeneratorModule, PromptTone

logger = logging.getLogger(__name__)


class DocumentGeneratorModule:
    """
    Module de génération de documents

    Utilisable pour :
    - Dossiers de financement
    - Rapports d'activité
    - Propositions de partenariat
    - Documentation technique
    """

    def __init__(self, ollama_host: str = "http://host.docker.internal:11434"):
        self.client = ollama.Client(host=ollama_host)
        self.prompt_generator = PromptGeneratorModule()
        logger.info(f"✅ DocumentGeneratorModule initialized")

    @staticmethod
    def _is_thinking_model(model: str) -> bool:
        """Modèles avec mode raisonnement natif (qwen3.x, deepseek-r1...)."""
        m = model.lower()
        return 'qwen3' in m or 'deepseek-r1' in m

    def _generate_with_llm(
        self,
        prompt: str,
        model: str = "mistral:7b-instruct-q4_K_M",
        max_tokens: int = 2000,
        system: Optional[str] = None,
    ) -> str:
        """Génère du texte avec le LLM"""
        model = resolve_model(model, "document")
        systeme = system or 'Tu es un rédacteur professionnel expert en documents institutionnels et techniques.'
        # Contexte d'après le prompt réel (le contexte amont — veille, recherche,
        # cahier des charges — dépasse vite un plafond fixe) et le modèle
        options = {
            'temperature': 0.7,
            **llm_limits(model, estimer_tokens(systeme) + estimer_tokens(prompt), max_tokens),
        }
        try:
            response = self.client.chat(
                model=model,
                messages=[
                    {
                        'role': 'system',
                        'content': systeme
                    },
                    {
                        'role': 'user',
                        'content': prompt
                    }
                ],
                options=options,
                # Désactive le mode thinking (qwen3.x) — sinon la réponse
                # part dans le champ thinking et le document sort vide
                **think_kwargs(model),
            )

            if log_llm_call("document", model, options, response) == "length":
                logger.warning(f"✂️ Document coupé à {options['num_predict']} tokens ({model})")
            content = response['message'].get('content') or ''
            if not content.strip():
                thinking = response['message'].get('thinking') or ''
                raise RuntimeError(
                    f"Le modèle n'a produit aucun contenu (thinking: {len(thinking)} chars). "
                    "Essayez un autre modèle dans les paramètres."
                )
            return content

        except Exception as e:
            logger.error(f"Document generation failed: {e}")
            raise

    async def generate_document(
        self,
        document_type: str,
        context: Dict[str, Any],
        sections: List[Dict[str, Any]],
        tone: PromptTone = PromptTone.PROFESSIONAL,
        model: Optional[str] = None
    ) -> str:
        """
        Génère un document complet

        Args:
            document_type: Type de document
            context: Contexte (projet, organisation, etc.)
            sections: Liste de sections à générer
            tone: Ton du document
            model: Modèle LLM à utiliser (optionnel)

        Returns:
            Document généré au format Markdown
        """
        logger.info(f"Generating {document_type} document with {len(sections)} sections")

        # Génère le prompt
        prompt = self.prompt_generator.generate_document_prompt(
            document_type=document_type,
            context=context,
            sections=sections,
            tone=tone
        )

        # Calcul du nombre de tokens nécessaires
        total_words = sum(section.get('max_words', 500) for section in sections)
        max_tokens = int(total_words * 2)  # Marge de sécurité

        # Génération
        # Appel bloquant déporté dans un thread : sinon la rédaction d'un document
        # gèle toute l'API pendant plusieurs minutes.
        document = await asyncio.to_thread(
            self._generate_with_llm,
            prompt=prompt,
            model=model or "mistral",
            max_tokens=max_tokens
        )

        logger.info(f"✓ Generated {document_type} document ({len(document)} chars)")

        return document

    async def write_deliverable(
        self,
        *,
        project_name: str,
        project_description: Optional[str],
        brief: str,
        plan: List[str],
        documents: Optional[str],
        upstream: Optional[str],
        model: Optional[str] = None,
        feedback: Optional[str] = None,
        precedente: Optional[str] = None,
        suivi: Optional[Dict[str, Any]] = None,
        sources: Optional[str] = None,
    ) -> str:
        """Rédige un livrable, puis le contrôle : jours de la semaine et additions
        sont vérifiés par le code (23/12). `suivi`, s'il est donné, reçoit
        « a_part » (les autres documents qu'il demande) et « erreurs » (les calculs
        encore faux après correction)."""
        suivi = suivi if suivi is not None else {}
        from app.services import remplacements
        dicte = remplacements.appliquer(feedback, precedente)
        if dicte:   # « remplace « A » par « B » » : le code, au mot près, sans rien réécrire
            from app.services.controles import montants_changes_sans_le_dire, verifier_les_calculs
            suivi["erreurs"] = montants_changes_sans_le_dire(dicte, documents) + verifier_les_calculs(dicte, False)
            logger.info("✓ Remplacements dictés appliqués par le code")
            return dicte
        budget = await self._reviser_le_budget(brief, feedback, documents, model)
        if budget:   # les chiffres sont faits par le code, le modèle écrit autour
            from app.services.budget_revise import consigne, poser
            brief += consigne(budget)
            precedente = poser(precedente, budget) if precedente else None
        document = await self._rediger(
            project_name=project_name, project_description=project_description, brief=brief, plan=plan,
            documents=documents, upstream=upstream, model=model, feedback=feedback, precedente=precedente,
            suivi=suivi,
        )
        from app.services.controles import commencer_au_titre
        document = commencer_au_titre(document or "")
        if budget:
            document = poser(document, budget)
        document = await self._controler(document, brief=brief, feedback=feedback, documents=documents,
                                         model=model, suivi=suivi)
        if (sources or "").strip():
            if budget:   # le budget calculé par le code est sûr : il confirme aussi
                from app.services.budget_revise import tableaux
                sources += "\n" + re.sub(r"[|*]+", " ", tableaux(budget))
            document = await self._retirer_les_inventions(document, sources, precedente, model, suivi)
        return document

    async def _demander(self, prompt: str, forme, modele: str, sortie: int, quoi: str):
        """Une question dont la réponse a une forme imposée (JSON)."""
        options = {"temperature": 0, **llm_limits(modele, estimer_tokens(prompt), sortie)}
        brut = await asyncio.to_thread(self.client.chat, model=modele, messages=[{"role": "user", "content": prompt}],
                                       format=forme.model_json_schema(), options=options, **think_kwargs(modele))
        log_llm_call(quoi, modele, options, brut)
        return forme.model_validate_json(brut["message"].get("content") or "")

    async def _retirer_les_inventions(self, document: str, sources: str, precedente: Optional[str],
                                      model: Optional[str], suivi: Dict[str, Any]) -> str:
        """Les explications que ni ses fichiers ni ses mots ne confirment (23/12). Le
        document reste tel quel si la relecture échoue."""
        from app.services import affirmations as a
        # « Refaire » : ce qu'il a déjà lu et gardé n'est pas rejugé
        liste = [p for p in a.phrases(document) if p.texte not in (precedente or "")]
        if not liste:
            return document
        modele = resolve_model(model or "mistral", "document")
        try:
            releve = await self._demander(a.prompt_releve(liste), a.Releve, modele, 4000, "relevé des explications")
            juges = [d for d in a.dossiers(releve, liste, sources) if not a.evidente(d)]
            if not juges:
                return document
            verdicts = await self._demander(a.prompt_verdicts(juges), a.Verdicts, modele, 5000, "vérification des explications")
            confirmes = {v.numero: v.confirme for v in verdicts.avis}
            # Sans avis du modèle, on ne retire rien
            douteux = [d for n, d in enumerate(juges, 1) if confirmes.get(n) is False]
            signaler = {id(d) for d in douteux if d.explication.genre == "jugement" or a.dite_en_partie(d)}
            par_phrase: Dict[int, List[Any]] = {}
            for d in douteux:
                if id(d) not in signaler:
                    par_phrase.setdefault(d.phrase.debut, []).append(d)
            changements, a_reecrire = [], []
            for groupe in par_phrase.values():
                phrase, texte = groupe[0].phrase, groupe[0].phrase.texte
                for d in groupe:
                    texte = a.sans_l_explication(texte, d.explication.explication) if texte else texte
                if texte is not None and a.reste_une_phrase(phrase, texte):
                    changements.append((phrase, texte))
                else:
                    a_reecrire.append((phrase, [d.explication.explication for d in groupe]))
            if a_reecrire:
                reponse = await self._demander(a.prompt_reecriture(a_reecrire), a.Reecritures, modele, 3000,
                                               "retrait des explications")
                for r in reponse.phrases:
                    if 1 <= r.numero <= len(a_reecrire):
                        phrase, explications = a_reecrire[r.numero - 1]
                        if a.retrait_acceptable(phrase.texte, r.corrigee, explications) and a.reste_une_phrase(phrase, r.corrigee):
                            changements.append((phrase, r.corrigee))
        except Exception as e:
            logger.warning(f"🔎 Relecture des explications impossible : {e}")
            return document
        changees = {p.debut for p, _ in changements}
        nom = lambda d: f"{d.explication.sujet.strip()} : « {d.explication.explication.strip()} »"[:300]  # noqa: E731
        suivi["retires"] = [nom(d) for d in douteux if d.phrase.debut in changees and id(d) not in signaler]
        # Ce qui aurait dû partir d'abord, les jugements ensuite ; une liste courte se lit
        restent = [d for d in douteux if d.phrase.debut not in changees or id(d) in signaler]
        restent.sort(key=lambda d: d.explication.genre == "jugement")
        suivi["a_verifier"] = list(dict.fromkeys(nom(d) for d in restent))[:6]
        logger.info(f"🔎 {len(juges)} explications relues, {len(suivi['retires'])} retirées, "
                    f"{len(suivi['a_verifier'])} à vérifier")
        return a.remplacer(document, changements)

    async def _reviser_le_budget(self, brief: str, feedback: Optional[str], documents: Optional[str],
                                 model: Optional[str]):
        """Le budget révisé et calculé, quand c'est ce qu'il demande et que son budget
        d'origine se lit ; None sinon : la rédaction ordinaire prend le relais."""
        from app.services import budget_revise as b
        demande = f"{brief}\n\n{feedback or ''}"
        budget = b.trouver(documents, demande)
        if budget is None:
            return None
        modele = resolve_model(model or "mistral", "document")
        messages = [{"role": "user", "content": b.prompt_revision(budget, demande)}]
        partiel = None
        for essai in range(4):   # quelques secondes chacun ; le code reconnaît une bonne réponse
            budget = b.trouver(documents, demande)
            options = {"temperature": 0.3 if essai else 0, **llm_limits(modele, estimer_tokens(messages[0]["content"]), 1500)}
            try:
                brut = await asyncio.to_thread(self.client.chat, model=modele, messages=messages, format=b.SCHEMA,
                                               options=options, **think_kwargs(modele))
                log_llm_call("révision d'un budget", modele, options, brut)
                if b.appliquer(budget, b.Revision.model_validate_json(brut["message"].get("content") or ""), demande):
                    break
                if budget.sans_piste and budget.changees:
                    partiel = budget
                logger.info(f"🧮 Révision du budget écartée : {(brut['message'].get('content') or '')[:600]}")
            except Exception as e:
                logger.warning(f"🧮 Révision du budget impossible : {e}")
        else:
            budget = partiel
        if budget is None:
            return None
        logger.info(f"🧮 Budget révisé par le code : {[(budget.lignes[i].libelle, budget.lignes[i].montant) for i in budget.changees]}")
        return budget

    async def _controler(self, document: str, *, brief: str, feedback: Optional[str], documents: Optional[str],
                         model: Optional[str], suivi: Dict[str, Any]) -> str:
        """Le modèle corrige les additions que le code trouve fausses, en trois essais au
        plus ; on ne garde une correction que si elle laisse moins d'erreurs."""
        from app.services.cafe import maintenant_paris
        from app.services.controles import corriger_les_jours, montants_changes_sans_le_dire, verifier_les_calculs
        from app.services.livrables import SYSTEME_LIVRABLE, appliquer_corrections, decouper_blocs, prompt_calculs

        aujourd_hui = maintenant_paris().date()
        document = corriger_les_jours(document or "", aujourd_hui)
        equilibre = bool(re.search(r"[ée]quilibr", f"{brief} {feedback or ''}", re.IGNORECASE))

        def verifier(texte: str) -> List[str]:
            return montants_changes_sans_le_dire(texte, documents) + verifier_les_calculs(texte, equilibre)

        erreurs = verifier(document)
        for _ in range(3):
            if not erreurs:
                break
            logger.info(f"🧮 Calculs à corriger : {' | '.join(erreurs)}")
            blocs = decouper_blocs(document)
            try:
                reponse = await asyncio.to_thread(
                    self._generate_with_llm,
                    prompt=prompt_calculs(blocs=blocs, erreurs=erreurs, brief=brief, feedback=feedback,
                                          documents=documents),
                    model=model or "mistral", max_tokens=6000, system=SYSTEME_LIVRABLE,
                )
            except Exception as e:   # le document reste, avec ses erreurs signalées
                logger.warning(f"🧮 Correction des calculs impossible : {e}")
                break
            corrige = appliquer_corrections(blocs, reponse)
            if not corrige:
                break
            corrige = corriger_les_jours(corrige, aujourd_hui)
            restantes = verifier(corrige)
            if len(restantes) < len(erreurs):
                document, erreurs = corrige, restantes
            else:
                break   # il n'y arrive pas : signaler plutôt que refaire le même essai
        suivi["erreurs"] = erreurs
        return document

    async def _rediger(
        self,
        *,
        project_name: str,
        project_description: Optional[str],
        brief: str,
        plan: List[str],
        documents: Optional[str],
        upstream: Optional[str],
        model: Optional[str],
        feedback: Optional[str],
        precedente: Optional[str],
        suivi: Dict[str, Any],
    ) -> str:
        """Rédige le livrable d'une tâche de rédaction, sans gabarit imposé.

        L'ancien chemin (`generate_document`) coulait tout dans « Introduction /
        Contenu principal / Conclusion » à 250 mots la section : un mémoire
        technique sortait en trois paragraphes, une offre financière sans un
        seul montant. Ici le plan vient des sous-tâches de l'utilisateur, les
        règles exigent du concret, et la longueur n'est plus plafonnée par section.
        """
        from app.services.livrables import (
            SYSTEME_LIVRABLE, documents_a_part, nettoyer_verification, prompt_document, prompt_verification,
        )

        pas_encore_applique = None
        if precedente and feedback:
            # « Refaire » : d'abord ce que la version précédente n'applique pas encore
            try:
                verification = await asyncio.to_thread(
                    self._generate_with_llm,
                    prompt=prompt_verification(brief=brief, feedback=feedback, precedente=precedente),
                    model=model or "mistral", max_tokens=1500, system=SYSTEME_LIVRABLE,
                )
                verification, suivi["a_part"] = documents_a_part(verification)
                pas_encore_applique = nettoyer_verification(verification)
                logger.info(f"🔁 Refaire : {pas_encore_applique or 'tout semble appliqué'}")
            except Exception as e:  # la vérification ne doit pas empêcher de refaire
                logger.warning(f"🔁 Vérification des remarques impossible : {e}")

        if precedente and feedback:
            # Correction ciblée : seuls les blocs concernés sont réécrits (18/12)
            from app.services.livrables import appliquer_corrections, decouper_blocs, prompt_correction
            blocs = decouper_blocs(precedente)
            if len(blocs) >= 3:
                try:
                    reponse = await asyncio.to_thread(
                        self._generate_with_llm,
                        prompt=prompt_correction(brief=brief, feedback=feedback, blocs=blocs,
                                                 pas_encore_applique=pas_encore_applique,
                                                 documents=documents, upstream=upstream,
                                                 a_part=suivi.get("a_part") or ()),
                        model=model or "mistral", max_tokens=8000, system=SYSTEME_LIVRABLE,
                    )
                    corrige = appliquer_corrections(blocs, reponse)
                    if corrige:
                        logger.info(f"✓ Livrable corrigé par blocs ({len(precedente)} → {len(corrige)} chars, "
                                    f"{len(reponse or '')} chars générés)")
                        return corrige
                    logger.warning("🔁 Correction par blocs inexploitable : réécriture complète")
                except Exception as e:
                    logger.warning(f"🔁 Correction par blocs impossible ({e}) : réécriture complète")

        prompt = prompt_document(
            project_name=project_name, project_description=project_description,
            brief=brief, plan=plan, documents=documents, upstream=upstream, feedback=feedback,
            precedente=precedente, pas_encore_applique=pas_encore_applique,
        )
        document = await asyncio.to_thread(
            self._generate_with_llm, prompt=prompt, model=model or "mistral",
            max_tokens=8000, system=SYSTEME_LIVRABLE,
        )
        logger.info(f"✓ Livrable rédigé ({len(document)} chars)")
        return document

    async def generate_funding_application(
        self,
        project_data: Dict[str, Any],
        funding_opportunity: Dict[str, Any],
        model: Optional[str] = None
    ) -> str:
        """
        Génère un dossier de demande de financement

        Args:
            project_data: Données du projet
            funding_opportunity: Détails de l'opportunité de financement
            model: Modèle LLM

        Returns:
            Dossier de demande
        """
        sections = [
            {
                "name": "Présentation de l'organisation",
                "max_words": 300,
                "required": True,
                "description": "Historique, mission, valeurs"
            },
            {
                "name": "Description du projet",
                "max_words": 600,
                "required": True,
                "description": "Objectifs, public cible, innovation"
            },
            {
                "name": "Méthodologie et plan d'action",
                "max_words": 500,
                "required": True,
                "description": "Étapes, calendrier, ressources"
            },
            {
                "name": "Budget prévisionnel",
                "max_words": 400,
                "required": True,
                "description": "Dépenses détaillées et sources de financement"
            },
            {
                "name": "Impact attendu et indicateurs",
                "max_words": 300,
                "required": True,
                "description": "Résultats mesurables, bénéficiaires"
            },
            {
                "name": "Pérennité du projet",
                "max_words": 200,
                "required": False,
                "description": "Stratégie de durabilité après financement"
            }
        ]

        context = {
            "organization": project_data.get("organization_name", ""),
            "project_name": project_data.get("project_name", ""),
            "funding_amount": funding_opportunity.get("amount", ""),
            "target_audience": "Commission de sélection",
            **project_data
        }

        return await self.generate_document(
            document_type="funding_application",
            context=context,
            sections=sections,
            tone=PromptTone.FORMAL,
            model=model
        )

    async def generate_activity_report(
        self,
        project_data: Dict[str, Any],
        period: Dict[str, str],
        activities: List[Dict[str, Any]],
        model: Optional[str] = None
    ) -> str:
        """
        Génère un rapport d'activité

        Args:
            project_data: Données du projet
            period: Période du rapport (start_date, end_date)
            activities: Liste des activités réalisées
            model: Modèle LLM

        Returns:
            Rapport d'activité
        """
        sections = [
            {
                "name": "Résumé exécutif",
                "max_words": 200,
                "required": True
            },
            {
                "name": "Activités réalisées",
                "max_words": 800,
                "required": True,
                "description": "Liste détaillée avec indicateurs"
            },
            {
                "name": "Résultats et impact",
                "max_words": 400,
                "required": True
            },
            {
                "name": "Difficultés rencontrées et solutions",
                "max_words": 300,
                "required": True
            },
            {
                "name": "Perspectives",
                "max_words": 200,
                "required": True
            }
        ]

        context = {
            "project_name": project_data.get("project_name", ""),
            "period_start": period.get("start_date", ""),
            "period_end": period.get("end_date", ""),
            "activities_count": len(activities),
            "target_audience": "Partenaires et financeurs",
            **project_data
        }

        return await self.generate_document(
            document_type="activity_report",
            context=context,
            sections=sections,
            tone=PromptTone.PROFESSIONAL,
            model=model
        )

    async def generate_budget(
        self,
        project_data: Dict[str, Any],
        budget_items: Optional[List[Dict[str, Any]]] = None
    ) -> str:
        """
        Génère un budget prévisionnel au format tableau Markdown

        Args:
            project_data: Données du projet
            budget_items: Items de budget existants (optionnel)

        Returns:
            Budget au format Markdown
        """
        prompt = f"""Crée un budget prévisionnel détaillé pour ce projet.

## PROJET

Nom: {project_data.get('project_name', 'N/A')}
Type: {project_data.get('type', 'N/A')}
Durée: {project_data.get('duration', '12 mois')}
Description: {project_data.get('description', 'N/A')[:300]}

{self._format_existing_budget_items(budget_items)}

## FORMAT ATTENDU

Tableau Markdown avec les colonnes suivantes:
| Poste | Quantité | Prix unitaire (€) | Total (€) | Justification |

Catégories à inclure:
1. **Ressources Humaines** (salaires, honoraires)
2. **Matériel et équipement**
3. **Prestations externes**
4. **Communication et diffusion**
5. **Frais de fonctionnement**
6. **Imprévus** (10% du total)

Ajoute:
- Sous-total par catégorie
- **TOTAL GÉNÉRAL**

Sois réaliste et détaillé. Justifie brièvement chaque poste important.
"""

        budget = await asyncio.to_thread(self._generate_with_llm, prompt, max_tokens=1500)

        logger.info("✓ Generated budget")

        return budget

    async def generate_section(
        self,
        section_name: str,
        requirements: Dict[str, Any],
        context: Dict[str, Any],
        model: Optional[str] = None
    ) -> str:
        """
        Génère une section individuelle

        Args:
            section_name: Nom de la section
            requirements: Contraintes (max_words, tone, etc.)
            context: Contexte pour la génération
            model: Modèle LLM

        Returns:
            Contenu de la section
        """
        max_words = requirements.get('max_words', 500)
        tone = requirements.get('tone', 'professional')

        prompt = f"""Rédige la section "{section_name}" avec les contraintes suivantes.

## CONTEXTE

{self._format_context(context)}

## CONTRAINTES

- Longueur maximale: {max_words} mots
- Ton: {tone}
- Format: {requirements.get('format', 'paragraphe')}

{self._format_additional_requirements(requirements)}

## CONTENU

Rédige la section en respectant toutes les contraintes.
"""

        section = await asyncio.to_thread(
            self._generate_with_llm, prompt, max_tokens=max_words * 2, model=model or "mistral"
        )

        logger.info(f"✓ Generated section '{section_name}' ({len(section)} chars)")

        return section

    def _format_existing_budget_items(self, items: Optional[List[Dict[str, Any]]]) -> str:
        """Formate les items de budget existants"""
        if not items:
            return "## INSTRUCTIONS\n\nCrée un budget complet basé sur le projet."

        lines = ["## ITEMS DE BUDGET EXISTANTS\n"]
        for item in items:
            lines.append(f"- {item.get('name', 'N/A')}: {item.get('amount', 0)}€")

        lines.append("\nIntègre ces éléments dans le budget final.")

        return "\n".join(lines)

    def _format_context(self, context: Dict[str, Any]) -> str:
        """Formate le contexte pour un prompt"""
        lines = []
        for key, value in context.items():
            if value:
                lines.append(f"**{key.replace('_', ' ').title()}:** {value}")

        return "\n".join(lines)

    def _format_additional_requirements(self, requirements: Dict[str, Any]) -> str:
        """Formate les exigences additionnelles"""
        lines = []

        if requirements.get('include_data'):
            lines.append("- Inclure des données chiffrées")

        if requirements.get('include_examples'):
            lines.append("- Fournir des exemples concrets")

        if requirements.get('focus_points'):
            lines.append(f"- Points à mettre en avant: {', '.join(requirements['focus_points'])}")

        return "\n".join(lines) if lines else ""
