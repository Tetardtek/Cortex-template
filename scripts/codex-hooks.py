#!/usr/bin/env python3
# brain-distribuable: oui
"""Les hooks du brain dans Codex — les poser, les voir, les retirer.

Codex lance des hooks aux mêmes moments que Claude Code, et leur passe la même forme
d'entrée (mesuré le 18/12, Codex 0.179.0) : nos gardes le lisent tels quels. Ce script
écrit leurs entrées dans `~/.codex/hooks.json`, et rien d'autre.

    python3 scripts/codex-hooks.py etat       posés ? sortie 0 oui, 1 non
    python3 scripts/codex-hooks.py brancher   les poser (ou les remettre à jour)
    python3 scripts/codex-hooks.py retirer    retirer les nôtres, et eux seuls

── Ce qu'il pose ───────────────────────────────────────────────────────────

    PreToolUse (Bash)   scripts/garde-commandes.py hook   les gestes qui ont coûté un incident
    UserPromptSubmit    scripts/hooks/claude-boite.sh     la boîte BSI, relevée avant chaque message

Rien ne réveille Codex entre deux messages : il n'a pas de guetteur. La relève au message
suivant est sa seule oreille, et le hook ne lui rappelle pas d'en armer un.

── Ce qu'il faut savoir ────────────────────────────────────────────────────

Codex n'exécute un hook qu'après l'accord de l'utilisateur (l'écran « Hooks need review »,
ou `/hooks`). 🔴 Cet accord porte sur la COMMANDE, pas sur le contenu du script, et un hook
tourne hors du bac à sable (mesuré le 18/12). Les commandes posées ici ne visent donc que
des scripts de CE brain, suivis par git : jamais un dossier de brouillons.

Les entrées des autres (les tiennes, celles d'un autre outil) ne sont ni lues ni touchées :
une entrée est « à nous » si sa commande vise un script de ce brain.
"""
from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent.parent
# (moment, matcher ou None, script du brain, arguments)
HOOKS = (("PreToolUse", "^Bash$", "scripts/garde-commandes.py", ("hook",)),
         ("UserPromptSubmit", "", "scripts/hooks/claude-boite.sh", ()))


def fichier() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "hooks.json"


def commande(script: str, args: tuple) -> str:
    # Un lanceur `.sh` choisit lui-même son Python (celui du moteur) : il se lance par bash.
    lanceur = "bash" if script.endswith(".sh") else "python3"
    return " ".join([lanceur, shlex.quote(str(BRAIN / script)), *args])


def voulues() -> dict:
    """Ce que ce brain pose, par moment : `{moment: [entrée, …]}`."""
    v: dict = {}
    for moment, matcher, script, args in HOOKS:
        if not (BRAIN / script).is_file():
            raise SystemExit(f"⛔ {script} absent de ce brain : rien n'est écrit")
        entree = {"hooks": [{"type": "command", "command": commande(script, args), "timeout": 10}]}
        if matcher:
            entree = {"matcher": matcher, **entree}
        v.setdefault(moment, []).append(entree)
    return v


def a_nous(entree) -> bool:
    """Une entrée dont une commande vise un script de ce brain."""
    if not isinstance(entree, dict):
        return False
    racine = str(BRAIN / "scripts") + os.sep
    return any(isinstance(h, dict) and racine in str(h.get("command", "")) for h in entree.get("hooks") or [])


def lire() -> dict:
    f = fichier()
    if not f.is_file():
        return {}
    d = json.loads(f.read_text(encoding="utf-8") or "{}")
    if not isinstance(d, dict) or not isinstance(d.get("hooks", {}), dict):
        raise ValueError("pas la forme attendue ({\"hooks\": {…}})")
    return d


def ecrire(d: dict) -> None:
    f = fichier()
    if not d.get("hooks"):
        d.pop("hooks", None)
    if not d:
        f.unlink(missing_ok=True)
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".json.brain")
    tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(f)


def sans_les_notres(d: dict) -> dict:
    hooks = {m: [e for e in (es if isinstance(es, list) else []) if not a_nous(e)]
             for m, es in (d.get("hooks") or {}).items()}
    return {**d, "hooks": {m: es for m, es in hooks.items() if es}}


def poses(d: dict) -> bool:
    actuels = {m: [e for e in (es if isinstance(es, list) else []) if a_nous(e)]
               for m, es in (d.get("hooks") or {}).items()}
    return {m: es for m, es in actuels.items() if es} == voulues()


def main(argv=None) -> int:
    geste = (argv if argv is not None else sys.argv[1:] or [""])[0]
    if geste not in ("etat", "brancher", "retirer"):
        print(__doc__)
        return 2
    try:
        d = lire()
    except ValueError as e:
        print(f"⛔ {fichier()} n'est pas lisible ({e}) — rien n'est écrit.")
        return 2
    if geste == "etat":
        ok = poses(d)
        print("✅ les hooks du brain sont posés dans Codex" if ok
              else "❌ les hooks du brain ne sont pas posés dans Codex (ou plus à jour) — codex-hooks.py brancher")
        return 0 if ok else 1
    reste = sans_les_notres(d)
    if geste == "brancher":
        for moment, entrees in voulues().items():
            reste.setdefault("hooks", {}).setdefault(moment, []).extend(entrees)
    ecrire(reste)
    if geste == "brancher":
        print(f"✅ posés — {fichier()}\n   Codex demandera ton accord au prochain lancement (« Hooks need review », ou /hooks).")
    else:
        print(f"✅ retirés — {fichier() if fichier().exists() else 'plus aucun hook : le fichier est retiré'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
