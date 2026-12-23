"""L'assistant du matin (lot 2) : UN projet proposé, adapté à la journée

Dans l'ordre voulu par l'utilisateur :
1. « Qu'as-tu à faire aujourd'hui ? » en texte libre : le modèle rapide en tire
   ce qui est pris, l'organisation et le temps qui reste (montré, corrigeable) ;
2. l'horizon : aujourd'hui, deux jours ou la semaine ;
3. l'envie, ensuite seulement ;
4. la proposition : le modèle des résumés choisit parmi les projets en cours,
   le code vérifie (projet éligible, geste qui tient dans le temps), sinon une
   règle simple : l'échéance, puis le projet oublié depuis le plus longtemps.

Les réponses ne sont pas toujours catégoriques : boutons OU texte libre,
interprété par le modèle rapide (« oui mais plutôt cet après-midi », « pas de
code, je suis fatigué ») ; ce qu'il faut en retenir change la suite.
Règles : tout refus est noté, « pas en ce moment » écarte le projet deux
semaines, après trois refus l'assistant n'insiste pas. Le soir : « où en
es-tu ? », la durée réelle corrige les estimations suivantes.
"""
import asyncio
import logging
import statistics
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Literal, Optional, Tuple

from ollama import Client
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.assistant import JourneeAssistant, PropositionAssistant
from app.models.project import Project
from app.models.project_summary import ProjectSummary
from app.models.task import Task, TaskStatus, TaskType, task_dependencies
from app.services import cafe
from app.services.model_registry import (
    llm_limits, log_llm_call, messages_tokens, resolve_model, think_kwargs,
)

logger = logging.getLogger(__name__)

HORIZONS = {"jour": 1, "deux_jours": 2, "semaine": 5}
LIBELLES_HORIZON = {"jour": "aujourd'hui", "deux_jours": "les deux prochains jours", "semaine": "la semaine"}
DUREES_MIN = {"15 min": 15, "1 h": 60, "demi-journée": 210}
REPONSES = ("oui", "autre_chose", "pas_en_ce_moment", "pas_aujourdhui", "sans_suite")
REFUS = ("autre_chose", "pas_en_ce_moment")
BILANS = ("fait", "en_partie", "pas_fait")
MISE_DE_COTE_JOURS = 14
MAX_REFUS = 3
MAX_CHOIX = 3
HEURE_DU_BILAN = 17
DELAI_DU_BILAN = timedelta(hours=2)   # pas de « où en es-tu ? » juste après le « oui »
FIN_DE_JOURNEE = 19            # heure de Paris, pour le temps restant par défaut
HEURES_PAR_JOUR = 6            # jours suivants de l'horizon, sans précision
TACHES_OUVERTES = (TaskStatus.CREATED, TaskStatus.READY, TaskStatus.GENERATING,
                   TaskStatus.MANUAL_REVIEW, TaskStatus.FAILED)
EN_ATTENTE_DE_RELECTURE = (TaskStatus.READY, TaskStatus.GENERATING, TaskStatus.MANUAL_REVIEW)
FIN_TROIS_REFUS = "Je n'insiste pas. Reviens quand tu veux, ou choisis toi-même dans tes projets."
FIN_PAS_AUJOURDHUI = "D'accord, pas aujourd'hui. Bonne journée !"
FIN_PLUS_RIEN = "Je n'ai plus rien à te proposer qui tienne dans ta journée."


# ------------------------------------------------------------- appels LLM --

async def _structure(prompt: str, schema: dict, model: str, sortie: int, libelle: str,
                     client: Optional[Client] = None, temperature: float = 0.2) -> dict:
    """Un appel au modèle, réponse contrainte par le schéma JSON."""
    from app.services.project_summary import _decoder
    client = client or Client(host=settings.OLLAMA_HOST)
    messages = [{"role": "user", "content": prompt}]
    options = {"temperature": temperature, **llm_limits(model, messages_tokens(messages), sortie)}
    reponse = await asyncio.to_thread(
        client.chat, model=model, messages=messages, format=schema, options=options, **think_kwargs(model)
    )
    log_llm_call(libelle, model, options, reponse)
    return _decoder(reponse["message"].get("content") or "")


async def modele_joignable() -> bool:
    """Ollama répond-il ? Sans lui, l'assistant ne lit rien : il doit le dire,
    pas se rabattre en silence (10/12 : Ollama éteint, 6 h « libres » affichées
    pour une journée pleine)."""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=2) as client:
            return (await client.get(f"{settings.OLLAMA_HOST.rstrip('/')}/api/version")).status_code == 200
    except Exception:
        return False


def en_retard(echeance: Optional[datetime], now: Optional[datetime] = None) -> bool:
    return echeance is not None and echeance < (now or datetime.now(timezone.utc))


def libelle_echeance(echeance: datetime) -> str:
    return f"en retard depuis le {echeance:%d/%m}" if en_retard(echeance) else f"échéance le {echeance:%d/%m}"


def modele_rapide() -> str:
    return resolve_model(settings.OLLAMA_MODEL_PROMPT, "rapide")


# ---------------------------------------------------------- 1. la journée --

class AnalyseJournee(BaseModel):
    pris: List[str] = Field(default_factory=list, description="Ce qui est déjà pris, une ligne chacun, avec l'heure si connue")
    organisation: str = Field(default="", description="Comment s'organise la journée, une phrase")
    temps_libre_min: int = Field(description="Temps libre restant sur l'horizon, en minutes")

    @field_validator("pris", mode="before")
    @classmethod
    def _pris(cls, v):
        return [" ".join(str(x).split())[:160] for x in (v or []) if str(x).strip()][:8]

    @field_validator("organisation")
    @classmethod
    def _organisation(cls, v: str) -> str:
        return " ".join((v or "").split())[:300]


SCHEMA_JOURNEE = AnalyseJournee.model_json_schema()


def reste_aujourdhui(now: Optional[datetime] = None) -> int:
    ici = cafe.maintenant_paris(now)
    fin = ici.replace(hour=FIN_DE_JOURNEE, minute=0, second=0, microsecond=0)
    return min(max(0, int((fin - ici).total_seconds() // 60)), HEURES_PAR_JOUR * 60)


def jours_de_l_horizon(horizon: str, now: Optional[datetime] = None) -> List[date]:
    """Les jours couverts. Moins d'une heure avant 19 h : on prépare demain."""
    ici = cafe.maintenant_paris(now)
    debut = ici.date() if reste_aujourdhui(now) >= 60 else ici.date() + timedelta(days=1)
    return [debut + timedelta(days=i) for i in range(HORIZONS[horizon])]


def temps_par_defaut(horizon: str, now: Optional[datetime] = None) -> int:
    """Le temps maximal, sans obligation : jusqu'à 19 h aujourd'hui (6 h au
    plus), puis 6 h par jour suivant. Le modèle ne peut que retirer."""
    ici = cafe.maintenant_paris(now)
    return sum(reste_aujourdhui(now) if jour == ici.date() else HEURES_PAR_JOUR * 60
               for jour in jours_de_l_horizon(horizon, now))


def plafond(horizon: str) -> int:
    return HORIZONS[horizon] * 12 * 60


def prompt_journee(texte: str, horizon: str, now: datetime) -> str:
    ici = cafe.maintenant_paris(now)
    demain = ici.date() + timedelta(days=1)
    jours = []
    for jour in jours_de_l_horizon(horizon, now):
        nom = f"{cafe.JOURS[jour.weekday()]} {jour:%d/%m}"
        if jour == ici.date():
            jours.append(f"- {nom} (aujourd'hui) : {reste_aujourdhui(now)} min disponibles au plus")
        else:
            jours.append(f"- {nom}{' (demain)' if jour == demain else ''} : {HEURES_PAR_JOUR * 60} min disponibles au plus")
    return f"""Nous sommes {cafe.JOURS[ici.weekday()]} {ici:%d/%m}, il est {ici:%H:%M}. Demain = {cafe.JOURS[demain.weekday()]} {demain:%d/%m}.
Jours à prendre en compte (et SEULEMENT ceux-là) :
{chr(10).join(jours)}

Voici ce que la personne a à faire, écrit par elle :
\"\"\"{texte.strip()}\"\"\"

Réponds :
- pris : ce qui est déjà pris (rendez-vous, obligations, trajets), une ligne chacun, avec l'heure si elle est donnée ;
- organisation : en une phrase, comment s'organise la journée (ex. « matinée prise, après-midi libre ») ;
- temps_libre_min : le temps qui lui reste pour avancer ses projets sur ces jours, en minutes : la somme des minutes disponibles ci-dessus, moins ce qui est pris et les trajets. Ignore ce qui tombe hors de ces jours.
N'invente rien qui ne soit pas écrit."""


async def analyser_journee(texte: str, horizon: str, now: Optional[datetime] = None,
                           client: Optional[Client] = None) -> Dict:
    now = now or datetime.now(timezone.utc)
    defaut = temps_par_defaut(horizon, now)
    if not (texte or "").strip():
        return {"pris": [], "organisation": "", "temps_libre_min": defaut, "mode": "defaut"}
    try:
        brut = await _structure(prompt_journee(texte, horizon, now), SCHEMA_JOURNEE, modele_rapide(), 500,
                                "journée de l'assistant", client)
        analyse = AnalyseJournee.model_validate(brut)
    except Exception as e:  # modèle indisponible ou illisible : le temps par défaut, corrigeable
        logger.warning(f"🧭 Journée non analysée ({str(e)[:160]}) : temps par défaut")
        return {"pris": [], "organisation": "", "temps_libre_min": defaut, "mode": "defaut"}
    # Le modèle ne peut que retirer du temps, jamais en inventer
    temps = max(0, min(analyse.temps_libre_min, defaut))
    return {"pris": analyse.pris, "organisation": analyse.organisation, "temps_libre_min": temps, "mode": "modele"}


async def journee_du_jour(db: AsyncSession, user_id: int, jour: Optional[date] = None) -> Optional[JourneeAssistant]:
    return (await db.execute(
        select(JourneeAssistant).where(JourneeAssistant.user_id == user_id,
                                       JourneeAssistant.jour == (jour or cafe.jour_du_cafe()))
    )).scalar_one_or_none()


async def ouvrir_journee(db: AsyncSession, user_id: int, texte: str, horizon: str,
                         client: Optional[Client] = None) -> JourneeAssistant:
    if horizon not in HORIZONS:
        raise ValueError("horizon inconnu")
    analyse = await analyser_journee(texte, horizon, client=client)
    journee = await journee_du_jour(db, user_id)
    if journee is None:
        journee = JourneeAssistant(user_id=user_id, jour=cafe.jour_du_cafe())
        db.add(journee)
    journee.texte = (texte or "").strip()[:4000] or None
    journee.horizon = horizon
    journee.analyse = {"pris": analyse["pris"], "organisation": analyse["organisation"], "mode": analyse["mode"]}
    journee.temps_libre_min = analyse["temps_libre_min"]
    journee.file = None          # la journée a changé : les propositions prêtes ne valent plus
    await db.flush()
    return journee


# --------------------------------------------------------- les candidats --

def minutes(duree: Optional[str]) -> int:
    return DUREES_MIN.get(duree or "", 60)


async def correction(db: AsyncSession, user_id: int) -> float:
    """Ce que prennent vraiment les gestes, d'après les derniers bilans (×1 sans assez de bilans)."""
    lignes = (await db.execute(
        select(PropositionAssistant.duree, PropositionAssistant.duree_reelle_min).where(
            PropositionAssistant.user_id == user_id,
            PropositionAssistant.duree_reelle_min.is_not(None),
            PropositionAssistant.bilan.in_(("fait", "en_partie")),
        ).order_by(PropositionAssistant.bilan_at.desc()).limit(10)
    )).all()
    rapports = [reel / minutes(duree) for duree, reel in lignes if reel and reel > 0]
    if len(rapports) < 3:
        return 1.0
    return round(max(0.5, min(3.0, statistics.median(rapports))), 2)


def duree_corrigee(duree: Optional[str], facteur: float) -> int:
    return int(round(minutes(duree) * facteur / 5) * 5)


async def ecartes(db: AsyncSession, user_id: int, journee: Optional[JourneeAssistant]) -> Dict[int, str]:
    """Projets à ne pas proposer : mis de côté (deux semaines) ou refusés aujourd'hui."""
    depuis = datetime.now(timezone.utc) - timedelta(days=MISE_DE_COTE_JOURS)
    lignes = (await db.execute(
        select(PropositionAssistant.project_id, PropositionAssistant.reponse, PropositionAssistant.journee_id).where(
            PropositionAssistant.user_id == user_id,
            PropositionAssistant.reponse.in_(REFUS),
            PropositionAssistant.answered_at >= depuis,
        )
    )).all()
    sortie: Dict[int, str] = {}
    for projet_id, reponse, journee_id in lignes:
        if reponse == "pas_en_ce_moment":
            sortie[projet_id] = "mis de côté"
        elif journee is not None and journee_id == journee.id:
            sortie.setdefault(projet_id, "refusé aujourd'hui")
    return sortie


async def _bloquee(db: AsyncSession, tache_id: Optional[int]) -> bool:
    """La tâche du prochain geste attend une tâche qui n'est pas terminée."""
    if not tache_id:
        return False
    attente = (await db.execute(
        select(func.count()).select_from(task_dependencies)
        .join(Task, Task.id == task_dependencies.c.depends_on_id)
        .where(task_dependencies.c.task_id == tache_id, Task.status != TaskStatus.COMPLETED)
    )).scalar_one()
    return attente > 0


async def candidats(db: AsyncSession, user_id: int, journee: Optional[JourneeAssistant]) -> List[Dict]:
    """Les projets en cours qui ont un résumé, avec ce que le code sait d'eux."""
    from app.services.project_summary import STATUTS_RESUMES
    projets = [p for p in (await db.execute(
        select(Project).where(Project.user_id == user_id, Project.status.in_(STATUTS_RESUMES))
    )).unique().scalars().all() if not cafe.est_projet_du_cafe(p)]
    if not projets:
        return []
    ids = [p.id for p in projets]
    resumes = {l.project_id: l.contenu for l in (await db.execute(
        select(ProjectSummary).where(ProjectSummary.project_id.in_(ids))
    )).scalars().all() if l.contenu}
    activite = dict((await db.execute(
        # Dernière activité : une tâche créée ou terminée
        select(Task.project_id, func.max(func.greatest(Task.created_at, func.coalesce(Task.completed_at, Task.created_at))))
        .where(Task.project_id.in_(ids)).group_by(Task.project_id)
    )).all())
    echeances = dict((await db.execute(
        select(Task.project_id, func.min(Task.due_date)).where(
            Task.project_id.in_(ids), Task.due_date.is_not(None), Task.status.in_(TACHES_OUVERTES),
        ).group_by(Task.project_id)
    )).all())
    exclus = await ecartes(db, user_id, journee)
    maintenant = datetime.now(timezone.utc)
    sortie = []
    for p in projets:
        resume = resumes.get(p.id)
        if not resume or p.id in exclus:
            continue
        if await _bloquee(db, resume.get("tache_id")):
            continue
        derniere = max(d for d in (activite.get(p.id), p.updated_at) if d is not None)
        sortie.append({
            "projet": p, "resume": resume,
            "jours_sans_activite": max(0, (maintenant - derniere).days),
            "echeance": echeances.get(p.id),
        })
    return sortie


def tient(candidat: Dict, temps_libre: int, facteur: float) -> bool:
    return duree_corrigee(candidat["resume"].get("duree"), facteur) <= temps_libre


def ordre_de_repli(liste: List[Dict]) -> List[Dict]:
    """La règle simple : l'échéance la plus proche, puis le projet le plus oublié."""
    loin = datetime.max.replace(tzinfo=timezone.utc)
    return sorted(liste, key=lambda c: (c["echeance"] or loin, -c["jours_sans_activite"], c["projet"].id))


# ------------------------------------------------------------- 2. choisir --

class Choix(BaseModel):
    projet_id: int
    raison: str = Field(description="Pourquoi ce projet maintenant, une phrase, en tutoyant")

    @field_validator("raison")
    @classmethod
    def _raison(cls, v: str) -> str:
        v = " ".join((v or "").split())
        if not v:
            raise ValueError("raison vide")
        return v[:300]


class Choix3(BaseModel):
    choix: List[Choix] = Field(max_length=MAX_CHOIX)

    @field_validator("choix", mode="before")
    @classmethod
    def _au_plus(cls, v):
        return v[:MAX_CHOIX] if isinstance(v, list) else v


SCHEMA_CHOIX = Choix3.model_json_schema()


def prompt_choix(liste: List[Dict], journee: JourneeAssistant, facteur: float,
                 idees: List[Dict], now: datetime) -> str:
    ici = cafe.maintenant_paris(now)
    blocs = []
    for c in liste:
        r, p = c["resume"], c["projet"]
        lignes = [f"#{p.id} {p.name}" + (f" ({p.space})" if p.space else ""),
                  f"  où ça en est : {r.get('etat', '')}"]
        if r.get("blocage"):
            lignes.append(f"  bloque : {r['blocage']}")
        lignes.append(f"  prochain geste : {r.get('prochain_geste', '')} "
                      f"(~{duree_corrigee(r.get('duree'), facteur)} min, {'l IA peut le faire' if r.get('qui') == 'ia' else 'pour toi'})")
        lignes.append(f"  sans activité depuis {c['jours_sans_activite']} jours"
                      + (f" ; {libelle_echeance(c['echeance'])}" if c["echeance"] else ""))
        blocs.append("\n".join(lignes))
    analyse = journee.analyse or {}
    contraintes = journee.contraintes or []
    idees_txt = "\n".join(f"- {i['texte']}" for i in idees) or "(aucune)"
    return f"""Tu es l'assistant du matin d'un créateur (art numérique, design graphique, technologie). Tu l'aides à CHOISIR, tu ne fais pas la liste de tout.

Nous sommes {cafe.JOURS[ici.weekday()]} {ici:%d/%m}, {ici:%H:%M}. Horizon : {LIBELLES_HORIZON[journee.horizon]}.
Ce qui est pris : {'; '.join(analyse.get('pris') or []) or 'rien de précisé'}.
Organisation : {analyse.get('organisation') or 'non précisée'}.
Temps libre : environ {journee.temps_libre_min} minutes.
Son envie : {journee.envie or 'non précisée'}.
Ce qu'il a dit en répondant : {'; '.join(contraintes) or 'rien'}.

Idées du café ce matin :
{idees_txt}

SES PROJETS (seuls choix possibles) :
{chr(10).join(blocs)}

Choisis jusqu'à {MAX_CHOIX} projets, le meilleur d'abord :
- le prochain geste doit tenir dans le temps libre ;
- respecte son envie et ce qu'il a dit (ex. « pas de code » écarte un geste de code) ;
- à égalité, préfère une échéance proche, puis un projet oublié depuis longtemps ;
- raison : une phrase concrète qui donne envie, en le tutoyant, qui cite le geste ou ce qui le rend opportun aujourd'hui ; n'invente rien qui ne soit pas écrit ci-dessus.
Utilise uniquement les numéros de la liste."""


async def modele_du_choix(db: AsyncSession, user_id: int) -> str:
    from app.services.project_summary import modele_des_resumes
    return await modele_des_resumes(db, user_id)


async def idees_du_cafe(db: AsyncSession, user_id: int) -> List[Dict]:
    from app.models.cafe import CafeDuJour
    ligne = (await db.execute(
        select(CafeDuJour).where(CafeDuJour.user_id == user_id, CafeDuJour.jour == cafe.jour_du_cafe())
    )).scalar_one_or_none()
    return list(ligne.idees or []) if ligne else []


def _entree(c: Dict, raison: str, source: str) -> Dict:
    r = c["resume"]
    return {"projet_id": c["projet"].id, "raison": raison, "source": source,
            "geste": r.get("prochain_geste"), "duree": r.get("duree"), "qui": r.get("qui"),
            "tache_id": r.get("tache_id"), "ia_peut_preparer": r.get("ia_peut_preparer")}


def raison_de_repli(c: Dict) -> str:
    if c["echeance"] and en_retard(c["echeance"]):
        return f"Une tâche est en retard depuis le {c['echeance']:%d/%m}."
    if c["echeance"]:
        return f"Une échéance arrive le {c['echeance']:%d/%m}."
    if c["jours_sans_activite"] >= 14:
        return f"Tu n'y as pas touché depuis {c['jours_sans_activite']} jours."
    return "Le prochain geste tient dans ton temps libre."


async def preparer_file(db: AsyncSession, user_id: int, journee: JourneeAssistant,
                        client: Optional[Client] = None, now: Optional[datetime] = None) -> List[Dict]:
    """Les propositions de la journée, dans l'ordre : celles du modèle vérifiées
    par le code, puis la règle de repli pour le reste."""
    now = now or datetime.now(timezone.utc)
    facteur = await correction(db, user_id)
    liste = await candidats(db, user_id, journee)
    if not liste:
        return []
    tiennent = [c for c in liste if tient(c, journee.temps_libre_min, facteur)]
    # Rien ne tient : les gestes les plus courts, plutôt que rien
    if not tiennent:
        plus_court = min(minutes(c["resume"].get("duree")) for c in liste)
        tiennent = [c for c in liste if minutes(c["resume"].get("duree")) == plus_court]
    par_id = {c["projet"].id: c for c in tiennent}

    file: List[Dict] = []
    try:
        brut = await _structure(
            prompt_choix(tiennent, journee, facteur, await idees_du_cafe(db, user_id), now), SCHEMA_CHOIX,
            await modele_du_choix(db, user_id), 600, "choix de l'assistant", client, temperature=0.3,
        )
        for choix in Choix3.model_validate(brut).choix:
            if choix.projet_id in par_id and choix.projet_id not in {e["projet_id"] for e in file}:
                file.append(_entree(par_id[choix.projet_id], choix.raison, "modele"))
    except Exception as e:  # modèle indisponible ou réponse inutilisable : la règle
        logger.warning(f"🧭 Choix du modèle indisponible ({str(e)[:160]}) : règle de repli")
    deja = {e["projet_id"] for e in file}
    file += [_entree(c, raison_de_repli(c), "regle") for c in ordre_de_repli(tiennent) if c["projet"].id not in deja]
    return file


# ----------------------------------------------------------- 3. proposer --

async def refus_du_jour(db: AsyncSession, journee: JourneeAssistant) -> int:
    return (await db.execute(
        select(func.count()).select_from(PropositionAssistant).where(
            PropositionAssistant.journee_id == journee.id, PropositionAssistant.reponse.in_(REFUS))
    )).scalar_one()


async def en_attente(db: AsyncSession, journee: JourneeAssistant) -> Optional[PropositionAssistant]:
    return (await db.execute(
        select(PropositionAssistant).where(PropositionAssistant.journee_id == journee.id,
                                           PropositionAssistant.reponse.is_(None))
        .order_by(PropositionAssistant.id.desc()).limit(1)
    )).scalar_one_or_none()


async def suivante(db: AsyncSession, user_id: int, journee: JourneeAssistant) -> Optional[PropositionAssistant]:
    """La prochaine de la file encore valable (rien de refusé ou d'écarté entre-temps)."""
    exclus = await ecartes(db, user_id, journee)
    file = list(journee.file or [])
    while file:
        entree = file.pop(0)
        if entree["projet_id"] in exclus:
            continue
        journee.file = file
        proposition = PropositionAssistant(
            user_id=user_id, journee_id=journee.id, project_id=entree["projet_id"],
            raison=entree["raison"], geste=entree["geste"], duree=entree["duree"], qui=entree["qui"],
            tache_id=entree["tache_id"], ia_peut_preparer=entree["ia_peut_preparer"], source=entree["source"],
        )
        db.add(proposition)
        await db.flush()
        return proposition
    journee.file = []
    return None


async def proposer(db: AsyncSession, user_id: int, envie: Optional[str],
                   client: Optional[Client] = None) -> Tuple[Optional[PropositionAssistant], Optional[str]]:
    journee = await journee_du_jour(db, user_id)
    if journee is None:
        raise LookupError("dis-moi d'abord ce que tu as à faire aujourd'hui")
    if await refus_du_jour(db, journee) >= MAX_REFUS:
        return None, FIN_TROIS_REFUS
    journee.envie = (envie or "").strip()[:1000] or None
    # Une proposition laissée sans réponse est remplacée, pas comptée comme un refus
    ancienne = await en_attente(db, journee)
    if ancienne is not None:
        await db.delete(ancienne)
    journee.file = await preparer_file(db, user_id, journee, client)
    proposition = await suivante(db, user_id, journee)
    return proposition, None if proposition else FIN_PLUS_RIEN


# ------------------------------------------------------------ 4. répondre --

class Interpretation(BaseModel):
    reponse: Literal["oui", "autre_chose", "pas_en_ce_moment", "pas_aujourdhui"]
    contrainte: Optional[str] = Field(default=None, description="Ce qu'il faut retenir pour la suite, une phrase, ou null")

    @field_validator("contrainte")
    @classmethod
    def _contrainte(cls, v):
        v = " ".join((v or "").split())
        return v[:200] or None


SCHEMA_INTERPRETATION = Interpretation.model_json_schema()


def prompt_interpretation(proposition: PropositionAssistant, nom_projet: str, texte: str) -> str:
    return f"""L'assistant a proposé : travailler sur « {nom_projet} », geste : {proposition.geste}.
La personne a répondu, avec ses mots :
\"\"\"{texte.strip()}\"\"\"

Classe sa réponse :
- oui : elle accepte (même avec une nuance, ex. « oui mais plutôt cet après-midi ») ;
- autre_chose : pas ce projet-là maintenant, propose autre chose ;
- pas_en_ce_moment : ce projet ne l'intéresse pas ces temps-ci (à écarter quelques semaines) ;
- pas_aujourdhui : elle ne veut rien faire de plus aujourd'hui.
contrainte : ce qu'il faut retenir pour les propositions suivantes (ex. « pas de code aujourd'hui », « plutôt l'après-midi », « je suis fatigué »), en une phrase ; null s'il n'y a rien à retenir."""


async def interpreter(proposition: PropositionAssistant, nom_projet: str, texte: str,
                      client: Optional[Client] = None) -> Interpretation:
    try:
        brut = await _structure(prompt_interpretation(proposition, nom_projet, texte), SCHEMA_INTERPRETATION,
                                modele_rapide(), 200, "réponse à l'assistant", client)
        return Interpretation.model_validate(brut)
    except Exception as e:
        # Incompris : on ne décide pas à sa place, on propose autre chose en retenant ses mots
        logger.warning(f"🧭 Réponse non interprétée ({str(e)[:160]})")
        return Interpretation(reponse="autre_chose", contrainte=texte.strip()[:200])


async def proposition_de(db: AsyncSession, user_id: int, proposition_id: int) -> PropositionAssistant:
    proposition = await db.get(PropositionAssistant, proposition_id)
    if proposition is None or proposition.user_id != user_id:
        raise LookupError("proposition introuvable")
    return proposition


async def repondre(db: AsyncSession, user_id: int, proposition_id: int, reponse: Optional[str],
                   texte: Optional[str], client: Optional[Client] = None) -> Dict:
    proposition = await proposition_de(db, user_id, proposition_id)
    if proposition.reponse is not None:
        raise ValueError("cette proposition a déjà une réponse")
    journee = await db.get(JourneeAssistant, proposition.journee_id)
    texte = (texte or "").strip()
    contrainte = None
    if reponse is None:
        if not texte:
            raise ValueError("une réponse ou quelques mots")
        projet = await db.get(Project, proposition.project_id)
        interpretation = await interpreter(proposition, projet.name if projet else "", texte, client)
        reponse, contrainte = interpretation.reponse, interpretation.contrainte
    elif reponse not in REPONSES:
        raise ValueError("réponse inconnue")

    proposition.reponse = reponse
    proposition.reponse_texte = texte[:1000] or None
    proposition.answered_at = datetime.now(timezone.utc)
    if contrainte:
        journee.contraintes = [*(journee.contraintes or []), contrainte][-5:]
    await db.flush()

    sortie = {"reponse": reponse, "contrainte": contrainte, "proposition": None, "fin": None}
    # « oui », ou « non merci » à une action de l'IA : ni refus ni suite à chercher
    if reponse in ("oui", "sans_suite"):
        return sortie
    if reponse == "pas_aujourdhui":
        journee.file = []
        sortie["fin"] = FIN_PAS_AUJOURDHUI
        return sortie
    if await refus_du_jour(db, journee) >= MAX_REFUS:
        sortie["fin"] = FIN_TROIS_REFUS
        return sortie
    # Ce qu'il a dit change la donne : la file est refaite en en tenant compte
    if contrainte:
        journee.file = await preparer_file(db, user_id, journee, client)
    sortie["proposition"] = await suivante(db, user_id, journee)
    if sortie["proposition"] is None:
        sortie["fin"] = FIN_PLUS_RIEN
    return sortie


# ------------------------------------------------- 5. l'IA prépare, le soir --

async def preparation_en_cours(db: AsyncSession, user_id: int) -> Optional[Task]:
    """Un seul travail préparé par l'assistant à la fois, et un seul résultat à relire."""
    return (await db.execute(
        select(Task).join(PropositionAssistant, PropositionAssistant.tache_preparee_id == Task.id).where(
            PropositionAssistant.user_id == user_id, Task.status.in_(EN_ATTENTE_DE_RELECTURE))
        .limit(1)
    )).scalar_one_or_none()


GENERABLES = (TaskStatus.CREATED, TaskStatus.READY)


async def preparer(db: AsyncSession, user_id: int, proposition_id: int) -> Task:
    """La tâche que l'IA va préparer : celle du geste si l'IA peut le faire,
    sinon une tâche de rédaction tirée de « ce que l'IA peut préparer ».
    La génération est lancée ensuite par la route habituelle des tâches."""
    proposition = await proposition_de(db, user_id, proposition_id)
    if proposition.reponse != "oui":
        raise ValueError("seulement pour une proposition acceptée")
    if proposition.tache_preparee_id:
        tache = await db.get(Task, proposition.tache_preparee_id)
        if tache is not None:
            return tache
    occupee = await preparation_en_cours(db, user_id)
    if occupee is not None:
        raise PermissionError(f"l'IA prépare déjà « {occupee.title} » : un seul travail à la fois")

    tache = None
    if proposition.qui == "ia" and proposition.tache_id:
        tache = await db.get(Task, proposition.tache_id)
        if tache is not None and (tache.status not in GENERABLES or tache.project_id != proposition.project_id):
            tache = None
    if tache is None:
        consigne = proposition.ia_peut_preparer or (proposition.geste if proposition.qui == "ia" else None)
        if not consigne:
            raise ValueError("rien que l'IA puisse préparer pour ce geste")
        description = consigne
        if proposition.source == "action":
            # Proposée en conversation : ce qu'il a dit donne le contexte du travail
            journee = await db.get(JourneeAssistant, proposition.journee_id)
            paroles = [m["texte"] for m in (journee.fil or []) if m.get("role") == "tom"][-4:] if journee else []
            if paroles:
                description += "\n\nCe qu'il a dit à l'assistant ce matin :\n" + "\n".join(f"- {p}" for p in paroles)
        # Le titre devient le nom du fichier : « Rapport financier 2025 », sans préfixe
        action = proposition.source == "action" and bool(proposition.geste)
        tache = Task(
            project_id=proposition.project_id,
            title=(proposition.geste if action else f"Préparé par l'assistant : {consigne}")[:255],
            description=description, task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.READY,
            task_metadata={"assistant": True, "proposition_id": proposition.id, "titre_propre": action},
        )
        db.add(tache)
        await db.flush()
    proposition.tache_preparee_id = tache.id
    return tache


async def bilan_a_faire(db: AsyncSession, user_id: int, now: Optional[datetime] = None) -> Optional[PropositionAssistant]:
    """« Où en es-tu ? » : un geste accepté, le soir même ou les jours suivants,
    et au moins deux heures après l'avoir accepté."""
    ici = cafe.maintenant_paris(now)
    lignes = (await db.execute(
        select(PropositionAssistant, JourneeAssistant.jour)
        .join(JourneeAssistant, JourneeAssistant.id == PropositionAssistant.journee_id)
        .where(PropositionAssistant.user_id == user_id, PropositionAssistant.reponse == "oui",
               PropositionAssistant.source != "action",   # ce que l'IA a fait n'a pas de bilan à lui demander
               PropositionAssistant.bilan.is_(None), JourneeAssistant.jour >= ici.date() - timedelta(days=3))
        .order_by(PropositionAssistant.id)
    )).all()
    for proposition, jour in lignes:
        assez_tot = proposition.answered_at is None or ici - proposition.answered_at >= DELAI_DU_BILAN
        if jour < ici.date() or (ici.hour >= HEURE_DU_BILAN and assez_tot):
            return proposition
    return None


async def faire_le_bilan(db: AsyncSession, user_id: int, proposition_id: int, bilan: str,
                         duree_reelle_min: Optional[int]) -> PropositionAssistant:
    proposition = await proposition_de(db, user_id, proposition_id)
    if bilan not in BILANS:
        raise ValueError("bilan inconnu")
    if proposition.reponse != "oui":
        raise ValueError("seulement pour une proposition acceptée")
    proposition.bilan = bilan
    proposition.duree_reelle_min = duree_reelle_min if bilan != "pas_fait" and duree_reelle_min and duree_reelle_min > 0 else None
    proposition.bilan_at = datetime.now(timezone.utc)
    return proposition


async def acceptee_du_jour(db: AsyncSession, journee: JourneeAssistant) -> Optional[PropositionAssistant]:
    return (await db.execute(
        select(PropositionAssistant).where(PropositionAssistant.journee_id == journee.id,
                                           PropositionAssistant.reponse == "oui",
                                           PropositionAssistant.source != "action")
        .order_by(PropositionAssistant.id.desc()).limit(1)
    )).scalar_one_or_none()


async def fin_du_jour(db: AsyncSession, journee: JourneeAssistant) -> Optional[str]:
    derniere = (await db.execute(
        select(PropositionAssistant.reponse).where(PropositionAssistant.journee_id == journee.id)
        .order_by(PropositionAssistant.id.desc()).limit(1)
    )).scalar_one_or_none()
    if derniere == "pas_aujourdhui":
        return FIN_PAS_AUJOURDHUI
    if await refus_du_jour(db, journee) >= MAX_REFUS:
        return FIN_TROIS_REFUS
    return None
