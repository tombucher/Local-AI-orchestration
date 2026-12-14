"""14/12 : la tâche 1265 (« réécrire avec la recherche GREP ») a reçu les règles
d'InDesign et les a oubliées : `.superscript = true` (n'existe pas), le texte
trouvé lu comme un objet, `\\u00A0` dans le GREP (« une majuscule »), et chaque
erreur avalée par un catch vide — « Exposants : 0 modification ». L'outil relit
désormais lui-même chaque script."""

import json

import pytest

from app.services import correction_fichier as cf
from app.services.code_extendscript import COMPTEUR, corriger_extendscript, relire

SCRIPT = r'''/** Microtypographie */
function afficherErreur(f, e) {
    try { $.writeln(f + e); } catch (e2) {
        // console absente
    }
}
function espaces(doc) {
    var motif = "[ \\u00A0]";
    app.findGrepPreferences.findWhat = motif + "([;:!?])";
    app.changeGrepPreferences.changeTo = "\\u202F$1";
    return doc.changeGrep().length;
}
function ordinaux(doc) {
    var n = 0;
    app.findGrepPreferences.findWhat = "([0-9]+)(er)\\b";
    var resultats = doc.findGrep();
    for (var i = 0; i < resultats.length; i++) {
        try {
            var texteTrouve = resultats[i].contents;
            texteTrouve.characters[1].superscript = true;
            n++;
        } catch (eFormat) {
            // formatage impossible
        }
    }
    return n;
}
function guillemets(doc) {
    app.findGrepPreferences.findWhat = "‘";
    app.changeGrepPreferences.changeTo = GUILLEMET_OUVRANT;
    doc.changeGrep();
    app.findGrepPreferences.findWhat = "‘(?=\\w)";
    app.changeGrepPreferences.changeTo = "’";
    var story = doc.stories[0];
    story.contents = story.contents.replace(/a/g, "b");
}
app.doScript(function () { espaces(app.activeDocument); }, ScriptLanguage.JAVASCRIPT, undefined,
             UndoModes.ENTIRE_SCRIPT, "Microtypographie");
'''


def test_les_corrections_sures():
    code, faits = corriger_extendscript("microtypographie-fr.jsx", SCRIPT)
    # \u dans ce qui part au GREP, y compris par une variable
    assert r'var motif = "[ \\x{00A0}]";' in code and r'changeTo = "\\x{202F}$1";' in code
    # .superscript → .position
    assert "texteTrouve.characters[1].position = Position.SUPERSCRIPT;" in code
    # le catch vide compte l'erreur ; pas celui du journal d'erreurs
    assert f"// formatage impossible\n            {COMPTEUR}++;\n        }}" in code
    assert code.count(f"{COMPTEUR}++") == 1
    assert f"var {COMPTEUR} = 0;" in code and code.rstrip().endswith('"); }')
    assert len(faits) == 3
    assert corriger_extendscript("microtypographie-fr.jsx", code) == (code, [])   # une 2e passe ne change rien


def test_la_relecture_trouve_ce_qui_reste():
    code, _ = corriger_extendscript("microtypographie-fr.jsx", SCRIPT)
    problemes = relire("microtypographie-fr.jsx", code)
    quoi = " ".join(p.quoi for p in problemes)
    assert "texteTrouve.characters n'existe pas" in quoi
    assert "réécrit tout un bloc de texte" in quoi
    assert quoi.count("U+2018") == 1      # changé en « : signalé ; changé en ’ : non
    lignes = code.split("\n")
    assert all(0 < p.ligne <= len(lignes) for p in problemes)
    assert "texteTrouve.characters" in lignes[next(p.ligne for p in problemes if "texteTrouve" in p.quoi) - 1]


class FauxModele:
    def __init__(self, *reponses):
        self.reponses, self.appels = list(reponses), []

    def chat(self, **kwargs):
        self.appels.append(kwargs)
        return {"message": {"content": json.dumps(self.reponses.pop(0))}, "done_reason": "stop"}


@pytest.fixture(autouse=True)
def sans_ollama(monkeypatch):
    monkeypatch.setattr(cf, "llm_limits", lambda model, prompt, sortie, plafond=None: {"num_predict": sortie})
    monkeypatch.setattr(cf, "think_kwargs", lambda model: {})


@pytest.mark.asyncio
async def test_le_modele_corrige_ce_que_la_relecture_a_trouve():
    code, _ = corriger_extendscript("microtypographie-fr.jsx", SCRIPT)
    n = next(p.ligne for p in relire("microtypographie-fr.jsx", code) if "texteTrouve" in p.quoi)
    lignes = code.split("\n")
    debut = n - 1   # « var texteTrouve = resultats[i].contents; »
    assert "var texteTrouve" in lignes[debut - 1]
    faux = FauxModele({"explication": "On garde l'objet trouvé.", "modifications": [
        {"ligne_debut": debut, "ligne_fin": n, "nouveau":
            "            var texteTrouve = resultats[i];\n"
            "            texteTrouve.characters[1].position = Position.SUPERSCRIPT;"}]},
        {"explication": "rien", "modifications": []})
    texte, faits, reste = await cf.relire_et_corriger("microtypographie-fr.jsx", SCRIPT, "code", faux)
    assert "var texteTrouve = resultats[i];" in texte
    assert not any("texteTrouve" in p.quoi for p in reste)
    assert any(f.startswith("relecture : texteTrouve") for f in faits)
    systeme = faux.appels[0]["messages"][0]["content"]
    assert cf.RELECTURE_DIT in systeme and f"Ligne {n}" in systeme
    assert f"{n:>4} |             texteTrouve.characters" in systeme   # la ligne en cause, numérotée


@pytest.mark.asyncio
async def test_une_correction_qui_n_arrange_rien_est_ecartee():
    faux = FauxModele({"explication": "…", "modifications": [
        {"ligne_debut": 1, "ligne_fin": 1, "nouveau": "/** Microtypographie (relue) */"}]})
    attendu, _ = corriger_extendscript("microtypographie-fr.jsx", SCRIPT)
    texte, _, reste = await cf.relire_et_corriger("microtypographie-fr.jsx", SCRIPT, "code", faux)
    assert texte == attendu and reste           # rien de réglé : la version d'avant est gardée


def test_les_maladresses_du_modele_sont_raccommodees():
    """Vu sur la tâche 1265 : la dernière accolade oubliée, ou la ligne suivante recopiée."""
    texte = "\n".join([
        "if (a) {",                      # 1
        "    var t = r[i].contents;",    # 2
        "    if (t) {",                  # 3
        "        t.characters[0].x = 1;",  # 4
        "        n++;",                  # 5
        "    }",                         # 6
        "}",                             # 7
        "n++;",                          # 8
    ])
    m = lambda d, f, n: cf.Modification(ligne_debut=d, ligne_fin=f, nouveau=n)  # noqa: E731
    # accolade de la ligne 6 oubliée
    oubli = m(2, 6, "    var t = r[i];\n    if (t) {\n        t.characters[0].x = 1;\n        n++;")
    nouveau, faits, ecartees = cf.appliquer_prudemment(texte, [oubli])
    assert ecartees == [] and nouveau.split("\n")[1:6] == [
        "    var t = r[i];", "    if (t) {", "        t.characters[0].x = 1;", "        n++;", "    }"]
    # ligne suivante (« } » de la 7) recopiée en trop
    double = m(6, 6, "    }\n}")
    nouveau, _, ecartees = cf.appliquer_prudemment(texte, [double])
    assert ecartees == [] and nouveau == texte
    # une bonne et une mauvaise : la bonne passe seule
    mauvaise = m(8, 8, "n++; {")
    nouveau, faits, ecartees = cf.appliquer_prudemment(texte, [oubli, mauvaise])
    assert len(faits) == 1 and len(ecartees) == 1 and "var t = r[i];" in nouveau
