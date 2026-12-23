"""
Ce que le code vérifie dans un livrable, parce que le modèle s'y trompe.

23/12/2026, documents d'une assemblée générale : des totaux qui n'étaient pas la
somme des lignes (droits d'auteur comptés deux fois, sous-lignes plus grandes que
leur poste), « vendredi 26 décembre » un samedi. Un budget faux est pire que pas
de budget : le code refait les additions et rend au modèle la liste des erreurs ;
ce qu'il n'arrive pas à corriger est signalé à l'utilisateur, jamais caché.
"""

import re
from datetime import date
from typing import List, Optional, Tuple

_JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
_MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
         "septembre", "octobre", "novembre", "décembre"]
_DATE = re.compile(r"\b(" + "|".join(_JOURS) + r")(\s+)(\d{1,2})(er)?(\s+)(" + "|".join(_MOIS) + r")(?:(\s+)(\d{4}))?\b",
                   re.IGNORECASE)
_ENTRE_GUILLEMETS = re.compile(r"«[^»\n]*»|\"[^\"\n]*\"")


def corriger_les_jours(texte: str, aujourd_hui: date) -> str:
    """« vendredi 26 décembre 2026 » → « samedi 26 décembre 2026 ». Le nom du jour
    se calcule. Sans année : seulement si la date est à moins de deux mois. Une
    citation entre guillemets n'est pas touchée."""
    cites = [m.span() for m in _ENTRE_GUILLEMETS.finditer(texte or "")]

    def corrige(m: re.Match) -> str:
        if any(a <= m.start() < b for a, b in cites):
            return m.group(0)
        mois = _MOIS.index(m.group(6).lower()) + 1
        candidats = []
        for annee in ([int(m.group(8))] if m.group(8) else [aujourd_hui.year + d for d in (-1, 0, 1)]):
            try:
                candidats.append(date(annee, mois, int(m.group(3))))
            except ValueError:
                pass
        if not m.group(8):
            candidats = [d for d in candidats if abs((d - aujourd_hui).days) <= 60]
        if not candidats:
            return m.group(0)
        juste = _JOURS[candidats[0].weekday()]
        dit = m.group(1)
        if dit.lower() == juste:
            return m.group(0)
        juste = juste.upper() if dit.isupper() else juste.capitalize() if dit[0].isupper() else juste
        return juste + m.group(0)[len(dit):]

    return _DATE.sub(corrige, texte or "")


def commencer_au_titre(texte: str) -> str:
    """Retire les notes de travail écrites avant le titre (« `Budget.pdf` — déjà déposé,
    ne pas réécrire ») ; un vrai début de document, plus long, est gardé."""
    m = re.search(r"^# \S", texte or "", re.MULTILINE)
    return texte[m.start():] if m and 0 < m.start() <= 900 else texte


# ------------------------------------------------------------------ montants --

_ESPACES = "[ \u00a0\u202f\u2009]"
_MONTANT = re.compile(rf"^([−–+-]?){_ESPACES}*(\d{{1,3}}(?:{_ESPACES}\d{{3}})+|\d+)(?:[.,](\d{{1,2}}))?{_ESPACES}*(?:€|euros?)"
                      rf"(?:{_ESPACES}*(?:HT|TTC))?$", re.IGNORECASE)
_SANS_CALCUL = re.compile(r"\b(tva|ttc|net à payer)\b", re.IGNORECASE)
_TOTAL = re.compile(r"^\s*(sous[- ]total|total)", re.IGNORECASE)
_SOLDE = re.compile(r"^\s*(excédent|déficit|résultat|bénéfice|perte|insuffisance|équilibre|écart)", re.IGNORECASE)
_SOUS_LIGNE = re.compile(r"^\s*(?:[—–↳└•]|-\s|dont\b|&nbsp;)", re.IGNORECASE)
_COMPTE = re.compile(r"^\s*(\d{2,4})\b(?!\s*(?:€|%|/))")


def montant(cellule: str) -> Optional[float]:
    """La valeur d'une cellule qui n'est QU'un montant en euros ; None sinon
    (vide, barrée, texte, pourcentage)."""
    propre = re.sub(r"[*_`]", "", cellule or "").strip()
    if "~~" in propre:
        return None
    m = _MONTANT.match(propre)
    if not m:
        return None
    valeur = float(re.sub(_ESPACES, "", m.group(2)) + "." + (m.group(3) or "0"))
    return -valeur if m.group(1) in ("−", "–", "-") else valeur


def euros(v: float) -> str:
    entier = f"{abs(v):,.2f}".replace(",", " ").replace(".", ",")
    entier = entier[:-3] if entier.endswith(",00") else entier
    return ("−" if v < 0 else "") + entier + " €"


def _tables(texte: str) -> List[Tuple[str, List[List[str]]]]:
    """Les tableaux Markdown : (titre au-dessus, lignes de cellules, en-tête compris)."""
    tables, titre, courant, code = [], "", None, False
    for ligne in (texte or "").split("\n"):
        nue = ligne.strip()
        if nue.startswith("```"):
            code = not code
        if not code and nue.startswith("|") and nue.count("|") >= 2:
            cellules = [c.strip() for c in nue.strip("|").split("|")]
            if courant is None:
                courant = []
                tables.append((titre, courant))
            if not all(re.fullmatch(r":?-{2,}:?|", c) for c in cellules):
                courant.append(cellules)
            continue
        courant = None
        if not code and re.match(r"^#{1,6}\s", nue):
            titre = nue.lstrip("# ").strip()
    return tables


def _sommes_possibles(lignes: List[Tuple[str, float]]) -> Tuple[float, List[float]]:
    """(la somme attendue, toutes celles qu'on accepte). Une sous-ligne (« — … »,
    « dont … », le compte 601 sous le poste 60) est déjà comprise dans son poste."""
    codes = {m.group(1) for nom, _ in lignes if (m := _COMPTE.match(nom))}
    tetes = []
    for nom, v in lignes:
        m = _COMPTE.match(nom)
        if _SOUS_LIGNE.match(nom) or (m and len(m.group(1)) > 2 and m.group(1)[:2] in codes):
            continue
        tetes.append(v)
    toutes = sum(v for _, v in lignes)
    principale = sum(tetes) if tetes else toutes
    # « 60 – Achats » suivi de son détail sans numéro : seuls les postes s'additionnent
    postes = [v for nom, v in lignes if (m := _COMPTE.match(nom)) and len(m.group(1)) == 2]
    comptes_seuls = any((m := _COMPTE.match(nom)) and len(m.group(1)) == 3 and m.group(1)[:2] not in codes
                        for nom, _ in lignes)
    if len(postes) >= 2 and len(postes) < len(tetes) and not comptes_seuls:
        return sum(postes), [sum(postes), principale, toutes]
    return principale, [principale, toutes]


def _postes_incoherents(lignes: List[Tuple[str, float]]) -> str:
    """Où chercher l'écart d'un total : les postes dont le détail écrit dessous donne un
    autre montant (« 64 : 26 000 € » suivi de « 6516 : 16 000 € »)."""
    pistes, poste, detail = [], None, []
    for nom, v in lignes + [("00", 0.0)]:
        m = _COMPTE.match(nom)
        if m and len(m.group(1)) == 2:
            if poste and detail and any(detail) and not _proches(sum(detail), poste[1]):
                pistes.append(f"« {poste[0]} » indique {euros(poste[1])} mais son détail fait {euros(sum(detail))}")
            poste, detail = (nom, v), []
        else:
            detail.append(v)
    return " Regarde d'abord : " + " ; ".join(pistes) + "." if pistes else ""


def _proches(a: float, b: float) -> bool:
    return abs(a - b) <= 1.01   # les arrondis d'un tableur à l'euro


def verifier_les_calculs(texte: str, equilibre: bool = False) -> List[str]:
    """Les erreurs de calcul des tableaux, en phrases que le modèle peut appliquer.
    `equilibre` : l'utilisateur veut des charges égales aux produits."""
    erreurs: List[str] = []
    for titre, lignes in _tables(texte):
        if len(lignes) < 3:
            continue
        ou = f"Tableau « {titre} »" if titre else "Tableau"
        entete = lignes[0]
        # Charges et produits côte à côte : le libellé est juste à gauche du montant
        noms_col = [re.sub(r"[*_]", "", c).strip().lower() for c in entete]
        cote_a_cote = any(noms_col.count(n) > 1 for n in noms_col if n)
        for col in range(1, max(len(l) for l in lignes)):
            nom_col = re.sub(r"[*_]", "", entete[col]).strip() if col < len(entete) else ""
            quel = f"{ou}, colonne « {nom_col} »" if nom_col else ou
            bloc: List[Tuple[str, float]] = []   # depuis le dernier total
            sous_totaux: List[float] = []
            totaux = {}
            tout: List[Tuple[str, float]] = []
            poste: Optional[Tuple[str, float]] = None
            details = 0.0

            def fermer_le_poste():
                if poste and details > poste[1] + 1.01 and poste[1] > 0:
                    erreurs.append(f"{quel} : les sous-lignes de « {poste[0]} » font {euros(details)}, "
                                   f"plus que ce poste ({euros(poste[1])}).")

            for cellules in lignes[1:]:
                a_gauche = cellules[col - 1:col] if cote_a_cote else cellules[:col]
                nom = re.sub(r"[*_`]", "", next((c for c in a_gauche if c and montant(c) is None), "")).strip()
                v = montant(cellules[col]) if col < len(cellules) else None
                if v is None:
                    if not any(cellules[1:]):   # une ligne de titre (« CHARGES ») : on repart
                        fermer_le_poste()
                        bloc, poste, details = [], None, 0.0
                    continue
                if _SANS_CALCUL.search(nom):
                    continue
                if _SOLDE.match(nom):
                    if "charges" in totaux and "produits" in totaux:
                        ecart = totaux["produits"] - totaux["charges"]
                        if not _proches(abs(ecart), abs(v)):
                            erreurs.append(f"{quel} : « {nom} » indique {euros(v)}, mais produits − charges = {euros(ecart)}.")
                    continue
                if _TOTAL.match(nom):
                    fermer_le_poste()
                    poste, details = None, 0.0
                    # Un tableau de résultat : « Total des produits » puis « Total des charges », sans lignes
                    if bloc or (sous_totaux and not re.search(r"charges|produits|dépenses|recettes", nom, re.I)):
                        attendue, possibles = _sommes_possibles(bloc) if bloc else (sum(sous_totaux), [])
                        possibles = possibles + [sum(sous_totaux) + p for p in (possibles or [0.0])]
                        if tout:
                            possibles += _sommes_possibles(tout)[1]
                        if not any(_proches(v, p) for p in possibles):
                            erreurs.append(f"{quel} : « {nom} » indique {euros(v)}, mais la somme des lignes fait "
                                           f"{euros(attendue)} (écart de {euros(attendue - v)}).{_postes_incoherents(bloc)}")
                    sous_totaux.append(v)
                    bas = nom.lower()
                    for cle in ("charges", "produits", "dépenses", "recettes"):
                        if cle in bas:
                            totaux[{"dépenses": "charges", "recettes": "produits"}.get(cle, cle)] = v
                    bloc = []
                    continue
                if _SOUS_LIGNE.match(nom):
                    details += v
                else:
                    fermer_le_poste()
                    poste, details = (nom, v), 0.0
                bloc.append((nom, v))
                tout.append((nom, v))
            fermer_le_poste()
            derniere = col == max(len(l) for l in lignes) - 1 or not re.search(r"précédent|avant|ajustement|écart", nom_col, re.I)
            if (equilibre and derniere and "charges" in totaux and "produits" in totaux
                    and re.search(r"prévisionnel|budget", f"{titre} {nom_col}", re.I)
                    and not re.search(r"précédent|avant|ajustement|écart|initial", nom_col, re.I)
                    and not _proches(totaux["charges"], totaux["produits"])):
                erreurs.append(f"{quel} : le budget doit être équilibré, or les charges font {euros(totaux['charges'])} "
                               f"et les produits {euros(totaux['produits'])} : les charges doivent "
                               f"{'baisser' if totaux['charges'] > totaux['produits'] else 'monter'} de "
                               f"{euros(abs(totaux['charges'] - totaux['produits']))}.")
    return list(dict.fromkeys(erreurs))[:12]


_LIGNE_DE_COMPTE = re.compile(rf"^\s*(\d{{2,4}})\s*[-–—]\s*(\D.*?)\s((?:\d{{1,3}}(?:{_ESPACES}\d{{3}})+|\d+)(?:,\d{{1,2}})?{_ESPACES}*€)\s*$",
                              re.MULTILINE)


def _comptes(lignes: List[Tuple[str, float]]) -> dict:
    """{compte: (libellé, montant)} des comptes sans détail dessous : un poste change
    forcément quand son détail change, c'est le détail qu'on compare."""
    comptes, codes = {}, []
    for i, (nom, v) in enumerate(lignes):
        m = _COMPTE.match(nom)
        if not m:
            continue
        suivant = _COMPTE.match(lignes[i + 1][0]) if i + 1 < len(lignes) else None
        detaille = len(m.group(1)) == 2 and i + 1 < len(lignes) and (not suivant or len(suivant.group(1)) > 2)
        if not detaille and m.group(1) not in codes:
            comptes[m.group(1)] = (nom, v)
        codes.append(m.group(1))
    return comptes


def montants_changes_sans_le_dire(texte: str, documents: Optional[str]) -> List[str]:
    """Un document repris de ses comptes, où un montant a bougé en silence (23/12 : les
    dons baissés de 1 000 € pour tomber juste). Le document d'origine est celui
    dont la plupart des comptes ont le même montant ; un changement annoncé cite l'ancien."""
    lignes = []
    for _, table in _tables(texte):
        for cellules in table[1:]:
            valeurs = [montant(c) for c in cellules]
            v = next((x for x in reversed(valeurs) if x is not None), None)
            if v is not None:
                nom = " ".join(re.sub(r"[*_`]", "", c) for c, x in zip(cellules, valeurs) if x is None and c)
                lignes.append((re.sub(r"^\s*dont\s+", "", nom, flags=re.IGNORECASE), v))
    ici = _comptes(lignes)
    meilleur, communs = None, 0
    for m in re.finditer(r"^=== (.+?) ===\n(.*?)(?=^=== |\Z)", documents or "", re.MULTILINE | re.DOTALL):
        if "écrit par l'outil" in m.group(1):
            continue
        source = _comptes([(f"{c} - {nom}", montant(v)) for c, nom, v in _LIGNE_DE_COMPTE.findall(m.group(2))])
        pareils = sum(1 for c, (_, v) in ici.items() if v and c in source and _proches(source[c][1], v))
        if pareils > communs and pareils >= 4 and 2 * pareils >= len(set(source) & set(ici)):
            meilleur, communs = (m.group(1).split("/")[-1], source), pareils
    if not meilleur:
        return []
    cites = {float(re.sub(_ESPACES, "", x)) for x in re.findall(rf"\d{{1,3}}(?:{_ESPACES}\d{{3}})+|\d+", texte)}
    nom_du_fichier, source = meilleur
    return [f"« {nom} » vaut {euros(v)}, alors que « {nom_du_fichier} » donne {euros(source[c][1])}, et le document ne "
            f"signale pas ce changement : remets {euros(source[c][1])}, sauf si ce changement est demandé."
            for c, (nom, v) in ici.items()
            if c in source and not _proches(source[c][1], v) and source[c][1] not in cites][:6]


_QUESTIONS = re.compile(r"^#{1,4}\s*(?:\d+[.)]\s*)?[^\n]*à compléter par toi[^\n]*\n(.*?)(?=^#{1,4}\s|\Z)",
                        re.IGNORECASE | re.MULTILINE | re.DOTALL)


def points_a_completer(texte: Optional[str], maximum: int = 5) -> List[str]:
    """Ce que le document demande encore à l'utilisateur : la liste « À compléter par
    toi », sinon les [À COMPLÉTER : …] du texte."""
    points: List[str] = []
    m = _QUESTIONS.search(texte or "")
    if m:
        points = [re.sub(r"[*`]|^\[[ x]?\]\s*", "", p).strip() for p in
                  re.findall(r"^\s*(?:[-*]|\d+[.)])\s+(.+)$", m.group(1), re.MULTILINE)]
    if not points:
        points = [p.strip() for p in re.findall(r"\[À COMPLÉTER\s*:?\s*([^\]]+)\]", texte or "", re.IGNORECASE)]
    propres = []
    for p in points:
        p = re.sub(r"^\[?À COMPLÉTER\s*:?\s*", "", p, flags=re.IGNORECASE).strip(" []")
        if p and p not in propres:
            propres.append(p[:220])
    return propres[:maximum]
