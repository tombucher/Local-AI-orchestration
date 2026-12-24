"""24/12 : pour un « s » oublié, le modèle avait aussi supprimé un titre et raccourci une
phrase. Un remplacement dicté se fait par le code, sans toucher au reste."""

import pytest

from app.services.modules.document_generator import DocumentGeneratorModule
from app.services.remplacements import appliquer

DOC = """# Rapport

## Points de vigilance

**Cotisations.** Elles s'élèvent à 200 €, contre 300 € l'an dernier.

---

## Contribution volontaires en nature

L'aide de l’équipe compte. L'aide reste bénévole.
"""
JUSTE = DOC.replace("## Contribution volontaires", "## Contributions volontaires")


@pytest.mark.parametrize("note", [
    "Corrige la faute : remplace « Contribution volontaires » par « Contributions volontaires »",
    "Corrige seulement cette faute, avec exactement le texte donné. Ne change aucun autre passage, aucun montant.\n"
    "- Titre « ## Contribution volontaires en nature » : remplace-le par « ## Contributions volontaires en nature ». "
    "Le paragraphe qui suit reste identique.",
    "« Contribution volontaires » doit s'écrire « Contributions volontaires »",
    'écris "Contributions volontaires" au lieu de "Contribution volontaires", merci',
    "« Contribution volontaires » → « Contributions volontaires »",
])
def test_seul_le_texte_dicte_change(note):
    assert appliquer(note, DOC) == JUSTE


def test_plusieurs_remplacements_et_apostrophes():
    note = ("- Cotisations : remplace « contre 300 € l’an dernier » par « contre 310 € l'an dernier »\n"
            "- Fin : remplace « L'aide de l'équipe » par « Le soutien de l'équipe »")
    doc = appliquer(note, DOC)
    assert "contre 310 € l'an dernier" in doc and "Le soutien de l'équipe compte." in doc
    assert "## Points de vigilance" in doc


@pytest.mark.parametrize("note", [
    "Remplace « Contribution volontaires » par « Contributions volontaires » et ajoute une conclusion",
    "Remplace « Contribution volontaires » par « Contributions volontaires ». La trésorière est Alice Martin.",
    "Remplace « Contribution volontaires » par « Contributions volontaires », et le total est de 250 €",
    "Remplace « Un texte absent » par « autre chose »",
    "Remplace « L'aide » par « Le soutien »",                 # deux endroits : lequel ?
    "Remplace tout le paragraphe par « Rien à signaler. »",
    "Le titre « Contribution volontaires » contient une faute",
    "Parle de « Rapport » et de « Cotisations »",
    "", None,
])
def test_au_moindre_doute_la_correction_habituelle(note):
    assert appliquer(note, DOC) is None


def test_partout():
    assert appliquer("Remplace partout « L'aide » par « Le soutien »", DOC).count("Le soutien") == 2


@pytest.mark.asyncio
async def test_refaire_n_appelle_pas_le_modele(monkeypatch):
    module = DocumentGeneratorModule()
    def interdit(*a, **k):
        raise AssertionError("aucun appel au modèle")
    monkeypatch.setattr(module, "_generate_with_llm", interdit)
    monkeypatch.setattr(module.client, "chat", interdit)
    suivi = {}
    doc = await module.write_deliverable(
        project_name="P", project_description=None, brief="Rapport financier", plan=[], documents=None, upstream=None,
        feedback="Remplace « Contribution volontaires » par « Contributions volontaires »", precedente=DOC,
        suivi=suivi, sources="des fichiers")
    assert doc == JUSTE and suivi["erreurs"] == []
