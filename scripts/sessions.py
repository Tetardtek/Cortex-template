#!/usr/bin/env python3
# brain-distribuable: oui
"""brain sessions — les sessions du brain, et leurs claims : les voir, les ouvrir, les fermer.

    brain sessions                       les sessions ouvertes ici — rien ne bouge
    brain sessions --toutes              sur toutes les machines
    brain sessions --vieilles            ouvertes depuis plus que leur durée de vie
    brain sessions --orphelines          ouvertes, mais la session Claude Code ne vit plus
    brain sessions --non-declarees       vivantes dans le brain, sans claim qui les déclare
    brain sessions --ouvrir <id> …       ouvrir le claim d'une session
    brain sessions --prolonger [<id>]    la session est vivante : repousser l'expiration
    brain sessions --prolonger <id> --duree <h>   choisir la prochaine échéance de son propre claim
    brain sessions --fermer <id> …       fermer son claim
    brain sessions --fermer-vieilles     fermer celles qui ont passé leur durée de vie
    brain sessions --rattacher           reprendre le claim d'une identité remplacée
    brain sessions --id <scope>          l'identifiant complet des sessions ouvertes de ce scope, sur
                                         toutes les machines — pour adresser un signal
    brain sessions --pret-a-compacter "<pourquoi>"
                                         au point calme : bon moment pour compacter — l'interface le
                                         montre à l'owner ; --pas-pret le retire

Une façade : le verbe parle français, les scripts font le travail et gardent
leurs noms — `bsi-query.sh` (lire), `bsi-claim.sh` (écrire), `claims-orphelins.py`.
Leur code de sortie traverse tel quel : le boot et le doctor s'y fient. Les noms
d'avant (`--scope`, `--result`…) restent des alias, hors de l'aide.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent / "lib"))
try:
    from session_agent import agent_session  # noqa: E402
except ImportError:                 # repli-sans-lib : un banc copie ce script seul — identité lue ici, trois outils
    def agent_session():
        return next((v for v in (__import__("os").environ.get(n, "").strip() for n in
                                 ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID")) if v), None)

ICI = Path(__file__).resolve().parent

# Les options d'un claim : le nom du verbe → le nom que `bsi-claim.sh` lit, et les
# noms d'avant, acceptés hors de l'aide.
OUVRIR = (("portee", "scope", ["--scope"], "le périmètre (brain/kernel, work/<projet>…)"),
          ("type", "type", [], "le type de session (work, brain, explore, pilote, chill, learning)"),
          ("zone", "zone", [], "la zone du claim"), ("mode", "mode", [], "le mode du claim"),
          ("recit", "story", ["--story"], "une phrase : ce que la session vient faire"),
          ("projet", "project", ["--project"], "le projet"), ("handoff", "handoff", [], "le handoff lié"),
          ("instance", "instance", [], "l'instance"), ("duree", "ttl", ["--ttl"], "la durée de vie, en heures — et, avec --prolonger ID : "
                                      "la prochaine échéance de son propre claim, en heures"),
          ("parent", "parent", [], "la session qui lance celle-ci (un pilote et ses workers)"),
          ("entree", "entree", [], "avec --parent : l'entrée de la file confiée au worker (exigée)"))
FERMER = (("resultat", "result", ["--result"], "ce que la session a produit"),
          ("energie", "energy", ["--energy"], "high, medium ou low"),
          ("intention", "intention", [], "l'intention"), ("etiquettes", "tags", ["--tags"], "des étiquettes"),
          ("livrables", "deliverables", ["--deliverables"], "les livrables"))


def lancer(cmd: list[str]) -> int:
    return subprocess.run(cmd).returncode


def analyseur() -> argparse.ArgumentParser:
    """Les options du verbe — lues aussi par le test qui juge les instructions des agents."""
    p = argparse.ArgumentParser(prog="brain sessions", description="Les sessions du brain, et leurs claims.")
    geste = p.add_mutually_exclusive_group()
    geste.add_argument("--toutes", action="store_true", help="les sessions ouvertes sur toutes les machines")
    geste.add_argument("--vieilles", action="store_true", help="ouvertes depuis plus que leur durée de vie")
    geste.add_argument("--orphelines", action="store_true", help="ouvertes, mais la session Claude Code ne vit plus")
    geste.add_argument("--non-declarees", action="store_true", help="vivantes dans le brain, sans claim qui les déclare")
    geste.add_argument("--sans-claim", dest="non_declarees", action="store_true", help=argparse.SUPPRESS)
    geste.add_argument("--ouvrir", metavar="ID", help="ouvrir le claim d'une session")
    geste.add_argument("--prolonger", metavar="ID", nargs="?", const="",
                       help="la session est vivante : repousser l'expiration (la sienne, sans ID)")
    geste.add_argument("--fermer", metavar="ID", nargs="?", const="",
                       help="fermer le claim d'une session (la sienne, sans ID)")
    geste.add_argument("--fermer-vieilles", action="store_true", help="fermer celles qui ont passé leur durée de vie")
    geste.add_argument("--rattacher", action="store_true", help="reprendre le claim d'une identité remplacée")
    geste.add_argument("--id", metavar="SCOPE", dest="id_de",
                       help="l'identifiant complet des sessions ouvertes de ce scope (toutes les machines)")
    geste.add_argument("--pret-a-compacter", metavar="POURQUOI", dest="pret",
                       help="au point calme : bon moment pour compacter (l'interface le montre)")
    geste.add_argument("--pas-pret", action="store_true", help="retirer « prête à compacter »")
    p.add_argument("--discret", action="store_true", help="avec --orphelines ou --prolonger : rien s'il n'y a rien")
    p.add_argument("--quiet", dest="discret", action="store_true", help=argparse.SUPPRESS)
    # Pour un script : le nombre seul (des ouvertes, ou des vieilles avec --vieilles).
    p.add_argument("--compte", action="store_true", help=argparse.SUPPRESS)
    # La dernière session en base, son type et sa santé — le signal 3 du boot (helloWorld).
    geste.add_argument("--sante", action="store_true", help=argparse.SUPPRESS)
    for nom, _, alias, aide in OUVRIR:
        p.add_argument(f"--{nom}", dest=nom, help=f"avec --ouvrir : {aide}")
        for vieux in alias:
            p.add_argument(vieux, dest=nom, help=argparse.SUPPRESS)
    for nom, _, alias, aide in FERMER:
        p.add_argument(f"--{nom}", dest=nom, help=f"avec --fermer : {aide}")
        for vieux in alias:
            p.add_argument(vieux, dest=nom, help=argparse.SUPPRESS)
    p.add_argument("--pas-le-mien", action="store_true", help="avec --fermer : le claim d'une autre session")
    return p


def main(argv: list[str] | None = None) -> int:
    a = analyseur().parse_args(argv)

    query = ["bash", str(ICI / "bsi-query.sh")]
    claim = ["bash", str(ICI / "bsi-claim.sh")]
    orphelins = [sys.executable, str(ICI / "claims-orphelins.py")]

    def options(table) -> list[str]:
        sortie = []
        for nom, interne, _, _ in table:
            valeur = getattr(a, nom)
            if valeur is not None:
                sortie += [f"--{interne}", valeur]
        return sortie

    if a.ouvrir:
        return lancer(claim + ["open", a.ouvrir] + options(OUVRIR))
    if a.fermer is not None:
        return lancer(claim + ["close"] + ([a.fermer] if a.fermer else []) + options(FERMER) + (["--pas-le-mien"] if a.pas_le_mien else []))
    if a.prolonger is not None:
        # `touch` lit ses options par paires `--clé valeur` : un `--quiet` seul après l'ID
        # passerait inaperçu, et en tête il serait pris pour l'absence d'ID.
        if a.duree is not None and not a.prolonger:
            print("❌ --prolonger --duree : nommer le claim — on ne choisit que l'échéance du sien", file=sys.stderr)
            return 1
        return lancer(claim + ["touch"] + ([a.prolonger] if a.prolonger else [])
                      + (["--heures", a.duree] if a.duree is not None else [])
                      + (["--quiet", "1"] if a.discret else []))
    if a.fermer_vieilles:
        return lancer(claim + ["close-stale"])
    if a.rattacher:
        return lancer(claim + ["rattacher"])
    if a.id_de:
        return identifiants(a.id_de)
    if a.pret is not None or a.pas_pret:
        return pret_a_compacter(a.pret if a.pret is not None else False)
    if a.orphelines:
        return lancer(orphelins + (["--quiet"] if a.discret else []))
    if a.non_declarees:
        return lancer(orphelins + ["--sans-claim"])
    if a.sante:
        return lancer(query + ["health"])
    if a.toutes:
        return lancer(query + ["peers"])
    if a.vieilles:
        return lancer(query + ["count-stale" if a.compte else "stale"])
    return lancer(query + ["count-open" if a.compte else "open"])


def identifiants(scope: str) -> int:
    """Les sessions ouvertes dont le scope est `scope` (ou le contient), sur toutes les machines
    que le moteur lit : leur identifiant complet, à copier dans `--envoyer`. Le 28/10, trois
    comptes rendus adressés à « pilote » n'ont été relevés par personne."""
    import json
    import os
    import urllib.request
    port = os.environ.get("BRAIN_PORT", "7700")
    try:
        d = json.loads(urllib.request.urlopen(
            f"http://127.0.0.1:{port}/bsi/claims?include_peers=true&status=open", timeout=10).read())
    except Exception as exc:                                   # noqa: BLE001
        print(f"  ❌ moteur injoignable ({exc}) — brain sessions --toutes les liste depuis la base",
              file=sys.stderr)
        return 1
    claims = d.get("claims", d) if isinstance(d, dict) else d
    exacts = [c for c in claims if c.get("scope") == scope]
    trouves = exacts or [c for c in claims if scope in (c.get("scope") or "")]
    if not trouves:
        print(f"  aucune session ouverte pour « {scope} »", file=sys.stderr)
        return 1
    for c in trouves:
        print(f"{c['sess_id']}\t{c.get('scope')}\t{c.get('_source', '')}")
    muets = d.get("peers_injoignables") if isinstance(d, dict) else None
    if muets:
        print(f"  ⓘ muettes : {', '.join(muets)} — leurs sessions n'y sont pas", file=sys.stderr)
    return 0


def pret_a_compacter(pret: str | bool) -> int:
    """Dire au moteur que la session est à un bon moment pour compacter (ou ne l'est plus) ;
    la session est lue par son claim."""
    import json
    import os
    import urllib.error
    import urllib.request
    if pret is not False and not str(pret).strip():
        print("  ❌ dire pourquoi c'est le moment (PR rendue, rien en cours…)", file=sys.stderr)
        return 2
    corps = json.dumps({"agent_session": agent_session(),
                        "pret": pret}).encode()
    port = os.environ.get("BRAIN_PORT", "7700")
    req = urllib.request.Request(f"http://127.0.0.1:{port}/bsi/sessions/contexte", data=corps,
                                 method="POST", headers={"Content-Type": "application/json"})
    try:
        recu = json.loads(urllib.request.urlopen(req, timeout=5).read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except Exception:                                      # noqa: BLE001
            detail = None
        print(f"  ❌ {detail or f'le moteur a répondu {e.code}'}", file=sys.stderr)
        return 1
    except Exception as exc:                                   # noqa: BLE001
        print(f"  ❌ moteur injoignable ({exc}) — le dire à l'owner directement", file=sys.stderr)
        return 1
    pct = recu.get("pct")
    if pret is False:
        print(f"  ✅ {recu['sess_id']} : plus « prête à compacter »")
    else:
        print(f"  ✅ {recu['sess_id']} prête à compacter" + (f" ({pct} %)" if pct is not None else "")
              + " — l'interface le montre à l'owner")
    return 0


if __name__ == "__main__":
    sys.exit(main())
