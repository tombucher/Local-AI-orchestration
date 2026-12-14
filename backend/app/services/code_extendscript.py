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


def _entete(code: str, noms: List[str]) -> str:
    corps = {nom: fn for _, nom, fn in _COMPLEMENTS}
    bloc = ["// --- Ajouté par l'orchestrateur : fonctions absentes d'ExtendScript (ES3) ---"]
    bloc += [f"if (!{nom}) {{ {nom} = {corps[nom]}; }}" for nom in noms]
    bloc.append("// --- fin de l'ajout ---")
    # Après les directives (#target, #include) et le commentaire d'en-tête
    m = re.match(r"(?:\s*(?:#[^\n]*|//[^\n]*|/\*.*?\*/))*\s*", code, re.DOTALL)
    coupe = m.end() if m else 0
    return code[:coupe] + "\n".join(bloc) + "\n\n" + code[coupe:]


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

    noms = _complements(code)
    if noms:
        code = _entete(code, noms)
        faits.append(f"ajouté en tête ce qu'ExtendScript n'a pas : {', '.join(noms)}")
    return code, faits
