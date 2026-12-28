<!-- Généré depuis skills/brain/src/moteur.md par scripts/docs-generer.py — ne pas éditer ici. -->
# brain-engine — le moteur

`brain-engine/` : l'API (`server.py`, port `BRAIN_PORT`, 7700), le serveur MCP
(`mcp_server.py`, port `BRAIN_MCP_PORT`, 7701), l'indexation (`embed.py`) et
la couche de données (`db.py`, et le CORE : livré dans `brain-engine/core/` dans un
fork, installé en paquet dans l'instance d'origine).

Deux racines, une seule source, `brain-engine/racines.py` : la **data** (le
brain servi) est reçue par `BRAIN_ROOT`, sinon c'est le parent du programme ; le
**programme** (`.env.local`, `schema.sql`) se sait où il est. Aucun module ne
déduit plus la racine de sa propre position — un test le vérifie dans l'AST.

## Les commandes

```bash
bash scripts/brain-engine.sh start     # l'API et le serveur MCP
bash scripts/brain-engine.sh stop      # seulement ce que start a lancé
bash scripts/brain-engine.sh status
bash scripts/brain-engine.sh embed     # indexer (Ollama + nomic-embed-text)
bash scripts/brain-engine.sh install systemd   # unités UTILISATEUR
```

`stop` n'arrête que ce que `start` a lancé, par son fichier de PID. Un moteur
lancé par systemd s'arrête par `systemctl --user stop brain-engine`.

**Les deux portes se lancent par `brain servir`** (`brain-engine/serve.py`) :
`start` et les unités systemd passent par lui. La déclaration — ports, mode,
secrets, scopes du MCP local — se décide là et nulle part ailleurs : pour
changer un port, `.env.local` ; jamais une ligne `Environment=` dans une unité.
`brain servir http` et `brain servir mcp` remplacent leur processus par le serveur
(le PID suivi est le sien) ; `brain servir` seul tient les deux au premier plan.
MYSECRETS est lu comme un `EnvironmentFile`, jamais exécuté.

## Les 110 routes de l'API

| Méthode | Route | Ce qu'elle fait |
|---|---|---|
| GET | `/agents` | Liste les agents, avec leur classification dérivée depuis agents/CATALOG.yml. |
| GET | `/agents/{agent_id}` | Un agent : sa ligne de `/agents`, d'où il vient (`noyau`, `instance`, ou `assemblé` par |
| POST | `/ambient/notify` | Diffuse un évènement aux clients WebSocket — un compagnon de bureau qui écoute `/ws`, par exemple. |
| GET | `/boot` | — |
| GET | `/brain/{path:path}` | Lit un fichier brain. Localhost = owner, sinon auth requise. |
| PUT | `/brain/{path:path}` | Écrit ou met à jour un document brain. |
| GET | `/bsi/auteurs-par-repli` | Les gestes sur un signal signés de l'instance faute d'auteur, comptés. |
| GET | `/bsi/claims` | Liste les claims BSI depuis la base. |
| POST | `/bsi/claims` | Crée un claim BSI dans la base. |
| POST | `/bsi/claims/close-stale` | Ferme les claims restés ouverts au-delà de leur expiration. |
| POST | `/bsi/claims/touch` | Repousse l'expiration des claims ouverts — le signe de vie du BSI. |
| PATCH | `/bsi/claims/{sess_id}` | Met à jour un claim BSI (status, result, close). |
| POST | `/bsi/claims/{sess_id}/echeance` | Une session choisit la prochaine échéance de SON claim (tranché de l'owner). |
| GET | `/bsi/locks` | Liste les locks actifs depuis la base. |
| POST | `/bsi/locks` | Acquiert un lock fichier. Échoue si déjà tenu par un autre holder. |
| DELETE | `/bsi/locks/{filepath:path}` | Libère un lock fichier. Seul le holder peut libérer. |
| GET | `/bsi/network` | Vue réseau BSI — état de chaque peer + claims open agrégés. |
| POST | `/bsi/sessions/contexte` | `{ agent_session, pct? , pret? , guetteur? }` : le remplissage du contexte d'une session (0-100), |
| GET | `/bsi/signals` | Les signaux entre sessions — `pending` par défaut, `all` pour tous les états. |
| POST | `/bsi/signals` | Émet un signal (`to`, `type`, `payload`, `projet`, `agent_session`) et l'annonce sur `/ws`. |
| POST | `/bsi/signals/annonce` | Annonce sur `/ws` un signal DÉJÀ écrit — `bsi:signal:new`. |
| POST | `/bsi/signals/{sig_id}/accuser` | `pending` → `delivered`, et `bsi:signal:accuse` sur `/ws`. |
| POST | `/bsi/signals/{sig_id}/rappel` | L'owner rappelle un signal : un NOUVEAU signal au même destinataire, qui cite |
| POST | `/bsi/signals/{sig_id}/suivi` | Pose `vu` ou `en_cours` (avec `lien` : une PR, une fiche) sur un signal, et |
| GET | `/demandes` | Les demandes à l'owner : les ouvertes et les lancées, puis les `closes` dernières. |
| POST | `/demandes` | Une session pose une demande : `commande`, `dossier`, `pourquoi`, `surveiller`. |
| POST | `/demandes/{demande_id}/fin` | La fin d'une demande lancée : `code`, `sortie`, `renvoyer`. La session l'apprend. |
| POST | `/demandes/{demande_id}/lancer` | L'interface de l'owner vient de la lancer — sur son poste ; ici rien ne se lance. |
| GET | `/demandes/{demande_id}/pr` | Ce que la forge dit de la PR d'une demande, lu par le moteur, jamais par l'interface. |
| POST | `/demandes/{demande_id}/refuser` | L'owner refuse une demande ouverte, avec un `mot` ; la session l'apprend. |
| POST | `/demandes/{demande_id}/retirer` | La session qui l'a posée retire une demande encore ouverte. |
| POST | `/demandes/{demande_id}/suivi` | Le lanceur confirme une exécution réelle. Aucun texte libre ni destinataire fourni. |
| GET | `/docs` | Les pages de docs/*.md, avec leur libellé, groupe et ordre déclarés. |
| GET | `/docs/{filename}` | Retourne le contenu brut d'un fichier docs/*.md. |
| GET | `/doctor` | Le dernier rapport du doctor : `{en_cours, lance_le, fini_le, duree_s, verdict, |
| POST | `/doctor` | Lance le doctor en tâche de fond (plusieurs minutes) ; `409` s'il tourne déjà. |
| GET | `/epingles` | Les fiches épinglées, par cible puis dans leur ordre. |
| POST | `/epingles` | Épingle `fiche` sur `cible` (`bord` ou un chantier), en dernier. L'owner seul. |
| POST | `/epingles/ordre` | Les épingles d'une `cible` dans l'ordre de `ids` — toutes. L'owner seul. |
| DELETE | `/epingles/{epingle_id}` | Désépingle. L'owner seul. |
| GET | `/fiches` | Les fiches du backlog, ouvertes et closes, lues dans leurs index générés. |
| GET | `/fiches/mandat/forme` | Ce que CE moteur sait lire et composer d'un mandat : les champs d'une place, les rôles, les |
| GET | `/fiches/{fiche}` | Une fiche, son texte (`texte: null` si elle n'est pas éclatée en fichier) et sa `version`. |
| POST | `/fiches/{fiche}/mandat/composer` | Le texte ENTIER d'une fiche de mandat avec les places qu'on lui propose — sans rien écrire. |
| GET | `/file` | La file : par machine, les sans-machine à part, les propositions ouvertes. |
| POST | `/file` | Ajoute une entrée en bas de sa machine. L'owner, un pilote, ou une session dans son chantier. |
| GET | `/file/ancien-chemin` | Les inscriptions d'exécutants par l'ancien chemin, comptées en trois cas. Boucle locale. |
| GET | `/file/invitations` | Les invitations EN ATTENTE. Boucle locale. |
| POST | `/file/ordre` | Réordonne les entrées à venir d'une machine. L'owner seul — le pilote le propose. |
| POST | `/file/propositions` | Propose à l'owner un ordre, une bascule, un retrait, ou de garer / reprendre un chantier. |
| GET | `/file/propositions/passees` | Les propositions décidées, les plus récentes d'abord. |
| POST | `/file/propositions/{prop_id}/accepter` | L'owner accepte : la proposition s'applique. |
| POST | `/file/propositions/{prop_id}/refuser` | L'owner refuse : rien ne bouge, la proposition se ferme. |
| POST | `/file/propositions/{prop_id}/rejouer` | L'owner rejoue une proposition passée : un geste neuf, maintenant. L'owner seul. |
| POST | `/file/suivant` | Prend la suivante pour `machine`, selon la place pour du lourd. |
| GET | `/file/tient` | La garde d'une PR : la session `agent_session` tient-elle une entrée prise ? |
| POST | `/file/{entree_id}/activite` | Dit l'étape en cours d'une entrée prise (« export du décor »). |
| GET | `/file/{entree_id}/activites` | Les étapes dites d'une entrée, la plus ancienne d'abord. |
| POST | `/file/{entree_id}/basculer` | Passe une entrée à venir sur une autre machine. L'owner seul — le pilote le propose. |
| POST | `/file/{entree_id}/decliner` | La session à qui l'entrée est proposée la décline, avec un mot. Une session. |
| POST | `/file/{entree_id}/finir` | La dit faite. L'owner, un pilote, ou la session à qui elle est. |
| POST | `/file/{entree_id}/invitations` | Qui TIENT l'entrée invite une session à en devenir exécutant. |
| POST | `/file/{entree_id}/invitations/accepter` | La session invitée accepte : son claim devient exécutant de l'entrée. Elle seule. |
| POST | `/file/{entree_id}/invitations/decliner` | La session invitée décline, avec un mot (exigé). Elle seule. |
| POST | `/file/{entree_id}/invitations/revoquer` | Retire une invitation EN ATTENTE. |
| POST | `/file/{entree_id}/prendre` | Prend une entrée à venir. L'owner, un pilote, ou une session. |
| POST | `/file/{entree_id}/proposer` | L'owner propose une entrée à venir à une session vivante. L'owner seul. |
| POST | `/file/{entree_id}/reprendre-entree` | Transfère une prise orpheline sans la remettre en file. |
| POST | `/file/{entree_id}/retirer` | La retire de la file. L'owner seul — le pilote le propose (une session aussi, pour l'une de |
| GET | `/focus` | Le focus : le cap (à la main), les fiches en cours (calculées), la dernière session. |
| GET | `/forge/issues` | Les issues ouvertes des projets, avec la fiche qu'elles portent (`[ATL-8] …`). |
| GET | `/forge/pulls` | Les PR des projets, lues sur la forge par le moteur (lecture seule, cache 60 s). |
| GET | `/health` | Sanity check — vérifie que le moteur répond. |
| GET | `/machine/charge` | La charge de cette machine : CPU, mémoire, pression (PSI), processus lourds, kills d'oomd. |
| GET | `/machine/charge/historique` | Les relevés de cette machine depuis `depuis` (date ISO UTC, ou `6h`) — 24 h par défaut. |
| POST | `/machine/cible` | Le dossier de compilation d'un claim ouvert : `<racine>/compilations/<sess_id>/`, |
| GET | `/machine/disque` | La place sur le disque des dépôts, par projet : la place libre (maintenant), et le |
| POST | `/machine/garde` | Garder un dossier : un worktree, un dossier de compilation qu'un pilote réutilisera. |
| POST | `/machine/garde/lever` | Lever une garde : l'owner, ou la session dont le claim l'a posée. |
| GET | `/machine/jetons` | La consommation de jetons de cette machine, relue des journaux de Claude Code : par |
| GET | `/owner/sans-marque` | Les gestes d'owner arrivés sans la marque, par route — à relever avant de rendre la marque |
| GET | `/programme` | L'état du programme : la version, le dernier relevé des versions de l'amont, les |
| GET | `/publication/essais` | Le dernier passage des essais de publication : `{en_cours, lance_le, fini_le, duree_s, |
| POST | `/publication/essais` | Lance les essais de publication en tâche de fond (le rendu, un fork neuf, un fork qui |
| GET | `/questions` | Les questions à l'owner : les formulaires ouverts, puis ceux à reporter, puis les `recents` |
| POST | `/questions` | Une session pose un formulaire : `questions`, une liste de 1 à 6. |
| GET | `/questions/brouillons` | Les brouillons dont la session est l'auteur ou une invitée ; l'owner (marque) les voit |
| POST | `/questions/brouillons` | Dépose un brouillon : `questions`, `pese` (`[]` : ordinaire, à dire) — ou une PIÈCE : |
| GET | `/questions/brouillons/{brouillon_id}` | Un brouillon entier. Pour qui n'est ni auteur ni invitée : 404, comme s'il n'existait pas. |
| POST | `/questions/brouillons/{brouillon_id}/clore` | L'auteur clôt sa pièce (`numero` : la note de clôture). Un fait, pas un consensus : une |
| POST | `/questions/brouillons/{brouillon_id}/invitations` | L'auteur invite la session qui porte `claim` (un claim ouvert de cette machine). |
| POST | `/questions/brouillons/{brouillon_id}/invitations/{invitation_id}/retirer` | L'auteur retire une invitation : la session invitée sort. |
| POST | `/questions/brouillons/{brouillon_id}/notes` | La note d'une invitée sur la version qu'elle a LUE (`version`) : `genre` (`avis`, `rien`), |
| POST | `/questions/brouillons/{brouillon_id}/poser` | L'auteur pose le formulaire depuis le brouillon (`numero` : le formulaire). Un brouillon |
| POST | `/questions/brouillons/{brouillon_id}/remplacements/{remplacement_id}/prendre` | L'auteur prend la question proposée : la version suivante. `version`, `notes` : ce qu'il |
| POST | `/questions/brouillons/{brouillon_id}/remplacements/{remplacement_id}/refuser` | L'auteur refuse la question proposée, avec son `motif`. `version`, `notes`, |
| POST | `/questions/brouillons/{brouillon_id}/verdicts` | Le verdict d'une invitée sur la version qu'elle a LUE (`version`) d'une pièce : `verdict` |
| POST | `/questions/brouillons/{brouillon_id}/versions` | L'auteur dépose une version corrigée (`questions` ; `pese` omis : inchangé) — pour une |
| GET | `/questions/brouillons/{brouillon_id}/versions/{version}` | Le TEXTE d'une version d'une pièce, la courante ou une passée, et son empreinte — rien |
| GET | `/questions/{formulaire_id}/image/{question_id}` | L'image jointe à une question — la copie gardée par le moteur ; boucle locale. |
| GET | `/questions/{formulaire_id}/relecture` | Ce que l'owner voit d'un formulaire posé depuis un brouillon : qui l'a relu, sur quelle |
| POST | `/questions/{formulaire_id}/repondre` | L'owner répond — à une partie du formulaire s'il veut : `reponses`, une liste de |
| POST | `/questions/{formulaire_id}/reportee` | « Reportée » : le tranché est écrit dans la fiche (`questions` : lesquelles, sinon toutes |
| POST | `/questions/{formulaire_id}/retirer` | La session qui l'a posé retire ses questions encore ouvertes (`questions` : lesquelles, |
| GET | `/search` | — |
| GET | `/state` | Environnement fondamental dérivé — Layer 2 uniquement. |
| GET | `/versions` | Ce qui est publié, ce qui partirait, la version de chaque machine — pour décider de |
| GET | `/visualize` | Retourne les coordonnées 3D UMAP des embeddings brain. Cache JSON regénéré si stale. |
| GET | `/workflows` | Ce qui avance EN AUTONOMIE — le résumé du palier b (BRAIN-079). |
| WS | `/ws` | WebSocket temps réel — les événements BSI (claims, verrous) et ceux de `/ambient/notify`. |

*Lues dans `server.py` (arbre syntaxique, décorateurs `@app.<méthode>`). La
description est la première ligne de la docstring de chaque route.*

## Les 10 outils MCP

- **`brain_search`** — Recherche sémantique dans le brain.
- **`brain_state`** — Environnement fondamental du brain — dérivé en temps réel, jamais stocké.
- **`brain_boot`** — Charge le contexte de boot du brain.
- **`brain_workflows`** — Retourne ce qui avance EN AUTONOMIE — le résumé du palier b (BRAIN-079).
- **`brain_agents`** — Retourne les agents disponibles dans le brain.
- **`brain_decisions`** — Retourne les dernières décisions architecturales (ADRs).
- **`brain_focus`** — Retourne le focus du brain : ce vers quoi on va, et ce qui est en cours.
- **`brain_write`** — Écrit un fichier dans le brain via PUT /brain/{path}.
- **`brain_content`** — Pipeline contenu du brain — vue unifiée atelier + publié.
- **`brain_content_promote`** — Promouvoir un contenu dans le pipeline.

Branchement de Claude Code, vers **cette** machine :
`claude mcp add --transport http brain http://127.0.0.1:7701/mcp`

## Les accès

Un porteur de jeton reçoit un **rôle** (`owner`, `mcp`, `public`), et le rôle
ouvre des zones — jamais un palier : il n'y en a plus (BRAIN-072). Jetons dans
`brain-engine/.env.local` : `BRAIN_TOKEN_OWNER`, `BRAIN_TOKEN_MCP`,
`BRAIN_TOKEN_PUBLIC`. Avec `BRAIN_TOKEN_MCP`, le client MCP doit envoyer
l'en-tête `x-api-key: <jeton>`.

Les deux serveurs écoutent sur `127.0.0.1` par défaut ; `BRAIN_BIND` choisit une
autre adresse pour les deux (`0.0.0.0` : toutes les interfaces). Ouverts au
réseau et sans jeton, l'API et le MCP ne répondent qu'à la machine elle-même (une
requête relayée par `X-Forwarded-For` compte comme distante). Avec des jetons, le
réseau passe, filtré par rôle.
