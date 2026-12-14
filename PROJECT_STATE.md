# 🚀 Orchestrateur IA — état du projet

**Dernière mise à jour : 9 décembre 2026**

## 📝 Ce que fait l'outil

Journal d'atelier assisté par IA locale (Ollama) pour un créateur art numérique + tech. Il **pilote** les projets (fiches `.md` dans des dossiers du Mac, décomposition en tâches, dépendances, priorité, pause et sommeil), **passe à l'action** (génération de code et de documents, veille textuelle, visuelle et appels à projets) et **donne envie de faire** (briefing du matin, ce qui t'attend, prochaine action évidente, relance des projets qui dorment).

Tout tourne en local : FastAPI + PostgreSQL dans Docker, React/Vite, Ollama natif sur macOS. Rien ne sort de la machine : les modèles cloud d'Ollama sont refusés.

## 🗓 14 décembre 2026 — scripts InDesign : les pièges d'ExtendScript ; le café voit les lignes citées

Tom a annulé 636-643 (gardé 635, qui régénère tout le script). 635 a tourné : InDesign a d'abord dit « Syntax error » ligne 285 (la même « / » non échappée que la 634 avait trouvée, recopiée par le modèle), puis, une fois corrigée à la main, « app.doBatch is not a function » ligne 1066 ; et `unitesSurface.indexOf(…)` (Array.indexOf, absent d'ExtendScript) aurait suivi.
- `services/code_extendscript.py` : pour un `.jsx` qui n'est pas du React, corrige sans modèle après génération (`corriger_extendscript`) : « / » échappée dans les classes d'expressions régulières (petit lecteur de JS : chaînes, commentaires, divisions ne sont pas touchés) ; `app.doBatch(…)` retiré, et pour InDesign le dernier appel `f();` devient `app.doScript(f, …, UndoModes.ENTIRE_SCRIPT, …)` ; compléments ES3 ajoutés après l'en-tête pour ce que le code utilise (Array.indexOf/forEach/map/filter…, trim, toISOString, Object.keys). Ce qui a été corrigé : `task_metadata.corrections_auto` + log 🩹. Le modèle reçoit aussi `NOTE_EXTENDSCRIPT` quand la tâche/le projet parle d'InDesign/Adobe. Sur la sortie de la 635 : les 3 erreurs corrigées, syntaxe valide (node --check).
- La discussion et le café : un fichier de code nommé dans les derniers messages (ou le seul du projet si un numéro de ligne est cité) est montré numéroté autour des lignes citées (± 40, « lignes 249 à 306 » compris) et jusqu'à la fin (le point d'entrée) — `boite_projets.extrait_cite`. Avant, il ne voyait que les 60 premières lignes et demandait « montre-moi les lignes 1060 à 1070 ». Consigne : donner la ligne exacte, en regardant la fonction qui la contient (sa 1re réponse sur doBatch aurait fait une récursion sans fin). Rejoué sans enregistrer sur la vraie discussion : bonne réponse (supprimer 1066, `app.doScript(appliquerMicrotypographie, …)` à la ligne 1183), 33 s.
- Non fait sans son accord : corriger le résultat de la 635 et sa copie dans le dossier Scripts d'InDesign.

## 🗓 13 décembre 2026 (suite) — tout lit tout ; une correction = une tâche

Retours de Tom : « il faut que tout lise tout » ; une correction de script demandée dans « Discuter avec l'IA » a donné 10 tâches + 2 veilles (projet 232, tâches 634-645).
- Cause : « Proposer des tâches à partir de la discussion » envoie à l'analyse, dont la consigne est « génère un plan d'action complet » ; elle ne voyait que le NOMBRE de tâches existantes. Le chat, lui, annonçait « je vais générer le plan de tâches ».
- `analyze_project(depuis_discussion=True)` (route `/analyze?depuis=discussion`, passé par ProjectDiscussion) : prompt `_build_prompt_suite` — tâches existantes par titre, fichiers produits par chemin, fin de la discussion, son dernier message ; « le plus souvent UNE tâche », « Corriger <chemin exact> » ; plafond `MAX_TACHES_SUITE = 3`, aucune veille. Essai réel sur une copie du projet 232 et de sa discussion : 1 tâche « Corriger microtypographie-fr.jsx » citant l'erreur de la ligne 277 (16 s). Le plan complet (menu « analyse IA ») liste aussi désormais les tâches existantes par titre.
- `_CORRECTION` reconnaît « régénérer / réécrire » : la tâche repart du fichier existant, montré en entier.
- Tout lit tout : `boite_projets.fichiers_pour_une_tache` (documents des autres tâches hors dépendances, fichiers déposés, en-tête du code sauf pour une tâche de code), branché dans les tâches code, document et recherche (`_fichiers_du_projet`, noté au journal) ; « Discuter avec l'IA » d'un projet en cours reçoit le dossier (`IdeationService._avec_le_dossier`) avec « une demande précise = une tâche, pas de GENERATE_TASKS ».
- Les 9 tâches CREATED du lot (635-643) n'ont pas été touchées : à Tom de dire.
- Puis (retour de Tom : « les tâches ne communiquent même pas avec les documents en production ») : la tâche 634 « Analyser… microtypographie-fr.jsx, ligne 277 » avait écrit « le fichier source n'a pas été fourni » ; même avec la boîte, une tâche ne voyait que les 60 premières lignes du code. Désormais un fichier que la tâche NOMME (titre, description, consigne) lui est donné EN ENTIER (40 000 car. au plus), même produit par une dépendance, numéroté pour une tâche qui l'analyse (« 277 | … »), brut pour une tâche de code ; pas de doublon quand le workspace le montre déjà comme « fichier à corriger ». Les tâches administratives reçoivent aussi les fichiers du projet. Sur le vrai lot 634-643 (lecture seule) : toutes reçoivent le script en entier.
  Essai réel (copie de 634 sur un compte jetable) : la tâche trouve l'erreur de la ligne 277 (« / » non échappé dans la classe de `echapperRegex`). Mais avec une limite à 40 000 car. le script numéroté (41 Ko, 1 162 lignes) était coupé ligne 980 et elle concluait « fichier tronqué, pas de point d'entrée » — faux (il finit par `appliquerMicrotypographie();`). Limite portée à 120 000 ; si un fichier doit être coupé, c'est écrit (« le vrai fichier continue, N lignes en tout, ne conclus rien sur la fin »).

## 🗓 13 décembre 2026 — la boîte Projets : l'IA lit les fichiers de ses projets

Retour de Tom : au café, « où sont les fichiers du projet de micro typographie, comment lancer le script ? » → « je n'ai pas accès à tes fichiers ». Le café ne recevait que le résumé des projets.
- `services/boite_projets.py` : `projets_evoques` (nom du projet cité, mots rares pesés plus, « micro typographie » en deux mots reconnu) ; `lire_le_dossier` donne au modèle où sont les fichiers (`~/Documents/…/Production` ou « pas encore sur son Mac »), la liste, puis le contenu — documents les plus proches de sa question d'abord (sinon le guide d'installation était coupé par le budget), en-tête des fichiers de code, ce qu'il a déposé lui-même dans le dossier du projet (hors fichiers cachés et Production/).
- Café (`assistant_conversation.dossiers_evoques`) : le projet cité dans ses 3 derniers messages ; consigne « réponds d'après ces fichiers, étapes une par ligne, manipulations UNIQUEMENT celles des fichiers, jamais « je n'ai pas accès » » ; schéma long (`SCHEMA_TOUR_DOSSIER`, 1 800 car.). Essai réel (qwen4) : réponse fidèle au guide (dossier Scripts, Fenêtre > Utilitaires > Scripts) ; au premier essai il avait ajouté de mémoire un menu d'Illustrator → consigne resserrée.
- Journal : `projects.file_journal` (migration `add_project_file_journal`) — le café « a lu », la synchro « a écrit sur ton Mac » ; affiché en bas de l'onglet Production.
- Les réponses du café avec étapes ou `chemins` s'affichent en Markdown (TaJournee).
- **Garde-fous** (indépendants du modèle) : Docker ne voit plus que `PROJECTS_SUBDIR` (« task management/Projets » dans le .env de Tom), monté au même chemin pour que les `source_path` ne changent pas (22 fiches vérifiées) ; lecture seule ici, l'écriture reste Production/ sans écraser un fichier retouché ; rien ne s'exécute. Port de l'API lié à 127.0.0.1 (le téléphone passe par le proxy du front).
- Constat : le guide du projet 232 parle de `MicrotypographieFrancaise.jsx`, le fichier produit s'appelle `microtypographie-fr.jsx`.

## 🗓 12 décembre 2026 — les fichiers produits : lire, télécharger, savoir où ils sont

Retour de Tom (projet « Script microtypographie française InDesign ») : un clic sur un document de l'onglet Production n'ouvrait rien ; pas de téléchargement fichier par fichier ; il ne savait pas où étaient les fichiers.
- `/projects/{id}/files` renvoie aussi le contenu des documents ; un document s'ouvre (rendu Markdown), un fichier de code aussi, avec « Télécharger » et « Ouvrir la tâche ».
- L'onglet dit où sont les fichiers : `~/Documents/<dossier du projet>/Production` (recopiés à chaque synchronisation) si le projet a sa fiche .md ; sinon « Pour l'instant, ces fichiers ne sont que dans l'outil » + « Les écrire dans mon dossier de projets » (= `write-md` : dossier, fiche, Production/).
- **Aucun `<Toaster>` n'était monté** : les confirmations et erreurs (`toast()`, y compris celles de l'intercepteur de l'API) ne s'affichaient nulle part. Monté dans `App.tsx`, en bas au centre, aux couleurs du journal.

## 🗓 11 décembre 2026 — une veille récurrente = une tâche

Remarque de Tom : chaque passage d'une veille créait une nouvelle tâche (« Veille — X · date ») ; 36 tâches de veille pour 18 veilles chez lui. Les résultats sont rangés par veille (et rattachés à la tâche du passage).
- `services/veille_passages.prochain_passage` : la tâche la plus récente de la veille (non annulée) est remise à READY (rapport, dates, essais remis à zéro ; `metadata.passages` garde les 20 dernières dates ; mots-clés à jour) ; créée seulement la première fois. Une tâche née de la récurrence prend le titre « Veille — nom » ; une tâche venue de la fiche .md garde le sien.
- Utilisé par le job de récurrence (`scheduler.check_veille_recurrence_job`) et par « Relancer » (`/tasks/{id}/veille-rescan`, la page se recharge).

## 🗓 11 décembre 2026 — « Refaire avec ma réponse », et le café protégé

Retour de Tom : il a répondu sous le mail de convocation à l'AG (tâche 599) ; rien ne se refaisait ; dans la conversation, « j'ai répondu, regénère » a créé une deuxième tâche (600). Et « Reporter dans le projet » sur une tâche rangée dans « Le café » a réécrit les mots-clés des 3 revues du café (AG, collégiale…) et la description du café.
- `POST /tasks/{id}/refaire` (rédaction terminée + réponse écrite) : la version actuelle va dans `metadata.versions` (5 au plus) et `version_precedente` ; la tâche repasse READY ; le prompt du livrable donne la version précédente (« garde ce qui va, corrige le reste ») et la réponse (« ne repose pas une question à laquelle il a répondu »). Bouton « Refaire avec ma réponse » sous « Ta réponse ». Essai : le mail refait applique tout.
- Conversation : une demande de reprise (`REPRENDRE` : regénère, refais, j'ai répondu, corrige…) vise le dernier travail rédigé du jour ; pas de nouvelle action_ia ; ce qu'il dit rejoint sa réponse sous la tâche ; carte « Reprendre » avec « Refaire ».
- « Le café » n'est pas un projet : `notes-to-project` / `notes-to-veille` → 409 ; `ProjectResponse.est_cafe` ; le bouton et le panneau « Description du projet » ne s'affichent pas.
- Retour de Tom : après « Refaire », sa réponse restait dans la zone comme si rien n'avait changé. Désormais la réponse déjà appliquée (`metadata.versions[-1].reponse`) s'affiche à part (« ✓ Prise en compte dans la version actuelle », avec « Voir la version d'avant ») et la zone ne garde que les ajouts ; en base, `user_notes` reste entière et les ajouts s'y concatènent (tâches en aval, carnet, fiche .md).
- Réparé avec l'accord de Tom : les 3 veilles du café et la description du café remises comme avant (entrées d'historique de la tâche 599 retirées), chrono oublié du 21/09 supprimé.
- Chrono : l'API renvoie l'entrée seule, l'écran lisait `elapsed_seconds` → « NaN:NaN ». Durée calculée depuis `started_at` (et `start_time`/`end_time` → `started_at`/`ended_at` dans le type). Chez Tom, un chrono tourne depuis le 21/09 (tâche 358).

## 🗓 10 décembre 2026 — le café relié aux projets

Constat : le café ne montrait que ses 3 veilles (une par jour : rien le jeudi), tandis que les 19 veilles des projets travaillaient en silence ; 16 projets actifs sur 22 sans activité depuis 30 jours.
- `cafe.pour_les_projets` : les nouvelles trouvailles des veilles de projets (3 derniers jours, pertinence ≥ 60, 2 par projet, 6 en tout ; projets actifs, en préparation ou en sommeil, pas archivés), avec depuis combien de jours le projet n'a pas bougé.
- Le café (`GET /cafe` → `pour_tes_projets`) les montre sous « Pour tes projets » ; la fenêtre de la barre des menus les signale (« Le café : pour X, Y »).
- Les idées du jour les lisent aussi (donc des idées même sans veille du café ce jour-là) et peuvent nommer un projet en sommeil.
- La conversation les voit (« pour le projet #… , sans activité depuis N j », avec le lien) : consigne de réveiller un projet endormi par une action_ia rattachée à ce projet, qui part de la trouvaille. La tâche préparée atterrit alors dans le projet, pas dans « Le café ».

### Retour de Tom : « je ne comprends pas la section » + un appel d'offres clos
- Chaque trouvaille « Pour tes projets » se tranche : **Garder pour <projet>** (statut saved : le projet la retient, la veille apprend ce registre), **Pas utile** (dismissed : la veille apprend à ne plus la servir), **Ouvrir le projet**. Une trouvaille tranchée ne revient plus au café.
- `cafe.perimee` : date limite passée, ou, pour un appel / une candidature / un marché, toutes les dates citées dans le titre ou le résumé sont passées (la date limite n'est enregistrée que pour 4 trouvailles sur 499). Appliqué au café et aux trouvailles des projets. L'appel d'offres « signalétique » (publié le 6/07, clos le 16/09) ne remonte plus.

### « Prépare-moi une note » et « Pas utile, parce que… »
- `POST /cafe/trouvailles/{id}/preparer` (`conversation.preparer_depuis_trouvaille`) : une action de l'IA acceptée d'office, une tâche de rédaction dans le projet (consigne tirée de la trouvaille : ce que c'est, ce que ça apporte, un premier pas < 1 h), un message dans la conversation du jour ; la trouvaille passe en « gardée ». Un seul travail à la fois (409 sinon). Essai : note pertinente en ~40 s.
- `POST /cafe/trouvailles/{id}/ecarter {raison}` : la raison (raccourcis « Hors sujet », « Pas une vraie ressource »… ou ses mots) va dans `user_notes` ; la veille la lit au prochain passage (exemples hors-sujet « (sa raison : …) » dans `unified_orchestrator` et le carnet de projet `project_memory`).

## 🗓 10 décembre 2026 — lot 3 : l'app « Atelier » dans la barre des menus

Tom : « l'orchestrateur tourne en arrière-plan, ça devient mon back, mais mon front est une simple conversation ».
- `mac/atelier/Atelier.swift` : une app sans icône dans le Dock (tasse de café dans la barre des menus). Clic : une petite fenêtre (420 × 640, WKWebView) sur la page `/conversation`. Clic droit : ouvrir l'atelier complet, recharger, « ouvrir à l'ouverture de session » (SMAppService, coché par Tom lui-même), état de l'accès à Calendrier, quitter. La même app porte le pont Calendrier (elle remplace « Calendrier de l'atelier »).
- `/conversation` (frontend) : la conversation seule, avec une ligne pour le café. Les liens vers le reste de l'outil s'ouvrent dans le navigateur ; la page se rafraîchit quand on rouvre la fenêtre après 2 min. Après la connexion, on revient à la page demandée (plus toujours au tableau de bord).
- `lancer.sh` compile si besoin, installe dans `~/Library/Application Support/Atelier/Atelier.app`, remplace une version plus ancienne qui tourne encore (`version` dans `/etat`). Journal : `~/Library/Logs/Atelier/atelier.log`.
- Pas de widget du bureau : il faudrait Xcode, et un widget ne permet pas de taper du texte.
- Premier essai de Tom dans la fenêtre : à son « super merci », l'assistant a écrit « je te prépare… tu le recevras ce soir » alors que rien ne démarre sans « Vas-y » (et c'est prêt en quelques minutes). La consigne dit désormais de PROPOSER, sans délai inventé ; à un simple merci, une phrase. Et une action encore ouverte n'est plus doublée quand le modèle la repropose.

## 🗓 10 décembre 2026 — l'assistant lit le calendrier du Mac, puis demande

Tom : « avant tout il faut checker le calendrier puis me demander » ; il n'y note pas tout (ni cours, ni train, ni conseil).
- **Le pont** `mac/calendrier/` : un petit serveur Swift (EventKit) lancé par `atelier.command`, à l'écoute sur 127.0.0.1:8765 seulement, protégé par `CALENDRIER_TOKEN` (créé dans `.env` par atelier.command). Il lit les événements du jour, tous calendriers, et n'écrit que dans un calendrier à part « Atelier » (créé au besoin, iCloud si possible). Il ne modifie ni ne supprime rien. C'est une petite app sans icône (« Calendrier de l'atelier »), compilée dans `mac/calendrier/build/` puis installée dans `~/Library/Application Support/Atelier/` : macOS refuse de lancer une app rangée dans ~/Documents, et un binaire nu lancé depuis une autre app se voyait refuser l'accès sans fenêtre. Au premier lancement, macOS demande l'accès à ses calendriers ; journal dans `~/Library/Logs/Atelier/` (le pont fait désormais partie de l'app « Atelier », voir lot 3).
- **L'assistant** (`services/calendrier.py`) : l'ouverture dit ce qu'il a lu (« Dans ton calendrier aujourd'hui : … Il y a autre chose ? » ou « ton calendrier est vide ») et fait partie du fil. Ce qui est pris = le calendrier + ce que Tom raconte, sans doublon ; le code calcule le temps libre. Ce qu'il raconte et qui manque au calendrier est proposé : « Je l'inscris dans ton calendrier ? » → Inscrire / Non (jamais reproposé ensuite).
- Sans jeton ou pont éteint, tout marche comme avant ; une ligne discrète dit ce qui manque (accès à accorder, pont à relancer).
- Piège : les Command Line Tools installés ont un bug connu (deux module maps « SwiftBridging ») ; `lancer.sh` compile en masquant le doublon par un overlay, sans sudo.
- 427 tests (le vrai Calendrier n'est jamais appelé par les tests).

## 🗓 10 décembre 2026 — l'assistant devient une conversation

Le formulaire « ta journée » (texte → horizon → envie → proposition) est remplacé par un fil de discussion (`services/assistant_conversation.py`, `POST /assistant/parler`, colonne `assistant_journees.fil`, migration `add_assistant_fil`).
- **Un tour** : Tom écrit comme il veut. Le modèle rapide relève seulement les créneaux pris (jour aujourdhui/demain/autre, début, fin) ; le **code** calcule le temps libre (`calculer_libre` : de maintenant ou 9 h jusqu'à 19 h, moins ce qui est pris, 6 h au plus par jour). Le modèle des résumés répond ensuite avec ce temps « CALCULÉ » sous les yeux : une intention (agir, proposer, question, répondre), puis une action, une proposition ou une question, puis 2-3 phrases.
- **Pouvoir d'agir** : `action_ia` = un titre court pour la carte + une consigne détaillée + le temps de relecture. « Vas-y » (`POST /assistant/propositions/{id}/lancer`) crée la tâche (consigne + ce que Tom a dit) et lance la génération ; « Non merci » la laisse de côté. Une seule à la fois : le code refuse une nouvelle action tant que la précédente n'est pas relue. Sans projet précis, elle va dans « Le café ».
- **Le code garde la main** : projet inventé ou écarté refusé ; trois refus et il n'insiste plus ; les boutons sous une proposition (Oui, Autre chose, Pas en ce moment, Pas aujourd'hui) sont appliqués sans passer par le modèle ; une proposition laissée sans réponse devient `sans_suite`, pas un refus ; un message sans horaires n'efface pas les créneaux déjà relevés ; une correction du temps à la main reste la sienne pour la journée ; les « #222 » sont remplacés par le nom du projet ; modèle injoignable → 503 et rien d'enregistré.
- **Pièges du modèle trouvés en vrai** (journée de Tom : départ 10 h, retour 21 h 30) : laissé calculer, qwen4 sans réflexion inventait « une fenêtre de 6 h 30 à 10 h » ; un champ facultatif du schéma est **sauté** (gemma sautait la liste des créneaux, qwen sautait `action_ia` en disant « je te prépare… ») → champs obligatoires, null permis ; sans borne de longueur, le message déroulait jusqu'à couper le JSON → `maxLength` et coupe à la dernière phrase entière ; gemma datait du lendemain → jour en choix fermé.
- Deuxième essai de Tom (10/12, 9 h 30) : 7 h « libres » pour une journée pleine. Le modèle rapide avait daté de demain toute sa journée, sans que Tom ait écrit « demain ». Désormais, sans autre jour cité (demain, un nom de jour, une date), tout est aujourd'hui (`recaler`) ; le relevé passe par le modèle de la conversation (un modèle chargé de moins) ; le prompt dit que trajets et soirée ne sont pas du temps libre.
- Bug corrigé au passage : l'API renvoie le statut de tâche en minuscules (`ready`) et l'interface comparait à `READY` : « Demander à l'IA de préparer » (étape 2) ne lançait jamais la génération.
- Vérifié de bout en bout sur un compte jetable avec sa journée : 51 min libres justes, « je te prépare tes questions sur le budget du site », « Vas-y », fiche de questions générée en ~30 s. 423 tests.

## 🗓 10 décembre 2026 — premier essai de Tom : Ollama éteint, et l'envie d'une vraie conversation

- Premier matin : Ollama était éteint. L'assistant s'est rabattu sans rien dire : 6 h « libres » pour une journée pleine (cours de 11 h 45 à 18 h, train, conseil municipal), et un projet choisi par la règle avec « une échéance arrive le 05/10 », une date passée. Désormais, `GET /assistant/aujourdhui` dit si le modèle répond (`modele_joignable`). La page affiche un avertissement, signale une journée qui n'a pas pu être lue et une proposition choisie sans le modèle. Une échéance passée est dite « en retard ».
- Retour de Tom : il attendait une discussion, avec des questions moins normées, et un assistant qui propose d'agir lui-même (« j'avance sur X, tu auras 30 min pour vérifier »). Accord donné : voir l'entrée ci-dessus.

## 🗓 9 décembre 2026 — lot 2, étape 2 : ta journée et UN projet

Page Assistant, sous le café (`services/assistant.py`, `api/v1/assistant.py`, `components/assistant/TaJournee.tsx` ; migration `add_assistant` : `assistant_journees`, `assistant_propositions`).
- **« Qu'as-tu à faire ? »** en texte libre et l'horizon (aujourd'hui, deux jours, la semaine). Le modèle rapide en tire ce qui est pris, l'organisation et le temps libre, que l'utilisateur peut corriger. Le prompt donne la date exacte de chaque jour : sans elle, gemma confondait « demain » et « jeudi ». Le code plafonne le temps libre au maximum possible (jusqu'à 19 h, 6 h par jour suivant) : le modèle ne peut que retirer du temps. Moins d'une heure avant 19 h, l'horizon commence le lendemain.
- **L'envie** : boutons et texte libre. **La proposition** : le modèle des résumés (qwen4) choisit jusqu'à 3 projets avec une raison. Il ne voit que les projets éligibles : en cours, avec un résumé, ni mis de côté, ni refusés aujourd'hui, ni bloqués (la tâche du geste attend une tâche non terminée), et dont le geste tient dans le temps libre. Le code retire les ids inventés. Le reste de la file suit la règle (échéance la plus proche, puis projet oublié depuis le plus longtemps), qui sert aussi quand le modèle n'est pas disponible.
- **Réponses** : oui, autre chose (la suivante est déjà prête, sans attente), pas en ce moment (projet écarté 14 jours), pas aujourd'hui. Ou du texte libre : le modèle rapide le classe et en tire une contrainte (« pas de code aujourd'hui »), et la file est refaite en en tenant compte. Après trois refus, l'assistant n'insiste pas.
- **Après un oui** : « Demander à l'IA de préparer ». C'est la tâche du geste si l'IA peut le faire, sinon une tâche de rédaction. Un seul travail préparé à la fois, et un seul résultat à relire.
- **Le soir** : « Où en es-tu ? », à partir de 17 h et au moins deux heures après le oui. La durée réelle corrige les estimations suivantes : médiane des 10 derniers bilans, à partir de 3 bilans, bornée entre 0,5 et 3.
- Vérifié avec les vrais modèles sur un compte jetable. Une clé React en double (journée n° 1 et proposition n° 1) dupliquait le résumé de la journée : corrigé.
- Tests : test_assistant.py (412 tests).

## 🗓 9 décembre 2026 — lot 2, étape 1 : le café

Revu avec Tom avant de coder : l'assistant commence par un café de 5 à 10 minutes, puis « qu'as-tu à faire aujourd'hui ? » en texte libre, l'horizon (jour, deux jours, semaine), l'envie, et enfin la proposition (étapes suivantes).
- **Chaque veille du café a son jour** (`veille_topics.cafe_jour`, 0 = lundi ; migration `add_cafe`) : elle passe la veille au soir à 18 h, heure de Paris (`cafe.prochain_passage`, branché dans `VeilleTopic.calculate_next_scan`). Si le Mac dormait, elle passe au réveil, toujours après les générations en cours.
- **Trois veilles types** à activer d'un bouton : Appels d'offres (lundi), Revue de presse écologique (mardi), Tendances visuelles (mercredi). Plus la création d'une veille du café (nom, portée, mots-clés, jour). Premier passage lancé tout de suite.
- Elles vivent dans un projet « Le café », créé à la première activation. Sa description sert de contexte au tri par pertinence. La marque est rangée dans `ideation_context`, parce que le formulaire du projet réécrit `features`. Ce projet n'a jamais de résumé.
- **La revue du matin** (`GET /cafe`) : seulement les veilles du jour, 8 trouvailles au plus de la dernière semaine (les écartées exclues). **1 à 3 idées** (`GET /cafe/idees`, modèle rapide, schéma JSON) : un id de projet inventé est retiré. Écrites une fois par jour dans `cafe_du_jour`, refaites seulement si les trouvailles changent.
- Page **Assistant** (`/assistant`, barre latérale) : le café en premier.
- **Modifier une veille du café** : le même formulaire que pour la créer, prérempli (nom, portée, mots-clés, description, jour), avec les mêmes règles (`PATCH /cafe/veilles/{id}`). Une veille type garde sa marque d'origine même renommée : son bouton ne la recrée pas (`cafe.modele_de`).
- Tests : test_cafe.py (402 tests).

## 🗓 9 décembre 2026 — lot 1 : des résumés fiables et des fiches complétées

- **Résumé de chaque projet en cours** (ACTIVE, PLANNING), table `project_summaries` (migration `add_project_summaries`) : où ça en est, ce qui bloque, le prochain geste, sa durée (15 min, 1 h ou demi-journée, pour le geste seulement), qui peut le faire (toi ou l'IA), ce que l'IA peut préparer, ce qui manque dans la fiche, et LA question la plus utile. `services/project_summary.py`.
  - Sources : carnet du projet (`build_project_memory`), tâches ouvertes avec ce qui les bloque, fiche `.md`, les 12 fichiers du dossier modifiés le plus récemment (hors `Production/` et fichiers cachés). Rien de daté du jour : leur empreinte (sha256) dit quand refaire le résumé.
  - Un projet par appel ; réponse contrainte par le schéma JSON (`format=` d'Ollama), revalidée par pydantic (durées et « qui » fermés), une seconde chance puis l'erreur est enregistrée et l'ancien résumé reste. Un id de tâche cité qui n'est pas une tâche ouverte est retiré. Consigne : rien d'inventé, ce qui est absent va dans « manques ».
  - Modèle : nouveau réglage « Résumés » dans Paramètres (`user_settings.ollama_model_summary`, vide = celui de l'analyse) ; réglé sur qwen4 pour Tom. Mesuré : 7 à 26 s par projet.
  - Planificateur toutes les 15 min (premier passage 2 min après le démarrage) : seulement les projets dont l'empreinte a changé, jamais pendant une génération (vérifié avant chaque projet), budget de 10 min par passage, une heure de pause après un échec. Bouton « Refaire » pour forcer.
- **Questions et fiches** : `reponse_vers_projet.py` étendu à une question posée sur un projet sans tâche. `POST /resumes/{id}/precision/proposer` renvoie la description réécrite par le modèle rapide SANS rien écrire ; `…/appliquer` écrit le texte accepté (retouchable) dans la description, l'historique et la fiche `.md`, puis relance le résumé (la question suivante arrive).
- **Page « Résumés »** (barre latérale, `/resumes`) : une carte par projet, l'aperçu de la modification montre en barré ce qui disparaît, en surligné la nouvelle version. Le dashboard ne change pas.
- Le carnet du projet distinguait mal : toutes les tâches non annulées étaient des « Chantiers en cours » ; les terminées sont maintenant « Chantiers terminés » (le résumé du projet 209 croyait qu'il restait neuf chantiers).
- `VERSION_CONSIGNE` entre dans l'empreinte : changer la consigne ou le schéma fait refaire tous les résumés au passage suivant.
- Limite connue : le modèle pose parfois encore deux questions en une (3 sur 21 après le contre-exemple ajouté à la consigne, contre 8 avant).
- Tests : test_resumes.py (393 tests).

## 🗓 9 décembre 2026 — lot 0 du brief « assistant du matin » : réparer avant d'ajouter

Voir `BRIEF-ASSISTANT.md`. Chaque diagnostic a été vérifié dans le code, les logs et la sauvegarde du 01/12 avant correction.

- **Sauvegardes vides** (06, 07 et 09/12 : 20 octets, un gzip vide). Cause lue dans les logs de `db-backup` : `pg_dump … Connection refused`. Quand Docker Desktop relance les conteneurs lui-même, il ignore `depends_on: service_healthy` et le dump part avant Postgres (déjà les 11 et 16/11). `pg_dump | gzip > f && …` ne voyait que le code de sortie de gzip, et la purge à 14 jours tournait quand même. Nouveau script `db-backup/sauvegarde.sh` : attend `pg_isready`, écrit dans un fichier temporaire gardé seulement si `pg_dump` réussit (`pipefail`) et que le dump se termine par sa ligne de fin, purge seulement après une sauvegarde valide en gardant toujours les 3 dernières bonnes, retente au bout d'une heure. Vérifié : Postgres injoignable, mot de passe faux, purge (dossier jetable), puis restauration de la nouvelle sauvegarde dans une base jetable : 130 tâches, 32 projets, même révision que la vraie base. Les bonnes sauvegardes des 24/11, 27/11 et 01/12 sont copiées en `backups/garde-*.sql.gz`, que la purge ignore.
- **Code coupé vers 250 lignes.** Les limites dépendaient du nom du modèle : « qwen3 » → 16 384 tokens de réponse, tout autre → 4 096. `inkling-2-mini` (réglage actuel) et `qwen4` annoncent pourtant 1 048 576 tokens de contexte ; tâche 568 : 9 576 caractères, coupée. Désormais `model_registry` lit le contexte maximal via `/api/show` (`context_length`) et calcule chaque appel (`llm_limits`) : contexte = prompt estimé + réponse + marge, arrondi par paliers (8k, 16k, 32k, 64k : pas de rechargement du modèle à chaque appel), plafonné par `OLLAMA_NUM_CTX_MAX` (65 536) et par le modèle ; si le prompt prend la place, la réponse est réduite plutôt que le prompt tronqué. Appliqué au code, au texte, à l'analyse de projet (qui n'envoyait aucun `num_ctx`), à l'idéation (4 096 fixes) et aux documents (16 384 fixes). Une ligne `🧮 LLM …` par appel : modèle, `num_ctx`, `num_predict`, tokens du prompt et de la réponse, `done_reason`. Sur `length`, la génération de code **reprend là où elle s'arrête** (2 reprises au plus, raccord sans balise ni répétition : `code_cleanup.raccorder`) ; le bandeau « coupé » ne reste que si c'est encore coupé après. Hors Qwen 3, plus de `repeat_penalty 1.1` (il pénalise la répétition, nature même du code) : le modèle garde ses réglages recommandés. Le style propre à Qwen 3 (`/no_think`, double passe des textes, jeton d'arrêt) reste réservé à Qwen 3. Mesuré avec `inkling-2-mini` : un fichier JS de **2 277 lignes** (79 898 caractères) sort complet en 13 min, une reprise après 16 384 tokens, syntaxe valide au raccord (`node --check`) ; contexte 32 768, 25 Go en mémoire (`ollama ps`).
- **Briefing générique depuis le 29/09.** Confirmé en rejouant le prompt réel du 01/12 : 22 projets, réponse limitée à 800 tokens, `done_reason: length`, JSON coupé ; il en faut ~1 000 à 1 300. Le basculement coïncide avec l'import des dossiers du Mac (3 projets le 28/09, 20 le 29). La réponse grandit avec le nombre de projets (`sortie_briefing`) ; le même prompt rejoué rend les 22 projets avec leurs vrais noms. Un repli est journalisé avec la fin de la réponse et enregistré (`daily_reports.fallback_reason`, migration `add_daily_report_fallback`) ; le journal affiche « Briefing de secours : … ».
- **Corrections de bug qui n'aboutissaient pas** (tâche 568, six rejets). Trois causes : le plan de fichiers lui donnait `app-2.js`, fichier neuf qu'aucune page ne charge ; au rejet son code était effacé ; l'erreur de l'aperçu n'était jamais transmise (« il y a une erreur javascript »). Une tâche de correction (« Correction… », « Corriger… », « bug »…, pas une tâche de création) vise désormais le fichier existant et reçoit sa version actuelle en entier avec la consigne de le réécrire corrigé ; « Demander un ajustement » sur une tâche à un seul fichier corrige son code au lieu de le jeter ; les erreurs de la console de l'aperçu sont jointes automatiquement, message exact compris.
- **Aperçu trompeur** (constaté en testant la 568 corrigée : « toujours une erreur javascript », message « Script error. »). La page d'entrée du projet était celle de la tâche « Test et débogage », coupée à 58 000 caractères au milieu d'un `<script>` : l'aperçu y ajoutait app.js, qui tombait DANS ce script inachevé, d'où une seule erreur opaque ; et la page n'a pas le `#viz-canvas` que cherche app.js. Le code corrigé était valide et s'affiche sur une page minimale. Désormais : un `<script>` non fermé est refermé avant d'ajouter les scripts ; une page du projet écrite par une autre tâche, coupée ou sans aucun des éléments que le script attend, est remplacée d'office par la page minimale, avec la raison affichée (`pageInutilisable`, utils/apercu.ts) ; « Script error. » est traduit en clair.
- **Même correctif dans l'onglet Production du projet** (le rapport de diagnostic montrait la même erreur) : même vérification `pageInutilisable`, page minimale d'office avec la raison, bouton « Ouvrir index.html » pour revenir à la page du projet, et la raison reprise dans le rapport « Copier le rapport ».
- **Un seul gros travail à la fois** (la 568 avait attendu 8 min 20 s son premier token) : la notation et les résumés des articles de veille et de financements passent par le modèle rapide (`OLLAMA_MODEL_PROMPT`), comme les « idées de relance » du briefing (`ProjectAnalyzer(..., model=)` impose un modèle). La file des tâches autonomes et les idées de relance attendent le tick suivant tant qu'une tâche est en GENERATING (`services/occupation.py`), vérifié avant chaque tâche du lot. Le rapport radar de la veille reste sur le modèle de l'utilisateur. Tests : test_travail_de_fond.py (374 tests).
- **Catalogue réduit à une seule expérience** (projet de test 209, tâches du 18/11 générées avant la règle « une tâche = son fichier ») : navigation, expérience 1 et expérience 2 écrivaient toutes app.js, aucune tâche n'écrivait la page du catalogue, et le rapport de « Test et débogage » était devenu index.html. Pour que ça ne se reproduise plus :
  - **page d'assemblage automatique** : dès qu'un projet a ≥ 2 scripts au plan et aucune page HTML, `assurer_page_assemblage` (project_workspace.py) crée la tâche « Page d'assemblage : index.html » (CREATED, `metadata.assemblage`), dépendante de toutes les parties, y compris celles ajoutées ensuite. Appelée après le découpage en tâches (`create_tasks_from_suggestions`), la fin de l'idéation et la création d'une tâche de code ;
  - **cohabitation** (`regles_de_cohabitation`, règle 7 du contexte) : la page charge TOUS les scripts et feuilles du plan et réserve `<section id="nom-du-fichier">` à chacun ; chaque script dessine uniquement dans sa section, id et classes préfixés, sans globale ;
  - **tâches transverses** (optimisation, tests…) : un fichier qu'elles créent alors qu'aucune tâche ne l'a encore écrit va dans `annexes/<tâche>/`, jamais page d'entrée ni pris en compte par la cohérence ;
  - **projet web reconnu** même quand aucune tâche ne nomme de fichier, d'après les techniques citées (WebGL, GSAP, Three.js, canvas, scroll…), sauf si une tâche est déjà rattachée à un autre langage.
  Tests : test_page_assemblage.py (381 tests).

## 🗓 Novembre 2026 — passe « simple et utile au quotidien »

Constat au 11/11 : 64 tâches « créées » dormaient, 0 en file, 0 à valider ; le journal annonçait « l'atelier est calme ». L'outil ne lance rien de lui-même et ne montrait pas ce qui attendait.

- **Ce qui t'attend** sur le journal : à valider, en échec (*Relancer*), en cours, et **à lancer** par projet dans l'ordre de priorité (*Lancer*, dépendances respectées). Même bouton *Lancer* dans le tableau des tâches d'un projet.
- La liste des tâches renvoyait **50 tâches maximum** : au-delà, le journal et la page Tâches en oubliaient en silence. Plafond à 500, dépendances incluses en une requête.
- **Briefing sur le modèle rapide** (`OLLAMA_MODEL_PROMPT`) : il arrive en une minute au lieu de plusieurs ; plus d'« idées de relance » (une analyse complète par projet) pour un projet qui a déjà des tâches en attente. La « prochaine action évidente » se limite aux cinq projets prioritaires.
- **`atelier.command`** : un double-clic lance Docker Desktop, Ollama, les services, les migrations et ouvre l'interface. `stop` arrête tout. Open WebUI passe en profil optionnel (`--profile chat`).
- **Navigation sur téléphone** : le bouton ☰ n'ouvrait rien ; il ouvre le sommaire.
- **Paramètres** : un tableau usage → modèle au lieu de cinq cadres de boutons radio ; un compte neuf reçoit des modèles installés, plus mistral/devstral.
- Le journal signale **Ollama injoignable** au lieu de laisser échouer en silence.
- Dépôt nettoyé : scripts obsolètes (`start.sh`, `setup-ollama.sh` qui tirait Mistral 7B, `trigger_gen.sh`, `test_endpoints.py`), `archive/`, `launch.md` (fondu dans le README), `package.json` racine (Vue/Pinia, étranger au projet), composants React jamais importés.

### 18 novembre : une page en trois fichiers, et l'aperçu à la validation
- **Constat** : valider du code sans le voir tourner ; une page de 30 000 caractères, styles et script compris (consigne « page HTML autonome, CSS et JS inclus » ajoutée le 12/11), au bord de la limite de sortie (`num_predict` 8192).
- **Page en trois fichiers** (`project_workspace.bundle_paths`) : une tâche dont le fichier est une page `.html`, dans un projet où aucune autre tâche ne produit de CSS ou de JS, écrit `x.html`, `x.css`, `x.js` en trois appels (`UnifiedOrchestrator._generer_page`) ; le CSS voit le HTML, le JS voit le HTML et un résumé du CSS (contrat d'interface, pas la feuille entière : le prompt restait trop long). Stockage : `generated_code` au format `=== chemin ===` (déjà lu par l'export et Production/), `metadata.artifact_files`. Filets : styles ou scripts écrits dans la page malgré la consigne sont sortis vers leurs fichiers (`extraire_en_ligne`, appel suivant évité si l'extrait est conséquent) ; raisonnement écrit avant le code retiré (`retirer_preambule`) ; réponse à côté (le nom du fichier seul) redemandée une fois puis échec clair (`fichier_plausible`) ; balises ``` retirées fichier par fichier.
- **Plan de fichiers** : « visuel », « génératif », « affiche », « maquette », « mockup », « prototype », « p5 »… donnent `<titre>.html` (le mot « animation » en faisait un `app.js` sans page, donc sans aperçu) ; « css »/« feuille de style » et « javascript »/« js » explicites gardent la priorité.
- **Aperçu à la validation** (`TaskCodeReview.tsx`, `GET /tasks/{id}/apercu`) : fichiers de la tâche + ceux du projet, page d'entrée de la tâche sinon du projet ; assemblage partagé avec l'onglet Production (`utils/apercu.ts`) ; sonde console (message des `Error` lisible, plus « {} »).
- **Ajuster un seul fichier** : `POST /tasks/{id}/reject` accepte `fichier` → code gardé, `metadata.fichier_a_ajuster`, la génération ne réécrit que lui (`_ajuster_un_fichier`, fichier courant montré en entier, jusqu'à 40 000 car.) ; la cible n'est retirée qu'après réussite. *Demander un ajustement* relance aussitôt la génération (avant : tâche laissée « prête »).
- **Modèle** : `num_predict` 16 384 pour qwen (sortie coupée signalée via `done_reason == "length"` → `metadata.fichiers_tronques`, bandeau à l'écran) ; délai d'Ollama 900 s au lieu de 300 (un prompt de 45 000 car. laissait qwen 27B muet plus de 5 min).
- Mesuré sur un visuel p5.js (qwen3.8 27B) : HTML 1 min, CSS 3 min, JS 6 min ; correction du seul HTML : 2 min, CSS et JS identiques à l'octet.

### 18 novembre (suite) : projet sans page, navigation, « Critique »
- **Constat** sur un vrai projet (« Catalogue Expérimentations Visuelles ») : planifié comme un projet Node/Vite (package.json, styles.css, app.js), sans page HTML, donc rien à afficher. Les tâches « Développement de la première expérience 3D », « … deuxième… », « Optimisation » n'avaient pas de fichier : chacune réécrivait app.js en entier, la dernière effaçait les autres. Plus des tâches de code « Test sur différents appareils » et « Déploiement » (58 000 caractères coupés net).
- **Planificateur** (`project_analyzer`) : code web sans installation (pas de package.json, npm, Vite, React ; bibliothèques via CDN), première tâche de code = `index.html`, chaque tâche nomme son fichier dans son llm_prompt, pas deux tâches sur le même fichier sauf une « Intégration » finale ; pas de tâche de code pour tester sur des appareils ou déployer. « Couvre tous les aspects : test, déploiement » retiré.
- **Plan de fichiers** : dans un projet web, une tâche qui crée une partie nouvelle (« Développement… », « Création… », « Réalisation… ») a son propre `<titre>.js` au lieu de réécrire ceux des autres.
- **Aperçu** : page minimale quand le projet n'a pas de HTML (`preparerApercu`, utils/apercu.ts) : styles, scripts (`type="module"` s'ils importent), éléments cherchés par id (`canvas` pour scene/toile/canvas), carte d'imports esm.sh avec les versions du package.json ; bouton *Page minimale* ; l'aperçu d'une tâche montre SA version de ses fichiers (`fichiers_de_la_tache`), même réécrits depuis par une autre. Coupure signalée aussi pour une sortie à un seul fichier.
- **Navigation** : fil d'Ariane d'une tâche = Projets › projet › tâche.
- **« Critique »** = chemin critique (marge nulle). Tâches enchaînées ou sans durée estimée : toutes à marge nulle, toutes « critiques ». L'étiquette n'apparaît plus que si une partie seulement des tâches ouvertes l'est. Rien à voir avec la priorité (P1 · Urgent).

### 12 novembre : livrables utilisables, et répondre à une tâche
- **Livrables** : sur un vrai appel d'offres, huit tâches terminées et rien d'utilisable. Causes : cahier des charges fourni **tronqué à 6 000 caractères** (budget porté à 14 000 / 24 000) ; documents coulés dans un gabarit « Introduction / Contenu / Conclusion » de 250 mots (remplacé par `livrables.py` : plan tiré des sous-tâches, concret exigé, `[À COMPLÉTER : …]` pour les données manquantes, pas de plafond par section) ; « recherche » qui rendait un plan de recherche (elle cherche maintenant : requêtes par le modèle rapide, SearXNG, pages lues, synthèse sourcée [n]) ; code visuel demandé en Python/Pillow (l'analyse et le prompt de code exigent une page HTML autonome pour tout ce qui se regarde).
- **Ta réponse** (`tasks.user_notes`) : bloc sous chaque tâche terminée. Injecté dans le contexte amont des tâches dépendantes (« font autorité »), dans le carnet de projet (donc toutes les veilles), et dans les prompts de relance. Bouton *Mettre à jour la veille du projet* → `POST /tasks/{id}/notes-to-veille` (`veille_update.py`) : le modèle rapide propose mots-clés à ajouter / retirer / exclure, l'historique d'affinage garde la note, `next_scan` passe à maintenant.
- **La réponse et les mots-clés vont dans la fiche** : « Réponse : … » sous la tâche (lu et écrit par `project_markdown`, inverse exact), « mots-clés: » de la ligne de méta mis à jour quand la veille évolue ; retouches chirurgicales (`reporter_dans_la_fiche`), empreinte mise à jour pour que la sync ne les relise pas comme une modification de l'utilisateur. Dans l'autre sens, une « Réponse : » ou des mots-clés retouchés à la main dans la fiche remontent dans la tâche et le sujet de veille. Bouton idempotent (même réponse → pas de nouvel appel au modèle), panneau « Veilles du projet » sous la réponse (`GET /projects/{id}/veille-topics`).
- **La réponse réécrit la description du projet** (12/11, après « il ne met pas à jour la fiche de projet ! » : la fiche disait toujours « À préciser : zone, montants… ») : bouton *Reporter dans le projet* → `POST /tasks/{id}/notes-to-project` (`reponse_vers_projet.py`) : le modèle rapide réécrit la description en intégrant la réponse (règles : ne rien changer d'autre, n'inventer rien ; proposition refusée si vide, sectionnée ou démesurée → repli : réponse ajoutée datée à la fin), `projects.description_history` garde les versions précédentes (idempotence), `ecrire_description` remplace le texte entre `# Titre` et la première tâche de la fiche. Panneau « Description du projet » sous la réponse.
- **Occurrences de veille** : titrées `Veille — <sujet> · JJ/MM/AAAA` (copier le titre de la précédente faisait renuméroter la fiche à chaque export : « (3) (2) ») et exclues de la fiche .md (`est_occurrence`) ; leurs résultats sont dans Production/.
- Récurrence des veilles (pour mémoire) : un `VeilleTopic` par sujet ; toutes les 15 min le planificateur crée une **nouvelle** tâche « Veille — … » en READY quand `next_scan` est passé, puis replanifie ; les occurrences passées restent.

### Octobre 2026
- **Projets en liste compacte** dépliable (vue d'ensemble sans défiler), **ordre de priorité** par glisser-déposer, **pause** (avec date de reprise automatique) et **sommeil**.
- **Fiches `.md`** : un dossier du Mac choisi dans Paramètres, un sous-dossier par **espace**, un dossier par projet avec sa fiche ; synchronisation toutes les 30 s dans les deux sens (cases cochées), fichiers générés rangés dans le dossier du projet, bouton *Écrire la fiche*.
- **Discussion avec l'IA sur un projet existant** pour en tirer des tâches ; page projet en onglets.
- Chaînage des tâches (chaque rédaction reçoit les résultats en amont), fichiers reliés entre eux, export du projet en bloc, aperçu qui reconnaît le langage d'après le contenu.

## ✅ Ce qui fonctionne (vérifié de bout en bout)

### Pilotage
- Création de projet par **dialogue d'idéation** (streaming SSE) puis finalisation.
- **Analyse IA** : décomposition en 10-15 tâches avec sous-tâches, priorités, dépendances et veilles suggérées ; création en un clic.
- **Score de maturité** : il note la qualité du **plan** (dépendances 30 %, descriptions 20 %, échéances 20 %, chemin critique 30 %) et **jamais ce qui a été produit**. L'intitulé et le sous-titre de l'interface le disent explicitement, sans quoi il se lit comme un taux d'avancement.
- **Chemin critique** (CPM) avec dates projetées et **frise Gantt SVG interactive** (étirer une estimation, créer une dépendance en glissant) ; score de maturité et conseils.
- Chrono par tâche (widget dans la barre), séries de jours productifs.

### Action
- **Génération de code** (revue manuelle, édition inline, regénération avec instructions) et **de documents**. Les tâches de code d'un même projet partagent un **plan de fichiers** (une tâche = un fichier) et voient le code déjà produit : le HTML référence le bon `styles.css`, le CSS réutilise les vraies classes.
- **Veille** par scope (actualités, tech, culturelle, financements, académique, **visuelle**), alimentée par **SearXNG auto-hébergé** (métamoteur local : Google + Brave + DuckDuckGo agrégés, sans clé ni quota) **et par tes propres flux RSS** (Paramètres → « Mes flux de veille ») : chaque flux ajouté est vérifié et ses thèmes déduits de son contenu, pour que la veille choisisse les sources adaptées au *sujet* (typographie → tes flux design ; climat → tes flux écologie). Un petit catalogue intégré complète quand la bibliothèque est vide. Anti-doublon persistant par sujet — chaque scan ne ramène que du neuf. Si le filtre lexical est trop étroit, la récolte est complétée par les dernières entrées et c'est l'analyse LLM qui tranche — récurrente (quotidienne/hebdo/mensuelle) ou **one-shot** ; rapport radar **illustré** — les moteurs et les flux fournissent déjà une vignette pour la plupart des résultats (23/45 sur SearXNG, ~100 % sur les flux), elle est conservée au lieu d'être jetée, et un bouton envoie l'illustration d'un article vers le moodboard — avec pépites, affinage par mots-clés qui apprend des résultats écartés, relance immédiate.
- **Appels à projets** : requêtes dédiées, extraction LLM des deadlines depuis les pages, tuile « Échéances à venir », Aides-Territoires en option (clé gratuite).
- **Moodboard** : Openverse, Wikimedia Commons, Art Institute of Chicago, Met Museum, flux RSS design et **Are.na** (collections curatées, `ARENA_ACCESS_TOKEN`) **Internet Archive** (sans clé ; meilleur rendement mesuré : 62 % d'images pertinentes, médiane 90) et, si la clé gratuite est renseignée, **Pexels** — seule source dont les images sont réutilisables sans vérifier les droits au cas par cas — épinglables par projet. Le moodboard rassemble **tout le visuel du projet** : les références collectées par la veille, les images déposées dans l'espace documents, et celles ajoutées à la main (par URL ou par fichier, bouton « Ajouter une image »). Une image que tu as choisie et dont l'adresse est morte reste affichée avec la mention « introuvable » au lieu de disparaître en silence. **Chaque vignette est regardée par un modèle vision** (gemma4, ~0,7 s) qui la note et la décrit : indispensable, puisque les sources nomment leurs images `IMG_8531.JPG` et qu'une image titrée « Brutalist Design » était un tracteur. La description remplace les titres illisibles. Une image que le modèle n'a pas pu regarder est **rétrogradée** sous le seuil : son score lexical atteint 95 dès qu'un mot de la requête traîne dans son titre, et une vignette injoignable se retrouvait en tête. Filtrées par pertinence : un moodboard vide plutôt qu'au hasard.
  ⚠️ Les images Are.na sont des **références** rassemblées par des utilisateurs, pas des visuels libres de droits.

### Proactivité
- **Briefing du matin** (8h) en français, ton d'atelier : top 3 du jour, **prochaine action évidente** par projet, échéances de financement intégrées.
- **Détection de stagnation** (7 jours sans activité) → suggestions de relance créables en un clic.

### Mémoire
- **Espace documents par projet** (`project_documents`, panneau dans la page projet) : notes, extraits de code et **images** déposés par l'utilisateur. Injectés dans les prompts selon la tâche, avec budget (12 000 car., 6 000 par document) ; au-delà les documents sont seulement cités. Les images ne partent qu'aux modèles annonçant `vision` (qwen3.8 et gemma4 l'annoncent), 3 au maximum. PDF hors périmètre : extraction trop coûteuse en local.
- **Carnet de projet** (`services/project_memory.py`) assemblé à la demande depuis la base (description, idéation, chantiers en cours, résultats gardés/écartés) et injecté dans toutes les générations de requêtes : veille, veille visuelle, financements. Jamais stocké, donc jamais périmé ; il apprend de ce que tu gardes et de ce que tu jettes.
- Volumétrie mesurée : le projet le plus fourni tient en ~1 800 tokens pour une fenêtre de 16k–32k — pas de recherche vectorielle nécessaire à ce stade.

### Sources de veille
- **Bibliothèque de flux personnelle** (`rss_feeds`, API `/settings/feeds`, UI dans Paramètres) : on ajoute une URL, elle est **vérifiée immédiatement** (un flux mort est refusé avec son motif) et ses **thèmes sont déduits** du titre, des catégories déclarées et des mots récurrents des entrées. À correspondance égale, tes flux passent devant le catalogue intégré.
- Bouton « re-vérifier » par flux : les sources meurent sans prévenir (deux des flux écolo de départ renvoyaient 404 depuis des mois).
- Garde-fou anti-SSRF à l'ajout : uniquement du http(s) public.

### Suivi d'exécution
- **Avancement en direct** (`services/task_progress.py`, champ `progress` de `GET /tasks/{id}`) : étape courante et compteur *n/N* pendant l'analyse. Registre en mémoire — la phase d'analyse tourne dans un savepoint, y écrire depuis une autre session bloquerait sur le verrou de la ligne `tasks`. S'efface après un redémarrage, ce qui signale une tâche morte au lieu de figer un faux avancement.

### Recherche web
- **SearXNG** (`docker compose up -d searxng`, `SEARXNG_URL`) est le backend prioritaire : métamoteur local, ni clé ni quota, lié à `127.0.0.1:8888`. Config dans `searxng/settings.yml` — **`json` doit figurer dans `search.formats`**, sinon l'API répond 403 (le backend le dit explicitement dans les logs).
- Ordre des backends : SearXNG → Brave (si clé) → DuckDuckGo. Repli automatique si SearXNG ne rend rien.
- Contexte : DuckDuckGo répondait 202 sur 100 % des requêtes (veille textuelle à zéro résultat) et l'offre gratuite de Brave n'existe plus. Après bascule : 42 résultats bruts, 11 pertinents sur une veille tech qui en rendait 0.

### Socle
- Scheduler (queue toutes les 2 min, veilles toutes les 15 min, watchdog 5 min, fiches `.md` toutes les 30 s, briefing 8h heure de Paris rattrapé au réveil), retry avec backoff.
- **Registre de modèles** : si un modèle Ollama configuré n'existe plus, repli automatique sur un modèle installé ; thinking désactivé par détection de capacités.
- Design system « journal d'atelier » (papier/encre/vermillon, Fraunces + Archivo), PWA installable.
- **~370 tests** backend (`./run_tests.sh`), sauvegardes Postgres quotidiennes (`./backups/`), rotation des logs.

## 🔒 Sécurité (audit du 19/09/2026)
- Isolation par utilisateur sur tous les endpoints ; 401 sans jeton, 404 sur les données d'autrui.
- Postgres et SearXNG liés à `127.0.0.1` (Open WebUI optionnel, profil `chat`) ; anti-brute-force sur le login (10 échecs / 15 min) ; garde-fou SSRF sur les récupérations de pages.
- Dépendances à jour (fastapi 0.141 / starlette 1.6, react-router 7, 0 vulnérabilité npm).
- À faire par toi : renforcer `POSTGRES_PASSWORD` ; ajouter une clé Brave Search pour fiabiliser la recherche web.

## 🤖 Modèles Ollama
| Usage | Modèle | Réglage |
|---|---|---|
| Code, documents, analyse, idéation | au choix dans Paramètres (déc. 2026 : `inkling-2-mini:26b-a5b-nvfp4` ; `qwen4:35b-a3b-nvfp4` installé ; `qwen3.8` désinstallé) | Paramètres (par utilisateur) |
| Requêtes de veille, scoring, briefing | `gemma4:12b-mlx` | `OLLAMA_MODEL_PROMPT` dans `.env` |

Les modèles changent souvent : ne jamais coder un nom en dur, passer par `backend/app/services/model_registry.py`. Préférer les variantes `-mlx` (Apple Silicon).

## 🐛 Bugs notables corrigés en 2026
- Génération LLM qui coupait au premier token (stop token vide) ; boucles de thinking sur qwen3.6+ (`think=False` natif).
- Analyse de projet vide (accolades doublées dans un prompt non-f-string ; appel Ollama synchrone qui gelait l'API ; modèle supprimé → 404 silencieux).
- Création des tâches suggérées qui relançait toute l'analyse ; veilles suggérées jamais planifiées ; veilles récurrentes dupliquées toutes les 15 min.
- « Créer X tâches » en 500 : lecture de `task.dependencies` après commit (lazy-load synchrone interdit en async) → insertion directe dans `task_dependencies`.
- Tâches de code cloisonnées : le HTML ignorait le CSS et le JS produits par les autres tâches → plan de fichiers partagé (`services/project_workspace.py`).
- Code généré encadré de balises ``` : nettoyé avant écriture (`services/code_cleanup.py`).
- Veille visuelle aberrante : le projet n'était jamais lu (requête littérale « veille visuelle »), les requêtes étaient trop longues pour des APIs à mots-clés (« glitch » → 20 images, « glitch art brutalist aesthetic » → 0), et aucun filtrage ne s'appliquait → `services/project_memory.py` + notation par couverture de requête.
- Flux RSS CreativeApplications mort (« RSS Feed Inactive ») → remplacé par Hyperallergic et Dezeen ; Openverse plafonné à 20 (401 au-delà) ; concurrence réseau bridée (DNS du conteneur saturé).
- Are.na : `/v2/search/blocks` renvoie 403 pour tout le monde → on passe par `/v2/search/channels` puis le contenu des collections, ce qui vaut mieux (curation humaine).
- **Streaming Ollama bloquant** : le client *synchrone* était itéré dans une coroutine, gelant toute l'API pendant chaque génération (mesuré : zéro tick de la boucle d'événements en 7,4 s ; health check en échec). Passage à `AsyncClient` + `async for` ; `document_generator` déporté en thread.
- Page projet qui remontait en haut à chaque modification du Gantt : `fetchProjectStats` passait `loading` à `true` et le loader plein écran démontait la page. Il ne s'affiche plus qu'au premier chargement.
- Tâches affichées « en vrac » : le tri topologique du chemin critique n'était pas utilisé. Rang numéroté, badge « À faire maintenant » et marqueur « Bloquée » avec ses dépendances.
- `create_all` au démarrage créait les tables des nouveaux modèles avant Alembic : chaque migration échouait ensuite sur « table already exists » et le schéma pouvait diverger en silence. Le démarrage **vérifie** désormais la révision et prévient si elle est en retard, sans rien créer.
- Rechargement uvicorn déclenché par tout fichier sous `backend/` (y compris les tests) : il tuait les tâches de fond en cours. Surveillance restreinte à `app/`.
- Moodboard qui débordait de toute la page : `<main className="flex-1">` sans `min-w-0` ne peut pas rétrécir sous la largeur intrinsèque de son contenu, et une légende `truncate` (nowrap) imposait 4 972 px dans une fenêtre de 1 440. Corrigé sur les six pages concernées.
- Vignettes chargées en `loading="lazy"` masquées en `display:none` : une image masquée n'entre jamais dans le viewport, donc n'est jamais chargée. Squelette superposé plutôt que masquage.
- **La portée choisie dans le formulaire de veille était ignorée** : elle était enregistrée dans `task_metadata['scope']` mais jamais relue, et l'orchestrateur créait systématiquement un sujet « actualités ». Choisir « Visuelle » n'avait donc aucun effet. La portée décide désormais du pipeline, et un sujet incohérent hérité du bug bascule vers la portée demandée.
- Tâche « à valider » sans contenu : impasse totale (rien à valider, à rejeter ni à relancer, le type `document_writing` n'étant pas relançable). La relance est autorisée quand il n'y a rien à perdre, et l'interface explique la situation au lieu de n'afficher qu'un en-tête.
- **Une tâche pouvait être « terminée » sans avoir rien produit** : le projet s'affichait alors comme abouti, toutes tâches faites, sans qu'aucun fichier n'existe. L'orchestrateur ne vérifiait jamais qu'un contenu avait été généré. Il marque désormais la tâche en échec — visible et relançable — et la page l'explique au lieu d'annoncer une réussite.
- Nouvel indicateur « avec un résultat réel » (`tasks_with_output`) : compter les statuts ne dit rien de ce qui existe.
- Flux d'actualité obsolètes corrigés : Yale E360 → `/feed.xml`, The Ecologist → `/rss` (les anciennes URL renvoyaient 404) ; Prosthetic Knowledge écarté (blog retiré).
- Recherche de financements qui renvoyait des datasets data.gouv au lieu d'appels à projets.
- `GET /tasks/{id}/logs` en 500 ; CORS hardcodé ; ~30 erreurs TypeScript qui cassaient `npm run build`.


## 🗺 Pistes suivantes

Côté code, tout est en place (19/09/2026) :
- **Recherche web** : Brave utilisé automatiquement dès que `BRAVE_SEARCH_API_KEY` est renseignée.
- **Accès distant** : API en chemin relatif + proxy Vite (`allowedHosts`), prêt pour Tailscale (voir README, « Depuis le téléphone »).
- **Gantt interactif** : poignée pour étirer l'estimation, glisser une barre sur une autre pour créer une dépendance.
- **Notifications** : briefing de 8h envoyé via ntfy si `NTFY_TOPIC` est configuré (`POST /reports/daily/generate?notify=true` pour tester).
- **Veille visuelle** : Wikimedia Commons et flux RSS design (Colossal, designboom, CreativeApplications, ou `topic.sources`) en plus d'Openverse / AIC / Met.

Sources écartées volontairement : **Unsplash** (API réservée aux usages « non-automated », appel obligatoire à `links.download_location` à chaque sélection, attribution par lien profil UTM — incompatible avec une veille programmée), **Cosmos.so** (section 8(F) de ses conditions : accès automatisé interdit, endpoint privé nécessitant un jeton perso) et **Pinterest** (pas de recherche publique dans l'API officielle, interdiction de stocker les données, et depuis le 18/08/2026 interdiction expresse d'alimenter des modèles d'IA). Ne pas y revenir via des wrappers tiers, qui font le même scraping.

Ce qui dépend de toi : créer la clé gratuite Pexels si tu veux cette source ; installer Tailscale (+ `tailscale serve`), installer l'app ntfy et choisir un topic. Idées ensuite : Web Push natif (une fois en HTTPS), Gantt avec déplacement des échéances, export PDF du briefing.

## 💡 Reprise de session
Lire ce fichier, puis `PROJECT_STRUCTURE.md` pour l'architecture. Lancer : `./atelier.command`, vérifier `curl localhost:8000/health`, tests : `./run_tests.sh`. Avant toute modification du backend, vérifier qu'aucune tâche n'est en `GENERATING` : le rechargement d'uvicorn tue les tâches de fond.
