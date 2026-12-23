"""
Réviser un budget : le modèle dit quelles lignes changent, le code calcule.

23/12/2026 : « retire la DRAC et la COMCOM, baisse la publicité, les droits d'auteur
et un peu les achats, le budget doit être équilibré ». Le modèle local n'y arrive pas,
même quand on lui montre ses erreurs : il finit par inventer des cotisations pour
tomber juste. Ici il ne rend que la liste des lignes touchées, chacune avec les mots
de l'utilisateur qui la demandent (vérifiés) ; les montants, les postes, les totaux et
les tableaux sont faits par le code, à partir du budget déposé par l'utilisateur.
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from app.services.controles import _ESPACES, _TOTAL, euros, montant

DEMANDE = re.compile(r"[ée]quilibr|retir|enlev|supprim|r[ée]dui|baiss|diminu|corrig|mettre [àa] jour|mise [àa] jour|"
                     r"r[ée]vis|augment|ajust|sans l", re.IGNORECASE)
_MONTANT_FINAL = re.compile(rf"^(.*?)\s*((?:\d{{1,3}}(?:{_ESPACES}\d{{3}})+|\d+)(?:,\d{{1,2}})?{_ESPACES}*€)\s*$")
_CODE = re.compile(r"^(\d{2,4})\s*[-–—]\s*(.+)$")
_REPERE = "[[TABLEAUX DU BUDGET]]"
_TITRE_BUDGET, _TITRE_CHANGEMENTS = "## Le budget", "## Ce qui change par rapport au budget de départ"


@dataclass
class Ligne:
    libelle: str
    cote: str                      # "charges" | "produits"
    code: Optional[str]
    depart: float
    poste: Optional[int] = None    # l'indice de son poste ; None : c'est un poste
    montant: float = 0.0


@dataclass
class Budget:
    fichier: str
    lignes: List[Ligne] = field(default_factory=list)
    changees: List[int] = field(default_factory=list)
    a_trouver: float = 0.0     # l'écart qui reste quand il veut un budget équilibré
    sans_piste: bool = False

    def feuilles(self) -> List[int]:
        """Les lignes qui se changent : les postes qui ont un détail se recalculent."""
        parents = {l.poste for l in self.lignes}
        return [i for i, l in enumerate(self.lignes) if i not in parents]

    def total(self, cote: str, depart: bool = False) -> float:
        return sum(l.depart if depart else l.montant for l in self.lignes if l.cote == cote and l.poste is None)

    def recalculer(self) -> None:
        for i, l in enumerate(self.lignes):
            enfants = [e for e in self.lignes if e.poste == i]
            if enfants:   # le poste bouge d'autant que son détail
                l.montant = l.depart + sum(e.montant - e.depart for e in enfants)


def lire_un_budget(nom: str, texte: str) -> Optional[Budget]:
    """Le budget écrit dans un document en deux colonnes (charges, produits). None si
    ses postes ne font pas ses totaux : on ne calcule que sur ce qu'on a bien lu."""
    budget, cote, poste, rubrique, totaux = Budget(nom), None, None, None, {}
    for brute in (texte or "").split("\n"):
        ligne = brute.strip()
        if re.match(r"^COLONNE DES (CHARGES|PRODUITS)", ligne):
            cote, poste, rubrique = ligne.split()[-1].lower(), None, None
            continue
        if cote is None:
            continue
        m = _MONTANT_FINAL.match(ligne)
        libelle, valeur = (m.group(1).strip(), montant(m.group(2))) if m else (ligne, None)
        if _TOTAL.match(libelle):
            if valeur is not None:
                totaux[cote] = valeur
            cote = None
            continue
        code = _CODE.match(libelle)
        if valeur is None:
            if not code and ligne.endswith(":"):
                rubrique = re.sub(r"\((?:s|x|aux)\)|\s*:$", "", ligne).strip()
            elif code:
                rubrique = None
                if len(code.group(1)) == 2:
                    poste = None   # un poste vide : ce qui suit ne va pas dans le précédent
            continue
        if not libelle:
            return None
        if code and len(code.group(1)) == 2:
            budget.lignes.append(Ligne(re.sub(r"\(\d\)$", "", code.group(2)).strip(), cote, code.group(1), valeur))
            poste, rubrique = len(budget.lignes) - 1, None
            continue
        if poste is None:
            return None
        if not code and re.match(r"^\(d[ée]tailler", libelle, re.IGNORECASE):
            libelle = rubrique or "Autre"
        budget.lignes.append(Ligne(code.group(2).strip() if code else libelle, cote, code.group(1) if code else None,
                                   valeur, poste))
    for i, l in enumerate(budget.lignes):
        l.montant = l.depart
        detail = [e.depart for e in budget.lignes if e.poste == i]
        if detail and sum(detail) > l.depart + 1:
            return None
    if set(totaux) != {"charges", "produits"} or any(abs(budget.total(c) - totaux[c]) > 2 for c in totaux):
        return None
    return budget


def trouver(documents: Optional[str], demande: str) -> Optional[Budget]:
    """Le budget prévisionnel déposé par l'utilisateur, si la demande est de le réviser."""
    if not re.search(r"budget|prévisionnel", demande[:200], re.IGNORECASE) or not DEMANDE.search(demande):
        return None
    for m in re.finditer(r"^=== (.+?) ===\n(.*?)(?=^=== |\Z)", documents or "", re.MULTILINE | re.DOTALL):
        nom, texte = m.groups()
        if "écrit par l'outil" in nom or not re.search(r"budget|pr[ée]visionnel", nom + texte[:300], re.IGNORECASE):
            continue
        budget = lire_un_budget(re.sub(r" \([^()]*\)$", "", nom.split("/")[-1]), texte)
        if budget:
            return budget
    return None


class Changement(BaseModel):
    ligne: int = Field(description="Le numéro de la ligne, dans la liste")
    ses_mots: str = Field(description="Les mots exacts de sa demande qui NOMMENT cette ligne (« enlevant de la publicité »), "
                                      "recopiés tels quels ; pas le verbe seul")
    action: Literal["retirer", "montant", "baisser", "augmenter"]
    montant: int = Field(description="Pour « montant » : le montant qu'il donne. Sinon 0")
    un_peu: bool = Field(description="true s'il dit « un peu », « dans une moindre mesure », « légèrement »")


class Revision(BaseModel):
    changements: List[Changement]
    equilibre: bool = Field(description="true s'il veut que charges = produits")


SCHEMA = Revision.model_json_schema()


def prompt_revision(budget: Budget, demande: str) -> str:
    lignes = "\n".join(f"{n}. [{budget.lignes[i].cote}] {budget.lignes[i].libelle} : {euros(budget.lignes[i].depart)}"
                       for n, i in enumerate(budget.feuilles(), 1))
    return (f"Les lignes de son budget :\n{lignes}\n\nSa demande :\n{demande.strip()}\n\n"
            "Donne les lignes que SA DEMANDE change, et seulement celles-là. Il écrit vite et en abrégé : COMCOM = "
            "communauté de communes, DRAC = ministère de la culture. « retirer » : il ne veut plus de cette ligne. "
            "« baisser » / « augmenter » : il ne donne pas de montant, l'outil le calculera pour équilibrer. "
            "« montant » : seulement s'il écrit lui-même le montant voulu dans CE budget (un montant d'une autre "
            "année ou des comptes clos n'en est pas un). « un_peu » vaut pour toutes les lignes de la même énumération "
            "(« dans une moindre mesure un peu de A et de B » : A et B).")


_VERBES = re.compile(r"^(?:enlev|retir|supprim|r[ée]dui|baiss|diminu|ajust|corrig|augment|[ée]quilibr|budget|charge|ligne|poste|"
                     r"subvention|montant|cons[ée]quence|moindre|mesure|dans|leur|mettre|jour)", re.IGNORECASE)


def _mots(texte: str) -> set:
    """Les mots qui comptent, au singulier : le modèle abrège ce qu'il cite."""
    return {m.rstrip("sx") for m in re.findall(r"\w{4,}", texte.lower())}


def _la_ligne(budget: Budget, feuilles: List[int], c: Changement) -> Optional[int]:
    """La ligne que désignent ses mots : le modèle se trompe parfois de numéro
    (« autres fournitures » → la ligne Assurance). Sans mot commun, son choix reste."""
    choisie = feuilles[c.ligne - 1] if 1 <= c.ligne <= len(feuilles) else None
    communs = {i: len(_mots(c.ses_mots) & _mots(budget.lignes[i].libelle)) for i in feuilles}
    mieux = max(communs.values(), default=0)
    if mieux and (choisie is None or communs[choisie] < mieux):
        candidates = [i for i in feuilles if communs[i] == mieux]
        return candidates[0] if len(candidates) == 1 else None
    return choisie


def appliquer(budget: Budget, revision: Revision, demande: str) -> bool:
    """Applique les changements demandés, équilibre, recalcule. False si la réponse du
    modèle n'est pas sûre : rien de reconnu, ou un équilibre demandé et pas atteint."""
    dit, feuilles, libres = _mots(demande), budget.feuilles(), {}
    for c in revision.changements:
        mots = _mots(c.ses_mots)
        numero = _la_ligne(budget, feuilles, c)
        if numero is None or numero in budget.changees or not mots <= dit or not any(not _VERBES.match(m) for m in mots):
            continue
        ligne, action = budget.lignes[numero], c.action
        # « enlever un peu de… », « réduire… » : baisser, même si le modèle dit retirer
        if action == "retirer" and (c.un_peu or re.search(r"r[ée]dui|baiss|diminu|un peu|\bde la\b", c.ses_mots, re.IGNORECASE)
                                    and ligne.cote == "charges"):
            action = "baisser"
        if action == "retirer":
            ligne.montant = 0.0
        elif action == "montant" and re.search(rf"\b{c.montant}\b", re.sub(r"(?<=\d)[ \u00a0\u202f.](?=\d{{3}})", "", demande)):
            ligne.montant = float(c.montant)
        elif action in ("baisser", "augmenter") and ligne.depart > 0:
            libres[numero] = (1.0 if c.un_peu else 3.0, action)
        else:
            continue
        budget.changees.append(numero)
    if not budget.changees:
        return False
    budget.recalculer()
    equilibre = revision.equilibre or bool(re.search(r"[ée]quilibr", demande, re.IGNORECASE))
    if equilibre:
        _equilibrer(budget, libres)
    budget.changees = [i for i in budget.changees if budget.lignes[i].montant != budget.lignes[i].depart]
    budget.recalculer()
    budget.a_trouver = budget.total("charges") - budget.total("produits") if equilibre else 0.0
    if abs(budget.a_trouver) >= 1:
        budget.sans_piste = not libres   # il n'a pas dit quelles charges baisser : on le lui demandera
        return False
    return bool(budget.changees)


def _equilibrer(budget: Budget, libres: Dict[int, tuple]) -> None:
    """Répartit l'écart sur les charges qu'il a désignées : en proportion de leur montant,
    trois fois moins pour celles à baisser « un peu ». Montants ronds, dernier ajustement
    sur la plus grosse ligne."""
    ecart = budget.total("charges") - budget.total("produits")   # > 0 : il faut baisser
    sens = "baisser" if ecart > 0 else "augmenter"
    lignes = [i for i, (_, action) in libres.items() if action == sens and budget.lignes[i].cote == "charges"]
    if abs(ecart) < 1 or not lignes:
        return
    if ecart > 0.9 * sum(budget.lignes[i].depart for i in lignes) and ecart > 0:
        return   # il faudrait vider ces lignes : c'est à lui de choisir, le contrôle le signalera
    reste, poids = abs(ecart), {i: libres[i][0] * budget.lignes[i].depart for i in lignes}
    parts = {i: 0.0 for i in lignes}
    for _ in range(len(lignes)):   # une ligne ne perd pas plus de 90 % : le surplus va aux autres
        ouvertes = [i for i in lignes if sens == "augmenter" or parts[i] < 0.9 * budget.lignes[i].depart - 1]
        if reste < 1 or not ouvertes:
            break
        somme, a_repartir = sum(poids[i] for i in ouvertes), reste
        for i in ouvertes:
            part = a_repartir * poids[i] / somme
            if sens == "baisser":
                part = min(part, 0.9 * budget.lignes[i].depart - parts[i])
            parts[i] += part
            reste -= part
    grosse = max(lignes, key=lambda i: budget.lignes[i].depart)
    parts = {i: round(p / 100) * 100.0 for i, p in parts.items()}
    parts[grosse] += abs(ecart) - sum(parts.values())
    for i, p in parts.items():
        budget.lignes[i].montant = budget.lignes[i].depart + (p if sens == "augmenter" else -p)


# ---------------------------------------------------------------- les tableaux --

def tableaux(budget: Budget) -> str:
    """Le budget révisé et ce qui change, en Markdown."""
    parties = [_TITRE_BUDGET]
    for cote in ("charges", "produits"):
        parties.append(f"\n### {cote.capitalize()}\n\n| Poste | Montant |\n|---|---:|")
        for l in budget.lignes:
            if l.cote != cote or (l.montant == 0 and l.poste is not None):
                continue
            nom = f"{l.code} – {l.libelle}" if l.code else l.libelle
            parties.append(f"| **{nom}** | **{euros(l.montant)}** |" if l.poste is None else f"| — {nom} | {euros(l.montant)} |")
        parties.append(f"| **Total des {cote}** | **{euros(budget.total(cote))}** |")
    solde = budget.total("produits") - budget.total("charges")
    parties.append("\n" + ("Le budget est équilibré : charges et produits sont égaux." if abs(solde) < 1
                           else f"{'Excédent' if solde > 0 else 'Déficit'} prévisionnel : {euros(abs(solde))}."))
    parties.append(f"\n{_TITRE_CHANGEMENTS}\n\n| Ligne | Au départ | Révisé | Différence |\n|---|---:|---:|---:|")
    for i in sorted(budget.changees):
        l = budget.lignes[i]
        parties.append(f"| {l.libelle} | {euros(l.depart)} | {euros(l.montant)} | {euros(l.montant - l.depart).replace('−', '− ')} |")
    return "\n".join(parties) + "\n"


def consigne(budget: Budget) -> str:
    """Ce que le modèle reçoit pour écrire autour des tableaux."""
    return ("\n\nLES TABLEAUX SONT DÉJÀ FAITS ET CALCULÉS par l'outil, à partir de « " + budget.fichier + " » et de sa "
            f"demande :\n\n{tableaux(budget)}\nN'écris AUCUN tableau et ne change aucun montant : écris une ligne "
            f"« {_REPERE} » là où ils doivent apparaître, l'outil les posera. Toi, écris le titre, une courte "
            "présentation des choix faits et des grandes orientations, d'après sa demande et ses documents. "
            "N'énumère pas les lignes inchangées, n'affirme aucune conséquence qu'il n'a pas dite (« la programmation "
            "n'est pas affectée »), ne parle ni des tableaux, ni des fichiers, ni de l'outil, ni de la mise en page : "
            "ses lecteurs votent ce budget. Tout montant cité "
            "doit être exactement l'un de ceux-ci."
            + (f" Le budget n'est PAS équilibré : il manque {euros(abs(budget.a_trouver))}. Ne propose pas de montants : "
               "dis-le, et mets dans « À compléter par toi » : quelles lignes de charges "
               f"{'baisser' if budget.a_trouver > 0 else 'augmenter'} de {euros(abs(budget.a_trouver))} au total ?"
               if abs(budget.a_trouver) >= 1 else ""))


def poser(texte: str, budget: Budget) -> str:
    """Met les tableaux calculés dans le document : au repère, à la place de ceux d'une
    version précédente, sinon après la présentation. Les tableaux du modèle sont retirés."""
    nouveau = tableaux(budget).strip()
    # Une version précédente : ses deux sections, sans le texte qui les suit
    for titre in (_TITRE_CHANGEMENTS, _TITRE_BUDGET):
        motif = re.compile(rf"^{re.escape(titre)}[ \t]*\n(?:[ \t]*\n|\|.*\n?|### (?:Charges|Produits)[ \t]*\n|"
                           r"Le budget est équilibré : charges.*\n?|(?:Excédent|Déficit) prévisionnel : .*\n?)*", re.MULTILINE)
        texte = motif.sub(lambda m: f"{_REPERE}\n\n", texte)
    # Les tableaux du modèle, et les intitulés qu'il recopie autour
    recopie = re.compile(r"\s*(?:\|.*|### (?:Charges|Produits)|Le budget est équilibré : charges et produits sont égaux\.)\s*")
    texte = "\n".join(l for l in texte.split("\n") if not recopie.fullmatch(l))
    repere = re.compile(rf"[`*« ]*{re.escape(_REPERE)}[`*» ]*")
    if repere.search(texte):
        texte = repere.sub(lambda m: f"\n\n{nouveau}\n\n", texte, count=1)
        texte = repere.sub("", texte)
    else:
        blocs = re.split(r"(?m)^(?=## )", texte, maxsplit=1)
        texte = blocs[0].rstrip() + f"\n\n{nouveau}\n\n" + (blocs[1] if len(blocs) > 1 else "")
    return re.sub(r"\n{3,}", "\n\n", _sans_titres_vides(texte)).strip() + "\n"


def _sans_titres_vides(texte: str) -> str:
    """Retire les titres que le modèle avait prévus pour ses propres tableaux."""
    garde: List[str] = []
    for bloc in reversed(re.split(r"(?m)^(?=#{2,6}\s|---\s*$)", texte)):
        titre, _, corps = bloc.partition("\n")
        niveau = len(titre) - len(titre.lstrip("#"))
        suivant = garde[-1] if garde else ""
        sous_partie = len(suivant) - len(suivant.lstrip("#")) > niveau
        if niveau >= 2 and not re.sub(r"[\s*_-]", "", corps) and not sous_partie:
            continue
        garde.append(bloc)
    return "".join(reversed(garde))
