"""14/12 : le script InDesign régénéré par la tâche 635 recopiait l'erreur que la
634 avait trouvée (« / » non échappée, Syntax error), puis appelait app.doBatch
(qui n'existe pas) et Array.indexOf (absent d'ExtendScript). Et le café, à qui
Tom collait « Ligne : 1066 », lui redemandait de lui montrer les lignes."""

from app.services.boite_projets import extrait_cite
from app.services.code_extendscript import barres_a_echapper, corriger_extendscript

SCRIPT = '''/**
 * Microtypographie — en-tête
 */
var UNITES = ["m", "cm"];

function echapperRegex(str) {
    return str.replace(/[/\\\\()\\[\\]{}.*+?^$|]/g, "\\\\$&");
}

function principal() {
    var doc = app.activeDocument;
    app.doBatch("Microtypographie");
    var x = 10 / 2 / 5;  // des divisions, pas des expressions régulières
    var s = "a/b[/]";    // une chaîne, pas une expression régulière
    if (UNITES.indexOf("m") !== -1) { app.findGrepPreferences = NothingEnum.NOTHING; }
    for (var i = 0; i < doc.stories.length; i++) {}
}

principal();
'''


def test_la_barre_d_une_classe_est_echappee_et_rien_d_autre():
    code, faits = corriger_extendscript("microtypographie-fr.jsx", SCRIPT)
    assert r'str.replace(/[\/\\()\[\]{}.*+?^$|]/g' in code
    assert "var x = 10 / 2 / 5;" in code and 'var s = "a/b[/]";' in code
    assert barres_a_echapper(code) == []
    assert any("ligne 7" in f for f in faits)


def test_do_batch_retire_et_lance_par_do_script():
    code, faits = corriger_extendscript("microtypographie-fr.jsx", SCRIPT)
    assert 'app.doBatch("' not in code
    assert code.rstrip().splitlines()[-1].startswith(
        "app.doScript(principal, ScriptLanguage.JAVASCRIPT, undefined, UndoModes.ENTIRE_SCRIPT")
    assert "\nprincipal();" not in code
    assert any("doBatch" in f for f in faits)


def test_les_fonctions_absentes_sont_ajoutees_apres_l_en_tete():
    code, faits = corriger_extendscript("microtypographie-fr.jsx", SCRIPT)
    assert code.startswith("/**")  # l'en-tête reste en tête
    assert "if (!Array.prototype.indexOf) { Array.prototype.indexOf = function" in code
    assert code.index("Array.prototype.indexOf") < code.index("var UNITES")
    assert "Array.prototype.forEach" not in code  # pas utilisé : pas ajouté
    # Une deuxième passe ne change plus rien
    assert corriger_extendscript("microtypographie-fr.jsx", code) == (code, [])


def test_un_composant_react_n_est_pas_touche():
    react = 'import React from "react";\nexport default () => <a href="/x">{"a".replace(/[/]/g, "")}</a>;\n'
    assert corriger_extendscript("Bouton.jsx", react) == (react, [])
    assert corriger_extendscript("script.js", SCRIPT) == (SCRIPT, [])


def test_le_cafe_voit_les_lignes_que_tom_cite():
    texte = "\n".join(f"ligne numéro {i}" for i in range(1, 1184))
    question = 'Numéro de l\'erreur : 24 app.doBatch is not a function Fichier: microtypographie-fr.jsx Ligne : 1066'
    extrait, total = extrait_cite(texte, question)
    assert total == 1183
    assert "1066 | ligne numéro 1066" in extrait
    assert "1026 | ligne numéro 1026" in extrait and "1183 | ligne numéro 1183" in extrait  # jusqu'au point d'entrée
    assert "  10 | ligne" not in extrait
    extrait, _ = extrait_cite(texte, "voici les lignes 249 à 306")
    assert " 249 | " in extrait and " 306 | " in extrait and "(lignes non montrées)" in extrait
