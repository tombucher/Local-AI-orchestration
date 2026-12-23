"""
Les explications inventées : les repérer avant de rendre un document.

23/12/2026, rapport financier et budget d'une assemblée générale : les chiffres
étaient justes, mais le modèle leur prêtait des causes (« en lien direct avec l'arrêt
du projet »), des usages (« matériel de festival ») et des origines que rien ne disait.
Une règle dans la consigne n'a pas suffi. Ici, une relecture à part : pour chaque
phrase qui explique ou attribue, le code cherche dans ses fichiers entiers et dans ses mots
les passages les plus proches, et le modèle dit seulement si l'un d'eux la confirme.
Une cause, un usage ou un auteur sans appui est retiré (le code n'accepte qu'un retrait :
ni mot ni montant nouveau) ; un jugement est seulement signalé. Tout est montré.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Dict, List, Literal, Optional, Sequence, Tuple

from pydantic import BaseModel, Field

from app.services.controles import _ESPACES

MAX_PHRASES = 110
SES_MOTS = "\n\n=== CE QU'IL A DIT ===\n"   # sépare ses fichiers de ses mots dans les sources
_FIN_DE_PHRASE = re.compile(r"(?<=[.!?…])\s+(?=[«\"*_(]*[A-ZÀ-Ý])")
_VIDES = set("avec dans pour cette cela dont elle elles leur leurs mais nous notre plus sans sont sous tout toute tous "
             "toutes vous votre entre etait etaient ainsi aussi comme donc fait faire meme etre avoir ayant".split())


_REND_COMPTE = re.compile(r"\b(rapport|bilan|budget|comptes?|compte[- ]rendu|proc[èe]s[- ]verbal|pv|synth[èe]se|"
                          r"[ée]tat des lieux|point sur)\b", re.IGNORECASE)
_FIXE_DES_REGLES = re.compile(r"\b(contrats?|conventions?|conditions?|accords?|devis|clauses?|r[èe]glement|cahier des charges|"
                              r"mod[èe]le|trame|lettre|courrier|m[ée]moire technique)\b", re.IGNORECASE)


def rend_compte(titre: str) -> bool:
    """Seuls les documents qui racontent des faits se relisent ainsi. Essai sur des
    conditions de paiement : « 30 jours par virement » est une règle qu'on fixe, pas une
    explication à confirmer, et la relecture vidait les clauses."""
    return bool(_REND_COMPTE.search(titre or "")) and not _FIXE_DES_REGLES.search(titre or "")


@dataclass
class Phrase:
    debut: int
    fin: int
    texte: str
    puce: bool = False


def phrases(document: str) -> List[Phrase]:
    """Les phrases du texte, avec leur place : ni titres, ni tableaux, ni code, ni la
    liste des points à compléter."""
    trouvees: List[Phrase] = []
    position, code, a_completer = 0, False, False
    for ligne in document.split("\n"):
        nue = ligne.strip()
        if nue.startswith("```"):
            code = not code
        elif re.match(r"^#{1,6}\s", nue):
            a_completer = "compléter" in nue.lower()
        elif not (code or a_completer or nue.startswith("|") or len(nue) < 25):
            decalage = re.match(r"^\s*(?:[-*+]\s+|\d+[.)]\s+|>\s*)?", ligne).end()
            corps, debut = ligne[decalage:], position + decalage
            curseur = 0
            for morceau in _FIN_DE_PHRASE.split(corps):
                ici = corps.index(morceau, curseur)
                curseur = ici + len(morceau)
                if len(morceau.strip()) >= 25:
                    trouvees.append(Phrase(debut + ici, debut + curseur, morceau, bool(decalage)))
        position += len(ligne) + 1
    return trouvees[:MAX_PHRASES]


class Explication(BaseModel):
    phrase: int = Field(description="Le numéro de la phrase")
    sujet: str = Field(description="Ce qui est expliqué, en 1 à 5 mots")
    genre: Literal["cause", "usage", "auteur", "jugement"] = Field(
        description="cause ou but ; usage ou contenu d'une somme ; auteur : qui a payé ou fait ; jugement ou conséquence")
    explication: str = Field(description="Le bout de la phrase qui l'explique, recopié tel quel, sans le reste de la phrase")


class Releve(BaseModel):
    explications: List[Explication]


class Avis(BaseModel):
    numero: int
    ce_que_disent_les_passages: str = Field(description="Sur ce sujet précis, en 8 mots au plus ; « rien » si aucun n'en parle")
    confirme: bool = Field(description="true seulement si un passage dit cette explication, à propos de ce sujet")


class Verdicts(BaseModel):
    avis: List[Avis]


def prompt_releve(liste: Sequence[Phrase]) -> str:
    numerotees = "\n".join(f"{n}. {p.texte}" for n, p in enumerate(liste, 1))
    return (f"Un document, phrase par phrase :\n{numerotees}\n\n"
            "Relève chaque bout de phrase qui EXPLIQUE un fait, un chiffre ou une décision, sans juger s'il est vrai :\n"
            "- une cause ou un but (« en raison de… », « lié à… », « grâce à… », « a permis de… ») ;\n"
            "- à quoi une somme a servi, de quoi un poste ou une recette est fait, souvent entre parenthèses ;\n"
            "- qui a payé, versé ou fait quelque chose ;\n"
            "- une conséquence ou un jugement (« reste couvert », « n'affecte pas », « exceptionnel », « années difficiles »).\n\n"
            "Exemples :\n"
            "« Les locations (1 200 €) baissent en raison du prêt d'une salle. » → sujet « baisse des locations », explication "
            "« en raison du prêt d'une salle »\n"
            "« Fournitures : 300 € (peinture et bois) » → sujet « fournitures », explication « (peinture et bois) »\n\n"
            "Deux explications dans une phrase : deux entrées. Ne relève pas : un montant, un total, une différence, "
            "l'annonce d'une liste, une proposition ou une demande, ni une phrase entière.")


@dataclass
class Dossier:
    """Une explication à juger, et ce que les sources disent de plus proche."""
    explication: Explication
    phrase: Phrase
    passages: List[str]


def _mots(texte: str) -> List[str]:
    """Les mots qui comptent, sans accents ni pluriels : « adhérent·es » = « adherent »."""
    plat = unicodedata.normalize("NFD", (texte or "").lower().replace("·", ""))
    plat = "".join(c for c in plat if not unicodedata.combining(c))
    return [m.rstrip("sx") for m in re.findall(r"[a-z0-9]{4,}", plat) if m not in _VIDES]


def _racines(texte: str) -> set:
    return {m[:6] for m in _mots(texte)}


def _passages(sources: str) -> List[str]:
    """Les sources en bouts d'environ 300 caractères, qui se recouvrent d'une ligne."""
    lignes, bouts, courant = [x.strip() for x in sources.split("\n") if x.strip()], [], []
    for ligne in lignes:
        for morceau in _FIN_DE_PHRASE.split(ligne) if len(ligne) > 300 else [ligne]:
            courant.append(morceau)
            if sum(map(len, courant)) >= 260:
                bouts.append(" ".join(courant)[:600])
                courant = courant[-1:]
    return bouts + ([" ".join(courant)[:600]] if courant else [])


_SUR_LUI_MEME = re.compile(r"\b(?:ce|présent) (?:rapport|document|budget)|soumis à l.approbation|compte (?:déposé|annuel)", re.IGNORECASE)


def dossiers(releve: Releve, liste: Sequence[Phrase], sources: str, par_explication: int = 3) -> List[Dossier]:
    """Pour chaque explication recopiée de sa phrase : les passages qui partagent le plus
    de mots (rares) avec elle et son sujet."""
    fichiers, _, mots_a_lui = sources.partition(SES_MOTS)
    bouts = _passages(fichiers)
    des_fichiers = len(bouts)
    bouts += _passages(mots_a_lui)
    racines = [_racines(b) for b in bouts]
    frequence: Dict[str, int] = {}
    for r in racines:
        for x in r:
            frequence[x] = frequence.get(x, 0) + 1
    trouves, deja = [], set()
    for e in releve.explications:
        if not 1 <= e.phrase <= len(liste):
            continue
        phrase, mots = liste[e.phrase - 1], _racines(e.explication)
        hors_montants = [m for m in _mots(e.explication) if not m.isdigit()]
        if re.match(r"\W*soit\b.*€", e.explication) or (_montants(e.explication) and len(hors_montants) <= 2):
            continue   # un montant ou une addition : vérifiés ailleurs
        if _SUR_LUI_MEME.search(e.explication) or (len(hors_montants) < 2 and "(" not in e.explication):
            continue   # « comprend : », « soumis à l'approbation » : rien à confirmer
        if not mots or len(mots & _racines(phrase.texte)) < 0.8 * len(mots) or (e.phrase, frozenset(mots)) in deja:
            continue
        deja.add((e.phrase, frozenset(mots)))
        sujet = _racines(e.sujet) - mots
        notes = [(sum(2 / frequence[x] for x in mots & r) + sum(1 / frequence[x] for x in sujet & r), -n)
                 for n, r in enumerate(racines)]
        # Ses mots ont leur place à part : sa demande explique souvent ce que les fichiers taisent
        classes = [(note, -n) for note, n in sorted(notes, reverse=True) if note > 0]
        meilleurs = [bouts[n] for _, n in classes if n < des_fichiers][:par_explication]
        meilleurs += [bouts[n] for _, n in classes if n >= des_fichiers][:2]
        trouves.append(Dossier(e, phrase, meilleurs))
    return trouves


def evidente(d: Dossier) -> bool:
    """Tous les mots de l'explication, et un mot de son sujet ou de sa phrase, dans un
    même passage : le code confirme seul."""
    mots = _racines(d.explication.explication)
    autour = (_racines(d.explication.sujet) | _racines(d.phrase.texte)) - mots
    return len(mots) >= 2 and any(mots <= r and autour & r for r in map(_racines, d.passages))


def dite_en_partie(d: Dossier) -> bool:
    """Un passage dit une bonne part de l'explication, sur ce sujet précis : vraie avec un
    peu de broderie. On la signale, on ne la retire pas."""
    mots = _racines(d.explication.explication)
    sujet = {m for m in _racines(d.explication.sujet) - mots if not m.isdigit()}
    # Dans une même phrase : deux phrases voisines ne font pas une explication
    dites = [_racines(p) for passage in d.passages for p in re.split(r"(?<=[.!?…;])\s+", passage)]
    return any(len(mots & r) >= max(2, 0.4 * len(mots)) and sujet & r for r in dites)


def prompt_verdicts(a_juger: Sequence[Dossier]) -> str:
    # Chaque passage n'est écrit qu'une fois : moitié moins à lire pour le modèle
    passages = list(dict.fromkeys(x for d in a_juger for x in d.passages))
    fiches = "\n".join(
        f"{n}. sujet : {d.explication.sujet[:90]} — explication : « {d.explication.explication} » — à comparer à : "
        + (", ".join(f"P{passages.index(x) + 1}" for x in d.passages) or "(aucun passage)")
        for n, d in enumerate(a_juger, 1))
    return ("Passages de ses fichiers et de ce qu'il a dit :\n" + "\n".join(f"P{n}. {x}" for n, x in enumerate(passages, 1))
            + f"\n\nExplications trouvées dans un document :\n{fiches}\n\n"
            "Pour chaque explication : un des passages dit-il CETTE explication à propos de CE sujet ? Un passage qui parle du même "
            "sujet sans donner cette cause, cet usage ou ce jugement ne confirme pas. Exemple : « enlève de la publicité » ne "
            "confirme pas que la publicité baisse à cause d'un projet arrêté. Un fait d'une autre année ne confirme pas. "
            "Des mots différents qui disent la même chose confirment.")


# ---------------------------------------------------------------- le retrait --

class Reecriture(BaseModel):
    numero: int
    corrigee: str = Field(description="La phrase sans les mots à retirer ; vide si elle ne dit plus rien d'utile")


class Reecritures(BaseModel):
    phrases: List[Reecriture]


def _montants(texte: str) -> List[str]:
    return sorted(re.sub(_ESPACES, "", m) for m in re.findall(rf"\d[\d,.]*(?:{_ESPACES}\d{{3}})*{_ESPACES}*(?:€|%)", texte))


def sans_l_explication(phrase: str, explication: str) -> Optional[str]:
    """Le retrait qui se fait sans modèle : la phrase entière, une parenthèse, ou la fin de la phrase après
    une virgule ou un tiret. None si la phrase demande à être réécrite."""
    if not _montants(phrase) and len(_racines(explication)) >= 0.75 * len(_racines(phrase)):
        return ""   # la phrase n'est que cette explication
    noyau = explication.strip(" ()[],;:.—–-")
    if not noyau or _montants(noyau) or phrase.count(noyau) != 1:
        return None
    avant, apres = phrase.split(noyau)
    if avant.rstrip().endswith("(") and apres.lstrip().startswith(")"):
        return re.sub(r"\s+([.,])", r"\1", (avant.rstrip()[:-1].rstrip() + " " + apres.lstrip()[1:].lstrip()).strip())
    if re.fullmatch(r"[\s.!»]*", apres) and re.search(r"(?:,|\s[—–])\s*$", avant):
        reste = re.sub(r"(?:,|\s[—–])\s*$", "", avant)
        return reste + ("." if apres.strip().startswith(".") else "") if _montants(reste) or len(_mots(reste)) >= 3 else None
    return None


def retrait_acceptable(phrase: str, corrigee: str, explications: Sequence[str]) -> bool:
    """Le modèle n'a fait que retirer : pas de mot nouveau, mêmes montants, et ce qui
    devait partir est parti. Une phrase vidée ne doit pas emporter un montant."""
    if _montants(phrase) != _montants(corrigee):
        return False
    if not corrigee.strip():
        return True
    if len(corrigee) >= len(phrase) or not _racines(corrigee) <= _racines(phrase):
        return False
    reste = _racines(corrigee)
    # Presque tout doit être parti : « Ce montant : billetterie, éditions » gardait l'essentiel
    return all(len(_racines(e) & reste) <= 0.3 * len(_racines(e)) for e in explications)


def finir(phrase: str, corrigee: str) -> str:
    """Un moignon (« La suppression de ce programme. ») part tout entier ; une phrase qui
    porte un montant reste toujours."""
    if not _montants(phrase) and len(_racines(corrigee)) < 0.45 * len(_racines(phrase)):
        return ""
    return corrigee


def reste_une_phrase(p: Phrase, corrigee: str) -> bool:
    """Dans un paragraphe, « Leur retrait — soit 17 000 €. » n'est plus une phrase : on
    signale au lieu de couper. Une puce ou un intitulé en gras se passe de verbe."""
    if p.puce or p.texte.startswith("**") or not _montants(p.texte):
        return True   # sans montant, `finir` enlève le moignon entier
    return len(_racines(corrigee)) >= 0.5 * len(_racines(p.texte))


def prompt_reecriture(a_reecrire: Sequence[Tuple[Phrase, List[str]]]) -> str:
    fiches = "\n".join(f"{n}. {p.texte}\n   À retirer : " + " ; ".join(f"« {e} »" for e in es)
                       for n, (p, es) in enumerate(a_reecrire, 1))
    return (f"{fiches}\n\nRécris chaque phrase sans les mots à retirer : personne ne les confirme. Garde le reste tel quel, "
            "tous les montants compris, avec une phrase française correcte. N'ajoute rien, ne remplace par rien. Si, sans "
            "ces mots, la phrase ne dit plus rien d'utile, rends une phrase vide.")


def remplacer(document: str, changements: Sequence[Tuple[Phrase, str]]) -> str:
    """Pose les phrases corrigées à leur place ; une puce ou un paragraphe vidé disparaît."""
    for p, nouvelle in sorted(changements, key=lambda c: -c[0].debut):
        nouvelle, suite = finir(p.texte, nouvelle.strip()), document[p.fin:]
        document = document[:p.debut] + nouvelle + (suite if nouvelle else suite.lstrip(" "))
    lignes = [re.sub(r"(?<=\S)[ \t]{2,}(?=\S)", " ", l) if l.count("|") < 2 else l for l in document.split("\n")]
    lignes = [l.rstrip() if l.endswith(". ") else l for l in lignes]
    lignes = [l for l in lignes if not re.fullmatch(r"\s*(?:[-*+]|\d+[.)])\s*", l)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lignes))
