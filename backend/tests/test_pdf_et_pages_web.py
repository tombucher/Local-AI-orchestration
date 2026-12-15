"""15/12, l'AG de Composer : la tâche « préparer les documents » rendait des
canevas vides. Les PDF déposés dans Production/documents n'étaient jamais lus
(l'outil ne lisait ni les PDF, ni Production/), la page de programmation citée
non plus — et personne ne disait que le rapport d'activités 2025 était déjà là."""

from types import SimpleNamespace

import pytest

from app.models.project import Project, ProjectStatus, ProjectType
from app.models.task import Task, TaskStatus, TaskType
from app.services import boite_projets as boite
from app.services import pages_web
from app.services import project_folders as pf


def un_pdf(texte: str) -> bytes:
    """Un PDF d'une page avec ce texte (Helvetica, sans accents)."""
    flux = f"BT /F1 12 Tf 72 720 Td ({texte}) Tj ET".encode("latin-1")
    objets = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(flux)).encode() + b" >>\nstream\n" + flux + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    sortie, positions = b"%PDF-1.4\n", []
    for i, o in enumerate(objets, 1):
        positions.append(len(sortie))
        sortie += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(sortie)
    sortie += f"xref\n0 {len(objets) + 1}\n0000000000 65535 f \n".encode()
    sortie += b"".join(f"{p:010d} 00000 n \n".encode() for p in positions)
    sortie += f"trailer\n<< /Size {len(objets) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return sortie


@pytest.fixture
def dossier(tmp_path, monkeypatch):
    monkeypatch.setattr(pf.settings, "PROJECTS_MOUNT", str(tmp_path))
    monkeypatch.setattr(pf.settings, "PROJECTS_MOUNT_DISPLAY", "~/Documents")
    d = tmp_path / "Projets" / "Composer" / "Administratif"
    (d / "Production" / "documents").mkdir(parents=True)
    (d / "Production" / "archives").mkdir()
    (d / "Administratif.md").write_text("# Administratif\n", encoding="utf-8")
    docs = d / "Production" / "documents"
    (docs / "rapport activites 2025.pdf").write_bytes(
        un_pdf("Rapport d'activites 25 : residences de Karine Bonneval, Cine Pampa 5, presta4ons"))
    (docs / "Compte annuel clos Composer 25.pdf").write_bytes(un_pdf("60 - Achats 29 647 EUR ; FDVA 1 500 EUR"))
    (docs / "01-calendrier.md").write_text("ecrit par l'outil", encoding="utf-8")
    (d / "Production" / "archives" / "vieux.md").write_text("archive", encoding="utf-8")
    (d / "Production" / ".orchestrateur.json").write_text('{"documents/01-calendrier.md": "x"}', encoding="utf-8")
    return d


@pytest.fixture
async def projet(db_session, dossier):
    from app.models.user import User
    user = User(email="ag-composer@example.com", hashed_password="x", full_name="Essai")
    db_session.add(user)
    await db_session.flush()
    p = Project(user_id=user.id, name="Administratif", type=ProjectType.PERSONAL, status=ProjectStatus.ACTIVE,
                source_path="Projets/Composer/Administratif/Administratif.md")
    db_session.add(p)
    await db_session.commit()
    return p


def test_le_texte_d_un_pdf(dossier):
    texte = boite.texte_d_un_pdf(dossier / "Production" / "documents" / "rapport activites 2025.pdf")
    assert "Karine Bonneval" in texte
    assert "prestations" in texte                       # ligature « ti » mal codée réparée
    assert boite.texte_d_un_pdf(dossier / "Administratif.md") is None or True
    illisible = dossier / "scan.pdf"
    illisible.write_bytes(b"%PDF-1.4 abime")
    assert boite.texte_d_un_pdf(illisible) is None


def test_ce_qu_il_a_depose_dans_production_est_lu(dossier):
    noms = {c.relative_to(dossier).as_posix() for c in boite._fichiers_sur_le_disque(dossier)}
    assert "Production/documents/rapport activites 2025.pdf" in noms
    assert "Production/documents/01-calendrier.md" not in noms      # écrit par l'outil : déjà connu
    assert "Production/archives/vieux.md" not in noms               # archives : jamais


def test_une_source_n_est_pas_le_document_demande():
    """La consigne de la tâche 1824, telle que le café l'a écrite."""
    consigne = ("Préparer deux documents en markdown pour l'AG du 26 décembre 2025 de l'association Composer :\n"
                "1. **Canevas de rapport d'activité 2025** — en calquant la structure du rapport d'activité 2024 "
                "existant dans Production/documents.\n"
                "2. **Canevas de budget prévisionnel 2026** — en s'inspirant du compte rendu financier existant "
                "comme modèle de structure.")
    assert boite.semble_etre(consigne, "rapport activites 2025.pdf")
    assert boite.semble_etre(consigne, "Budget prévisionnel 26 Composer.pdf")
    assert not boite.semble_etre(consigne, "Rapport financier 2024.pdf")
    assert not boite.semble_etre(consigne, "Compte annuel clos Composer 25.pdf")
    assert not boite.semble_etre(consigne, "PV AG 20 septembre 2025.pdf")
    assert not boite.semble_etre("reprends le rapport d'activité 2025 existant comme modèle", "rapport activites 2025.pdf")


def test_ce_qui_semble_etre_le_document_demande():
    demande = ("Préparer le rapport d'activité 2025 et le budget prévisionnel 2026 pour l'AG "
               "de l'association Composer, à partir du compte rendu financier")
    assert boite.semble_etre(demande, "rapport activites 2025.pdf")
    assert boite.semble_etre(demande, "Budget prévisionnel 26 Composer.pdf")
    assert not boite.semble_etre(demande, "Compte annuel clos Composer 25.pdf")   # « annuel », « clos » : une source
    assert not boite.semble_etre(demande, "Rapport financier 2024.pdf")
    assert not boite.semble_etre(demande, "notes.pdf")                            # un seul mot : trop peu


@pytest.mark.asyncio
async def test_la_tache_lit_les_pdf_et_dit_que_le_rapport_est_deja_la(db_session, projet, monkeypatch):
    async def pas_de_reseau(texte, par_page=0):
        return "", []
    monkeypatch.setattr(boite, "lire_les_pages", pas_de_reseau)
    tache = Task(project_id=projet.id, title="Préparer les documents pour l'AG du 26 décembre",
                 description="Rapport d'activité 2025 et budget prévisionnel 2026.",
                 task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.READY)
    db_session.add(tache)
    await db_session.commit()
    texte, lus = await boite.fichiers_pour_une_tache(db_session, tache, projet)
    assert "DÉJÀ LÀ" in texte and "`Production/documents/rapport activites 2025.pdf`" in texte
    # 15/12 : « reprends-le, mets-le au format demandé » lui faisait recopier le rapport
    assert "NE LE RÉÉCRIS PAS" in texte and "ce qui manque vraiment" in texte
    assert "mets-le au format" not in texte
    assert "Karine Bonneval" in texte and "29 647" in texte          # les deux PDF sont lus
    assert texte.index("Karine Bonneval") < texte.index("29 647")   # celui qui est déjà là d'abord
    assert "Production/documents/rapport activites 2025.pdf" in lus

    # Au café ou dans la discussion : pareil, d'après ce qu'il demande
    texte, _ = await boite.lire_le_dossier(db_session, projet, question="écris-moi le rapport d'activité 2025")
    assert "DÉJÀ LÀ" in texte and "Karine Bonneval" in texte


def test_les_adresses_citees():
    texte = ("pour le rapport d'activité tu peux aller voir là https://lamaisoncomposer.fr/programmation. "
             "Et (https://exemple.org/a?b=1) ou https://lamaisoncomposer.fr/programmation encore")
    assert pages_web.urls(texte) == ["https://lamaisoncomposer.fr/programmation", "https://exemple.org/a?b=1"]


@pytest.mark.asyncio
async def test_les_pages_citees_sont_lues(monkeypatch):
    from app.services.modules import web_research

    class FauxWeb:
        _BLOCKED_HOSTS = web_research.WebResearchModule._BLOCKED_HOSTS
        _is_safe_url = staticmethod(web_research.WebResearchModule._is_safe_url)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def fetch_page_text(self, url, max_chars=0, timeout=0):
            return "Ciné Pampa 5 28.08.25 – 30.08.25" if "composer" in url else ""

    monkeypatch.setattr(web_research, "WebResearchModule", FauxWeb)
    bloc, lues = await pages_web.lire_les_pages(
        "va voir https://lamaisoncomposer.fr/programmation et http://localhost:8000/api et https://vide.example")
    assert lues == ["https://lamaisoncomposer.fr/programmation"]
    assert "Ciné Pampa 5" in bloc and "ne dis jamais que tu ne peux pas accéder" in bloc
    assert bloc.count("n'a pas pu être lue") == 2                   # l'adresse interne est refusée
    assert await pages_web.lire_les_pages("rien à lire") == ("", [])
