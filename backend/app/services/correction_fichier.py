"""
L'outil corrige lui-même un fichier du projet depuis la discussion.

14/12, Tom colle dans « Discuter avec l'IA » l'erreur qu'InDesign lui donne
(« app.doBatch is not a function … microtypographie-fr.jsx Ligne : 1066 ») ;
la discussion lui expliquait quoi changer et c'était à lui de le faire, ou à
Claude. « Il faut que mon outil puisse le faire. »

Désormais : un message qui signale une erreur dans un fichier de code du projet
fait corriger ce fichier par l'outil.
- le modèle ne réécrit pas le fichier : il rend des remplacements de lignes
  précis (sortie JSON), appliqués ici ; refusés s'ils sortent du fichier, se
  chevauchent ou déséquilibrent accolades et parenthèses ;
- puis les pièges connus d'ExtendScript sont corrigés sans modèle ;
- la version précédente est gardée dans la tâche (metadata.versions) et,
  sur le Mac, dans Production/archives/ ; le fichier corrigé
  remplace celui de Production/.
"""

import asyncio
import logging
import posixpath
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from ollama import Client
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.project import Project
from app.models.task import Task
from app.services import boite_projets as boite
from app.services import project_folders as pf
from app.services.code_cleanup import join_multi_file, safe_path, split_multi_file
from app.services.code_extendscript import (
    NOTE_EXTENDSCRIPT, Probleme, corriger_extendscript, equilibre, est_extendscript, relire,
)
from app.services.model_registry import llm_limits, log_llm_call, messages_tokens, think_kwargs
from app.services.project_export import ProducedFile, collect_project_files

logger = logging.getLogger(__name__)

# Ce qui dit « ça ne marche pas » (une erreur collée, une demande de correction)
SIGNE_D_ERREUR = re.compile(
    r"erreur|error|exception|is not a function|is not defined|undefined|syntax|plant[ée]|bug|"
    r"ne (?:marche|fonctionne|se lance) (?:pas|plus)|corrige",
    re.IGNORECASE)
# Une réécriture n'est pas une correction de quelques lignes : c'est une tâche
# (« réécris le script avec la recherche GREP », 14/12)
REECRITURE = re.compile(r"r[ée][ée]cri|r[ée]g[ée]n[ée]r|refai[st]|refonte|tout le (?:script|fichier)|from scratch",
                        re.IGNORECASE)
MAX_MODIFICATIONS = 8
MAX_LIGNES_REMPLACEES = 60
MAX_VERSIONS = 5
SORTIE = 3000  # jetons de sortie : des remplacements, pas un fichier
_NUMERO = re.compile(r"^\s*\d{1,5} \| ?")


class Modification(BaseModel):
    ligne_debut: int = Field(description="Première ligne remplacée (numéro de l'extrait)")
    ligne_fin: int = Field(description="Dernière ligne remplacée, incluse (= ligne_debut pour une seule ligne)")
    nouveau: str = Field(description="Le texte qui remplace ces lignes, indentation comprise ; vide pour les supprimer")


class Correction(BaseModel):
    explication: str = Field(description="En deux ou trois phrases pour Tom, en le tutoyant : la cause et ce que tu changes",
                             max_length=700)
    modifications: List[Modification] = Field(max_length=MAX_MODIFICATIONS)


SCHEMA = Correction.model_json_schema()


@dataclass
class Resultat:
    fichier: str
    explication: str = ""
    changements: List[str] = field(default_factory=list)   # pour lui, une ligne chacun
    ecrit_sur_le_mac: Optional[str] = None
    ancienne_sur_le_mac: Optional[str] = None
    refus: Optional[str] = None                            # modifications du modèle écartées : pourquoi
    reste: List[Probleme] = field(default_factory=list)    # erreurs certaines que la relecture n'a pas pu corriger

    @property
    def corrige(self) -> bool:
        return bool(self.changements)


async def fichier_signale(db: AsyncSession, projet: Project, message: str) -> Optional[ProducedFile]:
    """Le fichier de code dont il signale l'erreur, s'il en signale une."""
    if not message or not SIGNE_D_ERREUR.search(message) or REECRITURE.search(message):
        return None
    code = (await collect_project_files(db, projet)).code
    cites = [f for f in code if boite.est_cite(f.path, message)]
    if not cites and len(code) == 1 and boite._LIGNE_CITEE.search(message):
        cites = code
    # Le nom le plus long d'abord : « exposants.jsx » ne doit pas l'emporter sur « microtypographie-fr.jsx »
    return max(cites, key=lambda f: len(posixpath.basename(f.path)), default=None)


def appliquer(texte: str, modifications: List[Modification]) -> Tuple[str, List[str]]:
    """Applique les remplacements de lignes. ValueError si l'un d'eux est douteux."""
    lignes = texte.split("\n")
    total = len(lignes)
    plages = sorted(((m.ligne_debut, m.ligne_fin, m.nouveau) for m in modifications), reverse=True)
    precedent_debut = total + 1
    faits = []
    for debut, fin, nouveau in plages:
        if not (1 <= debut <= fin <= total):
            raise ValueError(f"lignes {debut} à {fin} hors du fichier ({total} lignes)")
        if fin >= precedent_debut:
            raise ValueError("deux modifications se chevauchent")
        if fin - debut + 1 > MAX_LIGNES_REMPLACEES:
            raise ValueError(f"{fin - debut + 1} lignes remplacées d'un coup : trop pour une correction")
        precedent_debut = debut
        avant = lignes[debut - 1:fin]
        apres = nouveau.split("\n") if nouveau.strip() else []
        if apres and all(_NUMERO.match(l) for l in apres if l.strip()):
            apres = [_NUMERO.sub("", l) for l in apres]  # « 1066 |     app.doScript… » recopié
        if [l.rstrip() for l in avant] == [l.rstrip() for l in apres]:
            continue
        lignes[debut - 1:fin] = apres
        ou = f"ligne {debut}" if debut == fin else f"lignes {debut} à {fin}"
        faits.append(f"{ou} : {_resume(avant, apres)}")
    return "\n".join(lignes), list(reversed(faits))


_FERMANTE = re.compile(r"^\s*[}\])]+\s*;?\s*$")


def _raccommoder(avant: List[str], apres: List[str], suivante: Optional[str]) -> List[str]:
    """Les deux maladresses habituelles du modèle (14/12, relecture de la tâche 1265) :
    il recopie en dernier la ligne qui suit la plage (« compteModifications++; » en
    double), ou il oublie l'accolade fermante qui terminait la plage. On essaie, dans
    l'ordre, ce qui rétablit l'équilibre des accolades."""
    cible = equilibre("\n".join(avant))
    candidats = []
    if (apres and suivante is not None and apres[-1].strip() and apres[-1].strip() == suivante.strip()
            and (len(apres) > len(avant) or avant[-1].strip() != apres[-1].strip())):
        candidats.append(apres[:-1])          # la ligne suivante recopiée en trop
    candidats.append(apres)
    for k in (1, 2):                          # l'accolade de fin oubliée
        queue = avant[-k:]
        if len(avant) > k and all(_FERMANTE.match(l) for l in queue):
            candidats.append(apres + queue)
    for essai in candidats:
        if equilibre("\n".join(essai)) == cible:
            return essai
    return apres


def appliquer_prudemment(texte: str, modifications: List[Modification]) -> Tuple[str, List[str], List[str]]:
    """Comme `appliquer`, mais une modification douteuse est écartée seule (hors du
    fichier, chevauchement, trop longue, accolades déséquilibrées même raccommodées) :
    les bonnes passent. Renvoie (texte, ce qui a changé, ce qui a été écarté)."""
    lignes = texte.split("\n")
    total = len(lignes)
    faits, ecartees = [], []
    precedent_debut = total + 1
    for m in sorted(modifications, key=lambda m: (m.ligne_debut, m.ligne_fin), reverse=True):
        debut, fin = m.ligne_debut, m.ligne_fin
        ou = f"ligne {debut}" if debut == fin else f"lignes {debut} à {fin}"
        if not (1 <= debut <= fin <= total) or fin >= precedent_debut or fin - debut + 1 > MAX_LIGNES_REMPLACEES:
            ecartees.append(f"{ou} : hors du fichier, chevauchante ou trop longue")
            continue
        avant = lignes[debut - 1:fin]
        apres = m.nouveau.split("\n") if m.nouveau.strip() else []
        if apres and all(_NUMERO.match(l) for l in apres if l.strip()):
            apres = [_NUMERO.sub("", l) for l in apres]
        apres = _raccommoder(avant, apres, lignes[fin] if fin < len(lignes) else None)
        if equilibre("\n".join(apres)) != equilibre("\n".join(avant)):
            ecartees.append(f"{ou} : accolades ou parenthèses déséquilibrées")
            continue
        precedent_debut = debut
        if [l.rstrip() for l in avant] == [l.rstrip() for l in apres]:
            continue
        lignes[debut - 1:fin] = apres
        faits.append(f"{ou} : {_resume(avant, apres)}")
    return "\n".join(lignes), list(reversed(faits)), ecartees


def _resume(avant: List[str], apres: List[str]) -> str:
    """« `app.doBatch("…");` → `// (géré par app.doScript…)` » : la première ligne qui change."""
    def court(l: str) -> str:
        l = l.strip()
        return l if len(l) <= 90 else l[:87] + "…"
    vieux = [l for l in avant if l.strip() and l.rstrip() not in {a.rstrip() for a in apres}]
    neufs = [l for l in apres if l.strip() and l.rstrip() not in {a.rstrip() for a in avant}]
    if not neufs:
        return f"supprimé `{court(vieux[0])}`" if vieux else "supprimées"
    if not vieux:
        return f"ajouté `{court(neufs[0])}`"
    return f"`{court(vieux[0])}` → `{court(neufs[0])}`"


TOM_SIGNALE = "Tom signale ceci (souvent l'erreur affichée par le logiciel, avec le numéro de ligne)"
RELECTURE_DIT = "La relecture automatique du script a trouvé ces erreurs certaines ; corrige-les toutes"


def _prompt(chemin: str, extrait: str, total: int, message: str, adobe: bool,
            qui: str = TOM_SIGNALE) -> List[dict]:
    systeme = f"""Tu corriges le fichier `{chemin}` ({total} lignes) d'un projet de Tom. Voici les lignes utiles, numérotées comme dans le fichier :

{extrait}
{NOTE_EXTENDSCRIPT if adobe else ""}

{qui} :
« {message.strip()[:3000]} »

Rends la correction la plus petite qui supprime la cause :
- modifications : chaque fois, les numéros de la première et de la dernière ligne remplacées (numéros de l'extrait) et le texte complet qui les remplace, avec la même indentation ; « nouveau » vide pour supprimer des lignes ;
- ne touche à rien d'autre ; ne recopie pas les numéros « 1066 | » dans le texte ;
- regarde dans quelle fonction se trouve la ligne : un appel qui relancerait la fonction où il est écrit tournerait sans fin ;
- si la même erreur existe ailleurs dans les lignes montrées, corrige-la aussi ;
- explication : la cause et ce que tu changes, en deux ou trois phrases simples, en le tutoyant."""
    return [{"role": "system", "content": systeme},
            {"role": "user", "content": "Corrige le fichier."}]


async def _demander(modele: str, messages: List[dict], client: Optional[Client]) -> Correction:
    client = client or Client(host=settings.OLLAMA_HOST)
    options = {"temperature": 0.2, **llm_limits(modele, messages_tokens(messages), SORTIE)}
    brut = await asyncio.to_thread(client.chat, model=modele, messages=messages, format=SCHEMA,
                                   options=options, **think_kwargs(modele))
    log_llm_call("correction d'un fichier", modele, options, brut)
    from app.services.project_summary import _decoder
    return Correction.model_validate(_decoder(brut["message"].get("content") or ""))


PAR_PASSE = 4   # erreurs renvoyées au modèle à la fois : l'extrait reste lisible


async def relire_et_corriger(chemin: str, texte: str, modele: str, client: Optional[Client] = None,
                             passes: int = 3) -> Tuple[str, List[str], List[Probleme]]:
    """Relecture d'un script InDesign par l'outil (14/12 : le modèle oubliait les règles
    qu'on lui donnait). Corrige seul ce qui est sûr, puis renvoie au modèle, lignes
    numérotées, les erreurs certaines qui restent. Renvoie (texte, ce qui a été
    corrigé, ce qui reste)."""
    texte, faits = corriger_extendscript(chemin, texte)
    reste = relire(chemin, texte)
    for _ in range(passes):
        if not reste:
            break
        lot = reste[:PAR_PASSE]
        message = "\n".join(f"- {p}" for p in lot)
        extrait, total = boite.extrait_cite(texte, message)
        try:
            correction = await _demander(modele, _prompt(chemin, extrait, total, message, True, RELECTURE_DIT),
                                         client)
            nouveau, changes, ecartees = appliquer_prudemment(texte, correction.modifications)
            if ecartees:
                logger.warning(f"🔎 Relecture de {chemin} : écarté {' ; '.join(ecartees)}")
            if equilibre(nouveau) != equilibre(texte):
                raise ValueError("ses modifications déséquilibraient les accolades ou les parenthèses")
        except (ValueError, ValidationError) as e:
            # JSON mal formé, plage douteuse : une autre passe a ses chances (14/12)
            logger.warning(f"🔎 Relecture de {chemin} : correction du modèle écartée ({str(e)[:160]})")
            continue
        if not changes:
            break
        nouveau, auto = corriger_extendscript(chemin, nouveau)
        apres = relire(chemin, nouveau)
        if len(apres) >= len(reste):
            logger.warning(f"🔎 Relecture de {chemin} : la correction n'a rien réglé, on garde la version d'avant")
            break
        reglees = Counter(p.quoi for p in reste) - Counter(p.quoi for p in apres)
        faits += [f"relecture : {quoi.split(' : ')[0][:110]}" + (f" (×{n})" if n > 1 else "")
                  for quoi, n in reglees.items()] + auto
        texte, reste = nouveau, apres
    return texte, faits, reste


async def corriger(db: AsyncSession, projet: Project, fichier: ProducedFile, message: str,
                   modele: str, client: Optional[Client] = None) -> Resultat:
    """Corrige `fichier` d'après `message`, l'enregistre et l'écrit dans Production/."""
    res = Resultat(fichier=fichier.path)
    adobe = est_extendscript(fichier.path, fichier.content)
    extrait, total = boite.extrait_cite(fichier.content, message)
    texte = fichier.content
    try:
        correction = await _demander(modele, _prompt(fichier.path, extrait, total, message, adobe), client)
        res.explication = correction.explication.strip()
        if adobe:
            nouveau, faits, ecartees = appliquer_prudemment(texte, correction.modifications)
            if ecartees and not faits:
                raise ValueError(" ; ".join(ecartees))
            if equilibre(nouveau) != equilibre(texte):
                raise ValueError("ses modifications déséquilibraient les accolades ou les parenthèses")
        else:
            nouveau, faits = appliquer(texte, correction.modifications)
        texte, res.changements = nouveau, faits
    except (ValueError, ValidationError) as e:
        res.refus = str(e)[:200]
        logger.warning(f"🔧 Correction de {fichier.path} par le modèle écartée : {res.refus}")
    texte, auto, res.reste = await relire_et_corriger(fichier.path, texte, modele, client)
    res.changements += auto
    if texte == fichier.content:
        res.changements = []
        return res
    await _enregistrer(db, projet, fichier, texte, message, res)
    return res


async def _enregistrer(db: AsyncSession, projet: Project, fichier: ProducedFile, texte: str,
                       message: str, res: Resultat) -> None:
    task = (await db.execute(select(Task).where(Task.id == fichier.task_id))).unique().scalar_one()
    ancien = task.generated_code or ""
    morceaux = split_multi_file(ancien)
    if fichier.path in morceaux:
        morceaux[fichier.path] = texte
        task.generated_code = join_multi_file(morceaux)
    else:
        task.generated_code = texte
    metadata = dict(task.task_metadata or {})
    versions = list(metadata.get("versions") or [])
    versions.append({"date": datetime.now(timezone.utc).isoformat(), "contenu": ancien[:200000],
                     "reponse": f"Corrigé depuis la discussion : {message.strip()[:500]}"})
    metadata["versions"] = versions[-MAX_VERSIONS:]
    metadata["corrections_auto"] = res.changements
    if res.reste:
        metadata["a_verifier"] = [str(p) for p in res.reste]
    else:
        metadata.pop("a_verifier", None)
    task.task_metadata = metadata

    dossier = boite.dossier_du_projet(projet)
    rel = safe_path(fichier.path)
    if dossier is not None and rel:
        try:
            res.ecrit_sur_le_mac, res.ancienne_sur_le_mac = _ecrire(dossier, rel, texte)
        except (OSError, ValueError) as e:
            logger.warning(f"🔧 {rel} corrigé mais pas écrit sur le Mac : {e}")
    boite.noter(projet, "la discussion", "a corrigé",
                [f"{pf.SORTIES}/{rel}" if res.ecrit_sur_le_mac else fichier.path])
    await db.commit()


def _ecrire(dossier, rel: str, texte: str) -> Tuple[str, Optional[str]]:
    """Écrit le fichier corrigé dans Production/ ; l'ancien, s'il diffère, va dans
    Production/archives/. Renvoie les deux chemins tels qu'il les voit."""
    import json
    sortie = (dossier / pf.SORTIES).resolve()
    cible = (sortie / rel).resolve()
    if sortie not in cible.parents:
        raise ValueError(f"{rel} sortirait du dossier Production")
    ancienne = None
    if cible.exists():
        actuel = cible.read_text(encoding="utf-8", errors="replace")
        if actuel != texte:
            ancienne = pf.display_path(pf.relative(pf.archiver(sortie, rel, actuel)))
    pf._ecrire_atomique(cible, texte)
    # Le manifeste sait que c'est l'outil qui l'a écrit : la synchro ne le prend pas pour une retouche
    chemin_manifeste = sortie / pf.MANIFESTE
    try:
        manifeste = json.loads(chemin_manifeste.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifeste = {}
    manifeste[rel] = pf._empreinte(texte)
    manifeste.pop(f"{rel}#signale", None)
    pf._ecrire_atomique(chemin_manifeste, json.dumps(manifeste, ensure_ascii=False, indent=1))
    return pf.display_path(pf.relative(cible)), ancienne


def message_pour_tom(res: Resultat) -> str:
    """Ce que la discussion lui répond, sans repasser par le modèle."""
    nom = posixpath.basename(res.fichier)
    if not res.corrige:
        pourquoi = f" (ma proposition a été écartée : {res.refus})" if res.refus else ""
        return (f"Je n'ai pas réussi à corriger `{nom}` tout seul{pourquoi}. "
                f"{res.explication}\n\nRedis-moi l'erreur exacte, avec le numéro de ligne.").strip()
    lignes = [f"J'ai corrigé `{nom}`."]
    if res.explication and not res.refus:
        lignes.append(res.explication)
    lignes.append("\n**Ce qui a changé :**")
    lignes += [f"- {c}" for c in res.changements]
    if res.reste:
        lignes.append("\n**Ce que je n'ai pas su corriger, à vérifier :**")
        lignes += [f"- {p}" for p in res.reste[:8]]
    if res.ecrit_sur_le_mac:
        lignes.append(f"\nLe fichier à jour est ici : `{res.ecrit_sur_le_mac}`")
        if res.ancienne_sur_le_mac:
            lignes.append(f"L'ancienne version est gardée : `{res.ancienne_sur_le_mac}`")
        lignes.append("Si tu lances une copie placée ailleurs (le dossier Scripts d'InDesign, par exemple), "
                      "remplace-la par ce fichier, puis relance-le et dis-moi ce qui se passe.")
    else:
        lignes.append("\nLe fichier à jour est dans l'onglet Production du projet (l'ancienne version est gardée "
                      "dans la tâche). Télécharge-le, relance-le et dis-moi ce qui se passe.")
    return "\n".join(lignes)
