"""
Projet CPIE (16/12) : 23 tâches annoncées dans la discussion, 18 autres créées.
L'appel qui crée les tâches ne voyait que les 800 premiers caractères de l'annonce.
"""
from app.services.project_analyzer import ProjectAnalyzer

ANNONCE = """Maintenant je vais générer le plan de tâches complet :

GENERATE_TASKS

### 🎨 1. CRÉATION
""" + "\n".join(f"- [ ] Étape de création numéro {i} avec un intitulé assez long" for i in range(12)) + """

### 📄 5. ADMINISTRATIF
- [ ] Rédiger le contrat principal Tom Bücher ↔ CPIE
- [ ] Préparer les conditions générales de vente (CGV)
"""


def test_le_plan_annonce_arrive_en_entier():
    analyzer = ProjectAnalyzer.__new__(ProjectAnalyzer)
    transcript = [{"role": "USER", "content": "prépare les tâches"}, {"role": "ASSISTANT", "content": ANNONCE}]
    assert len(ANNONCE) > 800
    texte = analyzer._summarize_ideation_transcript(transcript)
    assert "PLAN ANNONCÉ" in texte
    assert "- Préparer les conditions générales de vente (CGV)" in texte   # au-delà des 800 caractères
    assert len(ProjectAnalyzer._plan_annonce(transcript)) == 14
    # La suite d'une discussion (1 à 3 tâches) n'en veut pas
    assert "PLAN ANNONCÉ" not in analyzer._summarize_ideation_transcript(transcript, avec_plan=False)


def test_sans_liste_pas_de_plan():
    transcript = [{"role": "ASSISTANT", "content": "Tu veux qu'on commence par quel bloc ?\n- [ ] une seule"}]
    assert ProjectAnalyzer._plan_annonce(transcript) == []


LISTE_RESSERREE = """Voici une liste resserrée, uniquement le volet administratif :

1. **Relire et corriger le devis existant** — identifier les incohérences
2. **Rédiger l'accord de sous-traitance — Développeur** — périmètre, rémunération
3. **Rédiger l'accord de sous-traitance — Prestataire SEO** — document plus léger
4. **Préparer les conditions de paiement** — acompte, échéances
"""


def test_une_liste_numerotee_en_reponse_a_sa_demande():
    transcript = [{"role": "USER", "content": "regénère une liste plus petite"},
                  {"role": "ASSISTANT", "content": LISTE_RESSERREE}]
    plan = ProjectAnalyzer._plan_annonce(transcript, depuis_la_derniere_demande=True)
    assert plan == ["Relire et corriger le devis existant", "Rédiger l'accord de sous-traitance — Développeur",
                    "Rédiger l'accord de sous-traitance — Prestataire SEO", "Préparer les conditions de paiement"]
    # Tom a reparlé depuis : la liste ne répond plus à sa dernière demande
    assert ProjectAnalyzer._plan_annonce(transcript + [{"role": "USER", "content": "et le site ?"}],
                                         depuis_la_derniere_demande=True) == []
    # Une liste numérotée de questions n'est pas un plan
    questions = [{"role": "ASSISTANT", "content": "Avant :\n1. Ton statut ?\n2. Le développeur ?\n3. Le SEO ?"}]
    assert ProjectAnalyzer._plan_annonce(questions) == []


def test_les_taches_hors_de_la_liste():
    plan = ["Relire et corriger le devis existant", "Préparer les conditions de paiement",
            "Rédiger le contrat principal"]
    titres = ["Relire et corriger le devis existant", "Rédiger le contrat de prestation Studio T&D — CPIE",
              "Préparer le plan de gestion de projet et le planning", "Développer les styles CSS du site CPIE"]
    assert ProjectAnalyzer._hors_du_plan(plan, titres) == [
        "Préparer le plan de gestion de projet et le planning", "Développer les styles CSS du site CPIE"]


def test_la_suite_suit_la_liste_annoncee():
    analyzer = ProjectAnalyzer.__new__(ProjectAnalyzer)
    transcript = [{"role": "USER", "content": "regénère une liste plus petite"},
                  {"role": "ASSISTANT", "content": LISTE_RESSERREE}]
    prompt = analyzer._build_prompt_suite(
        {"name": "CPIE", "description": "Site", "task_count": 1, "existing_tasks": [{"title": "Relire et corriger le devis existant", "status": "CREATED"}]},
        transcript, [])
    assert "LISTE ANNONCÉE" in prompt and "- Préparer les conditions de paiement" in prompt
    assert "jamais plus de" not in prompt
