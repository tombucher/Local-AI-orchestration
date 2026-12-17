"""17/12 : deux gros PDF ne doivent plus évincer les petits documents essentiels."""
from app.services.project_documents import _parts_equitables, MAX_CHARS_PER_DOCUMENT


def test_les_petits_documents_passent_en_entier():
    # Cas du CERFA Composer : formulaire, notice, consigne, présentation, budget
    longueurs = [17505, 8750, 1880, 1889, 537]
    parts = _parts_equitables(longueurs, 24000)
    assert parts[2:] == [1880, 1889, 537]
    assert parts[1] == 8750
    assert parts[0] == 24000 - sum(longueurs[1:])
    assert sum(parts) <= 24000


def test_budget_partage_entre_gros_documents():
    parts = _parts_equitables([50000, 50000, 50000], 24000)
    assert parts == [8000, 8000, 8000]


def test_plafond_par_document():
    assert _parts_equitables([40000], 24000) == [MAX_CHARS_PER_DOCUMENT]
