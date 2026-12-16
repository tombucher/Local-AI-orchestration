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
