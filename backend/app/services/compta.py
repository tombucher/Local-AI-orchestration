"""
La fiche de la compta (24/12) : l'outil de comptabilité de Tom, à part, dépose
« Compta 2026.md » dans le dossier d'un de ses projets. La compta calcule, ici on cite.

Le code lit la fiche et répond seul à « où en est la compta ? » ou « combien a coûté tel
projet ? » : un chiffre recopié par le modèle peut être faux. Une fiche mal formée, ou
dont le résultat ne tombe pas juste, est ignorée : mieux vaut se taire que citer faux.
"""

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Project
from app.services import boite_projets as boite
from app.services.controles import _tables, euros, montant
from app.services.project_folders import FICHE_COMPTA

logger = logging.getLogger(__name__)

_MAJ = re.compile(r"^Mise à jour : (.+?)(?: à \d{1,2}:\d{2})?\s*$", re.MULTILINE)
_PROVISOIRE = re.compile(r"^Statut : PROVISOIRE : (\d+) écritures? à vérifier, (\d+) pièces? non lues?(?:, (.+?))?\s*$", re.MULTILINE)
_SANS_ALERTE = re.compile(r"^Statut : Toutes les pièces du dossier sont lues", re.MULTILINE)

_COMPTA = re.compile(r"\bcompta(?:bilite)?\b")
_COMBIEN = re.compile(r"\bcombien\b.*\b(?:depens\w*|cout\w*|charges?|recettes?|factures?|pieces?|gagne\w*|rapporte\w*)\b"
                      r"|\b(?:depens\w*|cout\w*|gagne\w*|rapporte\w*)\b.*\bcombien\b")
_TOTAL_VOULU = re.compile(r"\b(?:depens\w*|charges?|recettes?|factures?|pieces?)\b")
_QUESTION = re.compile(r"\b(?:combien|ou (?:en )?(?:est|sont)|quel(?:le)?s?|reste\w*|etat|total|resultat)\b")
_AU_MODELE = re.compile(r"\b(?:comment|pourquoi|resume\w*|le point|prepare\w*|ecris|redige\w*|refais|corrige\w*|propose\w*|j ai cours)\b")
_MOTS_DE_COMPTA = re.compile(
    r"^(?:compta\w*|comptes?|combien|depens\w*|cout\w*|charges?|recettes?|produits?|totale?s?|resultats?|pieces?|factures?"
    r"|verif\w*|reste\w*|annee|deja|gagne\w*|rapporte\w*|argent|euros?|deficit|excedent|projets?|association|quel\w*"
    r"|etat|ouvre|montre|trouve|lien|20\d\d|cette|actuellement|moment|maintenant)$")
MAX_QUESTION = 160
SANS_PROJET = "Sans projet"


@dataclass
class Fiche:
    annee: str
    maj: str                 # « 24 décembre 2026 » : la dernière fois que les chiffres ont changé
    a_verifier: int          # écritures à vérifier + pièces non lues, comme la pastille de l'app Compta
    charges: float
    produits: float
    projets: List[Tuple[str, float, float]] = field(default_factory=list)   # (nom, charges, produits)
    montants: Set[float] = field(default_factory=set)
    precision: str = ""      # ce que la compta ajoute à son statut (« relevé bancaire non importé »)

    @property
    def reserves(self) -> List[str]:
        """Pourquoi ces chiffres ne sont pas définitifs. Des pièces toutes vérifiées ne
        suffisent pas : ses recettes viennent des relevés bancaires (24/12 : 0 pièce à
        vérifier, presque aucun produit, et un « déficit » qui n'en est pas un)."""
        sortie = [f"{_pieces(self.a_verifier)} à vérifier"] if self.a_verifier else []
        if self.precision:
            sortie.append(self.precision)
        elif self.charges > 0 and self.produits < self.charges / 20:
            sortie.append("presque aucune recette enregistrée")
        return sortie

    @property
    def provisoire(self) -> bool:
        return bool(self.reserves)


def lire(texte: str, annee: str) -> Optional[Fiche]:
    maj, provisoire = _MAJ.search(texte or ""), _PROVISOIRE.search(texte or "")
    if not maj or not (provisoire or _SANS_ALERTE.search(texte)):
        return None
    totaux: Dict[str, float] = {}
    projets, montants = [], set()
    for titre, table in _tables(texte):
        for cellules in table:
            valeurs = [montant(c) for c in cellules]
            montants |= {round(abs(v), 2) for v in valeurs if v}
            if "Par projet" in titre:
                if len(cellules) == 4 and None not in valeurs[1:]:
                    projets.append((cellules[0].strip(), valeurs[1], valeurs[2]))
            elif len(cellules) == 2 and valeurs[1] is not None:
                totaux[cellules[0].strip()] = valeurs[1]
    charges, produits = totaux.get("Total des charges"), totaux.get("Total des produits")
    if charges is None or produits is None:
        return None
    resultat = totaux.get("Excédent", -totaux.get("Déficit", 0.0))
    if abs(produits - charges - resultat) > 0.011 or (projets and (
            abs(sum(p[1] for p in projets) - charges) > 0.011 or abs(sum(p[2] for p in projets) - produits) > 0.011)):
        return None
    return Fiche(annee, maj.group(1), sum(map(int, provisoire.groups()[:2])) if provisoire else 0,
                 charges, produits, projets, montants, (provisoire.group(3) or "") if provisoire else "")


def fiches_du_projet(projet: Project) -> List[Fiche]:
    """La plus récente d'abord."""
    dossier = boite.dossier_du_projet(projet)
    trouvees = []
    for chemin in sorted(dossier.glob("Compta *.md"), reverse=True) if dossier else []:
        nom = FICHE_COMPTA.match(chemin.name)
        if not nom:
            continue
        fiche = lire(boite.lire_fichier(chemin) or "", nom.group(1))
        if fiche:
            trouvees.append(fiche)
        else:
            logger.warning(f"🧾 Fiche de compta non reconnue, ignorée : {chemin.name}")
    return trouvees


async def trouver(db: AsyncSession, user_id: int) -> Tuple[Optional[Project], List[Fiche]]:
    """Le projet où la compta dépose sa fiche, et ses fiches."""
    for projet in await boite.projets_de(db, user_id):
        fiches = await asyncio.to_thread(fiches_du_projet, projet)
        if fiches:
            return projet, fiches
    return None, []


def _pieces(n: int) -> str:
    return f"{n} pièce{'s' if n > 1 else ''}"


async def a_voir(db: AsyncSession, user_id: int) -> List[Dict]:
    """« À voir » : ce qui reste à vérifier dans la compta."""
    projet, fiches = await trouver(db, user_id)
    return [{"type": "projet", "id": projet.id, "titre": f"Compta {f.annee} : {', '.join(f.reserves)}",
             "projet": projet.name, "etat": f"dans l'app Compta, au {f.maj}", "actif": False}
            for f in fiches if f.provisoire][:2]


# ------------------------------------------------------------ répondre --

def _plat(texte: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", boite._sans_accents(texte or "")))


def en_parle(texte: str) -> bool:
    return bool(_COMPTA.search(_plat(texte)))


def projets_cites(texte: str, fiche: Fiche) -> List[Tuple[str, float, float]]:
    """Les projets de la compta dont il parle : le nom entier (« festival 6 » = FESTIVAL6),
    sinon ceux qui portent un de ses mots (« les concerts »)."""
    plat = _plat(texte)
    candidats = [p for p in fiche.projets if p[0] != SANS_PROJET and _plat(p[0])]
    entiers = [p for p in candidats if re.search(
        r"\b" + r"\s?".join(re.findall(r"[a-z]+|\d+", _plat(p[0]))) + r"\b", plat)]
    if entiers:
        return entiers
    dits = [m.rstrip("s") for m in plat.split() if len(m) >= 5 and not _MOTS_DE_COMPTA.match(m) and m not in boite.VIDES]
    return [p for p in candidats if any(mot.startswith(d) for d in dits for mot in _plat(p[0]).split())]


def _solde(charges: float, produits: float) -> str:
    ecart = round(produits - charges, 2)
    if ecart == 0:
        return "à l'équilibre"
    return f"soit un {'excédent' if ecart > 0 else 'déficit'} de {euros(abs(ecart))}"


def dire(texte: str, fiches: Sequence[Fiche]) -> Optional[str]:
    """La réponse chiffrée, ou None : pas une question sur la compta, ou il demande autre
    chose que ce que dit la fiche (le modèle répond alors, fiche en main)."""
    plat = _plat(texte)
    compta = bool(_COMPTA.search(plat))
    if not fiches or len(texte) > MAX_QUESTION or _AU_MODELE.search(plat):
        return None
    if not (_COMBIEN.search(plat) or (compta and ("?" in texte or _QUESTION.search(plat)))):
        return None
    annee = re.search(r"\b20\d\d\b", plat)
    fiche = next((f for f in fiches if f.annee == annee.group()), None) if annee else fiches[0]
    if fiche is None:
        if not compta:
            return None
        return (f"Je n'ai pas de fiche de compta pour {annee.group()}, seulement pour "
                f"{', '.join(f.annee for f in fiches)}.")
    cites = projets_cites(texte, fiche)
    if cites:
        lignes = [f"- **{nom}** : {euros(c)} de charges, {euros(p)} de produits" for nom, c, p in cites[:8]]
        message = f"Dans la compta {fiche.annee} (au {fiche.maj}) :\n\n" + "\n".join(lignes)
    else:
        reste = [m for m in boite._mots(texte) if not _MOTS_DE_COMPTA.match(m)]
        if reste or not (compta or _TOTAL_VOULU.search(plat)):
            return None
        message = (f"**Compta {fiche.annee}** (au {fiche.maj}) : {euros(fiche.charges)} de charges, "
                   f"{euros(fiche.produits)} de produits, {_solde(fiche.charges, fiche.produits)}.")
    if fiche.provisoire:
        message += f"\n\nChiffres provisoires dans l'app Compta : {', '.join(fiche.reserves)}."
    return message


async def repondre(db: AsyncSession, user_id: int, texte: str) -> Optional[Tuple[str, Project]]:
    plat = _plat(texte)
    if not (_COMPTA.search(plat) or _COMBIEN.search(plat)):
        return None
    projet, fiches = await trouver(db, user_id)
    message = dire(texte, fiches)
    return (message, projet) if message else None


# ------------------------------------------------------- dans un document --

def d_une_autre_annee(chemin: str, objet: str) -> bool:
    """« Rapport financier 2025 » ne doit pas recevoir les chiffres de 2026."""
    nom = FICHE_COMPTA.match(chemin.rsplit("/", 1)[-1])
    annees = set(re.findall(r"\b20\d\d\b", objet or ""))
    return bool(nom and annees and nom.group(1) not in annees)


def chiffres_provisoires(document: str, fiches: Sequence[Fiche], objet: str) -> List[str]:
    """Un document qui cite une compta pas encore vérifiée : à dire avant de le remettre."""
    cites = {round(abs(v), 2) for v in (montant(m) for m in re.findall(
        r"\d[\d \u00a0\u202f]*(?:,\d{1,2})?[ \u00a0\u202f]*€", document or "")) if v}
    return [f"Des montants viennent de la compta {f.annee}, encore provisoire au {f.maj} : "
            f"{', '.join(f.reserves)}"
            for f in fiches if f.provisoire and len(cites & f.montants) >= 2
            and not d_une_autre_annee(f"Compta {f.annee}.md", objet)]
