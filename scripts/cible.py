#!/usr/bin/env python3
# brain-distribuable: oui
"""brain cible — le dossier de compilation de cette session, un par claim.

    export CARGO_TARGET_DIR=$(brain cible)            # le claim de cette session
    export CARGO_TARGET_DIR=$(brain cible --claim sess-…-work-x)   # celui d'un worker
    export CARGO_TARGET_DIR=$(brain cible --claim sess-…-work-y --reprendre sess-…-work-x)
                                     # le dossier d'un worker fini passe au suivant, cache chaud

Le moteur le crée sous `<racine>/compilations/<sess_id>/` et le montre dans
`/machine/disque` avec son claim : fermé, il « pourrait partir ». Rien ne
s'efface seul — la session qui ferme son chantier le propose, l'owner décide.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent / "lib"))
try:
    from session_agent import agent_session  # noqa: E402
except ImportError:                 # repli-sans-lib : un banc copie ce script seul — identité lue ici, trois outils
    def agent_session():
        return next((v for v in (__import__("os").environ.get(n, "").strip() for n in
                                 ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID")) if v), None)


def appeler(corps: dict) -> dict:
    port = os.environ.get("BRAIN_PORT", "7700")
    req = urllib.request.Request(f"http://127.0.0.1:{port}/machine/cible", data=json.dumps(corps).encode(),
                                 method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except Exception:                                      # noqa: BLE001
            detail = None
        sys.exit(f"brain cible : {detail or f'le moteur a répondu {e.code}'}")
    except Exception as exc:                                   # noqa: BLE001
        sys.exit(f"brain cible : moteur injoignable ({exc})")


def main() -> None:
    p = argparse.ArgumentParser(prog="brain cible", description=__doc__.split("\n")[0])
    p.add_argument("--claim", help="le claim (un worker ouvert par son pilote) ; sinon celui de cette session")
    p.add_argument("--reprendre", metavar="CLAIM", help="reprendre le dossier d'un claim fermé (renommé, cache chaud)")
    a = p.parse_args()
    corps = {"claim": a.claim} if a.claim else {"agent_session": agent_session()}
    if a.reprendre:
        corps["reprendre"] = a.reprendre
    print(appeler(corps)["chemin"])


if __name__ == "__main__":
    main()
