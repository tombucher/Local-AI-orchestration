"""
Les explications inventées (23/12) : chiffres justes, mais des causes et des usages que
rien ne disait, dans un document à lire devant une assemblée. Le code cherche les
passages, n'accepte qu'un retrait, et ne touche jamais un montant.
"""

import json

import pytest

from app.services import affirmations as a
from app.services.modules.document_generator import DocumentGeneratorModule

DOCUMENT = """# Rapport financier

Les ventes baissent en raison du prêt d'une salle. Le festival a été annulé faute de calendrier.

## Charges

- Fournitures : 1 200 € (peinture et bois)
- Publicité : ramenée de 900 € à 400 €, en lien direct avec le festival annulé.
- Honoraires : 500 €, versés à un prestataire de coordination.

| Poste | Montant |
|---|---|
| Fournitures (peinture) | 1 200 € |

La suppression de ce festival a permis de réduire les affiches et les frais de réception.

## À compléter par toi

- Le nom du trésorier, en raison de la signature
"""
SOURCES = ("606 - Fournitures 1 200 €\n623 - Publicité 900 €\nil faut enlever de la publicité pour équilibrer.\n"
           "nous avons annulé le festival faute de calendrier trop distendu.\n" + "Une ligne sans rapport avec le sujet.\n" * 20)


def _e(phrase, sujet, explication, genre="cause"):
    return a.Explication(phrase=phrase, sujet=sujet, explication=explication, genre=genre)


def test_les_phrases_gardent_leur_place():
    liste = a.phrases(DOCUMENT)
    assert all(DOCUMENT[p.debut:p.fin] == p.texte for p in liste)
    textes = [p.texte for p in liste]
    assert textes[:2] == ["Les ventes baissent en raison du prêt d'une salle.", "Le festival a été annulé faute de calendrier."]
    assert not any("|" in t or "trésorier" in t or t.startswith("#") for t in textes)


def test_le_code_trouve_les_passages_et_ecarte_ce_qui_n_est_pas_dans_la_phrase():
    liste = a.phrases(DOCUMENT)
    releve = a.Releve(explications=[
        _e(2, "festival annulé", "faute de calendrier"),
        _e(2, "festival", "à cause de la pluie battante"),            # pas dans la phrase
        _e(99, "rien", "faute de calendrier"),
        _e(3, "fournitures", "soit 1 200 € de dépenses"),             # une addition, vérifiée ailleurs
        _e(4, "publicité", "ramenée :", "usage"),                     # un mot seul n'explique rien
    ])
    trouves = a.dossiers(releve, liste, SOURCES)
    assert len(trouves) == 1
    assert "faute de calendrier trop distendu" in trouves[0].passages[0]
    assert "faute de calendrier trop distendu" in a.prompt_verdicts(trouves)


def test_ses_mots_sont_toujours_compares():
    fichiers = "\n".join(f"Réduction des charges du poste {n} et équilibre du budget associatif voté en réunion publique." for n in range(40))
    sources = fichiers + a.SES_MOTS + "il faut baisser les charges car le budget doit être équilibré"
    liste = a.phrases("Le retrait impose une réduction des charges pour garder l'équilibre du budget.")
    juge, = a.dossiers(a.Releve(explications=[_e(1, "réduction des charges", "pour garder l'équilibre du budget")]), liste, sources)
    assert any("doit être équilibré" in p for p in juge.passages) and len(juge.passages) == 4


def test_ce_qui_est_ecrit_mot_pour_mot_est_confirme_par_le_code():
    sources = "Le fonctionnement reste à la charge des fondateurs (bénévolat, chauffage, électricité, accès internet)."
    liste = a.phrases("Les frais des fondateurs (chauffage, électricité, accès internet) ne figurent pas ici. "
                      "Les affiches des fondateurs (chauffage du hall, électricité de la scène) coûtent cher.")
    vrai, faux = a.dossiers(a.Releve(explications=[
        _e(1, "frais", "(chauffage, électricité, accès internet)", "usage"),
        _e(2, "affiches", "(chauffage du hall, électricité de la scène)", "usage")]), liste, sources)
    assert a.evidente(vrai) and not a.evidente(faux)


def test_une_explication_vraie_un_peu_brodee_est_signalee():
    sources = ("L'an dernier un déficit car nous attendions un paiement pour une prestation, réglé en février 2025.\n"
               "Le soutien au projet d'exposition a été interrompu.")
    liste = a.phrases("Ce déficit s'expliquait par un paiement de prestation réglé en février 2025, grevant le début de l'exercice.\n"
                      "Les droits d'auteur baissent en lien direct avec l'arrêt du projet d'exposition interrompu.")
    vraie, inventee = a.dossiers(a.Releve(explications=[
        _e(1, "déficit", "s'expliquait par un paiement de prestation réglé en février 2025, grevant le début de l'exercice"),
        _e(2, "droits d'auteur", "en lien direct avec l'arrêt du projet d'exposition interrompu")]), liste, sources)
    assert a.dite_en_partie(vraie) and not a.evidente(vraie)
    assert not a.dite_en_partie(inventee)      # le projet est bien arrêté, mais rien n'en fait la cause


def test_une_phrase_garde_son_verbe():
    phrase, = a.phrases("Leur retrait des produits — soit 17 000 € — impose une réduction symétrique des charges.")
    assert not a.reste_une_phrase(phrase, "Leur retrait des produits — soit 17 000 €.")
    puce, = a.phrases("- Honoraires : 500 €, versés à un prestataire de coordination culturelle.")
    assert puce.puce and a.reste_une_phrase(puce, "Honoraires : 500 €.")


def test_retirer_sans_modele():
    assert a.sans_l_explication("Fournitures : 1 200 € (peinture et bois)", "(peinture et bois)") == "Fournitures : 1 200 €"
    assert a.sans_l_explication("Publicité : 400 €, en lien direct avec le festival.", "en lien direct avec le festival") \
        == "Publicité : 400 €."
    assert a.sans_l_explication("Il baisse en raison du prêt, puis remonte.", "en raison du prêt") is None
    assert a.sans_l_explication("Le total, soit 1 200 € de matériel.", "soit 1 200 € de matériel") is None   # un montant


def test_un_retrait_a_moitie_n_en_est_pas_un():
    phrase = "Ce montant correspond aux ventes de l'association : billetterie des festivals, éditions, locations d'espaces."
    explication = "correspond aux ventes de l'association : billetterie des festivals, éditions, locations d'espaces"
    assert not a.retrait_acceptable(phrase, "Ce montant : billetterie des festivals, éditions, locations d'espaces.", [explication])
    assert a.sans_l_explication(phrase, explication) == ""


def test_seul_un_retrait_est_accepte():
    phrase, retirer = "Honoraires : 500 €, versés à un prestataire de coordination.", ["versés à un prestataire de coordination"]
    assert a.retrait_acceptable(phrase, "Honoraires : 500 €.", retirer)
    assert not a.retrait_acceptable(phrase, "Honoraires : 600 €.", retirer)                    # montant changé
    assert not a.retrait_acceptable(phrase, "", retirer)                                       # montant perdu
    assert not a.retrait_acceptable(phrase, "Honoraires : 500 €, versés au graphiste.", retirer)   # mot nouveau
    assert not a.retrait_acceptable(phrase, phrase[:-1], retirer)                              # rien retiré
    assert a.finir("La suppression de ce programme a permis de réduire les affiches et les frais de réception.",
                   "La suppression de ce programme.") == ""
    assert a.finir(phrase, "Honoraires : 500 €.") == "Honoraires : 500 €."


def test_un_contrat_ne_se_relit_pas_comme_un_rapport():
    assert all(a.rend_compte(t) for t in ("Rapport financier 2025", "Budget prévisionnel 2026", "PV de l'AG",
                                          "Point sur les documents de l'AG", "Compte rendu de la réunion"))
    assert not any(a.rend_compte(t) for t in ("Préparer les conditions de paiement", "Rédiger le contrat de prestation",
                                              "Vérifier la cohérence devis ↔ contrat", "Modèle de PV", "Remplir le CERFA", ""))


class Modele:
    """Répond au relevé, aux verdicts puis à la réécriture."""
    def __init__(self, *reponses):
        self.reponses, self.recus = list(reponses), []

    def chat(self, **k):
        self.recus.append(k["messages"][0]["content"])
        r = self.reponses.pop(0)
        if isinstance(r, Exception):
            raise r
        return {"message": {"content": json.dumps(r)}}


def _module(*reponses):
    module = DocumentGeneratorModule.__new__(DocumentGeneratorModule)
    module.client = Modele(*reponses)
    return module


def _avis(*confirmes):
    return {"avis": [{"numero": n, "ce_que_disent_les_passages": "x", "confirme": c} for n, c in enumerate(confirmes, 1)]}


RELEVE = {"explications": [e.model_dump() for e in (
    _e(1, "ventes", "en raison du prêt d'une salle"), _e(2, "festival annulé", "faute de calendrier"),
    _e(3, "fournitures", "(peinture et bois)", "usage"), _e(4, "publicité", "en lien direct avec le festival annulé"),
    _e(5, "honoraires", "versés à un prestataire de coordination", "auteur"),
    _e(6, "réception", "a permis de réduire les affiches et les frais", "jugement"))]}


@pytest.mark.asyncio
async def test_les_inventions_partent_et_le_vrai_reste():
    # « faute de calendrier » est dans ses mots : le code confirme, le modèle ne juge que les cinq autres
    module = _module(RELEVE, _avis(False, False, False, False, False),
                     {"phrases": [{"numero": 1, "corrigee": "Les ventes baissent."}]})
    suivi = {}
    doc = await module._retirer_les_inventions(DOCUMENT, SOURCES, None, "m", suivi)
    assert "faute de calendrier" in doc                                  # confirmé par ses mots
    assert "prêt d'une salle" not in doc and "(peinture et bois)" not in doc and "lien direct" not in doc and "prestataire" not in doc
    assert "- Fournitures : 1 200 €\n" in doc and "de 900 € à 400 €." in doc and "- Honoraires : 500 €." in doc
    assert "| Fournitures (peinture) | 1 200 € |" in doc                 # les tableaux ne bougent pas
    assert "a permis de réduire les affiches" in doc                     # un jugement est signalé, pas retiré
    assert len(suivi["retires"]) == 4 and len(suivi["a_verifier"]) == 1


@pytest.mark.asyncio
async def test_au_moindre_doute_le_document_reste():
    assert await _module(RuntimeError("ollama"))._retirer_les_inventions(DOCUMENT, SOURCES, None, "m", {}) == DOCUMENT
    suivi = {}                                                           # le modèle ne juge pas tout
    assert await _module(RELEVE, {"avis": []})._retirer_les_inventions(DOCUMENT, SOURCES, None, "m", suivi) == DOCUMENT
    module = _module()                                                   # « Refaire » : rien de neuf, rien à relire
    assert await module._retirer_les_inventions(DOCUMENT, SOURCES, DOCUMENT, "m", {}) == DOCUMENT
    assert module.client.recus == []


@pytest.mark.asyncio
async def test_une_reecriture_qui_ajoute_est_refusee_et_signalee():
    releve = {"explications": RELEVE["explications"][:1]}
    module = _module(releve, _avis(False), {"phrases": [{"numero": 1, "corrigee": "Les ventes baissent à cause de la crise."}]})
    suivi = {}
    assert await module._retirer_les_inventions(DOCUMENT, SOURCES, None, "m", suivi) == DOCUMENT
    assert suivi["retires"] == [] and "prêt d'une salle" in suivi["a_verifier"][0]
