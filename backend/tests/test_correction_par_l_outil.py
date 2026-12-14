"""14/12, Tom : « il faut que mon outil puisse le faire, il faut pas que ce soit
toi ». Il colle dans la discussion du projet l'erreur d'InDesign ; l'outil
corrige lui-même le fichier, garde l'ancienne version et met Production/ à jour."""

import json

import pytest
from sqlalchemy import select

from app.models.ideation_message import IdeationMessage, MessageRole
from app.models.project import Project, ProjectStatus, ProjectType
from app.models.task import Task, TaskStatus, TaskType
from app.services import correction_fichier as cf
from app.services import project_folders as pf
from app.services.ideation_service import IdeationService

SCRIPT = "\n".join([
    "/** Microtypographie */",                                # 1
    "function echapper(s) {",                                 # 2
    '    return s.replace(/[/\\\\()]/g, "\\\\$&");',          # 3
    "}",                                                      # 4
    "function principal() {",                                 # 5
    "    var doc = app.activeDocument;",                      # 6
    '    app.doBatch("Microtypo");',                          # 7
    "    var n = doc.stories.length;",                        # 8
    '    if (n === 0) { alert("vide"); }',                    # 9
    "}",                                                      # 10
    "principal();",                                           # 11
]) + "\n"

ERREUR = ("ok corrigé ! il y a encore une erreur : JavaScript Erreur ! Numéro de l'erreur : 24 "
          "app.doBatch is not a function Fichier : microtypographie-fr.jsx Ligne : 7")


class FauxModele:
    def __init__(self, *reponses):
        self.reponses, self.appels = list(reponses), []

    def chat(self, **kwargs):
        self.appels.append(kwargs)
        return {"message": {"content": json.dumps(self.reponses.pop(0))}, "done_reason": "stop"}


@pytest.fixture
async def test_user(db_session):
    from app.models.user import User
    user = User(email="correction-outil@example.com", hashed_password="x", full_name="Essai")
    db_session.add(user)
    await db_session.commit()
    return user


@pytest.fixture(autouse=True)
def sans_ollama(monkeypatch):
    monkeypatch.setattr(cf, "llm_limits", lambda model, prompt, sortie, plafond=None: {"num_predict": sortie})
    monkeypatch.setattr(cf, "think_kwargs", lambda model: {})


@pytest.fixture
def mac(tmp_path, monkeypatch):
    monkeypatch.setattr(pf.settings, "PROJECTS_MOUNT", str(tmp_path))
    monkeypatch.setattr(pf.settings, "PROJECTS_MOUNT_DISPLAY", "~/Documents")
    dossier = tmp_path / "Projets" / "Microtypo"
    (dossier / "Production").mkdir(parents=True)
    (dossier / "microtypo.md").write_text("# Microtypo\n", encoding="utf-8")
    return dossier


async def _projet(db, user, source_path=None):
    projet = Project(user_id=user.id, name="Script microtypographie InDesign", type=ProjectType.PERSONAL,
                     status=ProjectStatus.ACTIVE, source_path=source_path)
    db.add(projet)
    await db.flush()
    tache = Task(project_id=projet.id, title="Régénérer le script", task_type=TaskType.CODE_GENERATION,
                 status=TaskStatus.COMPLETED, generated_code=SCRIPT,
                 task_metadata={"artifact_path": "microtypographie-fr.jsx"})
    db.add(tache)
    await db.commit()
    return projet, tache


def test_appliquer_refuse_ce_qui_est_douteux():
    texte = "a\nb\nc\nd"
    m = lambda d, f, n: cf.Modification(ligne_debut=d, ligne_fin=f, nouveau=n)  # noqa: E731
    assert cf.appliquer(texte, [m(2, 2, "B"), m(4, 4, "")]) == ("a\nB\nc", ["ligne 2 : `b` → `B`", "ligne 4 : supprimé `d`"])
    assert cf.appliquer(texte, [m(3, 3, "   3 | C")])[0] == "a\nb\nC\nd"   # numéro recopié retiré
    for douteux in ([m(4, 9, "x")], [m(1, 2, "x"), m(2, 3, "y")]):
        with pytest.raises(ValueError):
            cf.appliquer(texte, douteux)


@pytest.mark.asyncio
async def test_la_discussion_corrige_le_fichier_elle_meme(db_session, test_user, mac):
    projet, tache = await _projet(db_session, test_user, "Projets/Microtypo/microtypo.md")
    # Production/ contient une version retouchée à la main : elle est gardée, pas perdue
    (mac / "Production" / "microtypographie-fr.jsx").write_text("// ma version retouchée\n", encoding="utf-8")
    db_session.add(IdeationMessage(project_id=projet.id, role=MessageRole.USER, content=ERREUR))
    await db_session.commit()

    faux = FauxModele({"explication": "app.doBatch n'existe pas dans InDesign : je le retire.",
                       "modifications": [{"ligne_debut": 7, "ligne_fin": 7, "nouveau": ""}]})
    service = IdeationService(db_session, user_id=test_user.id)
    signale = await service._fichier_signale(projet.id, await service.get_conversation_history(projet.id))
    assert signale and signale[1].path == "microtypographie-fr.jsx"
    res = await cf.corriger(db_session, projet, signale[1], ERREUR, "code", client=faux)

    # Le modèle a vu les lignes citées, numérotées, et l'erreur
    systeme = faux.appels[0]["messages"][0]["content"]
    assert '   7 |     app.doBatch("Microtypo");' in systeme and "Ligne : 7" in systeme
    assert faux.appels[0]["format"] == cf.SCHEMA

    await db_session.refresh(tache)
    code = tache.generated_code
    assert "app.doBatch" not in code
    assert r"/[\/\\()]/g" in code                                    # piège ExtendScript corrigé sans modèle
    assert tache.task_metadata["versions"][-1]["contenu"] == SCRIPT  # l'ancienne version est gardée
    assert res.changements[0] == 'ligne 7 : supprimé `app.doBatch("Microtypo");`'

    # Sur le Mac : Production/ à jour, l'ancienne rangée, le manifeste au courant
    assert (mac / "Production" / "microtypographie-fr.jsx").read_text(encoding="utf-8") == code
    anciennes = list((mac / "Production" / pf.ARCHIVES).iterdir())
    assert [a.read_text(encoding="utf-8") for a in anciennes] == ["// ma version retouchée\n"]
    manifeste = json.loads((mac / "Production" / pf.MANIFESTE).read_text(encoding="utf-8"))
    assert manifeste["microtypographie-fr.jsx"] == pf._empreinte(code)
    assert res.ecrit_sur_le_mac == "~/Documents/Projets/Microtypo/Production/microtypographie-fr.jsx"
    assert projet.file_journal[0]["action"] == "a corrigé"

    reponse = cf.message_pour_tom(res)
    assert "J'ai corrigé `microtypographie-fr.jsx`" in reponse and res.ecrit_sur_le_mac in reponse


@pytest.mark.asyncio
async def test_une_modification_qui_casse_le_code_est_ecartee(db_session, test_user):
    projet, tache = await _projet(db_session, test_user)
    faux = FauxModele({"explication": "…", "modifications": [{"ligne_debut": 9, "ligne_fin": 10, "nouveau": "    if (n === 0) {"}]})
    fichier = await cf.fichier_signale(db_session, projet, ERREUR)
    res = await cf.corriger(db_session, projet, fichier, ERREUR, "code", client=faux)
    assert "déséquilibr" in res.refus
    await db_session.refresh(tache)
    assert "if (n === 0) { alert" in tache.generated_code             # pas appliquée…
    assert 'app.doBatch("' not in tache.generated_code                 # … mais les pièges connus, si


@pytest.mark.asyncio
async def test_une_question_sans_erreur_reste_une_conversation(db_session, test_user):
    projet, _ = await _projet(db_session, test_user)
    assert await cf.fichier_signale(db_session, projet, "Comment j'installe microtypographie-fr.jsx ?") is None
    assert await cf.fichier_signale(db_session, projet, "J'ai une erreur dans InDesign") is None   # quel fichier ?
    assert await cf.fichier_signale(db_session, projet, "Syntax error ligne 3") is not None        # le seul script
    # Une réécriture complète passe par une tâche, pas par trois lignes changées
    assert await cf.fichier_signale(
        db_session, projet, "Corrige microtypographie-fr.jsx : réécris-le avec la recherche GREP") is None


def test_les_regles_indesign_sont_dites_au_modele():
    from app.services.code_extendscript import NOTE_EXTENDSCRIPT
    assert "n'écris JAMAIS story.contents" in NOTE_EXTENDSCRIPT
    assert "doc.changeGrep()" in NOTE_EXTENDSCRIPT and "Position.OT_SUPERSCRIPT" in NOTE_EXTENDSCRIPT
    assert '"\\\\x{202F}"' in NOTE_EXTENDSCRIPT   # la barre doublée, telle qu'à écrire en JavaScript


@pytest.mark.asyncio
async def test_la_reponse_de_la_discussion_est_la_correction(db_session, test_user, monkeypatch):
    projet, tache = await _projet(db_session, test_user)
    db_session.add(IdeationMessage(project_id=projet.id, role=MessageRole.USER, content=ERREUR))
    await db_session.commit()
    faux = FauxModele({"explication": "Je retire app.doBatch.",
                       "modifications": [{"ligne_debut": 7, "ligne_fin": 7, "nouveau": ""}]})
    monkeypatch.setattr(cf, "Client", lambda host=None: faux)

    service = IdeationService(db_session, user_id=test_user.id)
    morceaux = [m async for m in service.generate_assistant_response_stream(projet.id)]
    assert morceaux[0].startswith("Je corrige `microtypographie-fr.jsx`")
    dernier = (await db_session.execute(select(IdeationMessage).where(IdeationMessage.project_id == projet.id)
                                        .order_by(IdeationMessage.id.desc()))).scalars().first()
    assert dernier.role == MessageRole.ASSISTANT and "J'ai corrigé" in dernier.content
    assert dernier.meta["correction"] == "microtypographie-fr.jsx"
    await db_session.refresh(tache)
    assert "app.doBatch" not in tache.generated_code


@pytest.mark.asyncio
async def test_la_discussion_d_un_projet_indesign_connait_ses_regles(db_session, test_user):
    """14/12 : la discussion affirmait « le GREP seul ne peut pas appliquer un style »."""
    from types import SimpleNamespace
    projet, _ = await _projet(db_session, test_user)
    service = IdeationService(db_session, user_id=test_user.id)
    messages = [{"role": "system", "content": "x"}]
    await service._avec_le_dossier(projet.id, messages, [SimpleNamespace(
        role=MessageRole.USER, content="réécris microtypographie-fr.jsx avec la recherche GREP")])
    systeme = messages[0]["content"]
    assert "SCRIPTS ADOBE" in systeme and "Position.OT_SUPERSCRIPT" in systeme
    assert "uniquement en français" in systeme
    await db_session.rollback()
