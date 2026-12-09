"""
Limites d'un appel (contexte, longueur de réponse) d'après le modèle, pas son nom.

Cas du 24/11/2026 : avec `inkling-2-mini` (puis Qwen 4), la tâche 568 sortait
258 lignes de JavaScript et s'arrêtait net. Le code fixait les limites d'après
le nom : « qwen3 » → 16 384 tokens de réponse, tout autre modèle → 4 096, alors
que ces modèles annoncent un million de tokens de contexte. Le briefing du matin
était coupé de la même façon (800 tokens pour 20 projets) depuis le 29/09.
"""

import pytest

from app.models.task import Task
from app.services import llm_client as llm_client_module
from app.services import model_registry as registre
from app.services import ollama_service as ollama_service_module
from app.services.code_cleanup import raccorder
from app.services.llm_client import CONSIGNE_REPRISE, MAX_REPRISES, SORTIE_CODE, OllamaClient
from app.services.modules.analyzer import AnalyzerModule


@pytest.fixture
def contextes(monkeypatch):
    """Contexte maximal annoncé par modèle, sans interroger Ollama."""
    annonces = {}
    monkeypatch.setattr(registre, "context_length", lambda model: annonces.get(model))
    return annonces


# ─── Le registre ─────────────────────────────────────────────────────────────

def test_le_contexte_couvre_prompt_et_reponse_par_paliers(contextes):
    contextes["qwen4:35b-a3b-nvfp4"] = 1_048_576
    limites = registre.llm_limits("qwen4:35b-a3b-nvfp4", prompt_tokens=3000, sortie=16384)
    assert limites == {"num_ctx": 32768, "num_predict": 16384}
    # Quelques lignes de plus dans le prompt : même palier, pas de rechargement du modèle
    assert registre.llm_limits("qwen4:35b-a3b-nvfp4", 3200, 16384)["num_ctx"] == 32768
    # Petit appel : palier minimal
    assert registre.llm_limits("qwen4:35b-a3b-nvfp4", 500, 800)["num_ctx"] == registre.CTX_MIN


def test_un_million_annonce_ne_fait_pas_demander_un_million(contextes):
    contextes["qwen4:35b-a3b-nvfp4"] = 1_048_576
    limites = registre.llm_limits("qwen4:35b-a3b-nvfp4", prompt_tokens=200_000, sortie=16384)
    assert limites["num_ctx"] == 65536  # OLLAMA_NUM_CTX_MAX par défaut


def test_le_plafond_du_modele_reduit_la_reponse_plutot_que_le_prompt(contextes):
    contextes["petit:7b"] = 16384
    limites = registre.llm_limits("petit:7b", prompt_tokens=10_000, sortie=16384)
    assert limites["num_ctx"] == 16384
    # Le prompt reste entier : la réponse prend la place restante (reprise ensuite)
    assert limites["num_predict"] == 16384 - 10_000 - registre.MARGE_TOKENS


def test_modele_inconnu_d_ollama_garde_le_plafond_de_config(contextes):
    limites = registre.llm_limits("modele-sans-show", prompt_tokens=2000, sortie=4096)
    assert limites == {"num_ctx": 8192, "num_predict": 4096}


def test_le_contexte_maximal_est_lu_dans_show(monkeypatch):
    class FauxClient:
        def show(self, model):
            return {"capabilities": ["completion"],
                    "model_info": {"general.architecture": "qwen4_moe",
                                   "qwen4_moe.context_length": 1048576}}

    monkeypatch.setattr(registre, "_client", lambda: FauxClient())
    registre._ctx_cache.pop("qwen4:essai", None)
    assert registre.context_length("qwen4:essai") == 1048576
    registre._ctx_cache.pop("qwen4:essai", None)


def test_les_images_comptent_dans_le_prompt():
    sans = registre.messages_tokens([{"role": "user", "content": "x" * 300}])
    avec = registre.messages_tokens([{"role": "user", "content": "x" * 300, "images": ["a", "b"]}])
    assert avec - sans == 2 * registre.TOKENS_PAR_IMAGE


# ─── Le client de génération de code ─────────────────────────────────────────

@pytest.mark.parametrize("modele", ["qwen4:35b-a3b-nvfp4", "inkling-2-mini:26b-a5b-nvfp4", "qwen3.8:27b-mlx"])
def test_un_nouveau_modele_recoit_la_meme_longueur_de_reponse(contextes, modele):
    """Avant : 4 096 tokens pour tout modèle dont le nom ne contenait pas « qwen3 »."""
    contextes[modele] = 1_048_576
    client = OllamaClient()
    options = client._get_llm_options(
        client._is_qwen3_model(modele), modele, [{"role": "user", "content": "x" * 30_000}], SORTIE_CODE
    )
    assert options["num_predict"] == SORTIE_CODE
    assert options["num_ctx"] >= 10_000 + SORTIE_CODE
    if not client._is_qwen3_model(modele):
        # Une pénalité de répétition abîme le code (indentation, mots-clés répétés)
        assert "repeat_penalty" not in options


class FluxFactice:
    """Imite `AsyncClient.chat(stream=True)` : une réponse par appel, avec son done_reason."""

    def __init__(self, reponses):
        self.reponses = list(reponses)
        self.appels = []

    async def chat(self, **kwargs):
        self.appels.append(kwargs)
        texte, raison = self.reponses.pop(0)

        async def flux():
            for i in range(0, len(texte), 50):
                yield {"message": {"content": texte[i:i + 50]}, "done": False}
            yield {"message": {"content": ""}, "done": True, "done_reason": raison,
                   "prompt_eval_count": 100, "eval_count": 10}

        return flux()


def _client_factice(monkeypatch, contextes, reponses):
    contextes["qwen4:35b-a3b-nvfp4"] = 1_048_576
    monkeypatch.setattr(llm_client_module, "resolve_model", lambda m, p="": m, raising=False)
    monkeypatch.setattr(llm_client_module, "think_kwargs", lambda m: {})
    client = OllamaClient()
    client.async_client = FluxFactice(reponses)
    return client


def _tache():
    return Task(id=568, title="Correction bug", description="Corriger le script",
                llm_prompt="Écris app.js", task_metadata={})


async def test_une_sortie_coupee_reprend_la_ou_elle_s_arrete(monkeypatch, contextes):
    debut = "```javascript\nfunction a() {\n  return 1;\n}\nfunction b() {\n  const valeur = calculerQuelqueChoseDeLong("
    suite = "```javascript\nfunction b() {\n  const valeur = calculerQuelqueChoseDeLong(42);\n  return valeur;\n}\n```"
    client = _client_factice(monkeypatch, contextes, [(debut, "length"), (suite, "stop")])

    code = await client.generate_code(_tache(), model_override="qwen4:35b-a3b-nvfp4")

    assert code == ("function a() {\n  return 1;\n}\nfunction b() {\n"
                    "  const valeur = calculerQuelqueChoseDeLong(42);\n  return valeur;\n}")
    assert client.derniere_sortie_tronquee is False
    reprise = client.async_client.appels[1]["messages"]
    assert reprise[-2] == {"role": "assistant", "content": debut}
    assert reprise[-1]["content"] == CONSIGNE_REPRISE


async def test_toujours_coupee_apres_les_reprises_reste_signalee(monkeypatch, contextes):
    reponses = [(f"ligne_{i} = {i};\n" * 5, "length") for i in range(MAX_REPRISES + 1)]
    client = _client_factice(monkeypatch, contextes, reponses)

    code = await client.generate_code(_tache(), model_override="qwen4:35b-a3b-nvfp4")

    assert len(client.async_client.appels) == MAX_REPRISES + 1
    assert client.derniere_sortie_tronquee is True
    assert "ligne_0" in code and f"ligne_{MAX_REPRISES}" in code


async def test_une_sortie_complete_ne_relance_rien(monkeypatch, contextes):
    client = _client_factice(monkeypatch, contextes, [("const ok = true;", "stop")])
    assert await client.generate_code(_tache(), model_override="qwen4:35b-a3b-nvfp4") == "const ok = true;"
    assert len(client.async_client.appels) == 1
    assert client.derniere_sortie_tronquee is False


# ─── Raccord des reprises ────────────────────────────────────────────────────

def test_raccorder_retire_la_balise_rouverte_et_le_passage_recopie():
    debut = "const a = 1;\nconst tableauDesValeursInitiales = [1, 2, 3];\nfunction dessiner() {\n  fill("
    suite = "```js\nconst tableauDesValeursInitiales = [1, 2, 3];\nfunction dessiner() {\n  fill(255);\n}"
    assert raccorder(debut, suite) == (
        "const a = 1;\nconst tableauDesValeursInitiales = [1, 2, 3];\nfunction dessiner() {\n  fill(255);\n}"
    )


def test_raccorder_reprend_une_ligne_recopiee_en_entier():
    assert raccorder("a();\n  const largeur = wind", "  const largeur = windowWidth;\n") == \
        "a();\n  const largeur = windowWidth;\n"


def test_raccorder_colle_tel_quel_sans_chevauchement():
    assert raccorder("let x = ", "42;\n") == "let x = 42;\n"


# ─── Les autres appels ───────────────────────────────────────────────────────

def test_le_briefing_peut_demander_une_reponse_plus_longue(monkeypatch, contextes):
    contextes["gemma4:12b-mlx"] = 262_144
    vus = {}

    class FauxOllama:
        def chat(self, **kwargs):
            vus.update(kwargs["options"])
            return {"message": {"content": "{}"}, "done_reason": "stop"}

    monkeypatch.setattr("app.services.modules.analyzer.resolve_model", lambda m, p="": m)
    monkeypatch.setattr("app.services.modules.analyzer.think_kwargs", lambda m: {})
    analyseur = AnalyzerModule.__new__(AnalyzerModule)
    analyseur.client = FauxOllama()

    analyseur._generate_text("x" * 9000, model="gemma4:12b-mlx", sortie=2500)
    assert vus["num_predict"] == 2500 and vus["num_ctx"] >= 3000 + 2500

    analyseur._generate_text("court", model="gemma4:12b-mlx")  # scoring : 800 suffisent
    assert vus["num_predict"] == 800


def test_l_ideation_n_est_plus_tronquee_a_4096(contextes):
    contextes["qwen4:35b-a3b-nvfp4"] = 1_048_576
    options = ollama_service_module._options(
        "qwen4:35b-a3b-nvfp4", prompt_tokens=6000, options={"num_ctx": 4096, "temperature": 0.8}
    )
    assert options["num_ctx"] >= 6000 + ollama_service_module.SORTIE_IDEATION
    assert options["temperature"] == 0.8
