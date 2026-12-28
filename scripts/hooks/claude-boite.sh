#!/usr/bin/env bash
# brain-distribuable: oui
# claude-boite.sh — hook Claude Code `UserPromptSubmit` : la boîte BSI de la
# session, relevée avant chaque message de l'owner —.
#
# Déclaré dans ~/.claude/settings.json (hooks.UserPromptSubmit). Tout le
# travail est dans scripts/claude-boite.py ; ce lanceur ne fait que trouver le
# Python du venv, pour que la config de Claude Code n'ait pas à le connaître.
#
# ⚠️ Sort TOUJOURS en 0 : un hook UserPromptSubmit qui sort en 2 bloque le
# message. Une erreur s'écrit dans le contexte, elle n'empêche pas de parler.
source "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../lib/python.sh"
python3 "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../claude-boite.py" hook \
  || echo "⚠️ boîte BSI : le hook a échoué (code $?) — rien n'a été relevé."
exit 0
