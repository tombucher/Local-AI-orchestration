"""
Les documents de l'AG (23/12) : un vrai cas, inutilisable, et ce qui le corrige.

Tom veut « que tous les documents soient prêts ». Il a reçu un état des lieux où
les corrections empilaient un rapport financier et un budget aux totaux faux, avec
« voir BLOC APRÈS 13 » dans le texte, un samedi appelé vendredi, et un « vasy »
resté sans effet.
"""

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.api.v1 import tasks as routes_taches
from app.models.task import Task, TaskStatus, TaskType
from app.services import assistant_conversation as conversation
from app.services import boite_projets as boite
from app.services import budget_revise
from app.services import documents_a_part
from app.services.controles import (
    commencer_au_titre, corriger_les_jours, montants_changes_sans_le_dire, points_a_completer, verifier_les_calculs,
)
from app.services.livrables import appliquer_corrections, documents_a_part as lire_a_part, prompt_correction
from app.services.modules.document_generator import DocumentGeneratorModule
from app.services.project_export import _texte_du_document
from tests.test_assistant_conversation import _projet, faux, parler, resume, sans_ollama, tour  # noqa: F401

BUDGET_FAUX = """# Budget prévisionnel 2026

| Poste | Avant | Version corrigée |
|---|---|---|
| **CHARGES** | | |
| 601 — Achats | 8 000 € | 5 000 € |
| 64 — Charges de personnel | 26 000 € | 26 000 € |
| 6516 — Droits d'auteur | 26 000 € | 16 000 € |
| 65 — Autres charges | 1 500 € | 1 500 € |
| **Total des charges** | **35 500 €** | **22 500 €** |
| **PRODUITS** | | |
| 70 — Ventes | 13 000 € | 13 000 € |
| 74 — Subventions | 22 500 € | 9 500 € |
| — Département | 7 000 € | 7 000 € |
| — ~~DRAC~~ | ~~15 000 €~~ | 0 € |
| — Fonds de dotation | 500 € | 15 000 € |
| **Total des produits** | **35 500 €** | **22 500 €** |
"""


# ------------------------------------------------------------------ calculs --

def test_un_total_faux_et_des_sous_lignes_trop_grandes():
    erreurs = verifier_les_calculs(BUDGET_FAUX)
    assert any("Total des charges" in e and "22 500 €" in e and "32 500 €" in e for e in erreurs)
    assert any("74 — Subventions" in e and "22 000 €" in e for e in erreurs)
    assert not any("« Avant »" in e for e in erreurs)   # cette colonne tombe juste


def test_ce_qui_tombe_juste_ne_declenche_rien():
    texte = """## Fonctionnement
| CHARGES | Montant | PRODUITS | Montant |
|---|---|---|---|
| 60 – Achats | 2 500 € | 70 – Ventes | 3 000 € |
| Matières | 2 000 € | Concerts | 3 000 € |
| Costumes | 500 € | | |
| 64 – Personnel | 1 500 € | 74 – Subventions | 1 000 € |
| TOTAL DES CHARGES | 4 000 € | TOTAL DES PRODUITS | 4 000 € |

## Devis
| Lot | Qté | Prix |
|---|---|---|
| Acompte 30 % | 1 | 300 € |
| Solde | 1 | 700 € |
| Total HT | | 1 000 € |
| TVA 10 % | | 100 € |
| Total TTC | | 1 100 € |
"""
    assert verifier_les_calculs(texte, equilibre=True) == []


def test_un_budget_qu_il_veut_equilibre():
    texte = """## Budget prévisionnel 2026
| Poste | Montant |
|---|---|
| 60 — Achats | 100 € |
| Total des charges | 100 € |
| 70 — Ventes | 120 € |
| Total des produits | 120 € |
| Excédent | 50 € |
"""
    assert any("équilibré" in e for e in verifier_les_calculs(texte, equilibre=True))
    sans = verifier_les_calculs(texte)
    assert len(sans) == 1 and "produits − charges = 20 €" in sans[0]


def test_un_tableau_de_resultat_n_est_pas_une_addition():
    texte = """## Résultat
| | Montant |
|---|---|
| Total des produits | 52 000 € |
| Total des charges | 46 500 € |
| Excédent | 5 500 € |
"""
    assert verifier_les_calculs(texte) == []


def test_l_erreur_dit_ou_chercher():
    texte = """## Charges
| Poste | Montant |
|---|---|
| 60 – Achats | 8 000 € |
| 64 – Charges de personnel | 26 000 € |
| dont 641 – Rémunération | — |
| 6516 – Droits d'auteurs | 16 000 € |
| 65 – Autres charges | 1 500 € |
| Total des charges | 25 500 € |
"""
    erreur, = verifier_les_calculs(texte)
    assert "« 64 – Charges de personnel » indique 26 000 € mais son détail fait 16 000 €" in erreur


def test_un_montant_change_en_silence():
    source = ("=== Production/documents/Budget 26.pdf ===\n61 - Services 7 000 €\n613 - Locations 2 400 €\n616 - Assurance 2 200 €\n"
              "623 - Publicité 3 100 €\n70 - Ventes 13 000 €\n75 - Autres produits 13 000 €\n756 - Cotisations 500 €\n"
              "758 - Dons 12 500 €\n")
    texte = """Publicité : de 3 100 € à 1 200 €.

| Poste | Montant |
|---|---|
| 61 – Services | 7 000 € |
| dont 613 – Locations | 2 400 € |
| dont 616 – Assurance | 2 200 € |
| 623 – Publicité | 1 200 € |
| 70 – Ventes | 13 000 € |
| 75 – Autres produits | 12 000 € |
| 756 – Cotisations | 500 € |
| 758 – Dons | 11 500 € |
"""
    erreur, = montants_changes_sans_le_dire(texte, source)   # la publicité est annoncée, le poste 75 suit ses comptes
    assert "758 – Dons" in erreur and "12 500 €" in erreur and "Budget 26.pdf" in erreur
    assert montants_changes_sans_le_dire(texte, source.replace("Budget 26.pdf", "Budget 26.md (écrit par l'outil)")) == []
    assert montants_changes_sans_le_dire(texte, None) == []


def test_le_jour_de_la_semaine_se_calcule():
    jour = date(2026, 12, 23)
    assert corriger_les_jours("le vendredi 26 décembre 2026", jour) == "le samedi 26 décembre 2026"
    assert corriger_les_jours("### Vendredi 26 décembre", jour) == "### Samedi 26 décembre"
    assert corriger_les_jours("mercredi 23 décembre 2026", jour) == "mercredi 23 décembre 2026"
    assert corriger_les_jours("la convocation dit « vendredi 26 décembre 2026 »", jour).endswith("« vendredi 26 décembre 2026 »")
    assert corriger_les_jours("vendredi 20 septembre", jour) == "vendredi 20 septembre"   # trop loin : année inconnue


def test_pas_de_notes_avant_le_titre():
    assert commencer_au_titre("`Budget.pdf` — déjà déposé.\n\n---\n\n# Budget 2026\nx") == "# Budget 2026\nx"
    assert commencer_au_titre("Bonjour,\n\nMon mail.") == "Bonjour,\n\nMon mail."


def test_les_points_a_completer():
    assert points_a_completer("# R\n\n## À compléter par toi\n\n- [À COMPLÉTER : l'heure de l'AG]\n- le lieu\n\n## Suite\n- x") \
        == ["l'heure de l'AG", "le lieu"]
    assert points_a_completer("Heure : [À COMPLÉTER : heure]") == ["heure"]
    assert points_a_completer("# Rien") == []


# ----------------------------------------------------------- numéros de blocs --

def test_les_numeros_de_blocs_ne_sortent_pas():
    blocs = ["# Point", "## Statut\nx", "## Fin\ny"]
    texte = appliquer_corrections(blocs, "@@ BLOC 2\n## Statut\nvoir BLOC APRÈS 3, puis BLOC 3, tableau au BLOC APRÈS 3\n"
                                         "@@ APRÈS 3\n## Rapport financier\nz")
    assert "BLOC" not in texte
    assert "voir « Rapport financier », puis « Fin », tableau à « Rapport financier »" in texte


# ------------------------------------------------ contrôle dans la rédaction --

@pytest.mark.asyncio
async def test_le_modele_corrige_ses_additions(monkeypatch):
    module = DocumentGeneratorModule.__new__(DocumentGeneratorModule)
    appels = []
    juste = BUDGET_FAUX.replace("| 16 000 € |", "| dans 64 |").replace("**22 500 €** |\n| **PRODUITS", "**32 500 €** |\n| **PRODUITS") \
        .replace("| 9 500 € |", "| 22 500 € |").replace("| 13 000 € | 13 000 € |", "| 13 000 € | 10 000 € |") \
        .replace("**35 500 €** | **22 500 €** |\n", "**35 500 €** | **32 500 €** |\n")

    def faux_llm(prompt, model, max_tokens, system=None):
        appels.append(prompt)
        return BUDGET_FAUX if len(appels) == 1 else "@@ BLOC 1\n" + juste

    monkeypatch.setattr(module, "_generate_with_llm", faux_llm)
    suivi = {}
    doc = await module.write_deliverable(project_name="P", project_description=None, brief="Budget", plan=[],
                                         documents=None, upstream=None, model="m", suivi=suivi)
    assert len(appels) == 2 and "elles sont exactes" in appels[1] and "32 500 €" in appels[1]
    assert suivi["erreurs"] == [] and "32 500 €" in doc


@pytest.mark.asyncio
async def test_ce_qui_reste_faux_est_signale(monkeypatch):
    module = DocumentGeneratorModule.__new__(DocumentGeneratorModule)
    monkeypatch.setattr(module, "_generate_with_llm", lambda **k: BUDGET_FAUX if "Écris le document" in k["prompt"] else "je ne sais pas")
    suivi = {}
    doc = await module.write_deliverable(project_name="P", project_description=None, brief="Budget", plan=[],
                                         documents=None, upstream=None, model="m", suivi=suivi)
    assert doc.strip() == BUDGET_FAUX.strip() and len(suivi["erreurs"]) >= 2


# --------------------------------------------------------- documents à part --

def test_lire_les_documents_demandes():
    reste, docs = lire_a_part("- la DRAC → l'enlever\nDOCUMENT À PART : Rapport financier 2025 | commenter les comptes\n"
                              "- **DOCUMENT À PART** : « Budget prévisionnel 2026 » | sans DRAC ni COMCOM")
    assert reste == "- la DRAC → l'enlever"
    assert docs == [{"titre": "Rapport financier 2025", "consigne": "commenter les comptes"},
                    {"titre": "Budget prévisionnel 2026", "consigne": "sans DRAC ni COMCOM"}]
    p = prompt_correction(brief="b", feedback="f", blocs=["# A"], a_part=docs)
    assert "- Rapport financier 2025" in p and "Ne les écris pas ici" in p


@pytest.mark.asyncio
async def test_un_document_demande_est_une_tache(client, auth_headers, db_session):
    projet = await _projet(client, auth_headers, db_session, "Administratif", resume())
    origine = Task(project_id=projet, title="Point", task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.COMPLETED,
                   generated_code="# Point", user_notes="sans la DRAC")
    db_session.add(origine)
    await db_session.flush()
    demandes = [{"titre": "Rapport financier 2025", "consigne": "commenter"}]
    crees = await documents_a_part.creer(db_session, origine, demandes, origine.user_notes)
    assert [t.title for t in crees] == ["Rapport financier 2025"]
    assert "sans la DRAC" in crees[0].description and crees[0].status == TaskStatus.READY
    assert await documents_a_part.creer(db_session, origine, demandes) == []   # pas de doublon
    assert await routes_taches._documents_a_suivre(db_session, origine) == [crees[0].id]
    origine.status = TaskStatus.FAILED   # l'échec du premier ne bloque pas les autres
    assert await routes_taches._documents_a_suivre(db_session, origine) == [crees[0].id]
    crees[0].generated_code = "# Rapport financier 2025\n\nTexte."
    assert _texte_du_document(crees[0]) == "# Rapport financier 2025\n\nTexte.\n"   # un seul titre


# ---------------------------------------------------------------- le café --

@pytest.fixture
def generations(monkeypatch):
    lancees = []

    async def note(task_id):
        lancees.append(task_id)
    monkeypatch.setattr(routes_taches, "_generate_code_background", note)
    return lancees


@pytest.mark.asyncio
async def test_vasy_lance_les_documents_annonces(client, auth_headers, db_session, faux, generations):  # noqa: F811
    projet = await _projet(client, auth_headers, db_session, "Administratif", resume())
    db_session.add(Task(project_id=projet, title="Point sur l'AG", task_type=TaskType.DOCUMENT_WRITING,
                        status=TaskStatus.COMPLETED, user_notes="baisse la publicité et les droits d'auteur"))
    await db_session.commit()
    faux.reponses = [tour("Il manque deux documents, je les écris ?", intention="agir", action_ia={
        "projet_id": projet, "titre": "Les documents de l'AG", "consigne": "Les écrire", "relecture_min": 20,
        "documents": [{"titre": "Rapport financier 2025", "consigne": "Depuis les comptes"},
                      {"titre": "Budget prévisionnel 2026", "consigne": "Équilibré"}]})]
    r = (await parler(client, auth_headers, "je veux que tous les documents de l'AG soient prêts")).json()
    assert r["fil"][-1]["action"]["a_ecrire"] == ["Rapport financier 2025", "Budget prévisionnel 2026"]

    r = await parler(client, auth_headers, "vasy")
    assert r.status_code == 200 and len(faux.appels) == 1   # pas de nouvel appel au modèle
    fil = r.json()["fil"]
    assert "2 documents" in fil[-1]["texte"]
    documents = next(m["action"] for m in fil if m.get("action"))["documents"]
    assert [d["titre"] for d in documents] == ["Rapport financier 2025", "Budget prévisionnel 2026"]
    assert generations == [documents[0]["tache_id"]] and documents[0]["statut"] == "generating"
    for d in documents:   # ce qu'il avait répondu sous un autre document du projet les suit
        tache = await db_session.get(Task, d["tache_id"])
        assert "baisse la publicité" in tache.description


@pytest.mark.asyncio
async def test_vasy_apres_une_proposition_sans_bouton(client, auth_headers, db_session, faux, generations):  # noqa: F811
    projet = await _projet(client, auth_headers, db_session, "Administratif", resume())
    faux.reponses = [tour("Je t'écris le rapport financier : tu me dis Vas-y ?"),
                     tour("C'est parti.", intention="agir", action_ia={
                         "projet_id": projet, "titre": "Rapport financier 2025", "consigne": "L'écrire",
                         "relecture_min": 10, "documents": []})]
    await parler(client, auth_headers, "le rapport financier n'est pas fait")
    fil = (await parler(client, auth_headers, "vasy")).json()["fil"]
    assert len(generations) == 1 and "Je m'y mets" in fil[-1]["texte"]   # sans redemander


@pytest.mark.asyncio
async def test_le_cafe_trouve_le_projet_sans_son_nom(client, auth_headers, db_session):
    admin = await _projet(client, auth_headers, db_session, "Administratif", resume())
    await _projet(client, auth_headers, db_session, "Colorpicker", resume())
    db_session.add(Task(project_id=admin, title="Préparer les documents de l'AG du 26 décembre",
                        task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.COMPLETED))
    await db_session.commit()
    await _projet(client, auth_headers, db_session, "Bulletin « Par Cheux Nous »", resume())
    projets = [p for p in (await db_session.execute(select(boite.Project))).unique().scalars().all()]
    trouves = await boite.projet_par_le_contenu(db_session, "faire le point sur mon assemblée générale", projets)
    assert [p.name for p in trouves] == ["Administratif"]
    assert boite.projets_evoques("je ne me souviens pas où nous en sommes", projets) == []
    assert await boite.projet_par_le_contenu(db_session, "je suis fatigué ce matin", projets) == []


def test_repondre_a_une_question_du_document():
    def tache(titre, texte):
        return Task(title=titre, task_type=TaskType.DOCUMENT_WRITING, status=TaskStatus.COMPLETED, generated_code=texte)
    rapport = tache("Rapport financier 2025", "# R\n\n## À compléter par toi\n- le nom de l'expert comptable")
    budget = tache("Budget prévisionnel 2026", "# B")
    travaux = [rapport, budget]
    assert conversation.a_reprendre("l'expert comptable s'appelle Mme Roux", travaux) is rapport
    assert conversation.a_reprendre("corrige le budget prévisionnel, il manque les ventes", travaux) is budget
    assert conversation.a_reprendre("je voudrais faire le point sur le rapport financier 2025", travaux) is None
    assert conversation.a_reprendre("demain j'ai cours toute la journée", travaux) is None


def test_le_point_s_ecrit_en_lignes():
    assert conversation.en_lignes("Voici :  - Rapport 2025 : prêt. - Budget 2026 : à écrire. On y va ?") \
        == "Voici :\n- Rapport 2025 : prêt.\n- Budget 2026 : à écrire.\n\nOn y va ?"
    assert conversation.en_lignes("Un café - noir : oui") == "Un café - noir : oui"


def test_un_oui_n_est_pas_un_merci():
    assert all(conversation.dit_oui(t) for t in ("vasy", "Vas-y !", "ok", "oui vas y"))
    assert not any(conversation.dit_oui(t) for t in ("merci", "oui mais pas le budget", "", "non"))


# ------------------------------------------------------------- le PDF en colonnes --

class PageDeComptes:
    """Les morceaux d'un compte en deux colonnes, dans l'ordre où le PDF les donne."""
    LIGNES = [("COMPTE ANNUEL", 0, 200), ("CHARGES", 40, 180), ("PRODUITS", 300, 180),
              ("60 - Achats", 10, 160), ("100 €", 150, 160), ("70 - Ventes", 250, 160), ("50 €", 400, 160),
              ("61 - Services", 10, 140), ("20 €", 150, 140), ("74 - Subventions", 250, 140), ("70 €", 400, 140),
              ("618 - Documentation", 10, 120), ("(Détailler...)", 250, 120), ("70 €", 400, 120),
              ("64 - Personnel", 10, 100), ("75 - Autres", 250, 100),
              ("TOTAL DES CHARGES", 10, 80), ("120 €", 150, 80), ("TOTAL DES PRODUITS", 250, 80), ("120 €", 400, 80)]

    def extract_text(self, visitor_text=None):
        for t, x, y in self.LIGNES:
            if visitor_text:
                visitor_text(t, [1, 0, 0, 1, x, y], [1, 0, 0, 1, 0, 0], None, 10)
        return " ".join(t for t, _, _ in self.LIGNES)


def test_charges_et_produits_ne_se_melangent_plus():
    texte = boite._page_de_comptes(PageDeComptes())
    charges, produits = texte.split("COLONNE DES PRODUITS")
    assert "618 - Documentation\n" in charges and "(Détailler...) 70 €" in produits
    assert "TOTAL DES CHARGES 120 €" in charges and "TOTAL DES PRODUITS 120 €" in produits


# ------------------------------------------------------- le budget, par le code --

BUDGET_DEPOSE = """=== Production/documents/Budget prévisionnel 26.pdf (sur son Mac) ===
BUDGET PRÉVISIONNEL

COLONNE DES CHARGES
60 - Achats 8 000 €
601 - Achats matières et fournitures 6 000 €
606 - Autres fournitures 2 000 €
61 - Services extérieurs 5 000 €
616 - Assurance 5 000 €
62 - Autres services extérieurs 9 000 €
623 - Publicité, publication 3 100 €
625 - Déplacements, missions 5 900 €
64 - Charges de personnel 20 000 €
641 - Rémunération des personnels
6516 - Droits d'auteurs et de reproduction 20 000 €
65 - Autres charges de gestion courante 1 000 €
TOTAL DES CHARGES 43 000 €

COLONNE DES PRODUITS
70 - Vente de produits finis 12 000 €
74 - Subventions d'exploitation(2) 18 000 €
Ministère de la culture (DRAC, DGCA...) 10 000 €
Conseil(s) Régional(aux) :
(Détailler...) 1 000 €
Conseil(s) Départemental(aux) :
(Détailler...) 5 000 €
(Détailler...)
Communes, communautés de communes :
(Détailler...) 2 000 €
75 - Autres produits de gestion courante 13 000 €
756 - Cotisations 500 €
758 - Dons manuels - Mécénat 12 500 €
TOTAL DES PRODUITS 43 000 €
"""
SA_DEMANDE = ("Budget prévisionnel 2026\n\nil faut enlever les deux subventions de la DRAC et de la COMCOM, les budgets doivent "
              "être équilibré. Les cotisations 2025 c'est 210€. tu peux répartir en enlevant de la publicité et aussi des droits "
              "d'auteur tu peux aussi enlever dans une moindre mesure un peu de autres fournitures et de achats matières et fournitures.")


def _revision(budget, *changements, equilibre=True):
    numeros = {budget.lignes[i].libelle.split(" ")[0]: n for n, i in enumerate(budget.feuilles(), 1)}
    return budget_revise.Revision(equilibre=equilibre, changements=[
        budget_revise.Changement(ligne=numeros[l], ses_mots=m, action=a, montant=v, un_peu=p) for l, m, a, v, p in changements])


CE_QU_IL_DIT = [("Ministère", "retirer DRAC".replace("retirer", "enlever"), "retirer", 0, False),
                ("Communes,", "enlever COMCOM", "retirer", 0, False),
                ("Publicité,", "enlevant de la publicité", "baisser", 0, False),
                ("Droits", "enlevant droits d'auteur", "baisser", 0, False),
                ("Assurance", "un peu de autres fournitures", "baisser", 0, True),   # mauvais numéro
                ("Achats", "achats matières et fournitures", "baisser", 0, True)]


def test_le_code_equilibre_le_budget():
    budget = budget_revise.trouver(BUDGET_DEPOSE, SA_DEMANDE)
    assert budget_revise.appliquer(budget, _revision(budget, *CE_QU_IL_DIT), SA_DEMANDE)
    assert budget.total("charges") == budget.total("produits") == 31000
    par_nom = {l.libelle: l for l in budget.lignes}
    assert par_nom["Assurance"].montant == 5000 and par_nom["Autres fournitures"].montant < 2000
    baisse = lambda n: 1 - par_nom[n].montant / par_nom[n].depart   # noqa: E731
    assert baisse("Droits d'auteurs et de reproduction") > 2 * baisse("Achats matières et fournitures") > 0
    assert par_nom["Dons manuels - Mécénat"].montant == 12500
    texte = budget_revise.tableaux(budget)
    assert "Conseil Départemental | 5 000 €" in texte
    assert verifier_les_calculs(texte, equilibre=True) == [] and "DRAC" not in texte.split("## Ce qui change")[0]


def test_ce_qu_il_n_a_pas_demande_ne_bouge_pas():
    budget = budget_revise.trouver(BUDGET_DEPOSE, SA_DEMANDE)
    inventes = [("Cotisations", "cotisations", "montant", 2400, False), ("Déplacements,", "réduire les déplacements", "baisser", 0, False)]
    assert not budget_revise.appliquer(budget, _revision(budget, *inventes), SA_DEMANDE)
    assert budget.total("produits") == 43000


def test_une_reponse_douteuse_du_modele_est_ecartee():
    budget = budget_revise.trouver(BUDGET_DEPOSE, SA_DEMANDE)
    verbes = [(l, "enlever", "retirer", 0, False) for l, *_ in CE_QU_IL_DIT]          # ne nomme aucune ligne
    assert not budget_revise.appliquer(budget, _revision(budget, *verbes), SA_DEMANDE)
    budget = budget_revise.trouver(BUDGET_DEPOSE, SA_DEMANDE)
    assert not budget_revise.appliquer(budget, _revision(budget, *CE_QU_IL_DIT[:2]), SA_DEMANDE)   # pas d'équilibre
    assert budget.sans_piste and budget.a_trouver == 12000
    assert "quelles lignes de charges baisser de 12 000 €" in budget_revise.consigne(budget)
    budget = budget_revise.trouver(BUDGET_DEPOSE, SA_DEMANDE)
    retirer = [(l, m, "retirer", v, p) for l, m, a, v, p in CE_QU_IL_DIT[2:]]          # « un peu » n'est pas « tout »
    budget_revise.appliquer(budget, _revision(budget, *CE_QU_IL_DIT[:3], *retirer), SA_DEMANDE)
    assert {l.libelle: l for l in budget.lignes}["Autres fournitures"].montant > 0


def test_un_budget_mal_lu_n_est_pas_calcule():
    assert budget_revise.trouver(BUDGET_DEPOSE.replace("3 100 €", "9 100 €"), SA_DEMANDE) is None
    assert budget_revise.trouver(BUDGET_DEPOSE.replace("12 000 €", "11 000 €"), SA_DEMANDE) is None
    assert budget_revise.trouver(BUDGET_DEPOSE, "Rapport financier 2025\n\nCommenter les comptes, corrige") is None
    assert budget_revise.trouver(None, SA_DEMANDE) is None


def test_poser_les_tableaux_puis_les_remplacer():
    budget = budget_revise.trouver(BUDGET_DEPOSE, SA_DEMANDE)
    budget_revise.appliquer(budget, _revision(budget, *CE_QU_IL_DIT), SA_DEMANDE)
    texte = budget_revise.poser("# Budget\n\nIntro.\n\n[[TABLEAUX DU BUDGET]]\n\nConclusion.\n\n## Suite\nFin.", budget)
    assert texte.index("Intro.") < texte.index("Total des charges") < texte.index("Conclusion.") < texte.index("## Suite")
    assert budget_revise.poser(texte, budget) == texte          # « Refaire » : remplacés sur place, rien de perdu
    vides = budget_revise.poser("# Budget\n\nIntro.\n\n## Tableau des charges\n\n[[TABLEAUX DU BUDGET]]\n\n---\n\n"
                                "## Tableau des produits\n\n---\n\n## Suite\nFin.", budget)
    double = budget_revise.poser("# Budget\n\n[[TABLEAUX DU BUDGET]]\n\n### Produits\n\nLe budget est équilibré : charges et produits "
                                 "sont égaux.\n\n## Ce qui change par rapport au budget initial\n\n---\n\nLe vote.", budget)
    assert double.count("### Produits") == 1 and "budget initial" not in double and double.rstrip().endswith("---\n\nLe vote.")
    assert "## Tableau des" not in vides and "## Suite\nFin." in vides and "### Produits" in vides
    sans = budget_revise.poser("# Budget\n\nIntro.\n\n| a | b |\n|---|---|\n| c | 3 € |\n\n## Suite\nFin.", budget)
    assert "| c | 3 € |" not in sans and sans.index("Total des produits") < sans.index("## Suite")


@pytest.mark.asyncio
async def test_le_budget_ecrit_autour_des_tableaux_calcules(monkeypatch):
    module = DocumentGeneratorModule.__new__(DocumentGeneratorModule)
    budget = budget_revise.trouver(BUDGET_DEPOSE, SA_DEMANDE)
    revision = _revision(budget, *CE_QU_IL_DIT)

    class Client:
        def chat(self, **k):
            return {"message": {"content": revision.model_dump_json()}}
    module.client = Client()
    recus = []
    monkeypatch.setattr(module, "_generate_with_llm",
                        lambda **k: recus.append(k["prompt"]) or "# Budget prévisionnel 2026\n\nNos choix.\n\n[[TABLEAUX DU BUDGET]]")
    suivi = {}
    doc = await module.write_deliverable(project_name="P", project_description=None, brief=SA_DEMANDE, plan=[],
                                         documents=BUDGET_DEPOSE, upstream=None, model="m", suivi=suivi)
    assert len(recus) == 1 and "N'écris AUCUN tableau" in recus[0]
    assert suivi["erreurs"] == [] and doc.count("**31 000 €**") == 2 and "[[" not in doc
