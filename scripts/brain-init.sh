#!/bin/bash
# brain-distribuable: oui
# brain-init.sh — `brain init` : créer un brain sur une machine (les 13 étapes).
# Usage : [BRAIN_MACHINE=laptop] [PROJECTS_ROOT=~/Dev] brain init [nom] [dossier] [--sans-service] [--reecrire-claude-md]
#         brain init --verifier      les prérequis seulement — rien n'est écrit
#         brain init --help          cette aide
# Ex    : brain init my-brain ~/Dev/Brain
# Idempotent — safe à relancer si une étape a échoué : la seconde passe ne change rien.
# `--sans-service` : tout sauf les unités systemd (conteneur, essai).
# `--reecrire-claude-md` : remplacer un `~/.claude/CLAUDE.md` existant (sauvegardé).
#
# Le corps est celui de `brain-setup.sh`, déplacé tel quel : l'ancien nom reste, comme
# une redirection vers `brain init` (les forks et leur doc l'appellent). Ce qui
# s'ajoute : l'amorçage, qui vérifie les prérequis AVANT toute écriture.

source "$(dirname "${BASH_SOURCE[0]}")/lib/python.sh"  # python3 = celui du venv brain-engine

set -euo pipefail

# ── Config ──────────────────────────────────────────────────────────────────
# `--sans-service` peut se glisser n'importe où : il passe à `dolt-setup.sh`
# (conteneur, machine sans systemd, essai).
SANS_SERVICE=false
REECRIRE_CLAUDE_MD=false
VERIFIER=false
POSITIONNELS=()
for a in "$@"; do
  case "$a" in
    --sans-service) SANS_SERVICE=true ;;
    --reecrire-claude-md) REECRIRE_CLAUDE_MD=true ;;
    --verifier) VERIFIER=true ;;
    # L'aide : le bloc « Usage : » ci-dessus. Sans elle, `--help` tombait dans les
    # positionnels — un brain nommé « --help », et les étapes partaient (14/10).
    -h|--help)
      awk '/^# Usage :/ { u = 1 } u && /^#$/ { exit } u { sub(/^# ?/, ""); print }' "${BASH_SOURCE[0]}"
      exit 0 ;;
    -*)
      echo "brain init : option inconnue « $a » — connues : --sans-service, --reecrire-claude-md, --verifier, --help" >&2
      exit 2 ;;
    *) POSITIONNELS+=("$a") ;;
  esac
done
BRAIN_NAME="${POSITIONNELS[0]:-my-brain}"
# Par défaut, le dépôt de CE script. `~/Dev/Brain` en dur visait le brain de
# l'owner depuis n'importe quel fork cloné ailleurs : verrou de push, CLAUDE.md,
# venv, Dolt et build lancés sur la prod (relecture du 28/09).
BRAIN_ROOT="${POSITIONNELS[1]:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
# Le programme : la racine physique de ce script. Marqué `.cortex-programme`, il est
# installé à part et crée un brain AILLEURS : le dossier de données ne contient alors
# aucun fichier du programme — la vue le relie, les semis s'y copient.
PROGRAMME="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)"
A_PART=false
if [[ -e "$PROGRAMME/.cortex-programme" ]]; then
  # `--verifier` n'écrit rien : il n'a pas besoin du dossier — la procédure guidée le lance
  # AVANT d'en choisir un. Il exigeait le dossier, et sortait en 1 avant les prérequis.
  if [[ -z "${POSITIONNELS[1]:-}" ]] && ! $VERIFIER; then
    echo "❌ brain init : ce programme est installé à part — dis où créer le brain : brain init <nom> <dossier>" >&2
    exit 1
  fi
  if [[ -n "${POSITIONNELS[1]:-}" ]]; then
    BRAIN_ROOT="$(realpath -m "$BRAIN_ROOT")"
    if [[ "$BRAIN_ROOT" == "$PROGRAMME" || "$BRAIN_ROOT/" == "$PROGRAMME/"* ]]; then
      echo "❌ brain init : $BRAIN_ROOT est dans le programme — un brain vit à part de lui" >&2
      exit 1
    fi
  fi
  A_PART=true
fi
# Installé par un paquet : le programme vit dans un venv (celui de pipx, un parent
# porte `pyvenv.cfg`) qui a déjà ses dépendances, et la roue a déjà construit le
# dashboard — l'étape 6 n'a pas de venv à créer, l'étape 8 rien à construire, et
# ni l'une ni l'autre n'écrit dans le programme.
PAQUET=false
if $A_PART; then
  _d="$PROGRAMME"
  while [[ "$_d" != "/" && -n "$_d" ]]; do
    [[ -f "$_d/pyvenv.cfg" ]] && { PAQUET=true; break; }
    _d="$(dirname "$_d")"
  done
  unset _d
fi
# ── Le nom de la machine ─────────────────────────────────────────────────────
# Le nom de la MACHINE (desktop, laptop…), distinct du nom de l'instance : les
# registres (`satellites.yml`, `secrets.yml`) déclarent par machine. Il valait
# le nom de l'instance, et un laptop se déclarait `prod-laptop` quand la liste
# attendait `laptop`.
#
# Sans réglage il valait ENCORE le nom du brain : `monbrain@monbrain` ne distingue
# rien, et une seconde machine du même brain aurait porté le même nom (issue #33
# du gabarit, première installation d'un tiers). Le défaut est le nom d'hôte,
# ramené à des minuscules, des chiffres et des tirets ; `BRAIN_MACHINE=…` en
# choisit un autre. Le nom du brain reste le dernier recours (hôte sans nom).
#
# En bash seul (`$HOSTNAME`, que bash renseigne lui-même) : ce bloc tourne AVANT le
# contrôle des prérequis, et un `cut` ou un `sed` absent arrêtait l'installation ici,
# sans un mot sur ce qui manque — la suite entière l'a montré.
MACHINE_DEDUITE=false
if [[ -z "${BRAIN_MACHINE:-}" ]]; then
  MACHINE_DEDUITE=true
  BRAIN_MACHINE="${HOSTNAME:-}"
  BRAIN_MACHINE="${BRAIN_MACHINE%%.*}"
  # Les minuscules lettre à lettre : `${x,,}` demande bash 4, et le bash de macOS est un 3.2.
  _maj=ABCDEFGHIJKLMNOPQRSTUVWXYZ _min=abcdefghijklmnopqrstuvwxyz
  for ((_i = 0; _i < 26; _i++)); do BRAIN_MACHINE="${BRAIN_MACHINE//${_maj:_i:1}/${_min:_i:1}}"; done
  unset _maj _min _i
  BRAIN_MACHINE="${BRAIN_MACHINE//[^a-z0-9]/-}"
  while [[ "$BRAIN_MACHINE" == *--* ]]; do BRAIN_MACHINE="${BRAIN_MACHINE//--/-}"; done
  BRAIN_MACHINE="${BRAIN_MACHINE#-}"
  BRAIN_MACHINE="${BRAIN_MACHINE%-}"
  BRAIN_MACHINE="${BRAIN_MACHINE:-$BRAIN_NAME}"
fi
ETAPES=13

# ── Couleurs ─────────────────────────────────────────────────────────────────
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'
ok()   { echo -e "${GREEN}✅ $1${NC}"; }
warn() { echo -e "${YELLOW}⚠️  $1${NC}"; }
info() { echo -e "   $1"; }

# ── L'amorçage — les prérequis, AVANT toute écriture ─────────────────────────
#
# Le setup découvrait un prérequis manquant au milieu : sans `python3 -m venv`
# (Debian sans python3-venv), l'étape 6 avertissait et la suite tournait sur un
# brain sans moteur ; sans git, les hooks manquaient en silence. Ce qui empêche
# le brain de fonctionner arrête ici, avant le premier dossier créé, et dit
# comment l'installer. Ce qui le diminue seulement (Claude Code, Node pour le
# dashboard) se dit et n'arrête pas — l'étape 5 le redit.
PY_MIN="3.12"
manque=()
installer() {  # <paquet> → la commande, selon le gestionnaire de la machine
  if command -v pacman >/dev/null 2>&1; then echo "sudo pacman -S $1"
  elif command -v apt-get >/dev/null 2>&1; then echo "sudo apt install $2"
  elif command -v dnf >/dev/null 2>&1; then echo "sudo dnf install $3"
  elif command -v brew >/dev/null 2>&1; then echo "brew install $4"
  else echo "le paquet $1 de ta distribution"; fi
}
if ! command -v python3 >/dev/null 2>&1; then
  manque+=("python3 (>= $PY_MIN) — $(installer python python3 python3 python)")
elif ! python3 -c "import sys; sys.exit(0 if sys.version_info >= (${PY_MIN/./, }) else 1)" 2>/dev/null; then
  manque+=("python3 >= $PY_MIN (ici : $(python3 --version 2>&1 | awk '{print $2}')) — une version plus récente de Python")
elif ! $PAQUET && [[ ! -x "$PROGRAMME/brain-engine/.venv/bin/python3" ]] \
     && ! python3 -c "import venv, ensurepip" 2>/dev/null; then
  manque+=("le module venv de Python — $(installer python python3-venv python3 python)")
fi
command -v git >/dev/null 2>&1 || manque+=("git — $(installer git git git git)")
if (( ${#manque[@]} )); then
  echo "❌ brain init : il manque ce sans quoi le brain ne fonctionne pas — rien n'a été écrit." >&2
  for m in "${manque[@]}"; do echo "   • $m" >&2; done
  # La commande du cas : un clone se relance par son script, un programme installé par
  # la commande que pipx a posée.
  if $A_PART; then echo "   Puis relancer : brain init <nom> <dossier>" >&2
  else echo "   Puis relancer : bash scripts/brain init" >&2; fi
  exit 1
fi
# Node, pour construire le dashboard : sa PRÉSENCE ne suffit pas — un Node 18 passait
# `--verifier`, puis le build échouait. Une seule règle, l'amorçage et l'étape 5 la lisent.
node_suffit() {
  command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 || return 1
  local v maj min
  v=$(node --version 2>/dev/null | tr -d v)
  IFS=. read -r maj min _ <<< "$v"
  [[ "$maj" =~ ^[0-9]+$ && "$min" =~ ^[0-9]+$ ]] || return 1
  (( maj > 22 || (maj == 22 && min >= 12) || (maj == 20 && min >= 19) ))
}
# Un Node PRÉSENT qui ne démarre pas — une bibliothèque du système lui manque. Mesuré à la
# première installation d'un tiers (Ubuntu 24.04 sous WSL, Node posé par nvm) : il lui fallait
# `libatomic.so.1`, que rien ne citait ; ici il passait pour « absent », et l'étape 5 lisait sa
# version sous `set -e` (issue #31 du gabarit). Rend 0 et dit pourquoi dans NODE_PANNE.
NODE_PANNE=""
node_en_panne() {
  command -v node >/dev/null 2>&1 || return 1
  local err
  err=$(node --version 2>&1 >/dev/null) && return 1
  NODE_PANNE="${err%%$'\n'*}"
  NODE_PANNE="${NODE_PANNE:-aucun message}"
  [[ "$err" != *libatomic* ]] || NODE_PANNE+=" — sur Debian et Ubuntu : sudo apt install libatomic1"
  return 0
}
recommandes=()
command -v claude >/dev/null 2>&1 || recommandes+=("Claude Code — npm install -g @anthropic-ai/claude-code")
if ! $PAQUET && ! node_suffit; then
  if node_en_panne; then
    recommandes+=("Node.js est installé mais ne démarre pas ($NODE_PANNE) — le dashboard demande Node.js ^20.19 ou >= 22.12")
  else
    recommandes+=("Node.js ^20.19 ou >= 22.12 (ici : $(node --version 2>/dev/null || echo absent)), pour le dashboard — nvm install --lts")
  fi
fi
if $VERIFIER; then
  echo "✅ prérequis : python3 >= $PY_MIN, git — brain init peut tourner"
  for r in ${recommandes[@]+"${recommandes[@]}"}; do echo "⚠️  recommandé : $r"; done
  exit 0
fi

echo ""
echo "╔══════════════════════════════════════════════╗"
echo "║     brain init — nouvelle machine            ║"
echo "║     brain_name : $BRAIN_NAME"
echo "║     brain_root : $BRAIN_ROOT"
echo "╚══════════════════════════════════════════════╝"
echo ""

# ── Le dossier de données, quand le programme est ailleurs ───────────
#
# Un dépôt git à lui (ses données gardent leur histoire), les liens du programme et
# les semis — avant la première étape, qui lit déjà `profil/`, `brain-compose.yml`,
# `scripts/` à travers eux. Puis le brain se DÉCLARE : la commande le retrouve
# hors de son dossier (`${XDG_CONFIG_HOME:-~/.config}/brain-cortex/brain`).
if $A_PART; then
  echo "[ 0/$ETAPES ] Le dossier de données (programme installé à part : $PROGRAMME)..."
  mkdir -p "$BRAIN_ROOT"
  git -C "$BRAIN_ROOT" rev-parse --git-dir >/dev/null 2>&1 || git -C "$BRAIN_ROOT" init -q
  if BRAIN_ROOT="$BRAIN_ROOT" python3 "$PROGRAMME/scripts/vue.py" --relier; then
    ok "le programme relié, les semis posés — aucun fichier du programme dans $BRAIN_ROOT"
  else
    warn "la vue du programme n'a pas pu se poser entièrement (un fichier réel à sa place ?)"
  fi
  _pointeur="${XDG_CONFIG_HOME:-$HOME/.config}/brain-cortex/brain"
  mkdir -p "$(dirname "$_pointeur")" && printf '%s\n' "$BRAIN_ROOT" > "$_pointeur"
  ok "brain déclaré : $_pointeur"
fi

# ── Étape 1 — Les satellites ─────────────────────────────────────────────────
#
# Jusqu'au 27/09, cette étape vérifiait une clé SSH GitHub (en attendant une
# touche : sans terminal, le script s'arrêtait là), puis CLONAIT cinq dépôts de
# l'organisation de l'auteur dans `profil/`, `todo/`, `toolkit/`,
# `progression/` et `reviews/` — des dossiers que le gabarit PORTE déjà, avec
# un README chacun. git refuse de cloner dans un dossier non vide : sous
# `set -e`, l'installation d'un fork ne dépassait jamais l'étape 1.
#
# Un fork a déjà ses satellites : ce sont ces dossiers-là. Il les versionne à
# part quand il le veut (docs/satellites.md). Seule une instance qui DÉCLARE
# ses dépôts (`satellites.yml`) les clone — par machine, à l'étape 3.
echo "[ 1/$ETAPES ] Satellites..."
if [[ -f "$BRAIN_ROOT/satellites.yml" ]]; then
  info "satellites.yml présent — clonage à l'étape 3, par machine"
else
  # La liste suit `gabarit/couches.yml` (part: readme, et profil/) ; le .gitignore
  # du gabarit les tient tous hors du dépôt programme.
  for d in profil projets handoffs infrastructure workspace learning todo toolkit \
           progression reviews vie contenu instance/agents; do
    mkdir -p "$BRAIN_ROOT/$d"
  done
  ok "satellites : tes données (projets/, handoffs/, workspace/, profil/…) et tes surcharges d'agents (instance/agents/)"
  info "ton dépôt les ignore — versionne chacun à part, comme un satellite : docs/satellites.md"
fi

# ── Étape 2 — CLAUDE.md ──────────────────────────────────────────────────────
echo ""
echo "[ 2/$ETAPES ] Configuration CLAUDE.md..."
CLAUDE_TARGET="$HOME/.claude/CLAUDE.md"
CLAUDE_EXAMPLE="$BRAIN_ROOT/profil/CLAUDE.md.example"

mkdir -p "$HOME/.claude"

# Le setup se dit idempotent : l'étape 2 le devient. Elle remplaçait le
# `CLAUDE.md` à CHAQUE passage — sauvegardé, mais ce que l'utilisateur y avait
# ajouté disparaissait de la session suivante (2/10 : 90 lignes sur la machine
# de l'owner). Tranché par l'owner le 2/10 : un fichier existant n'est plus
# touché ; le modèle rendu est posé à côté.
CLAUDE_RENDU="$(mktemp)"
sed -e "s|<BRAIN_ROOT>|$BRAIN_ROOT|g" -e "s|<BRAIN_NAME>|$BRAIN_NAME|g" \
  "$CLAUDE_EXAMPLE" > "$CLAUDE_RENDU"
if [[ -L "$CLAUDE_TARGET" ]]; then
  # Un lien — vers un dépôt de dotfiles, souvent. `cp` le SUIT : il écraserait
  # le fichier du dépôt, et un lien cassé passe `! -f`. Rien ne s'écrit à
  # travers un lien, même avec --reecrire-claude-md.
  cp "$CLAUDE_RENDU" "$CLAUDE_TARGET.modele"
  warn "~/.claude/CLAUDE.md est un lien (→ $(readlink "$CLAUDE_TARGET")) — rien n'est écrit à travers."
  warn "  le modèle rendu : ~/.claude/CLAUDE.md.modele — à reporter dans le fichier que le lien désigne"
elif [[ ! -f "$CLAUDE_TARGET" ]]; then
  cp "$CLAUDE_RENDU" "$CLAUDE_TARGET"
  ok "~/.claude/CLAUDE.md écrit (brain_name=$BRAIN_NAME, brain_root=$BRAIN_ROOT)"
elif cmp -s "$CLAUDE_RENDU" "$CLAUDE_TARGET"; then
  ok "~/.claude/CLAUDE.md déjà à jour"
elif [[ "$REECRIRE_CLAUDE_MD" == true ]]; then
  # Une sauvegarde par passage : un `.bak` unique était écrasé au second
  # lancement par le fichier généré au premier — l'original perdu.
  SAUVEGARDE="$CLAUDE_TARGET.bak-$(date +%Y%m%d-%H%M%S)"
  cp "$CLAUDE_TARGET" "$SAUVEGARDE"
  cp "$CLAUDE_RENDU" "$CLAUDE_TARGET"
  warn "~/.claude/CLAUDE.md remplacé (--reecrire-claude-md) — l'ancien : $SAUVEGARDE"
else
  cp "$CLAUDE_RENDU" "$CLAUDE_TARGET.modele"
  warn "~/.claude/CLAUDE.md existe et diffère du modèle — laissé intact."
  warn "  le modèle rendu : ~/.claude/CLAUDE.md.modele — comparer :"
  warn "  diff -u ~/.claude/CLAUDE.md ~/.claude/CLAUDE.md.modele"
  warn "  (ou relancer avec --reecrire-claude-md pour le remplacer, l'ancien sauvegardé)"
fi
rm -f "$CLAUDE_RENDU"

# La skill `brain` — le mode d'emploi du brain pour l'agent, relié dans
# ~/.claude/skills/. Un dossier `brain` déjà là n'est jamais écrasé.
SKILL_CIBLE="$HOME/.claude/skills/brain"
if [[ -d "$BRAIN_ROOT/skills/brain" ]]; then
  mkdir -p "$HOME/.claude/skills"
  if [[ -L "$SKILL_CIBLE" && "$(readlink -f "$SKILL_CIBLE")" != "$(readlink -f "$BRAIN_ROOT/skills/brain")" ]]; then
    warn "~/.claude/skills/brain désigne déjà un AUTRE brain ($(readlink -f "$SKILL_CIBLE")) — laissé tel quel"
  elif [[ -L "$SKILL_CIBLE" || ! -e "$SKILL_CIBLE" ]]; then
    ln -sfn "$BRAIN_ROOT/skills/brain" "$SKILL_CIBLE"
    ok "skill brain reliée (~/.claude/skills/brain)"
  else
    warn "~/.claude/skills/brain existe déjà et n'est pas un lien — laissé tel quel"
  fi
fi

# La statusline du brain : le claim de la session, la branche, le modèle, le contexte
# (issue #27). Posée dans ~/.claude/settings.json SEULEMENT s'il n'y a pas de statusLine :
# celle qui existe n'est jamais remplacée — init dit la ligne à poser. Ni à travers un
# lien, ni dans un JSON illisible.
if [[ -f "$BRAIN_ROOT/scripts/brain-statusline.sh" ]]; then
  _sl_rc=0
  _sl="$(bash "$BRAIN_ROOT/scripts/brain-statusline.sh" brancher --brain "$BRAIN_ROOT")" || _sl_rc=$?
  case $_sl_rc in
    0) ok "statusline du brain branchée (~/.claude/settings.json : statusLine)" ;;
    1) ok "statusline du brain déjà branchée" ;;
    *) warn "statusline du brain non branchée — ~/.claude/settings.json laissé tel quel :"
       printf '%s\n' "$_sl" | sed 's/^/   /' ;;
  esac
fi

# Ce qui est propre à cette instance — sa forge, ses machines. `collaboration.md`, la même
# pour tous, y renvoie : sur un brain neuf le fichier n'existait pas, et la première session
# le cherchait (issue #32 du gabarit). Un modèle à remplir, jamais par-dessus le sien.
FORGE_LOCALE="$BRAIN_ROOT/profil/forge-locale.md"
FORGE_MODELE="$PROGRAMME/profil/forge-locale.exemple.md"
if [[ -e "$FORGE_LOCALE" || -L "$FORGE_LOCALE" ]]; then
  ok "profil/forge-locale.md : le tien, laissé tel quel"
elif [[ -f "$FORGE_MODELE" ]]; then
  cp "$FORGE_MODELE" "$FORGE_LOCALE"
  ok "profil/forge-locale.md posé — un modèle à remplir : ta forge, tes machines, tes outils"
fi

# ── Étape 3 — brain-compose.local.yml ────────────────────────────────────────
echo ""
echo "[ 3/$ETAPES ] brain-compose.local.yml..."
LOCAL_COMPOSE="$BRAIN_ROOT/brain-compose.local.yml"
KERNEL_VERSION=$(grep '^version:' "$BRAIN_ROOT/brain-compose.yml" | awk '{print $2}' | tr -d '"')
# `write_mode: readonly_kernel` ne se déclare que là où le push sera VRAIMENT
# verrouillé — une machine de plus d'une instance, qui a un `satellites.yml`
# (voir le verrou plus bas). Écrit partout, il mentait à chaque fork.
# Installé à part, `satellites.yml` ne dit que les satellites de l'utilisateur (décision de
# l'owner, 8/10) : il n'y a pas de noyau dans le dossier, rien à verrouiller.
#
# La machine DE PLUS trouve `satellites.yml` déjà là à sa première installation (il arrive avec
# le clone), et son `brain-compose.local.yml` le note alors. Un fork installé AVANT de déclarer
# ses satellites reste la machine d'origine : relancer `brain init` lui coupait le push, sans
# que git dise pourquoi (prévu par le premier fork d'un tiers, joué le 27/12).
INSTANCE_MULTI=false
if [[ -f "$BRAIN_ROOT/satellites.yml" ]] && ! ${A_PART:-false}; then
  # Ou sa posture le dit : un réplica installé avant cette note, ou configuré à la main. Celle de
  # l'instance ACTIVE seulement : le fichier d'un master nomme aussi la posture de ses pairs.
  if [[ ! -f "$LOCAL_COMPOSE" ]] \
     || grep -qE "^write_mode: *[\"']?readonly_kernel" "$LOCAL_COMPOSE" \
     || [[ "$(bash "$BRAIN_ROOT/scripts/posture-gate-check.sh" --posture 2>/dev/null || true)" == replica* ]]; then
    INSTANCE_MULTI=true
  fi
fi
WRITE_MODE=""
$INSTANCE_MULTI && WRITE_MODE="write_mode: readonly_kernel   # machine de plus d'une instance : son noyau se lit, il ne se pousse pas"
# Un fork (sans `satellites.yml`) lit son noyau : `noyau/` en lecture seule, ses
# retouches dans `instance/`. Pas une posture — ni le mode ni les sessions ne
# changent ; `noyau: ouvert` le garde modifiable.
NOYAU_LECTURE=""
$INSTANCE_MULTI || NOYAU_LECTURE="    noyau: lecture   # ton noyau/ se lit : tes retouches vont dans instance/ (noyau: ouvert pour le modifier)"

if [[ -f "$LOCAL_COMPOSE" ]]; then
  warn "brain-compose.local.yml existe déjà — skip"
  # Installé à part, le programme change par `pipx upgrade` : relancé ensuite, `brain init`
  # déclare la version reçue — la seule ligne `kernel_version`, comme `brain maj` le fait
  # pour un fork. Sans elle, le briefing annonçait la version d'avant (laptop, 8/10).
  if ${A_PART:-false} && [[ -n "$KERNEL_VERSION" ]]; then
    _avant=$(sed -n 's/^kernel_version: *"\{0,1\}\([0-9][0-9.]*\).*/\1/p' "$LOCAL_COMPOSE") || true
    _avant=${_avant%%$'\n'*}
    if [[ -n "$_avant" && "$_avant" != "$KERNEL_VERSION" ]]; then
      sed -i "s/^kernel_version:.*/kernel_version: \"$KERNEL_VERSION\"/" "$LOCAL_COMPOSE"
      ok "kernel_version : $_avant → $KERNEL_VERSION (brain-compose.local.yml)"
    fi
  fi
else
  # Le nom de la machine s'écrit comme une CHAÎNE : nu, YAML lisait `off` ou `null` comme rien
  # (identité incomplète), `On` comme vrai, `007` comme 7 — mesuré en relecture.
  MACHINE_YAML=${BRAIN_MACHINE//\\/\\\\}
  MACHINE_YAML=${MACHINE_YAML//\"/\\\"}
  cat > "$LOCAL_COMPOSE" << EOF
# brain-compose.local.yml — Registre machine ($BRAIN_NAME)
# NON VERSIONNÉ — gitignored.

kernel_path: $BRAIN_ROOT
kernel_version: "$KERNEL_VERSION"
last_kernel_sync: "$(date +%Y-%m-%d)"
machine: "$MACHINE_YAML"
${WRITE_MODE}

instances:
  $BRAIN_NAME:
    path: $BRAIN_ROOT
    brain_name: $BRAIN_NAME
    mode: prod
    docs_fetch: ask
    config_status: hydrated
    active: true
${NOYAU_LECTURE}
EOF
  ok "brain-compose.local.yml créé — machine : $BRAIN_MACHINE"
  if $MACHINE_DEDUITE; then
    info "le nom de cette machine vient de son nom d'hôte — pour un autre : la ligne machine: de brain-compose.local.yml"
  fi
  if [[ -n "$NOYAU_LECTURE" ]]; then
    info "noyau: lecture — noyau/ se lit, tes retouches d'agents vont dans instance/agents/"
  fi
fi

# ── Étape 3 (suite) — les satellites déclarés pour cette machine ────────────────────
if [[ -f "$BRAIN_ROOT/satellites.yml" ]]; then
  python3 "$BRAIN_ROOT/scripts/brain-satellites.py" --brain "$BRAIN_ROOT" --cloner \
    || warn "satellites incomplets (ce qui manque, et d'où les cloner : ci-dessus) — puis relancer : brain satellites --cloner"
fi

# ── Étape 3.1 — PATHS.md (remplacer les placeholders) ─────────────────────────
#
# Chaque marqueur se remplace pour lui-même. `<PROJECTS_ROOT>` ne l'était jamais,
# et tout dépendait de `<BRAIN_ROOT>` : un fork gardait `projects/ →
# <PROJECTS_ROOT>`, que le doctor voyait « déclaré et absent » (mesuré le 2/10
# sur un fork installé). Indépendants, un fork déjà installé se
# corrige en relançant le setup.
#
# Les projets : par défaut le dossier où le brain a été cloné (il existe
# forcément) ; `PROJECTS_ROOT=<dossier>` en choisit un autre.
#
# Le remplissage vit dans `semis-remplir.py` : `brain maj` le refait avec les mêmes
# fonctions quand une version change le semis de ce fichier.
PROJECTS_ROOT="${PROJECTS_ROOT:-$(dirname "$BRAIN_ROOT")}"
_remplaces=""; _rate=false
if [[ -f "$BRAIN_ROOT/PATHS.md" && -f "$PROGRAMME/scripts/semis-remplir.py" ]]; then
  _remplaces=$(python3 "$PROGRAMME/scripts/semis-remplir.py" --brain "$BRAIN_ROOT" --fichier PATHS.md \
    --projets "$PROJECTS_ROOT") \
    || { _rate=true; warn "PATHS.md n'a pas pu être rempli — relancer : python3 scripts/semis-remplir.py --brain $BRAIN_ROOT --fichier PATHS.md"; }
fi
if $_rate; then
  :
elif [[ -n "$_remplaces" ]]; then
  ok "PATHS.md configuré — $_remplaces (projets : $PROJECTS_ROOT)"
  [[ " $_remplaces " == *" <PROJECTS_ROOT> "* ]] && \
    info "  tes projets vivent ailleurs ? corrige la ligne projects/ de PATHS.md"
else
  info "PATHS.md déjà configuré — skip"
fi

# ── Étape 3.2 — focus.md (le semis du gabarit) ────────────────────────────────
#
# Le gabarit le sème à marqueurs (`<BRAIN_ROOT>`, `<DATE>`, une instance « prod » en dur)
# avec trois projets d'exemple présentés comme actifs : le premier briefing les lisait
# tels quels (issue #22). Rempli tant que c'est encore le semis — ce que la personne y a
# écrit reste ; relancé, rien ne change.
if [[ -f "$BRAIN_ROOT/focus.md" && -f "$PROGRAMME/scripts/semis-remplir.py" ]]; then
  if _focus=$(python3 "$PROGRAMME/scripts/semis-remplir.py" --brain "$BRAIN_ROOT" --nom "$BRAIN_NAME"); then
    [[ -n "$_focus" ]] && ok "focus.md rempli — $_focus"
  else
    warn "focus.md n'a pas pu être rempli — relancer : python3 scripts/semis-remplir.py --brain $BRAIN_ROOT --nom $BRAIN_NAME"
  fi
fi

# ── Lock kernel push (nouvelle machine d'une instance = readonly) ────────────
# Le verrou vise une MACHINE DE PLUS d'une instance existante : son noyau se
# lit, il ne se pousse pas. Il était posé partout — et un fork qui avait cloné
# SON dépôt ne pouvait plus pousser son propre brain. Une instance à plusieurs
# machines se reconnaît à son `satellites.yml` ; un fork neuf n'en a pas.
# Tranché par l'owner le 28/09.
PUSH_VERROUILLE=false
if $A_PART; then
  info "programme installé à part — le dossier est tes données, push laissé ouvert"
elif ! $INSTANCE_MULTI; then
  if [[ "$(git -C "$BRAIN_ROOT" remote get-url --push origin 2>/dev/null)" == no_push ]]; then
    # Posé par une version d'avant, ou à la main : on ne devine pas lequel, on le dit.
    PUSH_VERROUILLE=true
    warn "le push vers origin est coupé (no_push), et rien ici ne le demande — le résumé dit comment le rouvrir"
  else
    info "cette machine est celle d'origine — push laissé ouvert"
  fi
elif git -C "$BRAIN_ROOT" remote get-url origin >/dev/null 2>&1; then
  git -C "$BRAIN_ROOT" remote set-url --push origin no_push
  PUSH_VERROUILLE=true
  ok "Kernel push lockée (write_mode: readonly_kernel)"
else
  warn "pas de remote origin — rien à verrouiller"
fi

# ── Étape 3.5 — RETIRÉE le 11/09 ─────────────────────────────────────────────
#
# Elle demandait une « Brain API Key » au format `bk_live_…`, la validait, puis
# faisait :
#
#     sed -i "s|^brain_api_key:.*|brain_api_key: $api_key|" brain-compose.yml
#     ok "Clé enregistrée dans brain-compose.yml"
#
# 🔴 **Le champ `brain_api_key` n'existe plus** — supprimé par [BRAIN-072] avec
# tout le TierGate. Le `sed` ne trouvait donc aucune ligne à remplacer, ne
# changeait rien, et le script annonçait quand même « Clé enregistrée ».
# Mesuré le 11/09 sur une copie : empreinte identique avant et après.
#
# Un installateur qui réclame une clé pour un mécanisme supprimé, puis confirme
# un enregistrement qui n'a pas eu lieu — et ce script est
# `brain-distribuable: oui`, donc c'est ce que voit quelqu'un qui installe un
# fork.
#
# Il n'y a plus de tiers, plus de clé, plus de barrière : BRAIN-072 distribue le
# brain « sans aucune barrière ». Les RÔLES (`_TOKEN_MAP` owner/mcp/public →
# scopes) restent, mais ils ne se configurent pas ici — ils vivent dans
# MYSECRETS, étape suivante.

# ── Étape 4 — MYSECRETS ──────────────────────────────────────────────────────
echo ""
echo "[ 4/$ETAPES ] MYSECRETS..."
SECRETS_DIR="$BRAIN_ROOT/brain-secrets"
MYSECRETS="$SECRETS_DIR/MYSECRETS"

if [[ -f "$MYSECRETS" ]]; then
  ok "MYSECRETS présent ($MYSECRETS)"
else
  warn "MYSECRETS absent — fichier de secrets personnels."
  info ""
  info "Créer le dossier et le fichier :"
  info "  mkdir -p $SECRETS_DIR"
  info "  cp $BRAIN_ROOT/MYSECRETS.example $MYSECRETS"
  info "  → Remplir les valeurs (DB_PASSWORD, JWT_SECRET, etc.)"
  info ""
  warn "Le brain fonctionne sans MYSECRETS mais les sessions secrets seront bloquées."
fi
# Le dossier des secrets ENTIER hors du dépôt, puis son inventaire (`secrets.yml`). Le
# `.gitignore` livré ne taisait que le nom du fichier de secrets : l'inventaire était vu
# par git, et le doctor rougissait « registre absent » au premier passage (issue #24).
# Un brain déjà semé reçoit la ligne — rien d'autre n'est réécrit ; un inventaire présent
# n'est jamais touché. Avant le premier commit du dépôt de données, plus bas.
if source "$PROGRAMME/scripts/lib/secrets-semis.sh" 2>/dev/null; then
  if _gi="$(brain_secrets_taire "$BRAIN_ROOT")"; then
    ok ".gitignore : brain-secrets/ tu en entier — tes secrets et leur inventaire restent hors du dépôt"
    git -C "$BRAIN_ROOT" ls-files --error-unmatch .gitignore >/dev/null 2>&1 \
      && info "  la ligne ajoutée au .gitignore est à commiter : git -C $BRAIN_ROOT commit -m 'config: brain-secrets/ hors du dépôt' -- .gitignore"
  fi
  _rc=0; _inv="$(brain_secrets_inventaire "$BRAIN_ROOT")" || _rc=$?
  case $_rc in
    0) ok "inventaire des secrets posé (${_inv#"$BRAIN_ROOT"/}) — vide : des noms de clés, jamais une valeur" ;;
    2) warn "inventaire des secrets NON posé : git verrait brain-secrets/ — ajoute /brain-secrets/ au .gitignore, puis relance brain init" ;;
    3) info "inventaire des secrets : porté par le satellite déclaré dans satellites.yml — rien n'est posé ici" ;;
    4) warn "inventaire des secrets NON posé : satellites.yml illisible — impossible de savoir si un satellite le porte" ;;
  esac
fi

# ── Étape 5 — Les outils ─────────────────────────────────────────────────────
echo ""
echo "[ 5/$ETAPES ] Outils..."
if command -v claude &>/dev/null; then
  ok "Claude Code installé ($(claude --version 2>/dev/null || echo 'version inconnue'))"
else
  warn "Claude Code non installé — npm install -g @anthropic-ai/claude-code"
fi
# vite 8 (brain-ui) exige Node ^20.19 ou >= 22.12. La doc annonçait « 18+ » :
# le build échouait sur une version qu'elle déclarait suffisante.
NODE_OK=false
if node_en_panne; then
  warn "Node.js est installé mais ne démarre pas ($NODE_PANNE) — brain-ui ne sera pas construit"
elif command -v node &>/dev/null && command -v npm &>/dev/null; then
  nv=$(node --version | tr -d v)
  if node_suffit; then
    ok "Node.js $nv / npm $(npm --version)"
    NODE_OK=true
  else
    warn "Node.js $nv — brain-ui demande ^20.19 ou >= 22.12 (nvm install --lts)"
  fi
else
  warn "Node.js ou npm absent — brain-ui ne sera pas construit (nvm install --lts)"
fi
PY_OK=false
if command -v python3 &>/dev/null; then
  ok "Python $(python3 --version 2>&1 | awk '{print $2}')"
  PY_OK=true
else
  warn "python3 absent — brain-engine ne sera pas installé"
fi

# ── Étape 6 — brain-engine, dans son venv ───────────────────────────────────
#
# Un venv, pas `pip3 install --break-system-packages` : c'est lui que les
# scripts cherchent (`lib/python.sh`), et lui que le timer d'indexation appelle.
# Installées dans le système, les dépendances n'étaient vues par aucun des deux
#.
echo ""
echo "[ 6/$ETAPES ] brain-engine..."
VENV="$BRAIN_ROOT/brain-engine/.venv"
if $PAQUET; then
  ok "le Python du paquet ($(command -v python3)) — pas de venv à créer"
elif $PY_OK; then
  if [[ ! -x "$VENV/bin/python3" ]]; then
    python3 -m venv "$VENV" || warn "python3 -m venv a échoué — installer le module venv (Debian : python3-venv)"
  fi
  if [[ -x "$VENV/bin/python3" ]]; then
    info "Installation des dépendances (brain-engine/requirements.txt)..."
    if "$VENV/bin/python3" -m pip install -q -r "$BRAIN_ROOT/brain-engine/requirements.txt"; then
      ok "brain-engine/.venv prêt"
    else
      warn "pip install a échoué — relancer : brain-engine/.venv/bin/pip install -r brain-engine/requirements.txt"
    fi
  fi
fi

# ── Étape 7 — Dolt, la base du brain ────────────────────────────────────────
# Dolt est le socle de persistance (BRAIN-074). `dolt-setup.sh` installe Dolt
# sans root si besoin, crée la base, pose le service utilisateur et écrit
# `.env.local`. Idempotent : on peut le relancer seul.
echo ""
echo "[ 7/$ETAPES ] Dolt — la base du brain..."
DOLT_OPTS=()
$SANS_SERVICE && DOLT_OPTS+=(--sans-service)
if [[ -f "$BRAIN_ROOT/scripts/dolt-setup.sh" ]]; then
  bash "$BRAIN_ROOT/scripts/dolt-setup.sh" ${DOLT_OPTS[@]+"${DOLT_OPTS[@]}"} \
    || warn "Dolt : l'installation a échoué — relancer : bash scripts/dolt-setup.sh"
else
  warn "scripts/dolt-setup.sh absent — la base reste à installer"
fi
# La config locale du moteur, déclarée quoi qu'il arrive à Dolt : `dolt-setup.sh` l'écrit
# en dernier, et s'arrêtait avant elle si une étape échouait — chaque script disait alors
# « BRAIN_DB_BACKEND non declare » (issue #22). Là où le moteur la lit : la racine du
# brain chez un programme installé à part, `brain-engine/` sinon. Un fichier présent
# n'est jamais touché.
if source "$PROGRAMME/scripts/lib/donnees.sh" 2>/dev/null \
   && _env_ecrit="$(brain_env_local_declarer "$BRAIN_ROOT")"; then
  ok "${_env_ecrit#"$BRAIN_ROOT"/} — BRAIN_DB_BACKEND=dolt (la config locale du moteur)"
fi

# ── Étape 8 — brain-ui, construit ───────────────────────────────────────────
#
# Le moteur ne sert `/ui/` que si `brain-ui/dist/` existe (server.py). Le setup
# faisait `npm install` sans construire : le dashboard annoncé à la fin
# répondait 404. Et il posait `VITE_USE_MOCK=true` — un dashboard de
# données inventées, servi par un moteur qui avait les vraies.
echo ""
echo "[ 8/$ETAPES ] brain-ui..."
BRAIN_UI="$BRAIN_ROOT/brain-ui"
ENV_UI="$BRAIN_UI/.env.local"
ENV_UI_ANCIEN=$'VITE_USE_MOCK=true\nVITE_BRAIN_API='
if $PAQUET && [[ -f "$PROGRAMME/brain-ui/dist/index.html" ]]; then
  ok "brain-ui construit dans le paquet — rien à construire ici"
elif [[ ! -f "$BRAIN_UI/package.json" ]]; then
  warn "brain-ui/package.json absent — skip"
elif ! $NODE_OK; then
  warn "brain-ui non construit — Node manquant ou trop ancien (étape 5)"
else
  # Le moteur sert l'UI : même origine, API relative, vraies données.
  if [[ ! -f "$ENV_UI" || "$(cat "$ENV_UI")" == "$ENV_UI_ANCIEN" ]]; then
    printf 'VITE_USE_MOCK=false\nVITE_BRAIN_API=\n' > "$ENV_UI"
    ok "brain-ui/.env.local — données du moteur local"
  fi
  if [[ ! -d "$BRAIN_UI/node_modules" ]]; then
    info "Installation des dépendances brain-ui..."
    (cd "$BRAIN_UI" && npm ci --silent --no-audit --no-fund) \
      || warn "npm ci a échoué — relancer dans brain-ui/ : npm ci"
  fi
  if (cd "$BRAIN_UI" && npm run build --silent >/dev/null 2>&1); then
    ok "brain-ui construit (brain-ui/dist/)"
  else
    warn "le build a échoué — relancer dans brain-ui/ : npm run build"
  fi
fi

# ── Étape 9 — le moteur, en service ─────────────────────────────────────────
#
# La base était posée en service (étape 7) et le moteur non : le setup finissait
# en conseillant `brain-engine.sh start`, un lancement par fichier de PID qui ne
# survit pas au reboot. Au premier redémarrage, la base tournait, l'API (7700)
# et le MCP (7701) non — MCP en ECONNREFUSED, claims ouverts en repli local, et
# rien ne disait que c'était attendu (Cortex-Template#2, premier fork réel).
# Même règle que pour la base : un service, sauf `--sans-service`.
# Après le build de l'étape 8 : le moteur ne sert `/ui/` que si `dist/` existe.
echo ""
echo "[ 9/$ETAPES ] Le moteur et le serveur MCP..."
MOTEUR_SERVICE=false
if $SANS_SERVICE; then
  info "sans service — le moteur se lance à la main (voir ci-dessous)"
elif ! command -v systemctl >/dev/null 2>&1; then
  warn "systemctl absent — le moteur se lance à la main (voir ci-dessous)"
elif bash "$BRAIN_ROOT/scripts/brain-engine.sh" install systemd; then
  MOTEUR_SERVICE=true
else
  warn "le moteur n'est pas installé en service — relancer : bash scripts/brain-engine.sh install systemd"
fi

# ── Étape 9 (suite) — la base reçoit ce que le disque porte déjà ────────────
#
# Un dossier qui a déjà ses satellites (des handoffs, des projets) et une base neuve :
# rien ne remplissait la base — 60 handoffs sur le disque, 0 en base, deux contrôles du
# doctor rouges (laptop, 8/10). La réparation existait, personne ne la lançait. Le
# `--check` répond sans écrire (et s'abstient si la base ne répond pas) ; la synchro
# seulement s'il manque quelque chose.
if [[ -f "$BRAIN_ROOT/scripts/brain-db-sync.sh" ]]; then
  _rc=0
  bash "$BRAIN_ROOT/scripts/brain-db-sync.sh" --check --quiet >/dev/null 2>&1 || _rc=$?
  if [[ $_rc -eq 2 ]]; then
    if bash "$BRAIN_ROOT/scripts/brain-db-sync.sh" --quiet >/dev/null 2>&1; then
      ok "la base a reçu ce que le disque porte (handoffs, sessions…)"
    else
      warn "la base n'a pas reçu le disque — relancer : bash scripts/brain-db-sync.sh"
    fi
  elif $SANS_SERVICE; then
    info "sans service — la base, une fois servie, reçoit le disque : bash scripts/brain-db-sync.sh"
  fi
fi

# ── Étape 10 — la recherche sémantique (Ollama) ─────────────────────────────
#
# Facultative — le brain tourne sans — mais jusqu'au 28/09 personne ne le
# savait : un fork sans Ollama recevait « Aucun résultat » et croyait son brain
# vide. Le setup le DÉCLARE ; il n'installe rien (Ollama est un paquet
# du système). `ollama-setup.sh` sans option tire le modèle quand Ollama est là.
echo ""
echo "[10/$ETAPES] La recherche sémantique (Ollama)..."
RECHERCHE_PRETE=false
if bash "$BRAIN_ROOT/scripts/ollama-setup.sh" --verifier; then
  RECHERCHE_PRETE=true
else
  warn "recherche sémantique indisponible — le brain tourne sans ; voir ci-dessus pour l'activer"
fi

# ── Étape 11 — les hooks git ────────────────────────────────────────────────
#
# Ils tiennent le claim d'une session en vie (post-commit), refusent un commit
# sans type déclaré dans KERNEL.md (commit-msg), et gardent la base au rythme
# des handoffs (post-merge, post-rewrite). Livrés avec le gabarit, mais rien ne
# les posait : un fork qui suivait le README n'en avait aucun, et le doctor le
# disait — « hooks à réinstaller », « le hook post-commit touche le claim :
# ABSENT » (mesuré le 2/10 sur un fork installé). En dernier : ils
# appellent le venv et la base, posés aux étapes 6 et 7.
echo ""
echo "[11/$ETAPES] Les hooks git..."
if git -C "$BRAIN_ROOT" rev-parse --git-dir >/dev/null 2>&1; then
  if bash "$BRAIN_ROOT/scripts/install-brain-hooks.sh" >/dev/null; then
    ok "hooks git installés — un commit porte un type déclaré dans KERNEL.md (feat:, fix:…)"
  else
    warn "les hooks ne se sont pas installés — relancer : bash scripts/install-brain-hooks.sh"
  fi
else
  warn "$BRAIN_ROOT n'est pas un dépôt git — pas de hooks (un clone du gabarit en est un)"
fi

# ── Étape 12 — la vue des agents ────────────────────────────────────────────
#
# Quand le gabarit livre ses agents dans `noyau/agents/`, `agents/` est une VUE :
# des liens vers le noyau, ou vers `instance/agents/` quand l'instance surcharge un
# agent. git ne la versionne pas — un clone neuf n'a donc aucun `agents/`, et le
# boot n'aurait rien à lire. `brain vue` la construit ; les hooks la tiennent
# ensuite à jour (un checkout, une fusion). En dernier : elle calcule le catalogue
# avec le venv de l'étape 6. Sans `noyau/`, rien à faire.
echo ""
echo "[12/$ETAPES] La vue des agents..."
if [[ -d "$BRAIN_ROOT/noyau/agents" ]]; then
  _py="$BRAIN_ROOT/brain-engine/.venv/bin/python3"
  [[ -x "$_py" ]] || _py=python3
  if BRAIN_ROOT="$BRAIN_ROOT" "$_py" "$BRAIN_ROOT/scripts/vue.py" --construire >/dev/null; then
    ok "agents/ construit — tes surcharges vont dans instance/agents/, le noyau reste tel que livré"
  else
    warn "la vue ne s'est pas construite — relancer : bash scripts/brain vue --construire"
  fi
else
  info "pas de noyau/agents/ — agents/ est un dossier ordinaire, rien à construire"
fi

# ── Étape 13 — les gardes : lecture, commandes ─────────────────────────────
#
# Aucun sous-agent de Claude Code (le worker de l'autonomie, un Explore…) ne
# lit le personnel : `zone_personal` et `zone_aucune` de NIVEAUX.yml. Le garde
# est un hook `PreToolUse` du projet : il s'ajoute à `.claude/settings.json`
# sans toucher au reste — un hook à toi reste à côté.
echo ""
echo "[13/$ETAPES] Les réglages de Claude Code (gardes de lecture et des commandes, briefing du boot)..."
if python3 "$BRAIN_ROOT/scripts/garde-lecture.py" brancher --brain "$BRAIN_ROOT" >/dev/null; then
  ok "garde de lecture branché — aucun sous-agent ne lit le personnel (.claude/settings.json)"
else
  warn "le garde de lecture n'est pas posé — .claude/settings.json illisible ? relancer : python3 scripts/garde-lecture.py brancher"
fi
# Et le garde des commandes, dans les mêmes réglages : cinq gestes qui ont chacun coûté un
# incident (`git add -A` dans le brain, `source` sur MYSECRETS, `rm` par motif dans
# workspace/scratch/, une recherche qui saute les liens de la vue, `sed -i` sur un lien),
# refusés au moment où ils partent.
if [[ -f "$BRAIN_ROOT/scripts/garde-commandes.py" ]]; then
  if python3 "$BRAIN_ROOT/scripts/garde-commandes.py" brancher --brain "$BRAIN_ROOT" >/dev/null; then
    ok "garde des commandes branché — git add -A, source MYSECRETS… refusés au moment du geste (.claude/settings.json)"
  else
    warn "le garde des commandes n'est pas posé — relancer : python3 scripts/garde-commandes.py brancher"
  fi
fi
# Et le briefing du boot, dans les mêmes réglages : un hook `SessionStart` du projet, qui
# calcule le briefing à l'ouverture d'une session. L'installation ne le posait pas : sur un
# brain neuf, le briefing ne se déclenchait jamais seul (issue #34 du gabarit).
if python3 "$BRAIN_ROOT/scripts/briefing.py" --brancher --brain "$BRAIN_ROOT" >/dev/null; then
  ok "briefing du boot branché — calculé à l'ouverture d'une session (.claude/settings.json : SessionStart)"
else
  warn "le briefing du boot n'est pas branché — relancer : python3 scripts/briefing.py --brancher"
fi
# Installé à part, le programme est hors du dossier : Claude Code ne lit ni le noyau
# ni les agents (des liens vers lui) sans permission. Il est déclaré dans les mêmes
# réglages — qui ne s'appliquent qu'une fois le dossier approuvé dans Claude Code.
if $A_PART; then
  if python3 "$PROGRAMME/scripts/claude-programme.py" poser --brain "$BRAIN_ROOT" >/dev/null; then
    ok "Claude Code voit le programme (permissions.additionalDirectories, .claude/settings.json)"
  else
    warn "le programme n'est pas déclaré à Claude Code — relancer : python3 scripts/claude-programme.py poser --brain $BRAIN_ROOT"
  fi
fi

# ── Le dépôt de données : ses satellites tus, son premier commit ─────────────
#
# Installé à part, le dossier de données est un dépôt à lui (étape 0). Mesuré sur le
# laptop le 8/10 : aucun commit, et son `.gitignore` (celui du gabarit, semé) ne taisait
# que le CONTENU des satellites — 11 dépôts imbriqués « ni déclarés ni ignorés ». Le
# `.gitignore` tait maintenant chaque satellite (les dépôts présents, ceux de
# `satellites.yml`), et le premier commit garde les données d'origine.
if $A_PART && git -C "$BRAIN_ROOT" rev-parse --git-dir >/dev/null 2>&1; then
  # Ce que `vue --satellites` a désuivi (les semis d'un satellite devenu dépôt) se dit,
  # avec la commande pour le commiter — jamais un commit silencieux.
  if source "$PROGRAMME/scripts/lib/satellites-taire.sh" 2>/dev/null \
     && _sat="$(brain_satellites_taire "$BRAIN_ROOT" "$PROGRAMME")"; then
    ok "les satellites, des dépôts à part : le .gitignore du dossier les tait"
    [[ -n "$_sat" ]] && printf '%s\n' "$_sat"
  else
    warn "le .gitignore n'a pas tu les satellites — relancer : brain satellites --taire"
  fi
  if ! git -C "$BRAIN_ROOT" rev-parse -q --verify HEAD >/dev/null 2>&1; then
    if git -C "$BRAIN_ROOT" add -A >/dev/null 2>&1 \
       && git -C "$BRAIN_ROOT" commit -q -m "scribe: le brain naît — ses données (brain init)" >/dev/null 2>&1; then
      ok "le premier commit des données ($(git -C "$BRAIN_ROOT" rev-list --count HEAD) commit)"
    else
      warn "pas de premier commit (identité git absente ? git config user.name / user.email) — à faire : git -C $BRAIN_ROOT commit"
    fi
  fi
  # Les réglages du doctor (`instance/doctor/`) : le point de référence de la convention
  # de commit et le seuil des liens morts. Le doctor les posait à sa première passe, APRÈS
  # le premier commit — dont le premier porte l'empreinte : `git status` montrait
  # `?? instance/` à chaque brain neuf (issue #22). init les pose ici, jamais par-dessus
  # un réglage existant, et les commite à part. Relancé sur un brain dont le doctor les a
  # déjà écrits, il commite ceux qui ne le sont pas.
  if source "$PROGRAMME/scripts/lib/reglages-doctor.sh" 2>/dev/null; then
    brain_reglages_doctor "$BRAIN_ROOT" "$PROGRAMME" || true   # un échec se dit, il n'arrête pas init
  fi
fi

# ── Résumé ────────────────────────────────────────────────────────────────────
echo ""
echo "╔══════════════════════════════════════════════╗"
echo "║              Setup terminé                   ║"
echo "╚══════════════════════════════════════════════╝"
echo ""
echo "  brain_name : $BRAIN_NAME"
echo "  brain_root : $BRAIN_ROOT"
echo ""
echo "  Prochaines étapes :"
if $SANS_SERVICE; then
  echo "  → Démarrer la base (sans service) :"
  echo "      (cd $BRAIN_ROOT/brain-dolt && dolt sql-server --config config.yaml &)"
fi
if $MOTEUR_SERVICE; then
  echo "  → Le moteur et le serveur MCP tournent en service (brain-engine, brain-mcp) :"
  echo "      bash $BRAIN_ROOT/scripts/brain-engine.sh status"
else
  echo "  → Démarrer le moteur et le serveur MCP (à relancer après chaque reboot) :"
  echo "      bash $BRAIN_ROOT/scripts/brain-engine.sh start"
  echo "    ou, pour qu'ils survivent au reboot :"
  echo "      bash $BRAIN_ROOT/scripts/brain-engine.sh install systemd"
fi
if $RECHERCHE_PRETE; then
  echo "  → Indexer le brain pour la recherche sémantique :"
  echo "      bash $BRAIN_ROOT/scripts/brain-engine.sh embed"
else
  echo "  → La recherche sémantique (facultative) : installer Ollama, puis"
  echo "      bash $BRAIN_ROOT/scripts/ollama-setup.sh --indexer"
fi
echo "  → Le dashboard :"
echo "      http://localhost:${BRAIN_PORT:-7700}/ui/"
echo "  → Brancher Claude Code sur le brain :"
echo "      claude mcp add --transport http brain http://127.0.0.1:${BRAIN_MCP_PORT:-7701}/mcp"
echo "  → Une session :"
echo "      claude → brain boot"
if $A_PART; then
  # Les réglages du projet (le programme déclaré) ne valent qu'une fois le dossier
  # approuvé : avant, Claude Code ne lit ni le noyau ni les agents.
  echo "    La première fois, ouvre claude dans $BRAIN_ROOT et approuve le dossier :"
  echo "    avant, il ne lit ni le noyau ni les agents (le programme est hors du dossier)."
fi
echo ""
# Le résumé dit ce que le setup a FAIT : ce message était inconditionnel, et
# chaque fork lisait « verrouillé » alors que son push était ouvert.
if $PUSH_VERROUILLE; then
  if $INSTANCE_MULTI; then
    info "Le push vers origin est verrouillé (write_mode: readonly_kernel) : cette machine lit le noyau de l'instance."
    info "C'est en fait ta machine d'origine, réinstallée ? Retire aussi la ligne write_mode de brain-compose.local.yml."
  else
    info "Le push vers origin est coupé (no_push). Une version d'avant le coupait à un fork qui déclarait ses satellites."
  fi
  info "Pour pousser quand même : git remote set-url --push origin $(git -C "$BRAIN_ROOT" remote get-url origin 2>/dev/null || echo '<url>')"
elif $INSTANCE_MULTI; then
  info "Pas de remote origin : rien à verrouiller. Relancer brain init après l'avoir ajouté."
else
  info "Ton fork est à toi : le push vers origin est ouvert."
fi
echo ""
