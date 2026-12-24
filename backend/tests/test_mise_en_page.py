"""24/12 : « oui fais les PDF du rapport et du budget ». L'outil les fait lui-même, à la
demande, à côté du .md. Association et montants inventés."""

import io
import json
import re

import pytest
from pypdf import PdfReader
from sqlalchemy import select

from app.models.project import Project
from app.models.task import Task, TaskStatus, TaskType
from app.services import boite_projets as boite
from app.services import mise_en_page as mep
from app.services import project_folders as pf
from tests.test_assistant_conversation import faux, parler, sans_ollama  # noqa: F401
from tests.test_project_folders import _ecrire, mac, moi  # noqa: F401

RAPPORT = """# Rapport financier 2031

**Association Les Tilleuls — 12 mars 2032**

---

## Les recettes

L'ensemble s'élève à **12 340 €**, réparti comme suit :

| Poste | Montant |
|---|---|
| Ventes d'œuvres (compte 70) | 2 340 € |
| — 74 – Subventions | 10 000 € |
| **Total** | **12 340 €** |

- **Cotisations** : 305 € (40 adhérent·es)
  - dont − 15 € d’avoirs

*Fait à Trifouilly, le 1er mars 2032.*

Nom : ______________

Signature :
"""


def _lire(octets: bytes) -> str:
    return re.sub(r"\s+", " ", " ".join(p.extract_text() for p in PdfReader(io.BytesIO(octets)).pages))


def test_le_pdf_dit_exactement_ce_que_dit_le_document():
    octets = mep.en_pdf(RAPPORT)
    assert octets.startswith(b"%PDF")
    page = PdfReader(io.BytesIO(octets)).pages[0]
    assert [round(float(x)) for x in page.mediabox[2:]] == [595, 842]     # A4
    texte = _lire(octets)
    for attendu in ("12 340 €", "2 340 €", "10 000 €", "305 €", "− 15 €", "adhérent·es", "d’avoirs", "œuvres", "1 / 1", "Signature :"):
        assert attendu in texte, attendu
    assert "**" not in texte and "|" not in texte


def test_les_montants_s_alignent_a_droite_sans_qu_on_le_demande():
    page = mep.en_html(RAPPORT)
    assert '<td class="n">2\u00a0340\u00a0€</td>' in page and '<th class="n">Montant</th>' in page
    assert '<td class="detail">— 74' in page and '<table class="court">' in page
    assert page.count('<div class="fin">') == 1 and page.count("</div>") == 1


def test_un_seul_titre_et_les_manques_surlignes():
    page = mep.en_html("# Écrire le rapport\n\n# Rapport 2031\n\nPrésidence : [À COMPLÉTER : nom]\n")
    assert page.count("<h1>") == 1 and "<h1>Rapport 2031</h1>" in page
    assert "<mark>[À COMPLÉTER\u00a0: nom]</mark>" in page


def test_rien_n_est_charge_du_dehors(monkeypatch):
    import weasyprint
    demandes = []
    monkeypatch.setattr(weasyprint, "default_url_fetcher", lambda url, *a, **k: demandes.append(url) or {"string": b""})
    page = "# T\n\n![x](http://exemple.invalid/a.png) ![y](file:///etc/passwd)\n\n<img src='http://exemple.invalid/b.png'>\n"
    assert mep.en_pdf(page).startswith(b"%PDF")
    assert all(u.endswith(".woff2") for u in demandes)


@pytest.mark.parametrize("texte, oui", [
    ("fais les PDF du rapport et du budget", True),
    ("tu peux me donner le rapport financier en pdf ?", True),
    ("je voudrais le budget en PDF pour l'imprimer", True),
    ("mets-moi ça en pdf", True),
    ("lis le PDF que j'ai déposé", False),
    ("j'ai déposé les PDF de l'AG dans le dossier", False),
    ("fais un résumé du PDF des comptes", False),
    ("remplis le pdf du cerfa", False),
    ("écris une convocation en PDF", False),
    ("fais le rapport financier", False),
])
def test_ce_qui_demande_un_pdf(texte, oui):
    assert mep.demande_un_pdf(texte) is oui


async def _projet(db, moi, mac):
    _ecrire(mac, "Tilleuls", "tilleuls.md", "# Les Tilleuls\n\n## Rapport financier 2031\n\n## Budget prévisionnel 2032\n")
    await pf.sync_user(db, moi)
    projet = (await db.execute(select(Project).where(Project.user_id == moi))).scalars().one()
    taches = (await db.execute(select(Task).where(Task.project_id == projet.id).order_by(Task.id))).unique().scalars().all()
    for t, contenu in zip(taches, (RAPPORT, "# Budget 2032\n\nTotal : 9 000 €\n")):
        t.task_type, t.status, t.generated_code = TaskType.DOCUMENT_WRITING, TaskStatus.COMPLETED, contenu
        t.task_metadata = {**(t.task_metadata or {}), "titre_propre": True}
    await db.commit()
    return projet, taches, mac / "Projets" / "Tilleuls" / pf.SORTIES


def _pdfs(sortie):
    return sorted(p.name for p in (sortie / "documents").glob("*.pdf"))


@pytest.mark.asyncio
async def test_a_la_demande_puis_a_jour(db_session, moi, mac):
    projet, (rapport, _), sortie = await _projet(db_session, moi, mac)
    await pf.sync_user(db_session, moi)
    assert _pdfs(sortie) == []                                    # jamais sans qu'il le demande

    message, liens = await mep.repondre(db_session, moi, "fais les PDF du rapport financier et du budget prévisionnel")
    await db_session.commit()
    assert _pdfs(sortie) == ["01-rapport-financier-2031.pdf", "02-budget-prévisionnel-2032.pdf"]
    assert "documents/01-rapport-financier-2031.pdf" in message and len(liens) == 2

    # Ce n'est pas un document qu'il a déposé : l'IA ne le relit pas comme une source
    assert not [p for p in boite._fichiers_sur_le_disque(sortie.parent) if p.suffix == ".pdf"]

    pdf = sortie / "documents" / "01-rapport-financier-2031.pdf"
    avant = pdf.stat().st_mtime_ns
    await pf.sync_user(db_session, moi)
    assert pdf.stat().st_mtime_ns == avant                        # rien n'a changé : pas refait
    rapport.generated_code = RAPPORT.replace("305 €", "310 €")
    await db_session.commit()
    await pf.sync_user(db_session, moi)
    assert "310 €" in _lire(pdf.read_bytes())


@pytest.mark.asyncio
async def test_un_pdf_signe_sur_le_mac_n_est_jamais_perdu(db_session, moi, mac):
    _, (rapport, _), sortie = await _projet(db_session, moi, mac)
    await mep.repondre(db_session, moi, "fais le PDF du rapport financier")
    await db_session.commit()
    pdf = sortie / "documents" / "01-rapport-financier-2031.pdf"
    signe = pdf.read_bytes() + b"\n% signature"
    pdf.write_bytes(signe)
    await pf.sync_user(db_session, moi)
    assert pdf.read_bytes() == signe                              # même texte : on n'y touche pas
    rapport.generated_code = RAPPORT.replace("305 €", "310 €")
    await db_session.commit()
    await pf.sync_user(db_session, moi)
    assert "310 €" in _lire(pdf.read_bytes())
    assert [p.read_bytes() for p in (sortie / pf.ARCHIVES).rglob("*.pdf")] == [signe]


@pytest.mark.asyncio
async def test_renumerote_ou_en_echec(db_session, moi, mac, monkeypatch):
    _, (rapport, budget), sortie = await _projet(db_session, moi, mac)
    await mep.repondre(db_session, moi, "fais le PDF du budget prévisionnel")
    rapport.status = TaskStatus.CANCELLED
    await db_session.commit()
    await pf.sync_user(db_session, moi)
    assert _pdfs(sortie) == ["01-budget-prévisionnel-2032.pdf"]
    manifeste = json.loads((sortie / pf.MANIFESTE).read_text(encoding="utf-8"))
    assert not [k for k in manifeste if k.startswith("documents/02-")]

    def casse(_):
        raise RuntimeError("polices")
    monkeypatch.setattr(mep, "en_pdf", casse)
    budget.generated_code += "\nUn mot de plus.\n"
    await db_session.commit()
    rapport_synchro = await pf.sync_user(db_session, moi)
    assert rapport_synchro.warnings == []                         # le .md est bien écrit
    assert "Un mot de plus." in (sortie / "documents" / "01-budget-prévisionnel-2032.md").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_document_introuvable(db_session, moi, mac):
    await _projet(db_session, moi, mac)
    message, _ = await mep.repondre(db_session, moi, "fais les PDF du rapport financier et de la convocation")
    assert "« convocation »" in message
    assert await mep.repondre(db_session, moi, "fais le PDF de la convocation") is None    # au modèle de répondre


@pytest.mark.asyncio
async def test_dans_la_conversation_sans_le_modele(client, auth_headers, db_session, moi, mac, faux):
    _, _, sortie = await _projet(db_session, moi, mac)
    r = await parler(client, auth_headers, "fais le PDF du rapport financier")
    assert r.status_code == 200, r.text
    reponse = r.json()["fil"][-1]
    assert "01-rapport-financier-2031.pdf" in reponse["texte"] and reponse["liens"][0]["type"] == "tache"
    assert faux.appels == [] and _pdfs(sortie) == ["01-rapport-financier-2031.pdf"]
    # Plus tard, « où est… » donne aussi le PDF ; et l'outil s'en souvient
    reponse = (await parler(client, auth_headers, "où est le rapport financier ?")).json()["fil"][-1]
    assert "En PDF : `" in reponse["texte"]
