#!/usr/bin/env python3
# brain-distribuable: oui
"""brain demande — demander à l'owner de lancer une commande, au lieu de la lui faire recopier.

    brain demande --commande "<cmd>" --dossier <dossier> --pourquoi "<pourquoi>" [--surveiller]
                                          la poser : l'owner la relit en entier dans son interface et la
                                          lance d'un clic — sur son poste ; le moteur ne lance rien
    brain demande … --pr brain#5 --fiche ATL-33 --detail texte.md
                                          en plus : la PR, la fiche, un texte complet (markdown, lu dans le
                                          fichier, 12 000 caractères au plus) — l'owner juge sans aller sur la forge
    brain demande --commande - …          la commande lue sur l'entrée standard (plusieurs lignes, un heredoc)
    brain demande                         les demandes : ouvertes, lancées, et les dernières closes
    brain demande --retirer <id>          retirer une demande encore ouverte

Le résultat revient par un signal de l'owner (`owner@<machine>`) : réussie ou échouée, son
code, et la fin de la sortie si l'owner la renvoie — ou si la demande est `--surveiller`.
Le guetteur des signaux le relève. Une façade : tout passe par le moteur (`/demandes`),
signé par la session qui l'appelle (`CLAUDE_CODE_SESSION_ID` → son claim).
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

DETAIL_MAX = 12000                                             # = core.demandes.DETAIL_MAX
ETATS = {"ouverte": "ouverte — attend l'owner", "lancee": "lancée par l'owner",
         "reussie": "réussie", "echouee": "échouée", "refusee": "refusée", "retiree": "retirée"}


def analyseur() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="brain demande",
                                description="Demander à l'owner de lancer une commande, d'un clic.")
    p.add_argument("--commande", help="la commande, entière (« - » : lue sur l'entrée standard)")
    p.add_argument("--dossier", help="avec --commande : le dossier où la lancer (absolu, ou depuis ~)")
    p.add_argument("--pourquoi", help="avec --commande : pourquoi, en une ligne")
    p.add_argument("--surveiller", action="store_true",
                   help="avec --commande : la session suit ce qui tourne (la sortie lui revient)")
    p.add_argument("--pr", metavar="DEPOT#N", help="avec --commande : la PR dont il s'agit (brain#5)")
    p.add_argument("--fiche", metavar="PREFIXE-N", help="avec --commande : la fiche liée")
    p.add_argument("--detail", metavar="FICHIER.md",
                   help="avec --commande : un texte complet en markdown, lu dans ce fichier")
    p.add_argument("--retirer", type=int, metavar="ID", help="retirer une demande encore ouverte")
    return p


class Refus(Exception):
    """Le moteur a refusé, ou ne répond pas : le message est à dire tel quel."""


def appeler(methode: str, chemin: str, corps: dict | None = None) -> dict:
    """Le moteur de cette machine (`BRAIN_PORT`, 7700 par défaut), boucle locale."""
    port = os.environ.get("BRAIN_PORT", "7700")
    donnees = bytes(json.dumps(corps), "utf-8") if corps is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{chemin}", data=donnees, method=methode,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except Exception:                                      # noqa: BLE001
            detail = None
        raise Refus(detail or f"le moteur a répondu {e.code}") from None
    except Exception as exc:                                   # noqa: BLE001
        raise Refus(f"moteur injoignable ({exc}) — rien n'est posé : le relancer, puis réessayer") from None


def lire_detail(chemin: str) -> str:
    """Le texte du fichier, borné : trop long, on refuse ici plutôt que de le couper en silence."""
    try:
        with open(os.path.expanduser(chemin), encoding="utf-8") as f:
            texte = f.read(DETAIL_MAX + 2)
    except (OSError, UnicodeDecodeError) as exc:
        raise Refus(f"--detail : {chemin} illisible ({type(exc).__name__})") from None
    if len(texte.strip()) > DETAIL_MAX:
        raise Refus(f"--detail : {DETAIL_MAX} caractères au plus — le texte long va dans la PR ou la fiche")
    return texte


def _session() -> dict:
    agent = agent_session()
    return {"agent_session": agent} if agent else {}


def _ligne(d: dict) -> str:
    lignes = d["commande"].splitlines() or [""]
    suite = " …" if len(lignes) > 1 else ""
    fin = f" (code {d['code']})" if d.get("code") is not None else ""
    mot = f" — {d['mot']}" if d.get("mot") else ""
    return (f"    #{d['id']:<4} {ETATS.get(d['etat'], d['etat'])}{fin}{mot} · par {d['par']}\n"
            f"          $ {lignes[0]}{suite}   [{d['dossier']}]")


def main(argv: list[str] | None = None) -> int:
    p = analyseur()
    a = p.parse_args(argv)
    if not a.commande and (a.dossier or a.pourquoi or a.surveiller or a.pr or a.fiche or a.detail):
        p.error("--dossier, --pourquoi, --surveiller, --pr, --fiche et --detail vont avec --commande")
    try:
        if a.commande:
            if not a.dossier or not a.pourquoi:
                p.error("--commande demande --dossier et --pourquoi")
            commande = sys.stdin.read() if a.commande == "-" else a.commande
            plus = {k: v for k, v in (("pr", a.pr), ("fiche", a.fiche)) if v}
            if a.detail:
                plus["detail"] = lire_detail(a.detail)
            d = appeler("POST", "/demandes", {"commande": commande, "dossier": a.dossier,
                                              "pourquoi": a.pourquoi, "surveiller": a.surveiller,
                                              **plus, **_session()})
            print(f"  ✅ demande #{d['id']} posée — l'owner la voit dans son interface ; "
                  "le résultat reviendra par un signal")
        elif a.retirer:
            d = appeler("POST", f"/demandes/{a.retirer}/retirer", _session())
            print(f"  ✅ demande #{d['id']} retirée")
        else:
            etat = appeler("GET", "/demandes?closes=10")
            if not etat.get("presente", True):
                print("  la base de cette instance n'a pas encore les demandes (table à créer)")
                return 0
            if not etat["demandes"]:
                print("  aucune demande")
            for d in etat["demandes"]:
                print(_ligne(d))
    except Refus as exc:
        print(f"  ❌ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
