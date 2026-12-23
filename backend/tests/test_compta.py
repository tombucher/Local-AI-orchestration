"""24/12 : l'outil de compta dépose « Compta 2026.md » dans le dossier d'un projet. La
compta calcule, l'orchestrateur cite : jamais un chiffre recopié par le modèle.
Tous les noms et montants d'ici sont inventés."""

import pytest

from app.models.project import Project
from app.models.task import Task, TaskStatus, TaskType
from app.services import boite_projets as boite
from app.services import compta
from app.services import project_folders as pf
from tests.test_assistant_conversation import _projet, faux, parler, resume, sans_ollama, tour  # noqa: F401

FICHE = """# Compta 2031

Mise à jour : 24 décembre 2031 à 00:17
Statut : PROVISOIRE : 3 écritures à vérifier, 1 pièces non lues

Fiche écrite par l'outil de comptabilité, ne pas la modifier. Citer ces chiffres tels quels.

| | Montant |
|---|---:|
| Total des charges | 1 500,50 € |
| Total des produits | 1 200,00 € |
| Déficit | 300,50 € |

## Par projet

| Projet | Charges | Produits | Résultat |
|---|---:|---:|---:|
| Concert Alpha | 100,50 € | 0,00 € | -100,50 € |
| Concert Beta | 400,00 € | 0,00 € | -400,00 € |
| FESTIVAL6 | 1 000,00 € | 1 200,00 € | 200,00 € |

## Charges par compte

| Compte | Libellé | Montant |
|---|---|---:|
| 604 | Prestations | 1 500,50 € |
"""
VERIFIEE = FICHE.replace("PROVISOIRE : 3 écritures à vérifier, 1 pièces non lues",
                         "Toutes les pièces du dossier sont lues, aucune alerte en attente")


def test_la_fiche_se_lit():
    f = compta.lire(FICHE, "2031")
    assert (f.maj, f.a_verifier, f.charges, f.produits) == ("24 décembre 2031", 4, 1500.5, 1200)
    assert f.projets[2] == ("FESTIVAL6", 1000, 1200)
    assert not compta.lire(VERIFIEE, "2031").provisoire


@pytest.mark.parametrize("avant, apres", [
    ("| Déficit | 300,50 € |", "| Déficit | 30,50 € |"),              # le résultat ne tombe pas juste
    ("| Concert Beta | 400,00 €", "| Concert Beta | 40,00 €"),        # les projets ne font pas le total
    ("Statut : PROVISOIRE", "État : PROVISOIRE"),                     # on ne sait plus si c'est vérifié
    ("| Total des produits | 1 200,00 € |\n", ""),
])
def test_une_fiche_douteuse_est_ignoree(avant, apres):
    assert avant in FICHE and compta.lire(FICHE.replace(avant, apres), "2031") is None


@pytest.mark.parametrize("texte, attendu", [
    ("où en est la compta ?", ["1 500,50 € de charges", "déficit de 300,50 €", "4 pièces à vérifier"]),
    ("combien on a dépensé cette année ?", ["1 500,50 €"]),
    ("combien a coûté le festival 6 ?", ["**FESTIVAL6** : 1 000 € de charges, 1 200 € de produits"]),
    ("combien ont coûté les concerts ?", ["Concert Alpha", "Concert Beta"]),
    ("où en est la compta 2030 ?", ["pas de fiche de compta pour 2030"]),
])
def test_le_code_cite_la_fiche(texte, attendu):
    message = compta.dire(texte, [compta.lire(FICHE, "2031")])
    assert message and all(a in message for a in attendu), message
    assert ("provisoires" in message) == ("2030" not in message)


@pytest.mark.parametrize("texte", [
    "demain je fais ma compta",
    "combien ça coûte ?",
    "combien coûte un hébergement ?",
    "combien la compta compte-t-elle pour les transports ?",   # pas un projet : au modèle, fiche en main
    "fais le point sur la compta",
    "où en est le site de la mairie ?",
])
def test_le_reste_n_est_pas_pour_la_fiche(texte):
    assert compta.dire(texte, [compta.lire(FICHE, "2031")]) is None


@pytest.fixture
async def chez(client, auth_headers, db_session, tmp_path, monkeypatch):
    monkeypatch.setattr(pf.settings, "PROJECTS_MOUNT", str(tmp_path))
    dossier = tmp_path / "Projets" / "Bureau"
    dossier.mkdir(parents=True)
    (dossier / "Bureau.md").write_text("# Bureau\n", encoding="utf-8")
    (dossier / "Compta 2031.md").write_text(FICHE, encoding="utf-8")
    pid = await _projet(client, auth_headers, db_session, "Bureau", resume())
    projet = await db_session.get(Project, pid)
    projet.source_path = "Projets/Bureau/Bureau.md"
    await db_session.commit()
    return projet, dossier


@pytest.mark.asyncio
async def test_le_cafe_montre_la_compta_et_repond_sans_modele(client, auth_headers, chez, faux):
    projet, dossier = chez
    voir = (await client.get("/api/v1/assistant/reperes", headers=auth_headers)).json()["a_voir"]
    assert [(r["type"], r["id"], r["titre"]) for r in voir] == [("projet", projet.id, "Compta 2031 : 4 pièces à vérifier")]
    reponse = (await parler(client, auth_headers, "où en est la compta ?")).json()["fil"][-1]
    assert "1 500,50 €" in reponse["texte"] and reponse["liens"][0]["id"] == projet.id
    reponse = (await parler(client, auth_headers, "qu'est-ce qui m'attend ?")).json()["fil"][-1]
    assert "4 pièces à vérifier" in reponse["texte"]
    assert faux.appels == []

    # Une question plus fine : le modèle répond, la fiche sous les yeux
    faux.reponses.append(tour("Les prestations font 1 500,50 €."))
    await parler(client, auth_headers, "fais le point sur la compta, surtout les prestations")
    assert "| 604 | Prestations | 1 500,50 € |" in faux.appels[-1]["messages"][0]["content"]

    # Tout est vérifié, ou plus de fiche : plus rien à voir
    (dossier / "Compta 2031.md").write_text(VERIFIEE, encoding="utf-8")
    assert (await client.get("/api/v1/assistant/reperes", headers=auth_headers)).json()["a_voir"] == []
    (dossier / "Compta 2031.md").unlink()
    assert (await client.get("/api/v1/assistant/reperes", headers=auth_headers)).json()["a_voir"] == []


@pytest.mark.asyncio
async def test_un_rapport_d_une_autre_annee_ne_recoit_pas_la_fiche(chez, db_session):
    projet, _ = chez
    async def lus(titre):
        t = Task(project_id=projet.id, title=titre, description="", task_type=TaskType.DOCUMENT_WRITING,
                 status=TaskStatus.CREATED)
        db_session.add(t)
        await db_session.commit()
        return (await boite.fichiers_pour_une_tache(db_session, t, projet))[1]
    assert "Compta 2031.md" in await lus("Rapport financier 2031")
    assert "Compta 2031.md" in await lus("Point sur les dépenses")
    assert "Compta 2031.md" not in await lus("Rapport financier 2030")


def test_un_document_qui_cite_une_compta_provisoire_le_dit():
    fiches = [compta.lire(FICHE, "2031")]
    cite = "| Charges | 1 500,50 € |\n| Produits | 1 200 € |"
    assert "4 pièces à vérifier" in compta.chiffres_provisoires(cite, fiches, "Rapport financier 2031")[0]
    assert compta.chiffres_provisoires(cite, fiches, "Rapport financier 2030") == []
    assert compta.chiffres_provisoires("Location : 80 €", fiches, "Rapport 2031") == []
    assert compta.chiffres_provisoires(cite, [compta.lire(VERIFIEE, "2031")], "Rapport 2031") == []


def test_la_fiche_de_compta_n_est_pas_un_projet(tmp_path):
    (tmp_path / "Compta 2031.md").write_text(FICHE, encoding="utf-8")
    assert pf.pick_project_file(tmp_path) is None
    (tmp_path / "Vie du bureau.md").write_text("# Vie du bureau\n", encoding="utf-8")
    assert pf.pick_project_file(tmp_path).name == "Vie du bureau.md"


def test_des_pieces_verifiees_sans_recettes_restent_provisoires():
    """24/12 : 0 pièce à vérifier, mais les relevés bancaires pas encore importés : le café
    annonçait un déficit sans aucune réserve."""
    sans_recettes = VERIFIEE.replace("| Total des produits | 1 200,00 € |", "| Total des produits | 0,00 € |") \
        .replace("| Déficit | 300,50 € |", "| Déficit | 1 500,50 € |").replace("| 1 200,00 € | 200,00 € |", "| 0,00 € | -1 000,00 € |")
    message = compta.dire("où en est la compta ?", [compta.lire(sans_recettes, "2031")])
    assert "provisoires" in message and "presque aucune recette" in message
    # La compta peut le dire elle-même dans son statut
    dit = FICHE.replace("3 écritures à vérifier, 1 pièces non lues", "0 écritures à vérifier, 0 pièces non lues, relevé bancaire non importé")
    assert compta.lire(dit, "2031").reserves == ["relevé bancaire non importé"]
