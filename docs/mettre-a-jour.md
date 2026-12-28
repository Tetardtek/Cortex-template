---
# Généré depuis docs/src/mettre-a-jour.md par scripts/docs-generer.py — ne pas éditer ici.
label: Se mettre à jour
groupe: Démarrer
ordre: 1.5
---

# Se mettre à jour — recevoir une nouvelle version du gabarit

> Ton fork porte à la fois le programme (le gabarit) et ta mémoire (projets,
> sessions, config). Une mise à jour **fusionne** les deux : git fait ce
> travail. Kernel v3.8.2.

Cette page décrit la méthode tant que le gabarit se distribue comme un dépôt
git : chaque version est un **tag** (`v2.3.3`…), posé par-dessus la précédente. <!-- docs-verite: permis -->

---

## Une seule fois : l'amont, en lecture seule

```bash
git remote add upstream <URL_DU_GABARIT>
git remote set-url --push upstream DISABLED   # ton fork porte ta mémoire : elle ne remonte jamais
```

Une fois l'amont déclaré, le briefing te dit quand une version plus récente
existe : une ligne, sans insister. Le timer `brain-maj` (posé par
`bash scripts/brain-engine.sh install systemd`) lit les tags de l'amont une fois
par jour, sans rien rapatrier ; le démarrage, lui, ne touche jamais au réseau.
Tu restes libre de mettre à jour, ou non.

## En une commande : `brain maj`

```bash
brain maj                  # le plan : ta version, celle de l'amont, ce qui change — rien ne bouge
brain maj --appliquer      # la recevoir
```

Sans la commande `brain` — elle est posée par `install systemd` : un brain installé avec
`--sans-service`, ou dont `~/.local/bin` n'est pas dans le PATH, ne l'a pas —,
`bash scripts/brain maj` fait la même chose.

`brain maj` joue les étapes ci-dessous d'un bout à l'autre : il fusionne le
tag, recalcule les fichiers que le brain génère, réinstalle les unités,
déclare la version et branche le garde de lecture. Il ne se lance jamais seul.

- **Ce que tu as créé ne bouge pas** : tes pistes, ton profil, tes todos
  (git ne les voit pas), tes projets et tes agents (l'amont n'a pas ces
  fichiers). Ce que tu as modifié du gabarit est fusionné, pas écrasé.
- **Un fichier généré ne se fusionne pas, il se recalcule** : le catalogue
  des agents, la table des pistes, les pages de la doc. L'amont gagne, puis le
  calcul est refait chez toi, et tes agents et tes pistes y reviennent. La
  version d'avant de chacun est gardée dans
  `workspace/scratch/brain-maj-<version>/`, avec les commandes pour comparer.
- **`PATHS.md` et `focus.md` se reçoivent remplis** : le gabarit les sème à
  marqueurs (`<BRAIN_ROOT>`…), `brain init` les a remplis chez toi. Quand une
  version change leur semis, `brain maj` le remplit avec tes valeurs (lues dans
  ton fichier : ta ligne `projects/` corrigée garde son chemin), puis le fusionne
  à trois avec le tien. Ce qui n'est que du semis prend l'amont ; tes lignes
  restent — tes projets, ta direction. Une ligne que vous avez changée tous les
  deux : la tienne reste, celle de l'amont est posée à côté
  (`workspace/scratch/brain-maj-<version>/<fichier>.amont`), à relire. Le plan
  dit ce qu'il reçoit, `remplis.md` ce qu'il a fait ; l'avant est gardé. Une
  version qui ne change pas leur semis ne les touche pas.
- **C'est le `brain maj` de la version reçue qui la reçoit** : le tien passe la
  main au `scripts/maj.py` de la version, s'il diffère. Ce qu'elle apprend à la
  mise à jour te sert dès cette fois, pas à la suivante. Il prend la main dès le
  plan : `brain maj` tout court fait déjà tourner le code de la version que tu
  suis — celui que `--appliquer` ferait tourner de toute façon. « Le plan ne
  bouge rien » est donc la promesse de la version reçue.
- **Ta surcouche d'agents se relit, elle ne s'écrase pas** : un complément
  (`instance/agents/<nom>.complement.md`) suit le nouvel agent tout seul ; une
  surcharge (`instance/agents/<nom>.md`) le remplace en entier, et ce que le
  noyau y change ne t'arrive pas. Le plan nomme chaque surcharge concernée, et
  la liste, avec le diff de chacune, est posée dans
  `workspace/scratch/brain-maj-<version>/surcharges.md` — à relire avec ton
  brain, qui te proposera de reprendre ou de réduire la surcharge en complément.
- **Ce que la version range en satellites et que ton dépôt suit encore** (des
  projets commités avant qu'ils soient des satellites) : le plan le dit. Git ne
  les retire pas — rien ne se perd ; versionne-les à part quand tu veux
  ([les satellites](satellites.md)).
- **Un fichier à toi, là où la version en livre un, l'arrête aussi** : git
  écraserait sans un mot un fichier qu'il ignore (ta donnée, dans un satellite)
  si la fusion apporte un fichier suivi au même chemin. Le plan le nomme ;
  déplace-le, puis relance.
- **Ton noyau se lit, et la mise à jour l'écrit quand même** : un fork déclare
  `noyau: lecture` (son `noyau/` en lecture seule) ; `brain maj` lève le verrou le
  temps de la fusion, puis la vue le repose. Un fork installé avant cette clé la
  reçoit une fois : `brain maj --appliquer` l'écrit dans l'instance active de
  `brain-compose.local.yml`, et le dit. Jamais par-dessus `noyau: ouvert` (ton
  refus), jamais sur une machine qui a un `satellites.yml`.
- **Un conflit sur un fichier écrit à la main l'arrête avant toute fusion** :
  il le nomme, et le choix est le tien. Fusionne à la main (étape 3), puis
  relance `brain maj --appliquer` pour la suite.

Les étapes, pour les faire à la main ou comprendre ce qu'il fait :

## À chaque version

**1. Partir d'un état propre** : committer ton propre travail d'abord.

```bash
git status
```

**2. Récupérer, et regarder avant de fusionner**

```bash
git fetch upstream --tags
v=$(git tag -l 'v*' --sort=-v:refname | head -1)   # la version la plus récente
echo "$v"
git diff --stat HEAD..."$v"                        # ce qu'elle change depuis ton point de départ
```

La page ne nomme aucune version : c'est git qui la donne, et la commande reste
juste à la suivante.

**3. Fusionner le tag** : un tag plutôt que `main`, pour recevoir une version
publiée et non un état intermédiaire.

```bash
git merge "$v"
```

Git fait une fusion **à trois** : ce que tu avais reçu, ce que tu as changé,
ce que l'amont a changé. Un conflit n'arrive que sur un fichier que vous avez
modifié tous les deux. Garde tes ajouts, et prends ceux de l'amont.

**4. Réinstaller les unités et relancer le moteur** : il doit charger le
nouveau code, et une version peut changer ses unités systemd.

```bash
bash scripts/brain-engine.sh install systemd   # réécrit les unités, puis les relance
bash scripts/brain-engine.sh status
```

Un simple `systemctl --user restart` relancerait les unités **restées sur le
disque**, celles de ta version précédente : ce qu'une version change dans
l'environnement du moteur ne t'arriverait pas. `install systemd` sauvegarde à
côté une unité qu'il remplace, et `status` dit si les unités installées sont
restées celles d'une autre version.

Installé avec `--sans-service` : `bash scripts/brain-engine.sh stop`, puis `start`.

**5. Suivre le schéma de la base**

`brain maj` ne touche pas à ta base : il dit ce qui lui manque. Une version ajoute
des tables et des colonnes ; tant que tu ne les as pas, les commandes qui s'en servent
restent fermées. La base doit tourner, puis, dans **ton** terminal (une session
d'agent est refusée) :

```bash
brain schema                 # à blanc : ce qui partirait, ce qui manque
brain schema --completer     # à blanc : le détail, et la commande à lancer
brain schema --completer --appliquer --empreinte <celle qui vient de s'afficher>
```

Rien n'est retiré ni modifié : des tables se créent, des colonnes s'ajoutent, chacune
dans son commit. Ce que l'outil ne sait pas corriger (une colonne d'un autre type, un
index qui manque), il le nomme. Avant le premier geste, il commite tout ce que ta base
porte, et imprime ce commit : ce que tu avais y est.

Arrête le moteur pendant ce temps, la base restant allumée, puis relance-le : il a lu
l'ancienne forme de la base en démarrant, et personne d'autre n'écrit pendant
l'opération. Interrompue, elle se relance : l'outil reprend où il en était.

Une version retire aussi des tables. `brain schema` les liste, et :

```bash
brain schema --appliquer
```

Il refuse tout si une seule de ces tables contient des lignes : ce sont
peut-être les tiennes. Exporte-les, vide la table, puis relance.
Le doctor le rappelle tant qu'il reste une table à retirer (« la base a quitté
ce que le schéma retire »).

**6. Lire les notes de version** : elles disent ce qui se fait à la main, par
exemple une ligne à corriger dans ton `~/.claude/CLAUDE.md`, qui n'est pas dans
le dépôt. Relancer `brain init` pour une étape ne touche pas à ton
`~/.claude/CLAUDE.md` : s'il diffère du modèle, le modèle est posé à côté
(`CLAUDE.md.modele`), à comparer et fusionner à la main.

**7. Le déclarer** : dans `brain-compose.local.yml`, passe `kernel_version` à
la nouvelle version. C'est la trace que les étapes après la fusion sont faites :
au boot, un écart entre elle et la version du gabarit signale une mise à jour
pas terminée.

**8. Brancher les gardes** : `python3 scripts/garde-lecture.py brancher`
ajoute son hook à ton `.claude/settings.json`, que le dépôt ne suit pas — aucun
sous-agent de Claude Code ne lira ton personnel. `python3 scripts/garde-commandes.py
brancher` y ajoute le garde des commandes (`git add -A` dans le brain, `source` sur
`MYSECRETS`…, refusés au moment du geste). Chacun n'ajoute que son entrée, et ne
fait rien s'il y est déjà ; `etat` à la place de `brancher` le dit.

**Après une mise à jour de Claude Code** : `bash scripts/essai-garde-lecture.sh`.
Le garde reconnaît un sous-agent à un champ que Claude Code passe à ses hooks, et
que sa doc ne promet pas : une version qui le retire, et le garde laisse tout
passer. L'essai le vérifie de bout en bout, dans un projet jetable (deux appels
de modèle, haiku), et note la version sur laquelle il a tenu ; `brain doctor`
dit quand ton Claude Code est plus récent que cette version.

---

## Une autre machine de la même instance : `brain aligne`

Une instance sur plusieurs machines (elle déclare ses satellites dans
`satellites.yml`) n'a qu'un endroit où la version se reçoit : la machine où tu
lances `brain maj`. Les autres reprennent son tronc :

```bash
brain aligne               # sans la commande `brain` : bash scripts/brain aligne
```

Il récupère la branche suivie et la fusionne en avance rapide — jamais
`git pull`, jamais forcé. Sur une machine dont la posture refuse le noyau
(`noyau/` en lecture seule), il lève le verrou le temps de la fusion, puis le
repose en reconstruisant la vue des agents ; un agent que le tronc a retiré et
que rien n'a pu effacer est signalé, jamais effacé. Il déclare la version
reçue (`kernel_version`) et branche le garde de lecture. Comme `brain maj`,
c'est l'`aligne.py` de la version reçue qui fait le travail : s'il diffère du
tien, il prend la main.

---

## Un brain servi par le paquet : `pipx upgrade brain-cortex`

Installé par le paquet `brain-cortex`, ton dossier ne porte pas le programme :
il n'y a rien à fusionner, et `brain maj` (qui fusionne un tag dans un fork) n'est
pas le chemin. La version se reçoit ainsi, depuis ton dossier :

```bash
brain vue --deverrouiller          # d'abord, si ta version verrouille encore (voir dessous)
pipx upgrade brain-cortex          # le programme : la nouvelle version, depuis l'index de l'installation
brain init <nom> <dossier>         # le même nom, le même dossier qu'à l'installation
brain schema --completer           # à blanc : ce qui manque à la base, et la commande à lancer
brain doctor                       # le verdict : son code de sortie
```

- **Pourquoi déverrouiller** : jusqu'à la 3.8.0, `brain init` mettait le noyau du programme <!-- docs-verite: permis -->
  installé en lecture seule. Quand `pipx` passe par `uv` (il le choisit seul s'il le trouve),
  il ne peut plus remplacer ces fichiers, et la commande `brain` disparaît. Les versions
  suivantes ne posent plus ce verrou. Tes données ne sont pas touchées. Si c'est arrivé :

  ```bash
  chmod -R u+w "$(pipx environment --value PIPX_LOCAL_VENVS)/brain-cortex"
  pipx uninstall brain-cortex
  ```

  puis refais `pipx install` comme au premier jour, et `brain init` avec le même nom et le
  même dossier.
- **`brain schema --completer`** se lit comme pour un fork, à l'étape « Suivre le schéma de
  la base » : dans ton terminal, la base allumée. Il manque quelque chose : arrête le moteur
  avant de lancer la commande affichée, et relance-le après, il a lu l'ancienne forme de la
  base en démarrant.

  ```bash
  systemctl --user stop brain-engine      # sans service : bash scripts/brain-engine.sh stop
  brain schema --completer --appliquer --empreinte <celle qui vient de s'afficher>
  systemctl --user start brain-engine     # sans service : bash scripts/brain-engine.sh start
  ```

- **`pipx upgrade` garde l'index** donné à `pipx install` : il n'y a pas à le
  redonner. `pipx list` dit la version installée.
- **Le briefing te prévient** quand une version plus récente existe : une fois par jour,
  `brain-maj.timer` lit cet index (sans jeton), et la ligne nomme les commandes.
- **`brain init` relancé sur ton dossier** ne recrée rien de ce qui existe : ta
  config locale reste (seule sa ligne `kernel_version` suit la version reçue), tes
  données et tes satellites aussi — un modèle du gabarit ne se pose que dans un
  dossier absent ou vide. Il repose la vue du programme (les liens vers la version
  installée), réinstalle les unités et relance les services, rebranche les gardes de
  Claude Code. Installé avec `--sans-service`, relance-le avec. Ton `~/.claude/CLAUDE.md`
  n'est pas touché : s'il diffère du modèle, le modèle est posé à côté
  (`CLAUDE.md.modele`).
- **`brain doctor`** dit si le brain est sain sur la nouvelle version.
- **Pas d'amont git** : l'historique de ton dossier part de sa naissance (`brain init`),
  pas du gabarit. `brain maj` sert un fork cloné par git : ici, il le dit et renvoie à
  cette section. Un `git remote add upstream` n'y mène nulle part — aucun ancêtre commun
  à fusionner — et son `fetch` rapatrie les tags du gabarit dans ton dépôt.

---

## Passer au paquet, une fois : `brain migrer`

Un brain cloné par git porte son programme dans son dossier. Installé par le
paquet `brain-cortex`, le programme vit à part, et le dossier ne garde que tes
données. `brain migrer` fait ce passage, une fois, depuis le programme installé :

```bash
pipx install --index-url <INDEX> --pip-args="--extra-index-url https://pypi.org/simple" "brain-cortex==<VERSION>"
~/.local/share/pipx/venvs/brain-cortex/bin/brain migrer ~/Dev/Brain --a-blanc
~/.local/share/pipx/venvs/brain-cortex/bin/brain migrer ~/Dev/Brain
```

Pourquoi ce chemin long : la commande `brain` de `~/.local/bin` désigne encore
ton clone, et pipx ne la remplace pas (« pointing to unexpected location ») ;
`brain migrer` la fait désigner le paquet à la fin. `pipx install --force` la
remplacerait tout de suite. `<INDEX>` et `<VERSION>` : `installer-avec-claude.md` —
jamais `pipx install brain-cortex` sans index : il chercherait sur PyPI, où ce nom
n'est pas le nôtre.

**Il refuse avant de toucher quoi que ce soit** : du travail non commité ou des
commits non poussés (dans le clone ou un satellite), un paquet plus ancien que
le clone, une copie déjà là, et dans les entrées du programme (`scripts/`,
`noyau/`, `brain-engine/`…) un fichier qui diffère de celui du paquet — une
retouche à toi, nommée. Un script de ton instance ou un satellite qui vit dans
une entrée du programme passe avec `--laisser-l-instance` : il reste dans la
copie. `--a-blanc` dit tout cela sans rien faire.

**Puis** : la copie entière du dossier à côté (`~/Dev/Brain.avant-paquet`, son
`.git` compris — rien n'y est retiré) ; les unités systemd du brain arrêtées
(leurs fichiers gardés dans la copie) ; le programme quitte le dossier ; le
dossier devient un dépôt de données neuf (l'histoire d'avant reste dans la
copie) ; `brain init` pose le reste — la vue, une base Dolt locale (vide si la
tienne était ailleurs), les unités, les hooks. Un hook de `~/.claude/settings.json`
qui visait un script disparu est signalé, pas retiré. Il finit par `brain
doctor`, et ne sort 0 que s'il est vert.

**Revenir** : `brain migrer --annuler ~/Dev/Brain` remet la copie à sa place,
les unités d'avant dans leur état, et vérifie que le clone rendu est identique
à celui d'avant (son empreinte). Le dossier migré est mis de côté
(`~/Dev/Brain.migre-<date>`), jamais supprimé. La copie, elle, reste jusqu'à ce
que tu la retires.

---

## Ce qui ne bouge pas

Une mise à jour ne touche ni ta config de machine (`brain-compose.local.yml`),
ni tes secrets (`brain-secrets/`), ni ta base : ils ne sont pas dans le dépôt.
La base ne change que par l'étape 5, et seulement si tu l'appliques.
