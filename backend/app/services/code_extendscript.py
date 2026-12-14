"""
Pièges de syntaxe d'ExtendScript (le JavaScript d'InDesign, Illustrator, Photoshop).

ExtendScript suit une vieille norme (ES3) : une barre `/` laissée telle quelle
dans une classe de caractères d'une expression régulière, `/[/\\()]/`, y ferme
l'expression, et le script entier tombe en « Syntax error ». Les navigateurs
l'acceptent, les modèles l'écrivent sans y penser et la recopient d'une version
à l'autre même quand on leur signale l'erreur. On la corrige donc ici, sans
modèle : `[\\/…]` veut dire la même chose partout.
"""

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

# Après ces signes ou mots, une `/` ouvre une expression régulière (pas une division)
_AVANT_REGEX_SIGNES = set("(,=:[!&|?{};+-*%<>~^")
_AVANT_REGEX_MOTS = {"return", "typeof", "case", "do", "else", "in", "instanceof",
                     "new", "delete", "void", "throw"}
_MOT = re.compile(r"[A-Za-z_$][\w$]*")
_REACT = re.compile(r"^\s*import\s|from\s+['\"]react['\"]|\bReact\.", re.MULTILINE)


NOTE_EXTENDSCRIPT = """

CE FICHIER EST UN SCRIPT ADOBE (ExtendScript, norme ES3 de 1999) — ce qui marche dans un navigateur casse ici :
- pas de let, const, =>, `gabarits`, classes ; pas de Array.indexOf/forEach/map/filter, String.trim, JSON, Object.keys ;
- dans une expression régulière, écris \\/ pour une barre, même entre crochets : /[\\/\\\\]/ et jamais /[/]/ ;
- app.doBatch n'existe pas. Pour un seul Annuler dans InDesign : app.doScript(maFonction, ScriptLanguage.JAVASCRIPT, undefined, UndoModes.ENTIRE_SCRIPT, "Nom") en dernière ligne, à la place de l'appel maFonction();
- n'invente aucune méthode de l'API d'InDesign : si tu n'es pas sûr qu'elle existe, fais autrement.

DANS INDESIGN, POUR MODIFIER DU TEXTE EXISTANT :
- n'écris JAMAIS story.contents = …, paragraph.contents = … ni text.contents = … sur un texte déjà en place : InDesign remplace tout le bloc et perd la mise en forme locale (italiques, styles de caractère, notes de bas de page, blocs ancrés, liens) — sur un livre entier ;
- passe par la recherche GREP d'InDesign, qui garde la mise en forme : app.findGrepPreferences = app.changeGrepPreferences = NothingEnum.NOTHING; puis app.findGrepPreferences.findWhat = "…"; app.changeGrepPreferences.changeTo = "…"; var n = doc.changeGrep().length; et remets les préférences à NothingEnum.NOTHING à la fin. Le GREP d'InDesign accepte (?<=…), (?=…) et les caractères par leur code, la barre doublée dans la chaîne JavaScript : "\\\\x{202F}" (espace fine insécable), "\\\\x{00A0}" (insécable), "\\\\x{2019}" (apostrophe) ;
- exposant : app.changeGrepPreferences.position = Position.OT_SUPERSCRIPT (ou Position.SUPERSCRIPT), avec changeTo = "$0" ou sans changeTo, via doc.changeGrep(). characterAttributes n'existe pas ;
- n'avale pas une erreur en silence (catch vide) : compte-la et dis-la dans le compte rendu, sinon « 0 modification » cache un bug."""


# Un projet de scripts Adobe, d'après son nom, sa description ou ses fichiers
PROJET_ADOBE = re.compile(r"indesign|illustrator|photoshop|extendscript|after effects|\.jsx\b", re.IGNORECASE)


def est_extendscript(chemin: Optional[str], code: str) -> bool:
    """Un .jsx d'Adobe, pas un composant React."""
    if not chemin or not chemin.lower().endswith((".jsx", ".jsxinc")):
        return False
    return not _REACT.search(code or "")


def _fin_regex(code: str, debut: int) -> Tuple[Optional[int], List[int]]:
    """Fin d'une expression régulière ouverte à `debut`, et ses `/` non échappées en classe.

    (None, []) si ce n'en était pas une (pas refermée sur la même ligne).
    """
    i, en_classe, barres = debut + 1, False, []
    while i < len(code):
        c = code[i]
        if c == "\n":
            return None, []
        if c == "\\":
            i += 2
            continue
        if en_classe:
            if c == "]":
                en_classe = False
            elif c == "/":
                barres.append(i)
        elif c == "[":
            en_classe = True
        elif c == "/":
            return i, barres
        i += 1
    return None, []


def _parcourir(code: str) -> Tuple[List[int], str]:
    """(positions des `/` non échappées en classe d'expression régulière, squelette).

    Le squelette est le code sans chaînes, commentaires ni expressions régulières
    (remplacés par des espaces) : de quoi compter accolades et parenthèses."""
    positions: List[int] = []
    squelette = list(code)
    precedent = ""  # dernier signe ou mot significatif

    def effacer(a: int, b: int) -> None:
        for k in range(a, min(b, len(code))):
            if squelette[k] != "\n":
                squelette[k] = " "

    i, n = 0, len(code)
    while i < n:
        c = code[i]
        if c in " \t\r\n":
            i += 1
        elif code.startswith("//", i):
            fin = code.find("\n", i)
            fin = n if fin < 0 else fin
            effacer(i, fin)
            i = fin
        elif code.startswith("/*", i):
            fin = code.find("*/", i + 2)
            fin = n if fin < 0 else fin + 2
            effacer(i, fin)
            i = fin
        elif c in "'\"`":
            j = i + 1
            while j < n and code[j] != c:
                if code[j] == "\\":
                    j += 1
                elif code[j] == "\n" and c != "`":
                    break
                j += 1
            effacer(i, j + 1)
            i, precedent = j + 1, "chaîne"
        elif c == "/" and (not precedent or precedent in _AVANT_REGEX_SIGNES
                           or precedent in _AVANT_REGEX_MOTS):
            fin, barres = _fin_regex(code, i)
            if fin is None:
                i, precedent = i + 1, "/"
            else:
                positions.extend(barres)
                effacer(i, fin + 1)
                i = fin + 1
                while i < n and (code[i].isalnum() or code[i] in "_$"):
                    i += 1  # drapeaux g, i, m…
                precedent = "regex"
        else:
            mot = _MOT.match(code, i)
            if mot:
                precedent, i = mot.group(), mot.end()
            elif c.isdigit():
                while i < n and (code[i].isalnum() or code[i] == "."):
                    i += 1
                precedent = "nombre"
            else:
                precedent, i = c, i + 1
    return positions, "".join(squelette)


def barres_a_echapper(code: str) -> List[int]:
    """Positions des `/` non échappées dans une classe `[…]` d'expression régulière."""
    return _parcourir(code)[0]


def equilibre(code: str) -> Tuple[int, int, int]:
    """Accolades, parenthèses, crochets ouverts moins fermés (hors chaînes et commentaires)."""
    sq = _parcourir(code)[1]
    return sq.count("{") - sq.count("}"), sq.count("(") - sq.count(")"), sq.count("[") - sq.count("]")


# Ce que les modèles écrivent et qu'ExtendScript n'a pas (14/12 : « app.doBatch is
# not a function », puis Array.indexOf). Ajouté en tête seulement si le code s'en sert.
_COMPLEMENTS = [
    (r"\.indexOf\(", "Array.prototype.indexOf",
     "function (x, d) { for (var i = d || 0; i < this.length; i++) { if (this[i] === x) return i; } return -1; }"),
    (r"\.lastIndexOf\(", "Array.prototype.lastIndexOf",
     "function (x) { for (var i = this.length - 1; i >= 0; i--) { if (this[i] === x) return i; } return -1; }"),
    (r"\.forEach\(", "Array.prototype.forEach",
     "function (f, t) { for (var i = 0; i < this.length; i++) { f.call(t, this[i], i, this); } }"),
    (r"\.map\(", "Array.prototype.map",
     "function (f, t) { var r = []; for (var i = 0; i < this.length; i++) { r.push(f.call(t, this[i], i, this)); } return r; }"),
    (r"\.filter\(", "Array.prototype.filter",
     "function (f, t) { var r = []; for (var i = 0; i < this.length; i++) { if (f.call(t, this[i], i, this)) r.push(this[i]); } return r; }"),
    (r"\.some\(", "Array.prototype.some",
     "function (f, t) { for (var i = 0; i < this.length; i++) { if (f.call(t, this[i], i, this)) return true; } return false; }"),
    (r"\.every\(", "Array.prototype.every",
     "function (f, t) { for (var i = 0; i < this.length; i++) { if (!f.call(t, this[i], i, this)) return false; } return true; }"),
    (r"\.reduce\(", "Array.prototype.reduce",
     "function (f, v) { var i = 0; if (arguments.length < 2) { v = this[i++]; } for (; i < this.length; i++) { v = f(v, this[i], i, this); } return v; }"),
    (r"\bArray\.isArray\(", "Array.isArray",
     "function (a) { return a instanceof Array; }"),
    (r"\.trim\(", "String.prototype.trim",
     "function () { return this.replace(/^\\s+|\\s+$/g, \"\"); }"),
    (r"\.toISOString\(", "Date.prototype.toISOString",
     "function () { function z(n) { return (n < 10 ? \"0\" : \"\") + n; } return this.getUTCFullYear() + \"-\" + z(this.getUTCMonth() + 1) + \"-\" + z(this.getUTCDate()) + \"T\" + z(this.getUTCHours()) + \":\" + z(this.getUTCMinutes()) + \":\" + z(this.getUTCSeconds()) + \"Z\"; }"),
    (r"\bObject\.keys\(", "Object.keys",
     "function (o) { var r = []; for (var k in o) { if (o.hasOwnProperty(k)) r.push(k); } return r; }"),
]
_DO_BATCH = re.compile(r"^([ \t]*)app\.doBatch\s*\([^;\n]*\)\s*;?[ \t]*$", re.MULTILINE)
_INDESIGN = re.compile(r"findGrepPreferences|findTextPreferences|\.stories\b|#target\s+[\"']?indesign", re.IGNORECASE)
_APPEL_FINAL = re.compile(r"^([A-Za-z_$][\w$]*)\(\);?[ \t]*\Z", re.MULTILINE)


def _complements(code: str) -> List[str]:
    """Les fonctions modernes dont le code se sert et qu'il ne définit pas lui-même."""
    return [nom for motif, nom, _ in _COMPLEMENTS
            if re.search(motif, code) and f"{nom} =" not in code and f"{nom}=" not in code]


def _entete(code: str, lignes: List[str]) -> str:
    """Insère `lignes` après les directives (#target, #include) et le commentaire d'en-tête."""
    bloc = ["// --- Ajouté par l'orchestrateur (relecture des scripts InDesign) ---", *lignes,
            "// --- fin de l'ajout ---"]
    m = re.match(r"(?:\s*(?:#[^\n]*|//[^\n]*|/\*.*?\*/))*\s*", code, re.DOTALL)
    coupe = m.end() if m else 0
    return code[:coupe] + "\n".join(bloc) + "\n\n" + code[coupe:]


def _polyfills(noms: List[str]) -> List[str]:
    corps = {nom: fn for _, nom, fn in _COMPLEMENTS}
    return [f"if (!{nom}) {{ {nom} = {corps[nom]}; }}" for nom in noms]


# Dans une chaîne donnée au GREP d'InDesign, « \\u00A0 » veut dire « une majuscule
# suivie de 00A0 » : le code d'un caractère s'y écrit \x{00A0} (14/12, tâche 1265)
_U_DANS_CHAINE = re.compile(r"\\\\u([0-9A-Fa-f]{4})")
_GREP = re.compile(r"\b(?:findWhat|changeTo)\s*=\s*(.+)")
# .superscript / characterAttributes n'existent pas : c'est .position (14/12)
_SUPERSCRIPT = re.compile(r"(?:\.characterAttributes)?\.superscript\s*=\s*(true|false)\b")
# Un catch vide : l'erreur disparaît et le compte rendu dit « 0 modification »
_CATCH_VIDE = re.compile(r"catch\s*\((\w+)\)\s*\{((?:\s|//[^\n]*)*)\}")
_FONCTION = re.compile(r"function\s+(\w+)\s*\(")
_SANS_COMPTE = re.compile(r"erreur|error|log|journal|console|reinitialis|nettoy", re.IGNORECASE)
COMPTEUR = "__erreursIgnorees"
ALERTE_FINALE = (f'if ({COMPTEUR} > 0) {{ alert({COMPTEUR} + " erreur(s) ignor\\u00E9e(s) pendant le traitement : '
                 'certaines r\\u00E8gles n\'ont pas \\u00E9t\\u00E9 appliqu\\u00E9es. '
                 'Signale-le dans la discussion du projet."); }')


def _grep_en_x(code: str) -> Tuple[str, List[int]]:
    """\\uXXXX → \\x{XXXX} dans ce qui part au GREP d'InDesign (findWhat, changeTo, et les
    variables qu'ils utilisent)."""
    lignes = code.split("\n")
    noms = set()
    for l in lignes:
        m = _GREP.search(l)
        if m:
            noms |= set(re.findall(r"[A-Za-z_$][\w$]*", m.group(1)))
    affectation = re.compile(r"\b(?:var\s+)?(%s)\s*=(?!=)" % "|".join(map(re.escape, noms))) if noms else None
    touchees = []
    for i, l in enumerate(lignes):
        if _U_DANS_CHAINE.search(l) and (_GREP.search(l) or (affectation and affectation.search(l))):
            lignes[i] = _U_DANS_CHAINE.sub(lambda m: "\\\\x{" + m.group(1).upper() + "}", l)
            touchees.append(i + 1)
    return "\n".join(lignes), touchees


def _compter_les_catch_vides(code: str) -> Tuple[str, int]:
    morceaux, fin, n = [], 0, 0
    for m in _CATCH_VIDE.finditer(code):
        fonctions = _FONCTION.findall(code, 0, m.start())
        if fonctions and _SANS_COMPTE.search(fonctions[-1]):
            continue  # un journal qui ne s'écrit pas n'est pas une règle ratée
        corps = m.group(2)
        retrait = corps[corps.rfind("\n") + 1:] if "\n" in corps else ""
        if "\n" in corps:   # « catch (e) {\n    // on ignore\n}» : le compteur avant l'accolade, aligné
            interieur = corps[:corps.rfind("\n")]
            bloc = f"catch ({m.group(1)}) {{{interieur}\n{retrait}    {COMPTEUR}++;\n{retrait}}}"
        else:
            bloc = f"catch ({m.group(1)}) {{ {COMPTEUR}++; }}"
        morceaux += [code[fin:m.start()], bloc]
        fin, n = m.end(), n + 1
    return "".join(morceaux) + code[fin:], n


def corriger_extendscript(chemin: Optional[str], code: str) -> Tuple[str, List[str]]:
    """Corrige ce qui casse un script Adobe à coup sûr. Renvoie (code, ce qui a été corrigé)."""
    if not code or not est_extendscript(chemin, code):
        return code, []
    faits: List[str] = []
    positions = barres_a_echapper(code)
    if positions:
        lignes = sorted({code.count("\n", 0, p) + 1 for p in positions})
        for p in reversed(positions):
            code = code[:p] + "\\" + code[p:]
        faits.append(f"« / » échappée dans une expression régulière (ligne {', '.join(map(str, lignes))}) : "
                     "sinon « Syntax error »")

    if _DO_BATCH.search(code):
        code = _DO_BATCH.sub(r"\1// app.doBatch() n'existe pas dans InDesign (retiré par l'orchestrateur)", code)
        appel = _APPEL_FINAL.search(code.rstrip())
        if appel and _INDESIGN.search(code):
            nom = appel.group(1)
            code = (code.rstrip()[:appel.start()] +
                    f'app.doScript({nom}, ScriptLanguage.JAVASCRIPT, undefined, UndoModes.ENTIRE_SCRIPT, '
                    f'"{nom}");  // un seul Annuler pour tout le script\n')
            faits.append(f"app.doBatch() n'existe pas : retiré, et {nom}() lancé par app.doScript (un seul Annuler)")
        else:
            faits.append("app.doBatch() n'existe pas : retiré")

    code, touchees = _grep_en_x(code)
    if touchees:
        faits.append(f"codes de caractères du GREP écrits \\x{{…}} au lieu de \\u… (ligne "
                     f"{', '.join(map(str, touchees))}) : \\u y veut dire « une majuscule »")

    lignes_sup = sorted({code.count("\n", 0, m.start()) + 1 for m in _SUPERSCRIPT.finditer(code)})
    if lignes_sup:
        code = _SUPERSCRIPT.sub(lambda m: ".position = Position." + ("SUPERSCRIPT" if m.group(1) == "true" else "NORMAL"),
                                code)
        faits.append(f".superscript n'existe pas : remplacé par .position = Position.SUPERSCRIPT "
                     f"(ligne {', '.join(map(str, lignes_sup))})")

    entete: List[str] = []
    code, vides = _compter_les_catch_vides(code)
    if vides:
        if f"var {COMPTEUR}" not in code:
            entete.append(f"var {COMPTEUR} = 0;  // erreurs que le script avalait en silence")
        faits.append(f"{vides} erreur(s) avalée(s) en silence : désormais comptées et signalées à la fin du script")
    if COMPTEUR in code and ALERTE_FINALE not in code:
        code = code.rstrip() + "\n\n// Ce qui a échoué en silence est dit, pas caché derrière « 0 modification »\n" \
               + ALERTE_FINALE + "\n"

    noms = _complements(code)
    if noms:
        entete += _polyfills(noms)
        faits.append(f"ajouté en tête ce qu'ExtendScript n'a pas : {', '.join(noms)}")
    if entete:
        code = _entete(code, entete)
    return code, faits


# --------------------------------------------------- relecture : ce qui reste --

@dataclass
class Probleme:
    ligne: int
    quoi: str

    def __str__(self) -> str:
        return f"Ligne {self.ligne} : {self.quoi}"


# Erreurs certaines que l'outil ne sait pas corriger seul : renvoyées au modèle
_REGLES = [
    (re.compile(r"\b(?:story|stories(?:\[[^\]]*\]|\.\w+\([^)]*\))|parentStory|paragraph\w*|paragraphs?"
                r"(?:\[[^\]]*\]|\.\w+\([^)]*\)))\.contents\s*=(?!=)"),
     "réécrit tout un bloc de texte d'un coup (… .contents = …) : InDesign y perd la mise en forme locale. "
     "Fais le remplacement avec doc.changeGrep() (app.findGrepPreferences.findWhat / app.changeGrepPreferences.changeTo)"),
    (re.compile(r"\.baseline\s*=(?!=)"),
     "baseline ne se modifie pas dans InDesign : pour un exposant, .position = Position.SUPERSCRIPT"),
    (re.compile(r"characterAttributes"), "characterAttributes n'existe pas dans InDesign"),
]
_GUILLEMET_SIMPLE = re.compile(r"\\\\u2018|\\\\x\{2018\}|\\u2018|\u2018")
_VERS_GUILLEMET = re.compile(r"changeTo\s*=\s*[^;]*(?:OUVRANT|\\u00AB|\\\\x\{00AB\}|«)", re.IGNORECASE)
_VAR_CONTENTS = re.compile(r"\bvar\s+(\w+)\s*=\s*[^;\n]*\.contents\s*;")


def relire(chemin: Optional[str], code: str) -> List[Probleme]:
    """Les erreurs certaines qui restent dans un script InDesign, ligne par ligne."""
    if not code or not est_extendscript(chemin, code):
        return []
    lignes = code.split("\n")
    vus, problemes = set(), []

    def ajouter(n: int, quoi: str) -> None:
        if (n, quoi) not in vus:
            vus.add((n, quoi))
            problemes.append(Probleme(n, quoi))

    for i, l in enumerate(lignes, 1):
        if l.lstrip().startswith(("//", "*", "/*")):
            continue
        for motif, quoi in _REGLES:
            if motif.search(l):
                ajouter(i, quoi)
    # ‘ changé en « : dans un texte français, c'est presque toujours une apostrophe mal
    # codée (14/12 : 2 867 « » sur The Ford, texte extrait d'un PDF)
    for i, l in enumerate(lignes, 1):
        if _GUILLEMET_SIMPLE.search(l) and "findWhat" in l:
            suite = " ".join(lignes[i:i + 3])
            if _VERS_GUILLEMET.search(suite.split("findWhat")[0]):
                ajouter(i, "« ‘ » (U+2018) changé en « : dans un texte français, c'est presque toujours une "
                           "apostrophe mal codée (texte extrait d'un PDF). Change-le en ’ (U+2019), pas en «")
    # « var t = trouve[i].contents; » puis « t.characters » : contents est une chaîne
    for m in _VAR_CONTENTS.finditer(code):
        nom, debut = m.group(1), code.count("\n", 0, m.start()) + 1
        usage = re.compile(r"\b%s\.(characters|texts|words|contents|insertionPoints)\b" % re.escape(nom))
        for i in range(debut, min(len(lignes), debut + 40)):
            if usage.search(lignes[i]):
                ajouter(i + 1, f"{nom} contient le texte trouvé sous forme de chaîne (… .contents) : "
                               f"{nom}.{usage.search(lignes[i]).group(1)} n'existe pas. Garde l'objet trouvé "
                               f"(resultats[i]) et travaille sur ses characters")
                break
    return sorted(problemes, key=lambda p: p.ligne)
