"""L'assistant en conversation (retour de Tom, 10/12)

Le formulaire (journée → horizon → envie → proposition) ne conversait pas.
Ici, on parle : il raconte sa journée comme il veut ; le modèle des résumés
répond en quelques phrases, pose UNE question quand il lui manque quelque chose,
propose UN geste sur UN projet quand il a du temps, et surtout propose d'AGIR
lui-même (« je prépare l'ordre du jour, tu auras 30 min dans le train pour
relire ») : un bouton « Vas-y » lance le travail.

Chaque tour est une réponse structurée ; le code garde la main sur ce qui
compte : seulement de vrais projets éligibles, un temps libre jamais inventé
(plafonné), un seul travail de l'IA à la fois, refus notés comme avant.
"""
import asyncio
import copy
import logging
import re
from datetime import date, datetime, time as time_, timedelta, timezone
from typing import Dict, List, Literal, Optional, Tuple

from ollama import Client
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.assistant import JourneeAssistant, PropositionAssistant
from app.models.project import Project
from app.models.task import Task
from app.services import assistant as a
from app.services import boite_projets as boite
from app.services import calendrier
from app.services import cafe
from app.services import compta
from app.services import mise_en_page
from app.services import reperes

logger = logging.getLogger(__name__)

MAX_HISTORIQUE = 14            # messages du fil donnés au modèle
MAX_MESSAGE = 2000
MAX_MESSAGE_MODELE = 480   # imposé au modèle : sans borne, il déroule jusqu'à couper son JSON
SORTIE = 900

OUVERTURE = "Bonjour ! Raconte-moi ta journée : ce que tu as à faire, ce qui t'attend, comment tu te sens."


def _heure(hhmm: str) -> str:
    h, m = hhmm.split(":")
    return f"{int(h)} h" + (f" {m}" if m != "00" else "")


def ouverture(evenements: Optional[List[Dict]], jour: date) -> str:
    """« Avant tout, checker le calendrier, puis me demander » (Tom, 10/12)."""
    if evenements is None:
        return OUVERTURE
    creneaux = calendrier.creneaux_du_calendrier(evenements, jour)
    entieres = calendrier.journees_entieres(evenements)
    if not creneaux and not entieres:
        return ("Bonjour ! Ton calendrier est vide aujourd'hui. Qu'est-ce qui t'attend : cours, rendez-vous, "
                "trajets, et ce que tu dois préparer ?")
    vus = [f"{c['quoi']} {_heure(c['debut'])}–{_heure(c['fin'])}" for c in creneaux]
    vus += [f"{t} (toute la journée)" for t in entieres]
    return (f"Bonjour ! Dans ton calendrier aujourd'hui : {', '.join(vus)}. "
            "Il y a autre chose de prévu (cours, trajets…) ? Et qu'est-ce que tu dois préparer ?")


REPONSES_IMMEDIATES = {
    "oui": "C'est parti. Je te demanderai ce soir où tu en es.",
    "pas_aujourdhui": a.FIN_PAS_AUJOURDHUI,
}
LIBELLES_BOUTONS = {
    "oui": "Oui", "autre_chose": "Autre chose", "pas_en_ce_moment": "Pas en ce moment",
    "pas_aujourdhui": "Pas aujourd'hui", "sans_suite": "Non merci",
}


MAX_DOCUMENTS = 4


class PropositionTour(BaseModel):
    projet_id: int
    geste: str = Field(description="Le geste concret, une phrase")
    duree_min: int = Field(description="Durée du geste pour lui, en minutes")
    raison: str = Field(description="Pourquoi maintenant, une phrase")


class DocumentTour(BaseModel):
    titre: str = Field(description="Le nom du document tel qu'il sera remis (« Rapport financier 2025 »)",
                       json_schema_extra={"maxLength": 90})
    consigne: str = Field(description="Ce qu'il doit contenir, et de quels fichiers partir",
                          json_schema_extra={"maxLength": 600})


class ActionTour(BaseModel):
    projet_id: Optional[int] = Field(default=None, description="Numéro du projet concerné, ou null si aucun ne correspond")
    titre: str = Field(description="Ce qu'il verra sur la carte : 4 à 10 mots, sans jargon (« Tes questions sur le budget du site »)",
                       json_schema_extra={"maxLength": 90})
    consigne: str = Field(description="Ta consigne de travail détaillée : ce que tu vas préparer, pour qui, sous quelle forme")
    relecture_min: int = Field(description="Le temps qu'il lui faudra pour relire, en minutes")
    documents: List[DocumentTour] = Field(
        default_factory=list, description="S'il faut un ou plusieurs documents à remettre : un élément par document, 4 au plus, chacun aura "
                    "son fichier. Seulement ceux qui manquent. Liste vide pour un autre travail (note, questions, code).",
        json_schema_extra={"maxItems": MAX_DOCUMENTS})

    @field_validator("documents", mode="before")
    @classmethod
    def _documents(cls, v):
        return (v or [])[:MAX_DOCUMENTS]


class Tour(BaseModel):
    # L'ordre compte : le modèle décide d'abord (intention), remplit ce qui va
    # avec, puis écrit son message ; sinon il annonce « je peux préparer… » sans
    # remplir action_ia, et le bouton « Vas-y » n'apparaît pas.
    intention: Literal["agir", "proposer", "question", "repondre"] = Field(
        description="agir = tu prépares toi-même quelque chose (action_ia) ; proposer = un projet de la liste (proposition) ; question = il te manque vraiment une information ; repondre = rien d'autre à faire")
    # Obligatoires (null permis) : un champ facultatif, le modèle le saute
    reponse_a_la_proposition: Optional[Literal["oui", "autre_chose", "pas_en_ce_moment", "pas_aujourdhui"]]
    action_ia: Optional[ActionTour]
    proposition: Optional[PropositionTour]
    message: str = Field(description="Ta réponse, 2 ou 3 phrases courtes, en le tutoyant",
                         json_schema_extra={"maxLength": MAX_MESSAGE_MODELE})

    @field_validator("message")
    @classmethod
    def _message(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("message vide")
        v = v[:MAX_MESSAGE]
        # Coupé par la borne de longueur : on s'arrête à la dernière phrase entière
        if v[-1] not in ".!?…»)" and re.search(r"[.!?…]", v):
            v = v[: max(v.rfind(c) for c in ".!?…") + 1]
        return v

SCHEMA_TOUR = Tour.model_json_schema()
SCHEMA_TOUR["$defs"]["ActionTour"]["required"].append("documents")   # facultatif, le modèle le saute
# Quand il parle d'un projet dont on a lu le dossier : la réponse peut être des étapes
MAX_MESSAGE_DOSSIER = 1800
SORTIE_DOSSIER = 1800
SCHEMA_TOUR_DOSSIER = copy.deepcopy(SCHEMA_TOUR)
SCHEMA_TOUR_DOSSIER["properties"]["message"].update(
    maxLength=MAX_MESSAGE_DOSSIER,
    description="Ta réponse, en le tutoyant ; des étapes si c'est utile, une par ligne")


# ------------------------------------------------- le temps, calculé par le code --
# Sans phase de réflexion, le modèle compte mal les heures (10/12 : « une fenêtre
# de 6 h 30 à 10 h », 3 h 30 libres à 8 h 56 pour un départ à 10 h). Le modèle
# rapide relève seulement les créneaux pris ; le code fait l'arithmétique.

DEBUT_DE_JOURNEE = time_(9, 0)


class Creneau(BaseModel):
    jour: Literal["aujourdhui", "demain", "autre"]
    date: Optional[str] = Field(description="AAAA-MM-JJ seulement si jour = autre, sinon null")
    debut: str = Field(description="HH:MM")
    fin: str = Field(description="HH:MM")
    quoi: str

    @field_validator("debut", "fin")
    @classmethod
    def _heure(cls, v: str) -> str:
        m = re.match(r"^\s*(\d{1,2})\s*[h:H]\s*(\d{0,2})\s*$", v or "")
        if not m or int(m.group(1)) > 24 or int(m.group(2) or 0) > 59:
            raise ValueError(f"heure illisible : {v}")
        return f"{min(int(m.group(1)), 23):02d}:{int(m.group(2) or 0):02d}" if int(m.group(1)) < 24 else "23:59"


class Creneaux(BaseModel):
    creneaux: List[Creneau] = Field(description="Tous les créneaux où la personne est prise")
    horizon: Optional[Literal["jour", "deux_jours", "semaine"]] = None

    @field_validator("creneaux", mode="before")
    @classmethod
    def _lisibles(cls, v):
        sortie = []
        for c in (v or [])[:12]:
            try:
                sortie.append(Creneau.model_validate(c))
            except ValidationError:
                continue
        return sortie


SCHEMA_CRENEAUX = Creneaux.model_json_schema()


def prompt_creneaux(paroles: List[str], now: datetime) -> str:
    ici = cafe.maintenant_paris(now)
    demain = ici.date() + timedelta(days=1)
    return f"""Nous sommes {cafe.JOURS[ici.weekday()]} {ici.date().isoformat()}, il est {ici:%H:%M}. Demain = {cafe.JOURS[demain.weekday()]} {demain.isoformat()}.

Ce que la personne a écrit sur son emploi du temps :
\"\"\"{chr(10).join(paroles)}\"\"\"

Relève UNIQUEMENT les créneaux où elle est prise ; jour = aujourdhui s'il s'agit d'aujourd'hui (c'est le cas si elle ne précise pas), demain, ou autre avec la date (rendez-vous, cours, réunions, trajets), avec début et fin en HH:MM.
- « je pars vers 10 h » puis « j'y arriverai à 21 h 30 » : elle est prise de 10:00 à 21:30 (le trajet compte).
- Une heure de fin inconnue : estime-la raisonnablement (un rendez-vous ~1 h).
- Ce qu'elle doit préparer ou faire (« préparer la réunion ») n'est PAS un créneau.
horizon : jour, deux_jours ou semaine si elle parle de plusieurs jours, sinon null.
N'invente rien."""


def _date_du(creneau: Dict, now: datetime) -> Optional[date]:
    ici = cafe.maintenant_paris(now).date()
    jour = creneau.get("jour")
    if jour == "demain":
        return ici + timedelta(days=1)
    if jour == "autre":
        try:
            return date.fromisoformat((creneau.get("date") or "").strip())
        except ValueError:
            return None   # une date illisible ne doit pas tomber sur aujourd'hui
    return ici


def calculer_libre(creneaux: List[Dict], horizon: str, now: datetime):
    """Minutes libres sur l'horizon et créneaux libres lisibles : de maintenant
    (ou 9 h) à 19 h, moins ce qui est pris ; 6 h au plus par jour."""
    ici = cafe.maintenant_paris(now)
    total, libres = 0, []
    for jour in a.jours_de_l_horizon(horizon, now):
        debut = ici if jour == ici.date() else datetime.combine(jour, DEBUT_DE_JOURNEE, tzinfo=cafe.PARIS)
        fin = datetime.combine(jour, time_(a.FIN_DE_JOURNEE, 0), tzinfo=cafe.PARIS)
        pris = sorted(
            (datetime.combine(jour, time_.fromisoformat(c["debut"]), tzinfo=cafe.PARIS),
             datetime.combine(jour, time_.fromisoformat(c["fin"]), tzinfo=cafe.PARIS))
            for c in creneaux if _date_du(c, now) == jour and c["fin"] > c["debut"]
        )
        curseur, du_jour = debut, 0
        for d, f in pris + [(fin, fin)]:
            d = min(max(d, debut), fin)
            if d > curseur:
                minutes = int((d - curseur).total_seconds() // 60)
                if minutes >= 10:
                    libres.append(f"{cafe.JOURS[jour.weekday()]} {curseur:%H:%M}–{d:%H:%M} ({minutes} min)")
                du_jour += minutes
            curseur = max(curseur, min(f, fin))
        total += min(du_jour, a.HEURES_PAR_JOUR * 60)
    return total, libres


AUTRES_JOURS = re.compile(
    r"demain|semaine|week-?end|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|\b\d{1,2}\s*/\s*\d{1,2}\b|\b\d{1,2}\s+(?:janv|f[ée]v|mars|avr|mai|juin|juil|ao[uû]|sept|oct|nov|d[ée]c)",
    re.IGNORECASE)


def parle_d_autres_jours(paroles: List[str], now: datetime) -> bool:
    """A-t-il parlé d'un autre jour qu'aujourd'hui ? (le nom du jour même ne compte pas)"""
    aujourdhui = cafe.JOURS[cafe.maintenant_paris(now).weekday()]
    texte = " ".join(paroles).lower().replace(aujourdhui, "")
    return bool(AUTRES_JOURS.search(texte))


def recaler(releve: Creneaux, paroles: List[str], now: datetime) -> Creneaux:
    """Le 10/12, gemma a daté de demain toute une journée décrite sans le mot
    « demain » : 7 h « libres » pour une journée pleine. S'il n'a parlé d'aucun
    autre jour, tout est aujourd'hui, et l'horizon reste la journée."""
    if parle_d_autres_jours(paroles, now):
        return releve
    for c in releve.creneaux:
        c.jour, c.date = "aujourdhui", None
    releve.horizon = None
    return releve


async def extraire_creneaux(paroles: List[str], now: datetime, client: Client, model: str) -> Optional[Creneaux]:
    """Relève les créneaux pris, avec le modèle de la conversation (un seul
    modèle chargé) ; None s'il ne répond pas."""
    messages = [{"role": "user", "content": prompt_creneaux(paroles, now)}]
    options = {"temperature": 0.1, **a.llm_limits(model, a.messages_tokens(messages), 500)}
    try:
        brut = await asyncio.to_thread(
            client.chat, model=model, messages=messages, format=SCHEMA_CRENEAUX, options=options, **a.think_kwargs(model)
        )
        a.log_llm_call("créneaux de l'assistant", model, options, brut)
        from app.services.project_summary import _decoder
        return recaler(Creneaux.model_validate(_decoder(brut["message"].get("content") or "")), paroles, now)
    except (ValueError, ValidationError, KeyError) as e:
        logger.warning(f"🧭 Créneaux illisibles : {str(e)[:160]}")
        return None


def label_duree(minutes: int) -> str:
    """Les durées du résumé : la correction par les bilans s'y rattache."""
    return "15 min" if minutes <= 30 else "1 h" if minutes <= 120 else "demi-journée"


def etat_du_calendrier(analyse: Dict) -> str:
    if "calendrier" not in analyse:
        return "non lu (il te raconte sa journée)."
    entieres = analyse.get("journee_entiere") or []
    if not analyse["calendrier"] and not entieres:
        return "vide aujourd'hui : il n'y note pas tout, ce qu'il raconte compte autant."
    return ("lu" + (f" ; toute la journée : {', '.join(entieres)}" if entieres else "")
            + ". Il n'y note pas tout : ne redemande pas ce qui y est, mais ce qui manque.")


# 11/12 : « j'ai répondu, regénère le mail » → l'assistant créait une deuxième
# tâche. Une demande de reprise vise un travail déjà préparé aujourd'hui.
REPRENDRE = re.compile(r"r[ée]g[ée]n[èée]r|refai|refais|recommenc|reprend|corrig|nouvelle version|"
                       r"j.ai r[ée]pondu|mes r[ée]ponses|tenir compte|prends? en compte", re.IGNORECASE)


# « vasy », « ok vas-y », « oui » : il accepte ce que l'IA vient de proposer. 23/12 : il
# l'a écrit au lieu de cliquer, et l'assistant a répondu « c'est parti »… sans rien lancer.
ACCORD = re.compile(r"\W*(?:(?:oui|ok|okay|d.accord|allez|super|parfait|go|bien s[ûu]r|carr[ée]ment)\W*)*"
                    r"(?:vas[\s-]*y|allez[\s-]*y|fais[\s-]*le|lance(?:[\s-]*le|[\s-]*toi)?|c.est parti|je veux bien)?"
                    r"\W*(?:merci|stp|s.il te pla[îi]t)?\W*", re.IGNORECASE)


def en_lignes(message: str) -> str:
    """Un point écrit d'une traite (« … : - Rapport : prêt - Budget : à écrire ») → une ligne par document."""
    if len(re.findall(r"\s- (?=\S[^\n]{2,90}? : )", message)) < 2:
        return message
    message = re.sub(r"[ \t]*(?:\n[ \t]*)*\s- (?=\S[^\n]{2,90}? : )", "\n- ", message)
    # La question de la fin ne fait pas partie du dernier document
    return re.sub(r"([.!)]) +((?:Je|Tu|On|Dis)\b[^.!?\n]*[.!?])\s*$", r"\1\n\n\2", message)


def dit_oui(texte: Optional[str]) -> bool:
    texte = (texte or "").strip()
    return bool(texte) and len(texte) <= 40 and bool(ACCORD.fullmatch(texte)) \
        and not re.fullmatch(r"\W*(?:merci|super|parfait|stp)?\W*(?:merci)?\W*", texte, re.IGNORECASE)


async def travaux_du_jour(db: AsyncSession, journee: JourneeAssistant):
    """Les tâches que l'IA a préparées pour lui aujourd'hui, la plus récente en dernier,
    chacune suivie des documents rédigés à part."""
    from app.models.task import Task
    from app.services.documents_a_part import liees
    taches = (await db.execute(
        select(Task).join(PropositionAssistant, PropositionAssistant.tache_preparee_id == Task.id)
        .where(PropositionAssistant.journee_id == journee.id).order_by(PropositionAssistant.id)
    )).scalars().all()
    tous: List = []
    for t in taches:
        tous += [t, *await liees(db, t)]
    return tous


def a_reprendre(texte: Optional[str], travaux: List) -> Optional[object]:
    """Le travail qu'il demande de reprendre, ou dont il complète un point : celui dont
    le titre ou les questions ressemblent le plus à ce qu'il dit, sinon le dernier fini."""
    from app.models.task import TaskStatus, TaskType
    from app.services.controles import points_a_completer
    if not texte:
        return None
    finis = [t for t in travaux if t.task_type == TaskType.DOCUMENT_WRITING
             and t.status in (TaskStatus.COMPLETED, TaskStatus.MANUAL_REVIEW, TaskStatus.FAILED)]
    if not finis:
        return None
    dits = set(boite._mots(texte))

    def repond(t) -> int:
        return max((len(dits & set(boite._mots(p))) for p in points_a_completer(t.generated_code)), default=0)

    if REPRENDRE.search(texte):
        return max(enumerate(finis), key=lambda it: (repond(it[1]) + len(dits & set(boite._mots(it[1].title))), it[0]))[1]
    # Une réponse à une question du document (« l'expert comptable s'appelle… ») ; pas une
    # nouvelle demande qui lui ressemble (« je voudrais faire le point sur l'AG »)
    mieux = max(finis, key=repond)
    return mieux if repond(mieux) >= 2 and "?" not in texte else None


def prompt_systeme(liste: List[Dict], exclus: Dict[int, str], noms: Dict[int, str], journee: JourneeAssistant,
                   facteur: float, cafe_du_jour: Dict, refus: int, occupee: Optional[str], now: datetime,
                   travaux: Optional[List] = None, reprise: Optional[object] = None,
                   dossiers: Optional[List[Tuple[str, str]]] = None) -> str:
    ici = cafe.maintenant_paris(now)
    projets = []
    for c in liste:
        r, p = c["resume"], c["projet"]
        ligne = (f"#{p.id} {p.name}" + (f" ({p.space})" if p.space else "") + f" — {r.get('etat', '')}"
                 f" Prochain geste : {r.get('prochain_geste', '')} (~{a.duree_corrigee(r.get('duree'), facteur)} min,"
                 f" {'l IA peut le faire' if r.get('qui') == 'ia' else 'pour lui'})")
        if r.get("ia_peut_preparer"):
            ligne += f" Tu peux préparer : {r['ia_peut_preparer']}"
        if c["echeance"]:
            ligne += f" ; {a.libelle_echeance(c['echeance'])}"
        ligne += f" ; sans activité depuis {c['jours_sans_activite']} j."
        projets.append(ligne)
    ecartes = [f"{noms.get(pid, pid)} ({raison})" for pid, raison in exclus.items()]
    trouvailles = "\n".join(f"- {t}" for t in cafe_du_jour.get("trouvailles", [])) or "(rien ce matin)"
    idees = "\n".join(f"- {i}" for i in cafe_du_jour.get("idees", [])) or "(aucune)"
    analyse = journee.analyse or {}
    pris = "; ".join(analyse.get("pris") or []) or "rien de noté"
    libres = ", ".join(analyse.get("libres") or []) or "non calculé"
    deja = "; ".join(f"« {t.title.replace('Préparé par l' + chr(39) + 'assistant : ', '')} » ({t.status.value})"
                     for t in (travaux or [])) or "rien"
    if reprise is not None:
        consigne_reprise = (f"\nIl demande de reprendre « {reprise.title.replace('Préparé par l' + chr(39) + 'assistant : ', '')} ». "
                            "Ne propose PAS de nouvelle action_ia (action_ia = null) : dis-lui en une phrase que tu peux "
                            "le reprendre avec ses réponses, avec le bouton « Refaire » sous ton message.")
    else:
        consigne_reprise = ""
    if dossiers:
        lus = "\n\n".join(f"LE DOSSIER DU PROJET « {nom} » (ses vrais fichiers, que tu as sous les yeux)\n{texte}"
                          for nom, texte in dossiers)
        consigne_dossier = f"""

{lus}

IL PARLE DE CE PROJET : tu as lu son dossier ci-dessus. Pour savoir où sont ses fichiers, ce qu'ils contiennent ou comment s'en servir (installer, lancer), réponds d'après ces fichiers : donne-lui la réponse elle-même (où sont les fichiers, puis les étapes, une par ligne), pas seulement le nom du document, et dis en une fin de phrase dans quel fichier tu l'as lu. Ne dis JAMAIS que tu n'as pas accès à ses fichiers. Les manipulations (menus, chemins, raccourcis) : UNIQUEMENT celles écrites dans ces fichiers, recopiées telles quelles ; n'en ajoute aucune de mémoire. Si ce qu'il cherche n'y est pas, dis que tu ne le trouves pas dans le projet, sans inventer. Ici le message peut être plus long : chaque étape sur sa propre ligne, numérotée (« 1. … »), avec un vrai retour à la ligne ; les chemins et noms de fichiers entre `accents graves`. S'il demande où il en est ou veut que tout soit prêt : intention = agir. Pars de ce qu'il FAUT remettre (l'ordre du jour, le règlement, la demande), pas de la liste des fichiers ; un document de l'an dernier sans son équivalent cette année (« Rapport financier 2024 ») est à écrire. Dans action_ia.documents, un élément par document qui manque ou qu'il faut mettre à jour. Dans message, le point lui-même : une ligne par document à remettre, CHACUNE SUR SA PROPRE LIGNE commençant par « - » : « - Rapport d'activité 2025 : prêt (`le fichier`) » ou « - Rapport financier 2025 : à écrire, à partir de `le fichier` » ; puis une phrase : « Je les écris ? ». Seul un fichier déposé par lui (« sur son Mac ») peut être « prêt » ; un point, une trame ou un brouillon « écrit par l'outil » ne compte pas : ne le cite pas. Une erreur dans son code : tu as les lignes numérotées, ne les lui redemande pas ; donne la ligne exacte à changer et par quoi, en regardant dans quelle fonction elle se trouve."""
    else:
        consigne_dossier = ""
    return f"""Tu es l'assistant du matin d'un créateur indépendant (art numérique, design graphique, technologie ; associations, édition, enseignement). Vous discutez, en français, en vous tutoyant. Tu l'aides à décider quoi faire, UNE chose à la fois, et tu peux agir pour lui.

MAINTENANT : {cafe.JOURS[ici.weekday()]} {ici:%d/%m}, il est {ici:%H:%M}.
Son calendrier : {etat_du_calendrier(analyse)}
Ce qui est pris (calendrier et ce qu'il a raconté) : {pris}.
Temps libre (CALCULÉ, exact : utilise ces chiffres tels quels, ne recalcule pas, n'invente pas d'horaires) : {journee.temps_libre_min} min au total ; créneaux libres : {libres}. Ce sont les SEULS créneaux libres : les trajets, l'attente et la soirée ne sont pas du temps libre (après {a.FIN_DE_JOURNEE} h, on ne compte rien).
{"L'IA prépare déjà : « " + occupee + " ». Ne propose PAS d'autre action_ia tant que ce n'est pas relu." if occupee else "Aucun travail de l'IA en cours : tu peux proposer une action_ia."}
Déjà préparé par l'IA aujourd'hui : {deja}. S'il veut qu'un de ces travaux soit refait ou corrigé, ce n'est pas une nouvelle action_ia : il se reprend avec le bouton « Refaire » (ses réponses s'écrivent sous la tâche).{consigne_reprise}
Refus aujourd'hui : {refus}. {"À 3 refus, n'insiste plus : ne propose plus de projet." if refus < a.MAX_REFUS else "Il a déjà refusé 3 fois : ne propose plus de projet aujourd'hui."}

LE CAFÉ DE CE MATIN
Trouvailles :
{trouvailles}
Idées :
{idees}

SES PROJETS (les seuls que tu peux proposer, par leur numéro) :
{chr(10).join(projets) or "(aucun projet disponible)"}
Écartés en ce moment (ne les propose pas) : {", ".join(ecartes) or "aucun"}

COMMENT FAIRE
- Comprends sa journée : ce qui est pris, ce qu'il doit préparer. Le temps libre est calculé ci-dessus : appuie-toi dessus (« il te reste une heure avant de partir »), sans le recalculer.
- Tu as un POUVOIR D'AGIR, et c'est souvent ce qui l'aide le plus : dès que tu sais ce qu'il doit préparer ou ce qui avance un projet (questions à poser, ordre du jour, brouillon, plan, liste, recherche, texte, code simple), propose de le faire toi-même dans action_ia, avec le temps qu'il lui faudra pour relire et le moment où il pourra le faire (« tu auras 30 min dans le train pour relire »). Surtout quand il a peu de temps ou peu d'envie. Ça peut concerner ce qu'il doit préparer aujourd'hui même hors de la liste (projet_id null).
- action_ia est ce qui fait apparaître le bouton « Vas-y » : si tu peux préparer quelque chose, REMPLIS action_ia. Dans message, PROPOSE-le (« je peux te préparer tes questions sur le budget, 15 min pour relire dans le train : tu me dis Vas-y ? »), sans demander de précisions : il corrigera à la relecture. Rien ne démarre avant son « Vas-y » : ne dis jamais que c'est en cours ou fait, et ne promets pas de délai (« ce soir », « demain matin ») : c'est prêt quelques minutes après.
- Les trouvailles « pour le projet #… » viennent des veilles de ses projets. Quand il a un peu de temps ou d'envie, c'est la meilleure façon de réveiller un projet qui dort : propose une action_ia rattachée à ce projet (projet_id), qui part de la trouvaille (« j'ai vu X pour Y, en sommeil depuis deux mois : je te prépare une note de deux paragraphes sur ce que ça change ? »).
- S'il dit seulement merci ou d'accord, réponds en une phrase ; tu peux proposer une chose de plus seulement si elle l'aide vraiment aujourd'hui.
- Préfère agir à interroger : une question seulement si, sans la réponse, tu ne peux vraiment rien proposer ; jamais deux questions de suite. S'il a déjà dit ce qu'il doit faire, ne redemande pas : agis ou propose.
- Quand il a du temps pour lui, propose UN geste sur UN projet de la liste (proposition), qui tient dans son temps, en respectant son envie et son énergie.
- S'il répond à ta dernière proposition, classe sa réponse dans reponse_a_la_proposition (oui, autre_chose, pas_en_ce_moment = ce projet ne l'intéresse pas ces temps-ci, pas_aujourdhui = il ne veut plus rien faire aujourd'hui) ; sinon null.
- intention d'abord : « agir » dès que tu peux préparer quelque chose d'utile (c'est le cas le plus fréquent), et alors action_ia est OBLIGATOIRE ; « proposer » remplit proposition ; « question » seulement s'il te manque vraiment une information.
- Des documents à remettre (dossier, rapport, lettre, budget) : action_ia.documents, un élément par document qui MANQUE. Ne prépare jamais un « état des lieux », un « point » ou un « récapitulatif » : où en sont les choses, c'est à toi de le lui dire, tout de suite, dans message.
- UNE seule chose par tour : une action OU une proposition OU une question.
- message : 2 ou 3 phrases courtes, naturel, chaleureux sans flatterie, concret. Pas de liste à puces. Ne répète pas tout ce qu'il a dit. Ne cite jamais les numéros des projets, seulement leur nom exact : un lien vers chaque projet nommé s'affiche sous ton message. N'invente rien : seulement ce qui est écrit ici ou dans la conversation.{consigne_dossier}"""


async def dossiers_evoques(db: AsyncSession, user_id: int, journee: JourneeAssistant) -> List[Tuple[str, str, Optional[Project]]]:
    """Le dossier du projet dont il parle (« où sont les fichiers du projet de
    micro typographie ? », 13/12) : son dernier message d'abord, sinon les deux
    d'avant (« et le deuxième fichier ? » parle encore du même projet)."""
    projets = await boite.projets_de(db, user_id)
    paroles = [m["texte"] for m in journee.fil or [] if m.get("role") == "tom"]
    evoques = []
    for texte in reversed(paroles[-3:]):
        evoques = boite.projets_evoques(texte, projets)
        if not evoques and compta.en_parle(texte):
            chez, _ = await compta.trouver(db, user_id)
            evoques = [chez] if chez else []
        evoques = evoques or await boite.projet_par_le_contenu(db, texte, projets)
        if evoques:
            break
    question = " ".join(paroles[-2:])
    dossiers = []
    for projet in evoques:
        texte, lus = await boite.lire_le_dossier(db, projet, boite.BUDGET // len(evoques), question)
        boite.noter(projet, "le café", "a lu", lus)
        dossiers.append((projet.name, texte, projet))
    if not dossiers and paroles:
        # Une page citée sans projet nommé (« va voir là : https://… », 15/12)
        from app.services.pages_web import lire_les_pages
        pages, _ = await lire_les_pages(paroles[-1])
        if pages:
            dossiers.append(("les pages web qu'il cite", pages, None))
    return dossiers


async def _contexte_cafe(db: AsyncSession, user_id: int) -> Dict:
    aujourd_hui = cafe.jour_du_cafe()
    veilles = cafe.du_jour(await cafe.veilles_du_cafe(db, user_id), aujourd_hui)
    trouvailles = [r.title for r in await cafe.trouvailles(db, veilles)]
    # Les veilles de ses projets : c'est par là qu'un projet endormi se réveille
    for d in await cafe.pour_les_projets(db, user_id):
        dort = f", sans activité depuis {d['jours_sans_activite']} j" if d["jours_sans_activite"] >= 14 else ""
        url = f" <{d['resultat'].url}>" if d["resultat"].url else ""
        trouvailles.append(f"{d['resultat'].title}{url} — pour le projet #{d['projet'].id} {d['projet'].name}{dort}")
    idees = [i["texte"] for i in await a.idees_du_cafe(db, user_id)]
    return {"trouvailles": trouvailles[:12], "idees": idees}


def _messages(journee: JourneeAssistant) -> List[Dict]:
    sortie = []
    for m in (journee.fil or [])[-MAX_HISTORIQUE:]:
        sortie.append({"role": "user" if m["role"] == "tom" else "assistant", "content": m["texte"]})
    return sortie


async def _ajouter(journee: JourneeAssistant, role: str, texte: str, **liens) -> None:
    fil = list(journee.fil or [])
    fil.append({"role": role, "texte": texte, "at": datetime.now(timezone.utc).isoformat(),
                **{k: v for k, v in liens.items() if v is not None}})
    journee.fil = fil


async def _journee(db: AsyncSession, user_id: int) -> JourneeAssistant:
    journee = await a.journee_du_jour(db, user_id)
    if journee is None:
        journee = JourneeAssistant(user_id=user_id, jour=cafe.jour_du_cafe(), horizon="jour",
                                   temps_libre_min=a.temps_par_defaut("jour"), analyse={"pris": [], "organisation": "", "mode": "conversation"})
        db.add(journee)
        await db.flush()
    return journee


def _appliquer_reponse(proposition: PropositionAssistant, reponse: str, texte: str) -> None:
    proposition.reponse = reponse
    proposition.reponse_texte = texte[:1000] or None
    proposition.answered_at = datetime.now(timezone.utc)


async def _en_suspens(db: AsyncSession, journee: JourneeAssistant) -> List[PropositionAssistant]:
    return list((await db.execute(
        select(PropositionAssistant).where(PropositionAssistant.journee_id == journee.id,
                                           PropositionAssistant.reponse.is_(None))
        .order_by(PropositionAssistant.id)
    )).scalars().all())


def mettre_a_jour_le_temps(journee: JourneeAssistant, releve: Optional[Creneaux],
                           evenements: Optional[List[Dict]], now: datetime) -> None:
    """Ce qui est pris = le calendrier + ce qu'il a raconté (sans doublon) ; le
    code calcule le temps libre. Ce qu'il a raconté et qui n'est pas dans le
    calendrier est proposé à l'inscription."""
    if releve is None and evenements is None:
        return
    analyse = dict(journee.analyse or {})
    if releve is not None:
        if releve.horizon:
            journee.horizon = releve.horizon
        # Un message sans horaires n'efface pas ce qui a été relevé avant
        racontes = [c.model_dump() for c in releve.creneaux] or analyse.get("creneaux") or []
    else:
        racontes = analyse.get("creneaux") or []
    jour = cafe.maintenant_paris(now).date()
    du_calendrier = (calendrier.creneaux_du_calendrier(evenements, jour) if evenements is not None
                     else analyse.get("calendrier") or [])
    seuls = [c for c in racontes if not calendrier.deja_dans(c, du_calendrier)]
    tous = sorted(du_calendrier + seuls, key=lambda c: (c.get("jour") != "aujourdhui", c["debut"]))
    minutes, libres = calculer_libre(tous, journee.horizon, now)
    traites = set(analyse.get("inscrits") or []) | set(analyse.get("ignores") or [])
    analyse.update(
        mode="modele", creneaux=racontes, libres=libres,
        pris=[f"{c['quoi']} {c['debut']}–{c['fin']}" for c in tous],
        a_inscrire=[c for c in seuls if calendrier.cle(c) not in traites] if evenements is not None else [],
    )
    if evenements is not None:
        analyse.update(calendrier=du_calendrier, journee_entiere=calendrier.journees_entieres(evenements))
    journee.analyse = analyse
    # Une correction à la main reste la sienne pour la journée
    if "temps_corrige" not in analyse:
        journee.temps_libre_min = minutes


async def inscrire_au_calendrier(db: AsyncSession, user_id: int) -> JourneeAssistant:
    """« Inscrire » : ce qu'il a raconté va dans le calendrier « Atelier »."""
    journee = await a.journee_du_jour(db, user_id)
    if journee is None or not (journee.analyse or {}).get("a_inscrire"):
        raise LookupError("rien à inscrire")
    analyse = dict(journee.analyse)
    now = datetime.now(timezone.utc)
    faits, restes = [], []
    for c in analyse["a_inscrire"]:
        jour = _date_du(c, now)
        ident = None
        if jour is not None:
            debut = datetime.combine(jour, time_.fromisoformat(c["debut"]), tzinfo=cafe.PARIS)
            fin = datetime.combine(jour, time_.fromisoformat(c["fin"]), tzinfo=cafe.PARIS)
            titre = c["quoi"][:1].upper() + c["quoi"][1:]
            ident = await calendrier.inscrire(titre, debut, fin, "Inscrit par l'assistant de l'atelier.")
        (faits if ident else restes).append(c)
    if not faits:
        raise RuntimeError("Le calendrier n'a rien accepté : le pont avec Calendrier est-il lancé ?")
    analyse["inscrits"] = list(analyse.get("inscrits") or []) + [calendrier.cle(c) for c in faits]
    analyse["a_inscrire"] = restes
    journee.analyse = analyse
    liste = ", ".join(f"{c['quoi']} {_heure(c['debut'])}–{_heure(c['fin'])}" for c in faits)
    await _ajouter(journee, "assistant", f"C'est noté dans ton calendrier « Atelier » : {liste}."
                   + (" Le reste n'est pas passé." if restes else ""))
    await db.flush()
    return journee


async def ne_pas_inscrire(db: AsyncSession, user_id: int) -> JourneeAssistant:
    journee = await a.journee_du_jour(db, user_id)
    if journee is None:
        raise LookupError("pas de journée")
    analyse = dict(journee.analyse or {})
    analyse["ignores"] = list(analyse.get("ignores") or []) + [calendrier.cle(c) for c in analyse.get("a_inscrire") or []]
    analyse["a_inscrire"] = []
    journee.analyse = analyse
    await db.flush()
    return journee


async def parler(db: AsyncSession, user_id: int, texte: str, reponse: Optional[str] = None,
                 proposition_id: Optional[int] = None, client: Optional[Client] = None) -> JourneeAssistant:
    """Un tour de conversation. `reponse` : un bouton cliqué sous une proposition
    (appliqué tel quel, sans laisser le modèle l'interpréter)."""
    texte = (texte or "").strip()[:MAX_MESSAGE]
    if reponse is not None and reponse not in a.REPONSES:
        raise ValueError("réponse inconnue")
    if not texte and reponse is None:
        raise ValueError("un message ou une réponse")
    journee = await _journee(db, user_id)
    now = datetime.now(timezone.utc)
    evenements = await calendrier.evenements_du_jour(cafe.maintenant_paris(now).date())
    if not journee.fil:
        # Ce qu'il a lu en arrivant fait partie de la conversation
        await _ajouter(journee, "assistant", ouverture(evenements, cafe.maintenant_paris(now).date()))
    if not journee.texte and texte and reponse is None:
        journee.texte = texte
    avant = list(journee.fil or [])
    await _ajouter(journee, "tom", texte or LIBELLES_BOUTONS[reponse])

    # « Où est ce projet ? », « sur quoi tu travailles ? » : le code sait, et donne le lien
    repere = None
    if texte and reponse is None:
        repere = await mise_en_page.repondre(db, user_id, texte, avant) or await reperes.repondre(db, user_id, texte, avant)
    if repere is not None:
        await _ajouter(journee, "assistant", repere[0], liens=repere[1] or None)
        await db.flush()
        return journee

    suspens = await _en_suspens(db, journee)
    if reponse is not None:
        cible = next((p for p in suspens if p.id == proposition_id), suspens[-1] if suspens else None)
        if cible is None:
            raise LookupError("aucune proposition en attente")
        _appliquer_reponse(cible, reponse, texte)
        suspens = [p for p in suspens if p.id != cible.id]
        if reponse in REPONSES_IMMEDIATES or reponse == "sans_suite":
            # Rien à demander au modèle : la réponse est connue
            message = REPONSES_IMMEDIATES.get(reponse) or "D'accord, je laisse ça de côté."
            await _ajouter(journee, "assistant", message)
            await db.flush()
            return journee

    if reponse is None and dit_oui(texte):
        ouverte = next((p for p in reversed(suspens) if p.source == "action"), None)
        if ouverte is not None and await a.preparation_en_cours(db, user_id) is None:
            tache = await lancer_action(db, user_id, ouverte.id)
            journee.a_lancer = tache.id   # la route lance la génération, comme le bouton
            await db.flush()
            return journee

    client = client or Client(host=a.settings.OLLAMA_HOST)
    releve = None
    if texte and reponse is None:
        paroles = [m["texte"] for m in journee.fil or [] if m.get("role") == "tom"][-8:]
        releve = await extraire_creneaux(paroles, now, client, await a.modele_du_choix(db, user_id))
    mettre_a_jour_le_temps(journee, releve, evenements, now)

    refus = await a.refus_du_jour(db, journee)
    facteur = await a.correction(db, user_id)
    liste = await a.candidats(db, user_id, journee)
    exclus = await a.ecartes(db, user_id, journee)
    noms = dict((await db.execute(select(Project.id, Project.name).where(Project.user_id == user_id))).all())
    occupee = await a.preparation_en_cours(db, user_id)
    travaux = await travaux_du_jour(db, journee)
    reprise = a_reprendre(texte if reponse is None else None, travaux)
    dossiers = await dossiers_evoques(db, user_id, journee) if reponse is None else []
    systeme = prompt_systeme(liste, exclus, noms, journee, facteur, await _contexte_cafe(db, user_id),
                             refus, occupee.title if occupee else None, now, travaux, reprise,
                             [(nom, texte) for nom, texte, _ in dossiers])
    modele = await a.modele_du_choix(db, user_id)
    messages = [{"role": "system", "content": systeme}, *_messages(journee)]
    sortie, schema = (SORTIE_DOSSIER, SCHEMA_TOUR_DOSSIER) if dossiers else (SORTIE, SCHEMA_TOUR)
    options = {"temperature": 0.5, **a.llm_limits(modele, a.messages_tokens(messages), sortie)}
    brut = await asyncio.to_thread(
        client.chat, model=modele, messages=messages, format=schema, options=options, **a.think_kwargs(modele)
    )
    a.log_llm_call("conversation de l'assistant", modele, options, brut)
    from app.services.project_summary import _decoder
    try:
        tour = Tour.model_validate(_decoder(brut["message"].get("content") or ""))
    except (ValueError, ValidationError) as e:
        logger.warning(f"🧭 Tour de conversation illisible : {str(e)[:200]}")
        raise RuntimeError("le modèle a répondu de travers, réessaie") from e

    # Sa réponse à la dernière proposition, si le modèle en a reconnu une
    if reponse is None and tour.reponse_a_la_proposition and suspens:
        cible = next((p for p in reversed(suspens) if p.source != "action"), suspens[-1])
        _appliquer_reponse(cible, tour.reponse_a_la_proposition, texte)
        suspens = [p for p in suspens if p.id != cible.id]
    # Une action de l'IA encore ouverte et le modèle qui en repropose une (« merci »
    # après sa proposition, 10/12) : on garde la carte ouverte, pas de doublon
    action_ouverte = next((p for p in reversed(suspens) if p.source == "action"), None)
    if action_ouverte is not None and tour.action_ia is not None:
        suspens = [p for p in suspens if p.id != action_ouverte.id]
    else:
        action_ouverte = None
    # Ce qui est resté sans réponse et dont il parle déjà d'autre chose
    for p in suspens:
        _appliquer_reponse(p, "sans_suite", "")

    # Le code vérifie ce que le modèle propose
    refus = await a.refus_du_jour(db, journee)
    eligibles = {c["projet"].id: c for c in await a.candidats(db, user_id, journee)}
    proposition_id_cree = action_id = None
    if tour.proposition and refus < a.MAX_REFUS and tour.reponse_a_la_proposition != "pas_aujourdhui":
        p = tour.proposition
        if p.projet_id in eligibles:
            r = eligibles[p.projet_id]["resume"]
            nouvelle = PropositionAssistant(
                user_id=user_id, journee_id=journee.id, project_id=p.projet_id, raison=p.raison[:300],
                geste=p.geste[:500], duree=label_duree(p.duree_min), qui=r.get("qui"), tache_id=r.get("tache_id"),
                ia_peut_preparer=r.get("ia_peut_preparer"), source="conversation",
            )
            db.add(nouvelle)
            await db.flush()
            proposition_id_cree = nouvelle.id
        else:
            logger.info(f"🧭 Proposition écartée par le code : projet {p.projet_id} non éligible")
    if reprise is not None:
        # Ce qu'il vient de dire peut contenir des corrections : elles rejoignent sa réponse sous la tâche
        notes = (reprise.user_notes or "").strip()
        if texte.strip() and texte.strip() not in notes:
            reprise.user_notes = (notes + "\n\n" if notes else "") + f"(dit à l'assistant) {texte.strip()}"
        tour.action_ia = None
    documents, accord = None, False
    if (tour.action_ia and occupee is None and action_ouverte is None
            and tour.reponse_a_la_proposition != "pas_aujourdhui"):
        act = tour.action_ia
        projet_id = act.projet_id if act.projet_id in noms and act.projet_id not in exclus else None
        if projet_id is None:
            # Rien ne correspond dans ses projets : le travail va dans « Le café »
            projet_id = (await cafe.projet_du_cafe(db, user_id)).id
        action = PropositionAssistant(
            user_id=user_id, journee_id=journee.id, project_id=projet_id, raison=None,
            geste=(act.titre.strip() or act.consigne)[:200], duree=label_duree(act.relecture_min), qui="ia",
            ia_peut_preparer=act.consigne[:MAX_MESSAGE], source="action",
        )
        db.add(action)
        await db.flush()
        action_id = action.id
        # Un caractère chinois se glisse parfois dans ce qu'écrit le modèle
        documents = [{k: re.sub(r"[\u3040-\u30ff\u4e00-\u9fff]+", "", v) for k, v in d.model_dump().items()}
                     for d in act.documents if d.titre.strip()] or None
        accord = reponse is None and dit_oui(texte)   # il disait oui à une proposition restée sans bouton

    message = re.sub(r"(?:le )?projet #(\d+)|#(\d+)",
                     lambda m: noms.get(int(m.group(1) or m.group(2)), m.group(0)), tour.message)
    deja = {p.project_id for p in [await db.get(PropositionAssistant, i) for i in (proposition_id_cree, action_id) if i]}
    liens = await reperes.liens_du_message(db, user_id, message, [p for _, _, p in dossiers if p is not None], deja)
    await _ajouter(journee, "assistant", en_lignes(message), proposition_id=proposition_id_cree, action_id=action_id,
                   liens=liens or None,
                   documents=documents,
                   refaire_id=reprise.id if reprise is not None else None,
                   refaire_titre=reprise.title.replace("Préparé par l'assistant : ", "")[:120] if reprise is not None else None)
    await db.flush()
    if accord:
        journee.a_lancer = (await lancer_action(db, user_id, action_id)).id
        await db.flush()
    return journee


async def revenir(db: AsyncSession, user_id: int, index: int, at: Optional[str] = None) -> JourneeAssistant:
    """Revenir à un message de Tom (14/12, « modifier mon dernier message et le
    renvoyer ») : il est effacé avec tout ce qui le suit, et ce que ces tours
    avaient décidé est défait — propositions et actions nées des réponses effacées
    (sauf un travail déjà lancé ou déjà fait), réponses données depuis (la
    question redevient ouverte), mots ajoutés sous une tâche à reprendre."""
    journee = await a.journee_du_jour(db, user_id)
    fil = list(journee.fil or []) if journee else []
    if not (0 <= index < len(fil)) or fil[index].get("role") != "tom" or (at and fil[index].get("at") != at):
        raise LookupError("Ce message n'est plus dans la conversation : recharge la page.")
    garde, coupe = fil[:index], fil[index:]
    depuis = datetime.fromisoformat(fil[index]["at"]) if fil[index].get("at") else None

    def intact(p: PropositionAssistant) -> bool:   # ni travail lancé ni bilan : on peut défaire
        return p.tache_preparee_id is None and p.bilan is None

    nees = {m[k] for m in coupe for k in ("proposition_id", "action_id") if m.get(k)}
    for p in (await db.execute(select(PropositionAssistant).where(
            PropositionAssistant.journee_id == journee.id))).scalars().all():
        if p.id in nees:
            if intact(p):
                await db.delete(p)
        elif depuis and p.answered_at and p.answered_at >= depuis and intact(p):
            p.reponse = p.reponse_texte = p.answered_at = None
    dits = [m["texte"].strip() for m in coupe if m.get("role") == "tom" and m.get("texte")]
    for m in coupe:
        if m.get("refaire_id"):
            tache = await db.get(Task, m["refaire_id"])
            if tache is not None and tache.user_notes:
                notes = tache.user_notes
                for d in dits:
                    notes = notes.replace(f"\n\n(dit à l'assistant) {d}", "").replace(f"(dit à l'assistant) {d}", "")
                tache.user_notes = notes.strip() or None
    journee.fil = garde
    if not any(m.get("role") == "tom" for m in garde):
        journee.texte = None
    await db.flush()
    return journee


async def lancer_action(db: AsyncSession, user_id: int, proposition_id: int):
    """« Vas-y » : l'action est acceptée et la tâche préparée (génération lancée par l'interface)."""
    proposition = await a.proposition_de(db, user_id, proposition_id)
    if proposition.source != "action":
        raise ValueError("ce n'est pas une action de l'IA")
    if proposition.reponse not in (None, "oui"):
        raise ValueError("cette action a déjà une réponse")
    occupee = await a.preparation_en_cours(db, user_id)
    if occupee is not None and occupee.id != proposition.tache_preparee_id:
        raise PermissionError(f"l'IA prépare déjà « {occupee.title} » : un seul travail à la fois")
    if proposition.reponse is None:
        _appliquer_reponse(proposition, "oui", "")
    journee = await db.get(JourneeAssistant, proposition.journee_id)
    documents = next((m["documents"] for m in journee.fil or []
                      if m.get("action_id") == proposition.id and m.get("documents")), [])
    neuve = proposition.tache_preparee_id is None
    if neuve and documents:
        # Le premier document est la tâche de l'action, les autres suivent
        proposition.geste, proposition.ia_peut_preparer = documents[0]["titre"], documents[0]["consigne"]
    tache = await a.preparer(db, user_id, proposition_id)
    if neuve:
        from app.services.documents_a_part import consignes_recentes, creer
        deja_dit = await consignes_recentes(db, tache.project_id)
        if deja_dit:
            tache.description = (tache.description or "") + "\n\nCe qu'il a déjà répondu sur ce projet (à appliquer) :\n" + deja_dit
        paroles = "\n".join(f"- {m['texte']}" for m in (journee.fil or []) if m.get("role") == "tom")
        paroles = "\n\n".join(p for p in (deja_dit, paroles) if p)
        await creer(db, tache, documents[1:], paroles)
    combien = f"{len(documents)} documents, l'un après l'autre" if len(documents) > 1 else f"« {tache.title} »"
    await _ajouter(journee, "assistant", f"Je m'y mets : {combien}. Tout s'affichera ici, au fur et à mesure.")
    return tache


# ------------------------------------------- depuis une trouvaille du café --

def consigne_de_trouvaille(resultat, projet: Project) -> str:
    lignes = [f"Trouvaille de la veille du projet « {projet.name} » :", f"- {resultat.title}"]
    if resultat.url:
        lignes.append(f"- lien : {resultat.url}")
    if resultat.ai_summary or resultat.description:
        lignes.append(f"- résumé : {(resultat.ai_summary or resultat.description)[:600]}")
    for point in (resultat.key_points or [])[:4]:
        lignes.append(f"- {str(point)[:200]}")
    if resultat.relevance_reason:
        lignes.append(f"- pourquoi la veille l'a retenue : {resultat.relevance_reason[:300]}")
    lignes.append("")
    lignes.append("Écris une note courte (trois paragraphes au plus) : ce que c'est, ce que ça peut apporter "
                  "concrètement au projet, et un premier pas faisable en moins d'une heure. Tiens-t'en à ce qui "
                  "est écrit ici et à ce que tu sais du projet (tu n'as pas ouvert le lien : ne dis pas l'avoir "
                  "consulté) ; si quelque chose est incertain, dis-le.")
    return "\n".join(lignes)


async def preparer_depuis_trouvaille(db: AsyncSession, user_id: int, resultat_id: int):
    """« Prépare-moi quelque chose » sous une trouvaille de projet : l'IA écrit une
    note dans le projet, à partir de la trouvaille. C'est une action acceptée
    d'office (il a cliqué), visible dans la conversation du jour."""
    from app.models.task import Task, TaskStatus, TaskType
    from app.models.veille_result import VeilleResult, VeilleResultStatus
    from app.models.veille_topic import VeilleTopic
    ligne = (await db.execute(
        select(VeilleResult, Project).join(VeilleTopic, VeilleTopic.id == VeilleResult.topic_id)
        .join(Project, Project.id == VeilleTopic.project_id)
        .where(VeilleResult.id == resultat_id, Project.user_id == user_id)
    )).unique().first()
    if ligne is None:
        raise LookupError("trouvaille introuvable")
    resultat, projet = ligne
    if resultat.task_id:
        deja = await db.get(Task, resultat.task_id)
        if deja is not None:
            return deja
    occupee = await a.preparation_en_cours(db, user_id)
    if occupee is not None:
        raise PermissionError(f"l'IA prépare déjà « {occupee.title} » : un seul travail à la fois")

    journee = await _journee(db, user_id)
    consigne = consigne_de_trouvaille(resultat, projet)
    geste = f"Partir de « {resultat.title[:150]} »"
    action = PropositionAssistant(
        user_id=user_id, journee_id=journee.id, project_id=projet.id, raison=None, geste=geste[:200],
        duree=label_duree(10), qui="ia", ia_peut_preparer=consigne[:MAX_MESSAGE], source="action",
    )
    _appliquer_reponse(action, "oui", "")
    db.add(action)
    await db.flush()
    tache = Task(
        project_id=projet.id, title=f"Préparé par l'assistant : {geste}"[:255], description=consigne,
        task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.READY,
        task_metadata={"assistant": True, "proposition_id": action.id, "veille_result_id": resultat.id},
    )
    db.add(tache)
    await db.flush()
    action.tache_preparee_id = tache.id
    resultat.status, resultat.task_created, resultat.task_id = VeilleResultStatus.SAVED, True, tache.id
    await _ajouter(journee, "assistant",
                   f"Depuis le café : je pars de « {resultat.title[:120]} » pour {projet.name}. "
                   "Tu trouveras la note dans le projet quand ce sera prêt.", action_id=action.id)
    await db.flush()
    return tache
