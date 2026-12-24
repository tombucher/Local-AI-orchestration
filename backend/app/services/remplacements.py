"""
Les remplacements dictés : « remplace « A » par « B » » se fait par le code (24/12).

Pour un « s » oublié dans un titre, le modèle avait corrigé la faute, mais aussi supprimé
un autre titre et raccourci une phrase, malgré « ne change aucun autre passage ». Quand
sa réponse ne contient que des remplacements mot pour mot, tous retrouvés une seule fois
dans le document, il n'y a rien à rédiger : ni modèle, ni risque. Au moindre doute, None :
la correction habituelle prend le relais.
"""

import re
from typing import List, Optional, Tuple

from app.services.boite_projets import _sans_accents

_CITATION = r"(?:«\s*([^«»\n]+?)\s*»|“\s*([^“”\n]+?)\s*”|\"([^\"\n]+)\")"
_PAIRE = re.compile(_CITATION + r"([^«»“”\"\n.!?]{0,60}?)" + _CITATION)
_VERS = re.compile(r"(?:\b(?:par|en|devient|s['’ ]?ecri\w+|doit etre|il faut(?: ecrire| lire)?)|→|->|=>)\s*:?\s*$")
_AU_LIEU_DE = re.compile(r"\b(?:au lieu de|a la place de|et non(?: pas)?|et pas)\s*:?\s*$")
# « Ne change rien d'autre », « le paragraphe qui suit reste identique »
_PRECAUTION = re.compile(r"\b(?:ne (?:change|touche|modifie|corrige)\w*|n['’ ]?ajoute\w*|sans (?:rien )?(?:changer|toucher|modifier)"
                         r"|rest\w+ (?:identique|inchange|tel)\w*|rien d['’ ]autre)\b")
_AUTRE_TRAVAIL = re.compile(r"\b(?:ajout|supprim|retir|enlev|redui|raccourc|developp|precis|complet|reecri|refai|detaill)\w*")
_ANODINS = set("corrige corriger corrigez remplace remplacer remplacez change changer seulement juste uniquement faute fautes frappe "
               "orthographe coquille titre titres passage passages texte exactement donne avec cette dans mots phrase merci "
               "plait rapport document paragraphe ligne partout aussi faut ecrire ecris mets mettre doit bonjour peux erreur".split())


def _paires(note: str) -> Tuple[List[Tuple[str, str]], str]:
    """(les (ancien, nouveau), ce qui reste de la note une fois les paires ôtées)."""
    paires: List[Tuple[str, str]] = []

    def prendre(m: re.Match) -> str:
        premier, second = next(g for g in m.groups()[:3] if g), next(g for g in m.groups()[4:] if g)
        lien = _sans_accents(m.group(4))
        if _VERS.search(lien):
            paires.append((premier, second))
        elif _AU_LIEU_DE.search(lien):
            paires.append((second, premier))
        else:
            return m.group(0)
        return " "
    return paires, _PAIRE.sub(prendre, note)


def _rien_d_autre(reste: str) -> bool:
    if re.search(r"[«»“”\"]", reste):
        return False
    for phrase in re.split(r"[\n.!?;]+", _sans_accents(reste)):
        if _PRECAUTION.search(phrase):
            continue
        if _AUTRE_TRAVAIL.search(phrase):
            return False
        phrase = re.sub(r"^\s*\d{1,2}\)?\s*(?=$|[a-z])", "", phrase)   # « 1. »
        phrase = re.sub(r"^[^:]{0,80}:", "", phrase)   # l'endroit : « Points de vigilance : »
        if any(m.isdigit() or (len(m) >= 4 and m not in _ANODINS) for m in re.findall(r"[a-z0-9]+", phrase)):
            return False
    return True


def _motif(ancien: str) -> re.Pattern:
    """Le texte exact, aux espaces insécables et aux apostrophes près."""
    mots = [re.sub(r"['’]", "['’]", re.escape(m)) for m in ancien.split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(mots) + r"(?!\w)")


def appliquer(note: Optional[str], document: Optional[str]) -> Optional[str]:
    """Le document corrigé, ou None si ce n'est pas qu'une affaire de remplacements."""
    if not (note or "").strip() or not (document or "").strip():
        return None
    paires, reste = _paires(note)
    if not paires or not _rien_d_autre(reste):
        return None
    partout = bool(re.search(r"\bpartout\b", reste, re.IGNORECASE))
    for ancien, nouveau in paires:
        motif = _motif(ancien)
        fois = len(motif.findall(document))
        if ancien == nouveau or fois == 0 or (fois > 1 and not partout):
            return None
        document = motif.sub(lambda _: nouveau, document)
    return document
