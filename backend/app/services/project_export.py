"""
Rassemble ce qu'un projet a produit : ses fichiers de code, ses documents, ses veilles.

Sans cela, le résultat d'un projet restait éparpillé dans ses tâches et il fallait
le reconstituer à la main par copier-coller, fichier par fichier.
"""

import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.project import Project
from app.models.task import Task, TaskStatus, TaskType
from app.models.veille_result import VeilleResult, VeilleResultStatus
from app.services.code_contract import check_coherence
from app.services.code_language import detect_language, effective_path, file_slug
from app.services.project_workspace import build_file_plan
from app.services.task_chain import RESULT_TYPES
# Réexportés : project_folders et l'API les importent d'ici
from app.services.code_cleanup import join_multi_file, safe_path, split_multi_file  # noqa: F401

LIBELLES_LANGAGE = {"py": "Python", "html": "HTML", "htm": "HTML", "css": "CSS", "js": "JavaScript",
                    "md": "Markdown", "json": "JSON", "php": "PHP", "sh": "shell", "svg": "SVG"}

def _langage(path: str) -> str:
    extension = path.rsplit(".", 1)[-1].lower()
    return LIBELLES_LANGAGE.get(extension, extension)


TEXT_TYPES = {TaskType.DOCUMENT_WRITING, TaskType.RESEARCH, TaskType.ADMINISTRATIVE}


@dataclass
class ProducedFile:
    path: str
    content: str
    task_id: int
    task_title: str
    kind: str  # "code", "document", "veille"


@dataclass
class ProjectFiles:
    code: List[ProducedFile] = field(default_factory=list)
    documents: List[ProducedFile] = field(default_factory=list)
    coherence: List[str] = field(default_factory=list)

    @property
    def all(self) -> List[ProducedFile]:
        return self.code + self.documents


def _slug(text: str, max_length: int = 60) -> str:
    text = re.sub(r"[^\w\s-]", "", (text or "").lower(), flags=re.UNICODE)
    return re.sub(r"[\s_-]+", "-", text).strip("-")[:max_length] or "sans-titre"


def _texte_du_document(task: Task) -> str:
    """Un document demandé en toutes lettres part tel quel (il sera mis en page) : pas
    de second titre au-dessus du sien. Les autres gardent le titre de leur tâche."""
    texte = task.generated_code.strip()
    if (task.task_metadata or {}).get("titre_propre") and texte.startswith("# "):
        return texte + "\n"
    return f"# {task.title}\n\n{texte}\n"


def _veille_markdown(task: Task, results: List[VeilleResult]) -> str:
    lines = [f"# {task.title}", ""]
    if (task.generated_code or "").strip():
        lines += [task.generated_code.strip(), ""]
    if results:
        lines += ["## Résultats", ""]
        for r in results:
            ligne = f"- **{r.title.strip()}**"
            if r.deadline:
                ligne += f" (date limite : {r.deadline:%d/%m/%Y})"
            if r.url:
                ligne += f" — {r.url}"
            lines.append(ligne)
            resume = (r.ai_summary or r.description or "").strip()
            if resume and resume != r.title.strip():
                lines.append(f"  {resume[:400]}")
    return "\n".join(lines) + "\n"


def fichiers_de_la_tache(task: Task, plan: Dict[int, Optional[str]]) -> Dict[str, str]:
    """Les fichiers tels que cette tâche les a écrits (avant qu'une autre ne les remplace).

    Plusieurs fichiers (page en HTML + CSS + JS, ou retouches d'une tâche
    transverse) : chacun sous son chemin. Sinon le fichier du plan, renommé si
    le contenu en contredit l'extension.
    """
    code = (task.generated_code or "").strip()
    if not code:
        return {}
    plusieurs = split_multi_file(code)
    if plusieurs:
        return plusieurs
    prevu = safe_path((task.task_metadata or {}).get("artifact_path") or plan.get(task.id))
    path = safe_path(effective_path(prevu, code, file_slug(task.title)))
    return {path: code + "\n"} if path else {}


# Ce qu'une tâche transverse a créé hors du plan : visible, jamais page d'entrée
DOSSIER_ANNEXES = "annexes/"


async def collect_project_files(db: AsyncSession, project: Project) -> ProjectFiles:
    tasks = (await db.execute(
        select(Task).where(Task.project_id == project.id,
                           Task.status != TaskStatus.CANCELLED).order_by(Task.id)
    )).unique().scalars().all()

    files = ProjectFiles()

    # --- Code : le plan de fichiers, puis les retouches des tâches transverses
    code_tasks = [t for t in tasks if t.task_type == TaskType.CODE_GENERATION]
    plan = build_file_plan(code_tasks)
    au_plan = {p for p in plan.values() if p}
    # Fichiers déjà écrits par la tâche à qui le plan les confie
    ecrits = {chemin for t in code_tasks if (t.generated_code or "").strip()
              for chemin in [plan.get(t.id), *((t.task_metadata or {}).get("artifact_files") or [])] if chemin}
    by_path: Dict[str, ProducedFile] = {}
    renommes: List[str] = []
    for task in code_tasks:
        prevu = safe_path((task.task_metadata or {}).get("artifact_path") or plan.get(task.id))
        for path, body in fichiers_de_la_tache(task, plan).items():
            if prevu and path != prevu and len(split_multi_file(task.generated_code)) == 0:
                renommes.append(f"« {task.title} » contient du {_langage(path)}, pas du {_langage(prevu)} : "
                                f"rangé sous `{path}` au lieu de `{prevu}`.")
            # Une tâche transverse (optimisation, tests…) retouche des fichiers
            # déjà écrits ; ceux qu'elle crée vont dans annexes/. Le rapport de la
            # tâche « Test et débogage » était devenu l'index.html du catalogue (18/11).
            if not prevu and au_plan and path not in ecrits and path not in by_path:
                annexe = f"{DOSSIER_ANNEXES}{file_slug(task.title, 40)}/{posixpath.basename(path)}"
                pourquoi = "pas encore écrit par sa tâche" if path in au_plan else "absent du plan de fichiers"
                renommes.append(f"« {task.title} » a écrit `{path}`, {pourquoi} : rangé sous `{annexe}`.")
                path = annexe
            # Une tâche plus récente qui réécrit le même chemin le remplace
            by_path[path] = ProducedFile(path, body, task.id, task.title, "code")
    files.code = sorted(by_path.values(), key=lambda f: f.path)

    # --- Textes et veilles, numérotés dans l'ordre du projet
    rang = 0
    for task in tasks:
        if task.task_type in RESULT_TYPES:
            results = (await db.execute(
                select(VeilleResult).where(VeilleResult.task_id == task.id,
                                           VeilleResult.status != VeilleResultStatus.DISMISSED)
                .order_by(VeilleResult.relevance_score.desc())
            )).scalars().all()
            if not results and not (task.generated_code or "").strip():
                continue
            rang += 1
            files.documents.append(ProducedFile(
                f"veille/{rang:02d}-{_slug(task.title)}.md",
                _veille_markdown(task, list(results)), task.id, task.title, "veille"))
        elif task.task_type in TEXT_TYPES and (task.generated_code or "").strip():
            rang += 1
            files.documents.append(ProducedFile(
                f"documents/{rang:02d}-{_slug(task.title)}.md",
                _texte_du_document(task), task.id, task.title, "document"))

    files.coherence = renommes + check_coherence(
        {f.path: f.content for f in files.code if not f.path.startswith(DOSSIER_ANNEXES)})
    return files


def _readme(project: Project, files: ProjectFiles) -> str:
    lines = [f"# {project.name}", ""]
    if project.description:
        lines += [project.description.strip(), ""]
    lines.append(f"Exporté le {datetime.now(timezone.utc):%d/%m/%Y à %H:%M} UTC depuis l'Orchestrateur IA.")
    if files.code:
        lines += ["", "## Code", ""]
        lines += [f"- `{f.path}` — {f.task_title}" for f in files.code]
        if any(f.path.endswith((".html", ".htm")) for f in files.code):
            lines += ["", "Ouvre `index.html` dans un navigateur pour voir le site."]
    if files.documents:
        lines += ["", "## Documents et veilles", ""]
        lines += [f"- `{f.path}` — {f.task_title}" for f in files.documents]
    if files.coherence:
        lines += ["", "## Liens à vérifier entre les fichiers", ""]
        lines += [f"- {w}" for w in files.coherence]
    return "\n".join(lines) + "\n"


def build_zip(project: Project, files: ProjectFiles) -> bytes:
    buffer = io.BytesIO()
    racine = _slug(project.name, 40)
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{racine}/README.md", _readme(project, files))
        for f in files.all:
            archive.writestr(f"{racine}/{f.path}", f.content)
    return buffer.getvalue()


def zip_filename(project: Project) -> str:
    return f"{_slug(project.name, 40)}.zip"


def entry_page(files: ProjectFiles) -> Optional[str]:
    """La page d'entrée du site, si le projet en a une — une vraie page HTML."""
    pages = [f.path for f in files.code
             if f.path.endswith((".html", ".htm")) and not f.path.startswith(DOSSIER_ANNEXES)
             and detect_language(f.content) in ("html", None)]
    if not pages:
        return None
    return "index.html" if "index.html" in pages else pages[0]
