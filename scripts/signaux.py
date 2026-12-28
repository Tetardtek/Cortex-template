#!/usr/bin/env python3
# brain-distribuable: oui
"""brain signaux — les signaux entre sessions : les relever, en émettre, les accuser.

    brain signaux                         ce qui m'attend, ici et chez les peers — rien ne bouge
    brain signaux --ici                   ce qui m'attend SUR CETTE MACHINE : aucun peer n'est joint
    brain signaux --pour <dest>           la boîte d'un autre destinataire (une instance, une session)
    brain signaux --envoyes               les 20 derniers signaux émis d'ici, et leur état
    brain signaux --envoyer <dest> --type T --message "…" [--projet P] [--corrige <sig_id>]
    brain signaux --accuser <sig_id>      une fois TRAITÉ — jamais d'office
    brain signaux --en-cours <sig_id> [--lien L]
                                          le dire pris, avec une PR ou une fiche — l'interface et
                                          l'émetteur le voient
    brain signaux --nouveaux              ce que cette session n'a pas encore vu, en entier
    brain signaux --guetter [--intervalle S] [--continu]
                                          attend un signal nouveau pour cette session, l'annonce, sort
                                          — lancé en tâche de fond, il réveille la session (26/10) ;
                                          --continu : les annonce un par un sans sortir — sous Monitor,
                                          chaque signal est un événement

Une façade : le verbe parle français, `bsi-signal.sh` fait le travail et garde son
nom — le briefing, `brain etat` et `brain-status.sh` l'appellent. Son code de sortie traverse
tel quel. Le nom d'avant (`--payload`) reste un alias, hors de l'aide. Les types
(`READY_FOR_REVIEW`, `HANDOFF`…) sont des valeurs en base, pas des mots de la commande.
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
TYPES = ("READY_FOR_REVIEW", "REVIEWED", "BLOCKED_ON", "HANDOFF", "CHECKPOINT", "INFO")


def analyseur() -> argparse.ArgumentParser:
    """Les options du verbe — lues aussi par le test qui juge les instructions des agents."""
    p = argparse.ArgumentParser(prog="brain signaux",
                                description="Les signaux entre sessions : les relever, en émettre, les accuser.")
    geste = p.add_mutually_exclusive_group()
    geste.add_argument("--pour", metavar="DEST", help="la boîte d'un autre destinataire (instance ou session)")
    geste.add_argument("--envoyes", action="store_true", help="les 20 derniers signaux émis d'ici, et leur état")
    geste.add_argument("--envoyer", metavar="DEST", help="émettre un signal vers une instance ou une session")
    geste.add_argument("--accuser", metavar="SIG_ID", help="accuser un signal une fois traité, même chez un peer")
    geste.add_argument("--en-cours", metavar="SIG_ID", dest="en_cours",
                       help="dire un signal pris (avec --lien : une PR, une fiche)")
    geste.add_argument("--nouveaux", action="store_true",
                       help="ce que cette session n'a pas encore vu, en entier")
    geste.add_argument("--guetter", action="store_true",
                       help="attendre un signal nouveau pour cette session, l'annoncer et sortir "
                            "(en tâche de fond : sa fin réveille la session)")
    p.add_argument("--ici", action="store_true",
                   help="la relève (seule ou avec --pour) reste sur cette machine : aucun peer n'est joint")
    p.add_argument("--intervalle", type=float, default=30, metavar="S",
                   help="avec --guetter : secondes entre deux relevés (30)")
    p.add_argument("--continu", action="store_true",
                   help="avec --guetter : annoncer chaque signal et continuer (sous Monitor)")
    p.add_argument("--lien", help="avec --en-cours : la PR ou la fiche qui le traite")
    p.add_argument("--type", choices=TYPES, metavar="TYPE", help=f"avec --envoyer : {', '.join(TYPES)}")
    p.add_argument("--message", help="avec --envoyer : ce que le signal dit")
    p.add_argument("--payload", dest="message", help=argparse.SUPPRESS)
    p.add_argument("--projet", help="avec --envoyer : le projet concerné")
    p.add_argument("--cle", help="avec --envoyer : la clé de publication, pour REPRENDRE un envoi dont l'issue "
                                 "est restée inconnue — le même envoi sous la même clé ne publie pas deux fois")
    p.add_argument("--corrige", metavar="SIG_ID",
                   help="avec --envoyer : le signal que celui-ci corrige")
    return p


def main() -> int:
    p = analyseur()
    a = p.parse_args()
    if not a.envoyer and (a.type or a.message or a.projet or a.corrige or a.cle is not None):
        p.error("--type, --message, --projet, --corrige et --cle vont avec --envoyer")
    if a.ici and (a.envoyes or a.envoyer or a.accuser or a.en_cours or a.nouveaux or a.guetter):
        p.error("--ici va avec la relève : seul, ou avec --pour (--nouveaux et --guetter sont déjà locaux)")
    if a.continu and not a.guetter:
        p.error("--continu va avec --guetter")
    if a.lien and not a.en_cours:
        p.error("--lien va avec --en-cours")
    if a.nouveaux:
        # Le calcul du hook, même curseur : les annoncer les note vus, ici et au moteur.
        return subprocess.run([sys.executable, str(ICI / "claude-boite.py"), "nouveaux"]).returncode
    if a.en_cours:
        return en_cours(a.en_cours, a.lien)
    if a.guetter:
        # Le calcul du hook (`claude-boite.py`), même curseur : ce que l'un annonce, l'autre ne le répète pas.
        return subprocess.run([sys.executable, str(ICI / "claude-boite.py"), "guetter",
                               "--intervalle", str(a.intervalle)] + (["--continu"] if a.continu else [])).returncode
    if a.envoyer:
        cmd = ["send", a.envoyer]
        if a.type:
            cmd += ["--type", a.type]
        if a.projet:
            cmd += ["--projet", a.projet]
        if a.corrige:
            cmd += ["--corrige", a.corrige]
        if a.cle is not None:               # même vide : c'est au CORE de la refuser, pas à la porte de l'avaler
            cmd += ["--cle", a.cle]
        if a.message is not None:
            cmd += ["--payload", a.message]
    elif a.accuser:
        cmd = ["ack", a.accuser]
    elif a.envoyes:
        cmd = ["outbox"]
    elif a.pour:
        cmd = ["inbox", *(["--ici"] if a.ici else []), a.pour]
    else:
        cmd = ["inbox", *(["--ici"] if a.ici else [])]
    return subprocess.run(["bash", str(ICI / "bsi-signal.sh"), *cmd]).returncode


def en_cours(sig_id: str, lien: str | None) -> int:
    """`en_cours` au moteur, signé par la session (son claim) ; il le porte au pair qui tient
    le signal. Le moteur muet : refusé, le dire — un « pris » qui ne se voit nulle part
    ne vaut rien."""
    import json
    import os
    import urllib.error
    import urllib.parse
    import urllib.request
    port = os.environ.get("BRAIN_PORT", "7700")
    corps = json.dumps({"etat": "en_cours", "lien": lien,
                        "agent_session": agent_session()}).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/bsi/signals/{urllib.parse.quote(sig_id)}/suivi",
        data=corps, method="POST", headers={"Content-Type": "application/json"})
    try:
        recu = json.loads(urllib.request.urlopen(req, timeout=10).read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except Exception:                                      # noqa: BLE001
            detail = None
        print(f"  ❌ {sig_id} : {detail or f'le moteur a répondu {e.code}'}", file=sys.stderr)
        return 1
    except Exception as exc:                                   # noqa: BLE001
        print(f"  ❌ moteur injoignable ({exc}) — rien n'est noté : le relancer, puis réessayer",
              file=sys.stderr)
        return 1
    pris = [x for x in recu.get("suivis", []) if x.get("etat") == "en_cours"]
    par = pris[-1]["par"] if pris else "?"
    print(f"  ✅ {sig_id} en cours, par {par}" + (f" — {lien}" if lien else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
