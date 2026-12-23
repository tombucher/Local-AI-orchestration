"""« Refaire » corrige seulement les blocs concernés (18/12).

Réécrire tout un contrat pour deux clauses coûtait dix minutes et perdait des
clauses qu'on ne demandait pas de toucher.
"""
import pytest

from app.services.livrables import appliquer_corrections, decouper_blocs, prompt_correction
from app.services.modules.document_generator import DocumentGeneratorModule

CONTRAT = """# Contrat

Entre les soussignés.

## Article 1 — Objet

Le site.

## Article 2 — Prix

8 150 € HT.

```
# pas un titre
```

## Article 3 — Droits

Cession non exclusive.
"""


def test_decoupage_par_titres_hors_code():
    blocs = decouper_blocs(CONTRAT)
    assert [b.split("\n", 1)[0] for b in blocs] == [
        "# Contrat", "## Article 1 — Objet", "## Article 2 — Prix", "## Article 3 — Droits"]
    assert "# pas un titre" in blocs[2]


def test_recollage_remplace_ajoute_supprime():
    blocs = decouper_blocs(CONTRAT)
    reponse = ("<think>…</think>\n@@ BLOC 4\n## Article 3 — Droits\n\nCession pour 10 ans.\n"
               "@@ APRÈS 4\n## Article 4 — Garantie\n\nTrois mois.\n@@ BLOC 2\n")
    doc = appliquer_corrections(blocs, reponse)
    assert "Cession pour 10 ans." in doc and "Cession non exclusive" not in doc
    assert doc.index("Article 3") < doc.index("Article 4 — Garantie")
    assert "Article 1" not in doc                     # supprimé
    assert "8 150 € HT." in doc and "Entre les soussignés." in doc  # intacts


def test_reponse_inexploitable():
    blocs = decouper_blocs(CONTRAT)
    assert appliquer_corrections(blocs, "Voici le document corrigé : …") is None
    assert appliquer_corrections(blocs, "@@ BLOC 99\nhors limites") is None


def test_le_prompt_numerote_les_blocs():
    p = prompt_correction(brief="Contrat", feedback="durée de cession", blocs=decouper_blocs(CONTRAT))
    assert "@@ BLOC 4\n## Article 3 — Droits" in p and "durée de cession" in p
    assert "Ne réécris PAS tout le document" in p


@pytest.mark.asyncio
async def test_refaire_ne_regenere_que_le_bloc(monkeypatch):
    module = DocumentGeneratorModule.__new__(DocumentGeneratorModule)
    appels = []

    def faux(prompt, model, max_tokens, system=None):
        appels.append(prompt)
        if len(appels) == 1:
            return "- durée de cession absente → article 3"
        return "@@ BLOC 4\n## Article 3 — Droits\n\nCession non exclusive, pour 10 ans."

    monkeypatch.setattr(module, "_generate_with_llm", faux)
    doc = await module.write_deliverable(project_name="P", project_description=None, brief="Contrat",
                                         plan=[], documents=None, upstream=None, model="m",
                                         feedback="Ajoute une durée de cession", precedente=CONTRAT)
    assert len(appels) == 2
    assert "pour 10 ans" in doc and "8 150 € HT." in doc and "Le site." in doc


@pytest.mark.asyncio
async def test_repli_sur_la_reecriture_complete(monkeypatch):
    module = DocumentGeneratorModule.__new__(DocumentGeneratorModule)
    appels = []

    def faux(prompt, model, max_tokens, system=None):
        appels.append(prompt)
        return ["RIEN", "pas de marque", "# Contrat réécrit"][len(appels) - 1]

    monkeypatch.setattr(module, "_generate_with_llm", faux)
    doc = await module.write_deliverable(project_name="P", project_description=None, brief="Contrat",
                                         plan=[], documents=None, upstream=None, model="m",
                                         feedback="x", precedente=CONTRAT)
    assert doc == "# Contrat réécrit" and len(appels) == 3


RAPPORT = """# Rapport

Contexte.

## Les charges

| Poste | Montant |
|---|---|
| Achats | 200 € |

### Commentaire

Achats : du matériel de festival.

## Comptes

Soumis au vote.

*Pour l'association,*

[À COMPLÉTER : signature]
"""


def test_le_voisin_recopie_ne_double_pas_le_document():
    blocs = decouper_blocs(RAPPORT)
    doc = appliquer_corrections(blocs, "@@ BLOC 3\n" + blocs[1].strip() + "\n\n### Commentaire\n\nAchats : 200 €.\n"
                                       "@@ APRÈS 4\n*Pour l'association,*\n\nNom : ____\n\nSignature :")
    assert doc.count("## Les charges") == 1 and doc.count("| Achats |") == 1
    assert "festival" not in doc and "Achats : 200 €." in doc
    assert doc.count("Pour l'association") == 1 and "À COMPLÉTER" not in doc and "Soumis au vote." in doc
    assert doc.rstrip().endswith("Signature :")


def test_un_mauvais_numero_ne_supprime_rien():
    blocs = decouper_blocs(RAPPORT)
    doc = appliquer_corrections(blocs, "@@ BLOC 2\n### Commentaire\n\nAchats : 200 €.")
    assert "| Achats | 200 € |" in doc and doc.count("### Commentaire") == 1 and "festival" not in doc


def test_un_vrai_ajout_et_une_suppression_restent_possibles():
    blocs = decouper_blocs(RAPPORT)
    doc = appliquer_corrections(blocs, "@@ BLOC 3\n@@ APRÈS 1\n## Résultat\n\nExcédent.\n@@ APRÈS 4\nFait le 23 décembre.")
    assert "Commentaire" not in doc and doc.index("## Résultat") < doc.index("## Les charges")
    assert "[À COMPLÉTER : signature]\n\nFait le 23 décembre." in doc
