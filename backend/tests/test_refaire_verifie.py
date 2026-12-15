"""
« Refaire » vérifie d'abord ce qui n'est pas appliqué (15/12, tâche 1824).

Avec « garde ce qui va, corrige le reste », le modèle jugeait les remarques
de Tom déjà appliquées et recopiait sa version précédente presque mot pour mot.
"""
import pytest

from app.services.livrables import nettoyer_verification, prompt_document, prompt_verification
from app.services.modules.document_generator import DocumentGeneratorModule


def test_la_verification_confronte_remarques_et_version():
    p = prompt_verification(brief="Documents de l'AG", feedback="pas de DRAC en 2026",
                            precedente="Subventions 2026 : DRAC 15 000 €")
    assert p.startswith("## Aujourd'hui")
    assert "pas de DRAC en 2026" in p and "DRAC 15 000 €" in p
    assert "RIEN" in p
    assert nettoyer_verification("RIEN.") is None
    assert nettoyer_verification("<think>hm</think>\n  rien ") is None
    assert nettoyer_verification("- pas de DRAC → retirer la ligne") == "- pas de DRAC → retirer la ligne"


def test_les_points_non_appliques_passent_dans_la_consigne():
    prompt = prompt_document(project_name="P", project_description=None, brief="AG",
                             feedback="pas de DRAC", precedente="DRAC 15 000 €",
                             pas_encore_applique="- pas de DRAC → retirer la ligne 2026")
    assert "n'applique pas encore" in prompt and "retirer la ligne 2026" in prompt
    # Sans version précédente, pas de bloc
    assert "n'applique pas encore" not in prompt_document(
        project_name="P", project_description=None, brief="AG", pas_encore_applique="x")


@pytest.mark.asyncio
async def test_refaire_appelle_d_abord_la_verification(monkeypatch):
    module = DocumentGeneratorModule.__new__(DocumentGeneratorModule)
    appels = []

    def faux(prompt, model, max_tokens, system=None):
        appels.append(prompt)
        return "- pas de DRAC → retirer la ligne" if len(appels) == 1 else "# Document"

    monkeypatch.setattr(module, "_generate_with_llm", faux)
    doc = await module.write_deliverable(project_name="P", project_description=None, brief="AG",
                                         plan=[], documents=None, upstream=None, model="m",
                                         feedback="pas de DRAC", precedente="DRAC 15 000 €")
    assert doc == "# Document" and len(appels) == 2
    assert "vérifie dans la version" in appels[0]
    assert "- pas de DRAC → retirer la ligne" in appels[1]

    # Première rédaction : un seul appel
    appels.clear()
    await module.write_deliverable(project_name="P", project_description=None, brief="AG",
                                   plan=[], documents=None, upstream=None, model="m")
    assert len(appels) == 1
