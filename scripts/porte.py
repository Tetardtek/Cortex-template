#!/usr/bin/env python3
# brain-distribuable: oui
"""La porte d'un dépôt — pas d'essais verts sur ce commit, pas de push.

Un dépôt déclare sa porte par un script versionné, `tools/porte.sh`, lancé depuis sa
racine : sortie 0, les essais sont verts. Un dépôt sans ce script n'est pas concerné.

    python3 scripts/porte.py passer   [--depot <d>]          lance la porte, garde la preuve
    python3 scripts/porte.py verifier [<commit>] [--depot <d>]
    python3 scripts/porte.py brancher [--depot <d>]          pose le hook `pre-push`
    python3 scripts/porte.py etat     [--depot <d>]
    python3 scripts/porte.py pre-push                        l'entrée du hook (refs sur stdin)

── La preuve ───────────────────────────────────────────────────────────────

Un fichier par commit, `<git commun>/porte/<sha>.json` : partagé par les worktrees, jamais
versionné. Elle vaut pour CE commit : un commit de plus n'en a pas. `passer` refuse un
arbre modifié (il éprouverait autre chose que le commit), et n'écrit rien si la porte a
bougé HEAD ou un fichier suivi. Une porte rouge retire la preuve d'avant.

── Ce que le hook juge ─────────────────────────────────────────────────────

Les branches poussées, par leur dernier commit. Pas les étiquettes, pas une suppression,
ni un commit que le distant a déjà. Un commit qui RETIRE la porte, quand le tronc distant
en a une, est refusé.

── Ce qu'il ne fait pas, et le dit ─────────────────────────────────────────

Il empêche l'oubli, pas la triche : `git push --no-verify` le saute (le garde des
commandes le refuse à l'agent), et un clone où il n'est pas branché ne l'a pas. La preuve
reste sur la machine qui l'a faite.

Sorties : 0 vert ou pas concerné · 1 refusé, ou porte rouge · 2 geste impossible.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

PORTE = "tools/porte.sh"
MARQUE = "brain-porte: pre-push"


class Impossible(Exception):
    """Le geste ne peut pas se juger : jamais rendu comme un vert."""


def environnement() -> dict:
    """Sans les `GIT_*` qu'un hook reçoit : ils désigneraient le dépôt du push, partout."""
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(depot: Path, *args: str, tolere: bool = False) -> str | None:
    r = subprocess.run(["git", "-C", str(depot), *args], capture_output=True, text=True, env=environnement())
    if r.returncode != 0:
        if tolere:
            return None
        raise Impossible(f"git {' '.join(args)} : {r.stderr.strip() or r.returncode}")
    return r.stdout.strip()


def racine(depot: Path) -> Path:
    return Path(git(depot, "rev-parse", "--show-toplevel"))


def commun(depot: Path) -> Path:
    return Path(git(depot, "rev-parse", "--path-format=absolute", "--git-common-dir"))


def commit_de(depot: Path, ref: str) -> str:
    return git(depot, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", tolere=True) or _inconnu(ref)


def _inconnu(ref: str) -> str:
    raise Impossible(f"commit inconnu : {ref}")


def a_une_porte(depot: Path, ref: str) -> bool:
    return git(depot, "cat-file", "-e", f"{ref}:{PORTE}", tolere=True) is not None


def fichier_preuve(depot: Path, sha: str) -> Path:
    return commun(depot) / "porte" / f"{sha}.json"


def preuve(depot: Path, sha: str) -> dict | None:
    """La preuve de ce commit, ou None. Illisible ou d'un autre commit : pas de preuve."""
    try:
        d = json.loads(fichier_preuve(depot, sha).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("commit") == sha else None


def refus(depot: Path, sha: str, distant: str = "origin") -> str | None:
    """Pourquoi ce commit ne passe pas, ou None."""
    if not a_une_porte(depot, sha):
        if a_une_porte(depot, f"refs/remotes/{distant}/HEAD"):
            return f"{sha[:10]} retire {PORTE}, que le tronc de {distant} porte"
        return None
    if preuve(depot, sha):
        return None
    return f"{sha[:10]} n'a pas passé la porte ({PORTE})"


def passer(depot: Path) -> int:
    haut = racine(depot)
    sha = commit_de(haut, "HEAD")
    if not a_une_porte(haut, sha):
        print(f"pas de porte ici : {PORTE} n'est pas dans le commit {sha[:10]}")
        return 2
    if git(haut, "status", "--porcelain", "--untracked-files=no"):
        print("❌ l'arbre est modifié : la porte éprouverait autre chose que le commit. Commiter d'abord.")
        return 2
    neufs = git(haut, "ls-files", "--others", "--exclude-standard")
    if neufs:
        print(f"⚠️  {len(neufs.splitlines())} fichier(s) non suivi(s) présents pendant la porte : "
              f"{', '.join(neufs.splitlines()[:5])}")
    f = fichier_preuve(haut, sha)
    f.unlink(missing_ok=True)                 # rouge ou coupée : la preuve d'avant ne survit pas
    debut = time.monotonic()
    code = subprocess.run(["bash", PORTE], cwd=haut, env=environnement()).returncode
    duree = round(time.monotonic() - debut)
    if code != 0:
        print(f"❌ porte ROUGE sur {sha[:10]} (code {code}, {duree} s)")
        return 1
    if commit_de(haut, "HEAD") != sha or git(haut, "status", "--porcelain", "--untracked-files=no"):
        print("❌ le commit ou un fichier suivi a changé pendant la porte : aucune preuve écrite")
        return 1
    f.parent.mkdir(exist_ok=True)
    tmp = f.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"commit": sha, "porte": git(haut, "rev-parse", f"{sha}:{PORTE}"),
                               "machine": platform.node(), "duree_s": duree,
                               "le": datetime.now(timezone.utc).isoformat(timespec="seconds")}) + "\n",
                   encoding="utf-8")
    tmp.replace(f)
    print(f"✅ porte verte sur {sha[:10]} ({duree} s)")
    return 0


def verifier(depot: Path, ref: str) -> int:
    sha = commit_de(depot, ref)
    raison = refus(depot, sha)
    if raison:
        print(f"❌ {raison}")
        return 1
    p = preuve(depot, sha)
    print(f"✅ {sha[:10]} : " + (f"porte verte le {p.get('le')} sur {p.get('machine')}" if p else "pas de porte ici"))
    return 0


def pre_push(depot: Path, distant: str, entree: str) -> int:
    """Les lignes de git : `<ref locale> <sha local> <ref distante> <sha distant>`."""
    raisons = []
    for ligne in entree.splitlines():
        mots = ligne.split()
        if len(mots) != 4:
            if mots:
                raise Impossible(f"ligne de push illisible : {ligne!r}")
            continue
        _, sha, vers, _ = mots
        if not vers.startswith("refs/heads/") or set(sha) == {"0"}:
            continue
        if git(depot, "for-each-ref", "--count=1", f"--contains={sha}", f"refs/remotes/{distant}/"):
            continue                          # le distant l'a déjà : rien n'entre
        raison = refus(depot, sha, distant)
        if raison:
            raisons.append(f"{vers.removeprefix('refs/heads/')} : {raison}")
    if not raisons:
        return 0
    moi = shlex.quote(str(Path(__file__).resolve()))
    print("🛑 push refusé\n   " + "\n   ".join(raisons)
          + f"\n   Passer la porte sur ce commit, puis repousser : python3 {moi} passer", file=sys.stderr)
    return 1


def lanceur() -> str:
    moi = shlex.quote(str(Path(__file__).resolve()))
    return (f"#!/usr/bin/env bash\n# {MARQUE} — posé par porte.py ; ne pas éditer, relancer `brancher`.\n"
            f"if [ ! -f {moi} ]; then\n"
            f"  echo \"🛑 push refusé : l'outil de la porte est introuvable ({moi}) — relancer porte.py brancher\" >&2\n"
            f"  exit 1\nfi\nexec python3 {moi} pre-push \"$@\"\n")


def hook_de(depot: Path) -> Path:
    if git(depot, "config", "--get", "core.hooksPath", tolere=True):
        raise Impossible("`core.hooksPath` est réglé ici : y appeler `porte.py pre-push` à la main")
    return commun(depot) / "hooks" / "pre-push"


def brancher(depot: Path) -> int:
    h = hook_de(depot)
    if h.exists() and MARQUE not in h.read_text(encoding="utf-8", errors="replace"):
        raise Impossible(f"un autre hook est déjà là, laissé en place : {h}")
    h.parent.mkdir(parents=True, exist_ok=True)
    h.write_text(lanceur(), encoding="utf-8")
    h.chmod(0o755)
    print(f"✅ porte branchée — {h}")
    return 0


def etat(depot: Path) -> int:
    if not a_une_porte(depot, "HEAD"):
        print(f"· pas de porte ici ({PORTE})")
        return 0
    h = hook_de(depot)
    ok = h.is_file() and os.access(h, os.X_OK) and h.read_text(encoding="utf-8", errors="replace") == lanceur()
    print("✅ porte branchée" if ok else "❌ porte déclarée, hook absent ou périmé — porte.py brancher")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="porte.py", description="La porte d'un dépôt : les essais, par commit.")
    s = p.add_subparsers(dest="geste", required=True)
    for nom in ("passer", "verifier", "brancher", "etat", "pre-push"):
        g = s.add_parser(nom)
        g.add_argument("--depot", type=Path, default=Path("."))
        if nom == "verifier":
            g.add_argument("commit", nargs="?", default="HEAD")
        if nom == "pre-push":
            g.add_argument("distant", nargs="?", default="origin")
            g.add_argument("url", nargs="?")
    a = p.parse_args(argv)
    try:
        if a.geste == "passer":
            return passer(a.depot)
        if a.geste == "verifier":
            return verifier(a.depot, a.commit)
        if a.geste == "brancher":
            return brancher(a.depot)
        if a.geste == "etat":
            return etat(a.depot)
        return pre_push(a.depot, a.distant, sys.stdin.read())
    except Impossible as e:
        print(f"⛔ {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
