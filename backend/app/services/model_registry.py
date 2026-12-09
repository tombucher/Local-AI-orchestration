"""
Registre des modèles Ollama — résolution centrale du modèle à utiliser.

Problème résolu : les préférences utilisateur et les défauts de config
référencent des modèles qui peuvent avoir été supprimés d'Ollama (404).
Ici, tout appel LLM passe par `resolve_model()` : le modèle préféré s'il
est installé, sinon un repli réellement disponible, avec un avertissement.

`supports_thinking()` lit les capacités réelles du modèle (API /show) pour
décider s'il faut passer `think=False` — plus fiable qu'une détection par nom.
"""
import logging
import time
from typing import Any, Dict, List, Optional

import ollama

from app.core.config import settings

logger = logging.getLogger(__name__)

_LIST_TTL_SECONDS = 60
_list_cache: Dict[str, Any] = {"ts": 0.0, "models": []}
_caps_cache: Dict[str, set] = {}
_warned_missing: set = set()
# Modèles cloud d'Ollama (champ `remote_host`) : exécutés sur ollama.com, ils
# enverraient les projets hors de la machine. L'orchestrateur est strictement
# local : ils ne sont ni proposés, ni utilisés, même choisis explicitement.
_cloud_names: set = set()


def _client() -> ollama.Client:
    return ollama.Client(host=settings.OLLAMA_HOST)


def _field(obj: Any, *keys: str) -> Optional[Any]:
    """Lit un champ sur un dict ou un objet pydantic (ollama>=0.5)."""
    for key in keys:
        if isinstance(obj, dict) and obj.get(key) is not None:
            return obj[key]
        value = getattr(obj, key, None)
        if value is not None:
            return value
    return None


def list_local_models_detailed(force: bool = False) -> List[Dict[str, Any]]:
    """Modèles installés (nom, taille, date), avec cache court."""
    now = time.time()
    if not force and _list_cache["models"] and now - _list_cache["ts"] < _LIST_TTL_SECONDS:
        return _list_cache["models"]
    try:
        resp = _client().list()
        raw = _field(resp, "models") or []
        models = []
        for m in raw:
            name = _field(m, "model", "name")
            if not name:
                continue
            if _field(m, "remote_host") or looks_like_cloud(name):
                _cloud_names.add(name)
                continue
            models.append({
                "name": name,
                "size": _field(m, "size") or 0,
                "modified_at": str(_field(m, "modified_at") or ""),
            })
        _list_cache.update(ts=now, models=models)
        return models
    except Exception as e:
        logger.warning(f"Ollama model list failed: {e}")
        return _list_cache["models"]


def looks_like_cloud(name: Optional[str]) -> bool:
    """`deepseek-v4-flash:cloud`, `gpt-oss:120b-cloud`… : le tag trahit un modèle distant."""
    tag = (name or "").lower().partition(":")[2]
    return "cloud" in tag


def is_cloud_model(name: Optional[str]) -> bool:
    return bool(name) and (name in _cloud_names or looks_like_cloud(name))


def list_local_models(force: bool = False) -> List[str]:
    return [m["name"] for m in list_local_models_detailed(force)]


def _is_usable_for_fallback(name: str) -> bool:
    lowered = name.lower()
    return "embed" not in lowered and not is_cloud_model(name)


def _matches(preferred: str, installed: List[str]) -> Optional[str]:
    """Correspondance exacte, ou sans tag (ex: 'devstral-small-2' ~ 'devstral-small-2:latest')."""
    if preferred in installed:
        return preferred
    base = preferred.split(":")[0]
    for name in installed:
        if name.split(":")[0] == base:
            return name
    return None


def resolve_model(preferred: Optional[str], purpose: str = "") -> str:
    """Retourne le modèle préféré s'il est installé, sinon un repli disponible.

    Ordre de repli : défaut de config (OLLAMA_MODEL_CODE) → premier modèle
    local utilisable (hors embeddings et modèles cloud) → n'importe lequel.
    Si Ollama ne répond pas, renvoie le préféré tel quel (l'erreur remontera
    à l'appel).
    """
    preferred = preferred or settings.OLLAMA_MODEL_CODE
    installed = list_local_models()  # modèles cloud déjà exclus

    if is_cloud_model(preferred):
        if ("cloud", preferred) not in _warned_missing:
            _warned_missing.add(("cloud", preferred))
            logger.warning(
                f"🔒 Modèle cloud '{preferred}' refusé{f' ({purpose})' if purpose else ''} : "
                "l'orchestrateur ne fait rien sortir de la machine. Repli sur un modèle local."
            )
        if not installed:
            return settings.OLLAMA_MODEL_CODE
    elif not installed:
        return preferred
    else:
        match = _matches(preferred, installed)
        if match:
            return match

    candidates = [m for m in installed if _is_usable_for_fallback(m)] or installed
    fallback = _matches(settings.OLLAMA_MODEL_CODE, candidates) or candidates[0]

    key = (preferred, fallback)
    if key not in _warned_missing and not is_cloud_model(preferred):
        _warned_missing.add(key)
        logger.warning(
            f"⚠️ Modèle '{preferred}' introuvable dans Ollama"
            f"{f' ({purpose})' if purpose else ''} → repli sur '{fallback}'. "
            "Mets à jour tes préférences de modèles dans Paramètres."
        )
    return fallback


def _capabilities(model: str) -> set:
    """Capacités annoncées par Ollama pour ce modèle, mises en cache.

    Renvoie un ensemble vide si /show échoue — les appelants retombent alors sur
    leur propre heuristique plutôt que de supposer une capacité absente.
    """
    if model in _caps_cache:
        return _caps_cache[model]
    try:
        info = _client().show(model)
        caps = set(_field(info, "capabilities") or [])
        _caps_cache[model] = caps
        return caps
    except Exception as e:
        logger.debug(f"show({model}) failed: {e}")
        return set()


def supports_thinking(model: str) -> bool:
    """True si le modèle expose la capacité 'thinking' (qwen3.x, deepseek-r1, gpt-oss…).
    Lu via l'API /show et mis en cache ; repli sur une heuristique par nom."""
    caps = _capabilities(model)
    if caps:
        return "thinking" in caps
    lowered = model.lower()
    return any(tag in lowered for tag in ("qwen3", "deepseek-r1", "gpt-oss"))


def supports_vision(model: str) -> bool:
    """Le modèle accepte-t-il des images ? (capacité `vision` annoncée par /show)

    qwen3.8 et gemma4 l'annoncent. Inutile d'envoyer des images à un modèle qui
    ne les lit pas : ce serait du contexte gaspillé, voire une erreur Ollama.
    En cas d'échec de /show on répond False — ne pas envoyer vaut mieux qu'échouer.
    """
    return "vision" in _capabilities(model)


def think_kwargs(model: str) -> Dict[str, Any]:
    """Kwargs à passer à client.chat() : think=False seulement si le modèle le supporte
    (les modèles sans thinking rejettent le paramètre)."""
    return {"think": False} if supports_thinking(model) else {}


# ─────────────────────────────────────────────────────────────────────────────
# Limites d'un appel : contexte (num_ctx) et longueur de réponse (num_predict)
#
# Avant (déc. 2026) : chaque module fixait ses limites d'après le NOM du modèle
# (« qwen3 » → 32 768 / 16 384, tous les autres → 16 384 / 4 096). Un modèle
# plus récent (qwen4, inkling…) recevait les limites basses : le code sortait
# coupé vers 250 lignes, le briefing JSON coupé à 800 tokens. Ici, tout se
# décide d'après ce qu'Ollama annonce du modèle et ce dont l'appel a besoin.
# ─────────────────────────────────────────────────────────────────────────────

_ctx_cache: Dict[str, Optional[int]] = {}

CTX_MIN = 8192
MARGE_TOKENS = 1024        # gabarit de chat, jetons spéciaux, erreur d'estimation
TOKENS_PAR_IMAGE = 1536    # ordre de grandeur pour une image envoyée à un modèle vision
CARACTERES_PAR_TOKEN = 3   # prudent : ~3,5-4 pour du français, ~2,5-3 pour du code


def context_length(model: str) -> Optional[int]:
    """Contexte maximal annoncé par Ollama (`<archi>.context_length` dans /show)."""
    if model in _ctx_cache:
        return _ctx_cache[model]
    try:
        info = _client().show(model)
        model_info = _field(info, "modelinfo", "model_info") or {}
        if not isinstance(model_info, dict):
            model_info = dict(model_info)
        longueur = next(
            (int(v) for k, v in model_info.items() if str(k).endswith(".context_length") and v),
            None,
        )
        _ctx_cache[model] = longueur
        return longueur
    except Exception as e:
        logger.debug(f"show({model}) failed: {e}")
        return None


def estimer_tokens(texte_ou_caracteres: Any) -> int:
    """Estimation prudente (on surestime) du nombre de tokens d'un texte."""
    n = texte_ou_caracteres if isinstance(texte_ou_caracteres, int) else len(texte_ou_caracteres or "")
    return n // CARACTERES_PAR_TOKEN + 1


def _palier(besoin: int) -> int:
    """Arrondit au palier supérieur (8k, 16k, 32k, 64k…).

    Ollama recharge le modèle quand num_ctx change : des paliers fixes évitent
    un rechargement à chaque appel dont le prompt diffère de quelques lignes.
    """
    palier = CTX_MIN
    while palier < besoin:
        palier *= 2
    return palier


def llm_limits(
    model: str,
    prompt_tokens: int,
    sortie: int,
    plafond: Optional[int] = None,
) -> Dict[str, int]:
    """`num_ctx` et `num_predict` pour un appel.

    - `prompt_tokens` : estimation de tout ce qu'on envoie (`estimer_tokens`) ;
    - `sortie` : longueur de réponse souhaitée.

    Le contexte couvre prompt + réponse + marge, arrondi au palier, sans dépasser
    ni le plafond (`OLLAMA_NUM_CTX_MAX`) ni ce que le modèle annonce. Si le prompt
    laisse moins de place que souhaité, la réponse est réduite d'autant (l'appelant
    peut reprendre une sortie coupée) plutôt que de laisser Ollama tronquer le
    début du prompt sans le dire.
    """
    plafond = plafond or settings.OLLAMA_NUM_CTX_MAX
    maximum_modele = context_length(model)
    if maximum_modele:
        plafond = min(plafond, maximum_modele)
    plafond = max(plafond, CTX_MIN)

    num_ctx = min(_palier(prompt_tokens + sortie + MARGE_TOKENS), plafond)
    place = num_ctx - prompt_tokens - MARGE_TOKENS
    # Jamais plus que demandé ; au moins 1 024 si le prompt remplit presque tout
    num_predict = min(sortie, max(place, 1024))
    if place < sortie:
        logger.warning(
            f"🧮 {model} : prompt ≈{prompt_tokens} tokens, contexte plafonné à {num_ctx} → "
            f"réponse limitée à {num_predict} tokens au lieu de {sortie}"
        )
    return {"num_ctx": num_ctx, "num_predict": num_predict}


def messages_tokens(messages: List[Dict[str, Any]]) -> int:
    """Estimation des tokens d'une liste de messages de chat (images comprises)."""
    total = 0
    for m in messages:
        total += estimer_tokens(str(m.get("content") or ""))
        total += TOKENS_PAR_IMAGE * len(m.get("images") or [])
    return total


def log_llm_call(contexte: str, model: str, options: Dict[str, Any], final: Any) -> Optional[str]:
    """Une ligne par appel : de quoi comparer avec `ollama ps` et repérer une coupure.

    `final` est la réponse (ou le dernier morceau du streaming). Renvoie le
    `done_reason` (« stop », « length »…).
    """
    done_reason = _field(final, "done_reason")
    logger.info(
        f"🧮 LLM {contexte} | modèle={model} num_ctx={options.get('num_ctx')} "
        f"num_predict={options.get('num_predict')} prompt={_field(final, 'prompt_eval_count')} "
        f"sortie={_field(final, 'eval_count')} done_reason={done_reason}"
    )
    return done_reason
