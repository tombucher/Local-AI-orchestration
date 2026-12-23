"""
Le calendrier du Mac, par le petit serveur `mac/atelier` (lancé par
atelier.command, à l'écoute sur le Mac seulement, protégé par CALENDRIER_TOKEN).

Retour de Tom (10/12) : « avant tout il faut checker le calendrier puis me
demander ». L'assistant lit la journée dans Calendrier, demande ce qui manque
(Tom n'y note pas tout : ni ses cours, ni le train, ni le conseil), puis
propose d'inscrire ce qu'il a raconté dans un calendrier « Atelier » à part.

Sans jeton ou sans serveur, tout se passe comme avant : rien n'est bloqué.
"""

import logging
from datetime import date, datetime, time as time_, timedelta
from typing import Dict, List, Optional

import httpx

from app.core.config import settings
from app.services import cafe

logger = logging.getLogger(__name__)

DELAI = 4.0   # secondes : Calendrier rafraîchit parfois ses sources


def actif() -> bool:
    return len(settings.CALENDRIER_TOKEN or "") >= 16


async def _appel(methode: str, chemin: str, **kwargs) -> Optional[httpx.Response]:
    if not actif():
        return None
    try:
        async with httpx.AsyncClient(timeout=DELAI) as client:
            return await client.request(methode, settings.CALENDRIER_HOST.rstrip("/") + chemin,
                                        headers={"X-Atelier-Token": settings.CALENDRIER_TOKEN}, **kwargs)
    except httpx.HTTPError as e:
        logger.info(f"📅 Calendrier injoignable ({type(e).__name__})")
        return None


async def etat() -> str:
    """inactif (pas de jeton), injoignable, a_demander, refuse ou autorise."""
    if not actif():
        return "inactif"
    r = await _appel("GET", "/etat")
    if r is None or r.status_code != 200:
        return "injoignable"
    return r.json().get("acces") or "injoignable"


async def evenements_du_jour(jour: date) -> Optional[List[Dict]]:
    """Les événements du jour, tous calendriers ; None si on ne peut pas lire."""
    r = await _appel("GET", "/evenements", params={"jour": jour.isoformat()})
    if r is None or r.status_code != 200:
        return None
    return list(r.json().get("evenements") or [])


async def inscrire(titre: str, debut: datetime, fin: datetime, notes: str = "") -> Optional[str]:
    """Écrit un événement dans le calendrier « Atelier » ; son id, ou None."""
    r = await _appel("POST", "/evenements", json={
        "titre": titre, "debut": debut.isoformat(), "fin": fin.isoformat(), "notes": notes})
    if r is None or r.status_code != 200:
        logger.warning(f"📅 Inscription refusée : {r.status_code if r is not None else 'injoignable'}")
        return None
    return r.json().get("id")


def _paris(valeur: str) -> datetime:
    return datetime.fromisoformat(valeur.replace("Z", "+00:00")).astimezone(cafe.PARIS)


def creneaux_du_calendrier(evenements: List[Dict], jour: date) -> List[Dict]:
    """Les événements à heure fixe, ramenés à ce jour et à l'heure de Paris,
    dans la forme des créneaux de la conversation."""
    sortie = []
    for e in evenements:
        if e.get("journee_entiere"):
            continue
        try:
            debut, fin = _paris(e["debut"]), _paris(e["fin"])
        except (KeyError, ValueError):
            continue
        minuit = datetime.combine(jour, time_(0, 0), tzinfo=cafe.PARIS)
        debut, fin = max(debut, minuit), min(fin, minuit + timedelta(days=1) - timedelta(minutes=1))
        if fin <= debut:
            continue
        sortie.append({"jour": "aujourdhui", "date": None, "debut": f"{debut:%H:%M}", "fin": f"{fin:%H:%M}",
                       "quoi": (e.get("titre") or "occupé")[:160], "source": "calendrier"})
    return sortie


def journees_entieres(evenements: List[Dict]) -> List[str]:
    # Une fête présente dans trois calendriers ne se dit qu'une fois
    return list(dict.fromkeys(e["titre"][:160] for e in evenements if e.get("journee_entiere") and e.get("titre")))


def deja_dans(creneau: Dict, calendrier: List[Dict]) -> bool:
    """Un créneau raconté qui recouvre largement un événement du calendrier n'est pas à réinscrire."""
    if creneau.get("jour") != "aujourdhui":
        return False
    for c in calendrier:
        recouvrement = min(creneau["fin"], c["fin"]) > max(creneau["debut"], c["debut"])
        if recouvrement and abs(_minutes(creneau["debut"]) - _minutes(c["debut"])) <= 30:
            return True
    return False


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def cle(creneau: Dict) -> str:
    return f"{creneau.get('jour')}|{creneau.get('date') or ''}|{creneau['debut']}|{creneau['fin']}|{creneau['quoi'].lower()}"
