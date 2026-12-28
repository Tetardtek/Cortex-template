#!/usr/bin/env python3
# brain-distribuable: oui
"""brain garde — garder un dossier qu'on réutilisera : jamais « pourrait partir ».

    brain garde                                      les gardes de cette machine
    brain garde <chemin> --pourquoi "…" --jours 3    une garde ponctuelle (un worker) : elle expire seule
    brain garde <chemin> --pourquoi "…"              une garde de long terme : jusqu'à ce qu'on la lève
    brain garde --lever <chemin>                     la lever (la session qui l'a posée, ou l'owner)

Une session signe par son claim ; sans session, c'est l'owner. Rien ne s'efface
jamais d'ici : une garde dit seulement « ne propose pas ce dossier au ménage ».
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
except ImportError:                 # repli-sans-lib : un banc copie ce script seul — l'identité se lit ici
    def agent_session():
        env = __import__("os").environ
        return next((v for v in (env.get(n, "").strip() for n in
                                 ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID")) if v), None)
# À part, exprès : une lib d'avant la marque (une mise à jour à moitié faite) ne doit pas faire
# perdre l'identité de session ci-dessus — le moteur prendrait la commande pour celle de l'owner.
try:
    from session_agent import MARQUE_DE_L_OWNER, owner_se_declare  # noqa: E402
except ImportError:                 # repli-sans-marque : le mot `owner` reste inconnu, rien n'est marqué
    MARQUE_DE_L_OWNER = {}

    def owner_se_declare(argv, verbe, env=None):
        return False, list(argv)


def appeler(methode: str, chemin: str, corps: dict | None = None) -> dict:
    port = os.environ.get("BRAIN_PORT", "7700")
    donnees = json.dumps(corps).encode() if corps is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{chemin}", data=donnees, method=methode,
                                 headers={"Content-Type": "application/json",
                                          **(MARQUE_DE_L_OWNER if _OWNER else {})})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except Exception:                                      # noqa: BLE001
            detail = None
        sys.exit(f"brain garde : {detail or f'le moteur a répondu {e.code}'}")
    except Exception as exc:                                   # noqa: BLE001
        sys.exit(f"brain garde : moteur injoignable ({exc})")


_OWNER = False       # l'owner s'est déclaré pour cette commande (`brain owner …`) : ses appels portent la marque


def _session() -> dict:
    agent = agent_session()
    return {"agent_session": agent} if agent else {}


def montrer() -> None:
    gardes = appeler("GET", "/machine/disque").get("gardes") or []
    if not gardes:
        print("  aucune garde")
    for g in gardes:
        duree = (" — EXPIRÉE" if g.get("expiree") else f" — jusqu'au {g['expire_le']} UTC") if g.get("expire_le") \
            else " — long terme"
        print(f"  {g['chemin']}\n      {g['pourquoi']} · par {g['par']}, depuis {g['posee_le']} UTC{duree}")


def main() -> None:
    p = argparse.ArgumentParser(prog="brain garde", description=__doc__.split("\n")[0])
    p.add_argument("chemin", nargs="?", help="le dossier à garder")
    p.add_argument("--pourquoi", help="pourquoi on le garde (obligatoire pour poser)")
    p.add_argument("--jours", type=int, help="une garde ponctuelle : elle expire après N jours (1 à 365)")
    p.add_argument("--lever", metavar="CHEMIN", help="lever la garde de ce dossier")
    global _OWNER
    _OWNER, argv = owner_se_declare(sys.argv[1:], "garde")
    a = p.parse_args(argv)
    if a.lever:
        r = appeler("POST", "/machine/garde/lever", {"chemin": os.path.abspath(a.lever), **_session()})
        print(f"  garde levée : {r['chemin']}")
    elif a.chemin:
        if not a.pourquoi:
            sys.exit("brain garde : --pourquoi est à dire")
        corps = {"chemin": os.path.abspath(a.chemin), "pourquoi": a.pourquoi, **_session()}
        if a.jours is not None:
            corps["jours"] = a.jours
        r = appeler("POST", "/machine/garde", corps)
        quand = f"jusqu'au {r['expire_le']} UTC" if r.get("expire_le") else "long terme"
        print(f"  gardé : {r['chemin']} ({quand}) · par {r['par']}")
    else:
        montrer()


if __name__ == "__main__":
    main()
