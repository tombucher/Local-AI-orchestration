"""
Projet CPIE (16/12) : le bouton « Téléverser » grisait les PDF et les Word, les
contrats .docx du dossier n'étaient pas lus, et l'onglet Documents ne montrait
rien de ce que Tom avait mis dans le dossier du projet.
"""
import io
import zipfile

import pytest

from app.models.project import Project, ProjectStatus, ProjectType
from app.services import boite_projets as boite
from app.services import project_folders as pf
from tests.test_pdf_et_pages_web import un_pdf


def un_docx(*paragraphes: str) -> bytes:
    corps = "".join(f'<w:p><w:r><w:t xml:space="preserve">{p}</w:t></w:r></w:p>' for p in paragraphes)
    xml = ('<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
           f'wordprocessingml/2006/main"><w:body>{corps}</w:body></w:document>')
    flux = io.BytesIO()
    with zipfile.ZipFile(flux, "w") as z:
        z.writestr("word/document.xml", xml)
    return flux.getvalue()


@pytest.fixture
def dossier(tmp_path, monkeypatch):
    monkeypatch.setattr(pf.settings, "PROJECTS_MOUNT", str(tmp_path))
    monkeypatch.setattr(pf.settings, "PROJECTS_MOUNT_DISPLAY", "~/Documents")
    d = tmp_path / "Projets" / "Pro" / "CPIE"
    docs = d / "Production" / "documents"
    docs.mkdir(parents=True)
    (d / "CPIE.md").write_text("# CPIE\n", encoding="utf-8")
    (docs / "Contrat_conception.docx").write_bytes(un_docx("Contrat de conception", "Prestataire : Tom &amp; Delhia"))
    (docs / "Devis.pdf").write_bytes(un_pdf("Devis pour le site internet du CPIE"))
    (docs / "maquette.sketch").write_bytes(b"\x00\x01")
    return d


def test_un_word_se_lit(dossier):
    texte = boite.lire_fichier(dossier / "Production" / "documents" / "Contrat_conception.docx")
    assert texte == "Contrat de conception\nPrestataire : Tom & Delhia"
    assert boite.texte_d_octets("x.docx", b"pas un zip") is None


@pytest.mark.asyncio
async def test_l_onglet_documents_montre_le_dossier(client, auth_headers, db_session, dossier):
    from sqlalchemy import select
    from app.models.user import User
    user = (await db_session.execute(select(User).where(User.email == "tester@example.com"))).scalar_one()
    p = Project(user_id=user.id, name="CPIE", type=ProjectType.PERSONAL, status=ProjectStatus.ACTIVE,
                source_path="Projets/Pro/CPIE/CPIE.md")
    db_session.add(p)
    await db_session.commit()

    r = await client.get(f"/api/v1/projects/{p.id}/documents/dossier", headers=auth_headers)
    assert r.status_code == 200
    data = r.json()
    assert data["dossier"] == "~/Documents/Projets/Pro/CPIE"
    lus = {f["chemin"].split("/")[-1]: f["lu"] for f in data["fichiers"]}
    assert lus == {"Contrat_conception.docx": True, "Devis.pdf": True, "maquette.sketch": False}

    # Téléverser un Word et un PDF : leur texte est gardé
    for nom, octets, attendu in (("contrat.docx", un_docx("Article 1 : objet"), "Article 1"),
                                 ("devis.pdf", un_pdf("Devis du site : total 4 800 EUR HT"), "4 800")):
        r = await client.post(f"/api/v1/projects/{p.id}/documents/upload", headers=auth_headers,
                              files={"file": (nom, octets)})
        assert r.status_code == 201, r.text
        detail = await client.get(f"/api/v1/projects/{p.id}/documents/{r.json()['id']}", headers=auth_headers)
        assert attendu in detail.json()["content"]
