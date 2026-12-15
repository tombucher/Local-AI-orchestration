"""Les pages web que Tom cite (15/12 : « pour le rapport d'activité tu peux aller
voir là : https://lamaisoncomposer.fr/programmation » — la tâche répondait « je n'ai
pas pu accéder au site »). L'outil les lit lui-même et en donne le texte au modèle.

Rien ne part vers un modèle en ligne : c'est une simple lecture de page, avec le
garde-fou réseau de la veille (pas d'adresse interne, ni Ollama, ni la base).
"""

import logging
import re
from typing import List, Tuple

logger = logging.getLogger(__name__)

MAX_PAGES = 3
PAR_PAGE = 12000
_URL = re.compile(r"https?://[^\s<>()\[\]{}\"'«»`]+", re.IGNORECASE)


def urls(texte: str) -> List[str]:
    """Les adresses citées, sans la ponctuation qui les suit, sans doublon."""
    vues = []
    for m in _URL.finditer(texte or ""):
        url = m.group(0).rstrip(".,;:!?…")
        if url not in vues:
            vues.append(url)
    return vues[:MAX_PAGES]


async def lire_les_pages(texte: str, par_page: int = PAR_PAGE) -> Tuple[str, List[str]]:
    """(bloc à donner au modèle, adresses lues). Vide s'il ne cite aucune page."""
    adresses = urls(texte)
    if not adresses:
        return "", []
    from app.services.modules.web_research import WebResearchModule
    blocs, lues = [], []
    try:
        async with WebResearchModule() as web:
            for url in adresses:
                contenu = ""
                if web._is_safe_url(url):
                    contenu = await web.fetch_page_text(url, max_chars=par_page)
                if contenu:
                    blocs.append(f"=== {url} (lue à l'instant) ===\n{contenu}")
                    lues.append(url)
                else:
                    blocs.append(f"=== {url} === la page n'a pas pu être lue (adresse refusée, "
                                 "site injoignable ou page vide) : dis-le à Tom.")
    except Exception as e:   # le réseau ne doit jamais faire échouer la réponse
        logger.warning(f"🌐 Pages citées illisibles : {str(e)[:160]}")
        return "", []
    return ("## Les pages web que Tom cite\n"
            "L'outil vient de les lire pour toi : voici leur texte. Sers-t'en (dates, titres, lieux, "
            "noms) et ne dis jamais que tu ne peux pas accéder au site.\n\n" + "\n\n".join(blocs)), lues
