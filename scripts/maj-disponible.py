#!/usr/bin/env python3
# brain-distribuable: oui
"""maj-disponible.py — une version plus récente existe-t-elle chez l'amont ?

Usage :
    maj-disponible.py            lit les tags de l'amont, écrit l'état (le timer)
    maj-disponible.py --lire     ce que le briefing affiche — sans réseau

Sortie de `--lire` : 0 = rien à dire (à jour, ou pas d'amont) ; 1 = une ligne à
afficher (une version plus récente, ou une vérification impossible depuis
longtemps).

── Une information, pas une injonction ────────────────────────────────────

Le fork va lire les tags de son amont, à son rythme ; la forge ne pousse rien.
Quand une version plus récente existe, le briefing le dit en UNE ligne : la
version disponible, la sienne, la page à lire. Pas de rouge, pas d'insistance :
chacun reste libre de mettre à jour, ou non (l'owner, 30/09).

L'amont est le remote que la page « Se mettre à jour » fait déclarer :

    git remote add upstream <URL_DU_GABARIT>
    git remote set-url --push upstream DISABLED

Sans lui — le brain source, ou un fork qui ne suit pas l'amont — rien ne
s'affiche. La vérification le dit dans son journal, le briefing se tait.

Un brain servi par le paquet n'a pas cet amont, par construction : sa source
est l'index que pipx a gardé de l'installation, et la ligne du briefing nomme
`pipx upgrade brain-cortex`, puis `brain init`.

── Jamais sur le chemin du boot ───────────────────────────────────────────

`--lire` n'appelle jamais git ni le réseau : il lit l'état qu'un passage
quotidien (brain-maj.timer) a écrit. Une forge injoignable ne se lit pas comme
« à jour » : l'état garde la date du dernier succès, et le briefing le dit au
bout de sept jours sans vérification réussie.

`git ls-remote --tags` ne demande aucun jeton pour un dépôt public et n'écrit
rien dans le dépôt : on lit les tags, on ne les rapatrie pas.

Variables : BRAIN_ROOT (défaut : le brain de ce script),
            BRAIN_MAJ_REMOTE (défaut `upstream`),
            BRAIN_MAJ_ETAT (défaut $XDG_STATE_HOME/brain/maj-disponible.json).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _racine_des_donnees(env_d_abord: bool = False) -> Path:
    """La data de ce script, par `brain-engine/donnees.py` du programme : sans la
    marque d'un programme installé à part, la position (et `BRAIN_ROOT` si `env_d_abord`),
    comme avant. Un banc qui ne copie que ce script n'a pas `donnees.py` : la position."""
    import os as _os
    ici = Path(__file__).resolve().parent.parent
    src = ici / "brain-engine" / "donnees.py"
    if not src.is_file():
        return Path(_os.environ.get("BRAIN_ROOT") or ici) if env_d_abord else ici
    import importlib.util
    spec = importlib.util.spec_from_file_location("_brain_donnees", src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    try:
        return mod.trouver_donnees(ici, env_d_abord=env_d_abord)[0]
    except RuntimeError as exc:
        raise SystemExit(f"❌ {exc}")


TAG = re.compile(r"refs/tags/v(\d+)\.(\d+)\.(\d+)$")
VERSION = re.compile(r'^version:\s*"?(\d+)\.(\d+)\.(\d+)"?\s*$', re.M)
DELAI = 30                         # secondes pour joindre l'amont
SANS_NOUVELLES = timedelta(days=7)
PAGE = "docs/mettre-a-jour.md"


def racines() -> tuple[Path, str, Path]:
    brain = _racine_des_donnees(env_d_abord=True)
    remote = os.environ.get("BRAIN_MAJ_REMOTE") or "upstream"
    etat = os.environ.get("BRAIN_MAJ_ETAT")
    if not etat:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        etat = base / "brain" / "maj-disponible.json"
    return brain, remote, Path(etat)


def version_locale(brain: Path) -> tuple[int, int, int] | None:
    try:
        m = VERSION.search((brain / "brain-compose.yml").read_text(encoding="utf-8"))
    except OSError:
        return None
    return tuple(int(x) for x in m.groups()) if m else None


# ── Le brain servi par le paquet : l'index de pipx, pas un remote git ──────
#
# Installé par pipx, le programme vit à part (la marque `.cortex-programme`) et le dossier
# du brain n'a pas d'amont git, par construction : le passage notait « sans amont », et le
# briefing se taisait à jamais. La source des versions est alors l'index que pipx a gardé
# de l'installation (`pipx_metadata.json` du venv, son `--index-url`) — le registre, lu
# sans jeton — et la version installée, celle que la roue déclare (`provenance.json`).

PAQUET = re.compile(r"brain[_-]cortex-(\d+)\.(\d+)\.(\d+)[-.]")


def programme_a_part() -> Path | None:
    ici = Path(__file__).resolve().parent.parent
    return ici if (ici / ".cortex-programme").exists() else None


def venv_de(programme: Path) -> Path | None:
    for d in programme.parents:
        if (d / "pyvenv.cfg").is_file():
            return d
    return None


def index_du_paquet(programme: Path) -> str | None:
    venv = venv_de(programme)
    try:
        meta = json.loads((venv / "pipx_metadata.json").read_text(encoding="utf-8")) if venv else {}
    except (OSError, ValueError):
        return None
    args = list((meta.get("main_package") or {}).get("pip_args") or [])
    for i, a in enumerate(args):
        if a == "--index-url" and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--index-url="):
            return a.split("=", 1)[1]
    return None


def version_du_paquet(programme: Path, brain: Path):
    try:
        v = json.loads((programme.parent / "provenance.json").read_text(encoding="utf-8")).get("version", "")
        return tuple(int(x) for x in v.split("."))
    except (OSError, ValueError, AttributeError):
        return version_locale(brain)


def verifier_paquet(programme: Path, brain: Path, maintenant: datetime) -> dict:
    """Le passage du timer chez le paquet : lit la page du projet sur l'index, rien d'autre."""
    import urllib.request
    locale = version_du_paquet(programme, brain)
    etat = {"date": maintenant.strftime("%Y-%m-%dT%H:%M:%SZ"), "locale": texte(locale), "source": "paquet"}
    index = index_du_paquet(programme)
    if not index:
        return {**etat, "resultat": "sans index"}
    url = index.rstrip("/") + "/brain-cortex/"
    try:
        with urllib.request.urlopen(url, timeout=DELAI) as r:
            page = r.read().decode("utf-8", "replace")
    except Exception as e:                                  # noqa: BLE001 — tout échec est « injoignable »
        return {**etat, "resultat": "injoignable", "detail": f"{url} : {e}"[:200]}
    versions = [tuple(int(x) for x in m.groups()) for m in PAQUET.finditer(page)]
    if not versions:
        return {**etat, "resultat": "sans version", "succes": etat["date"]}
    derniere = max(versions)
    return {**etat, "succes": etat["date"], "amont": texte(derniere),
            "resultat": "plus récente" if locale and derniere > locale else "à jour"}


def texte(v) -> str:
    return ".".join(str(x) for x in v) if v else "?"


def verifier(brain: Path, remote: str, maintenant: datetime) -> dict:
    """Le passage du timer : lit les tags, ne touche pas au dépôt."""
    locale = version_locale(brain)
    etat = {"date": maintenant.strftime("%Y-%m-%dT%H:%M:%SZ"), "locale": texte(locale)}
    connu = subprocess.run(["git", "-C", str(brain), "remote", "get-url", remote],
                           capture_output=True, text=True)
    if connu.returncode != 0:
        return {**etat, "resultat": "sans amont"}
    try:
        r = subprocess.run(["git", "-C", str(brain), "ls-remote", "--tags", remote],
                           capture_output=True, text=True, timeout=DELAI,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0",
                                # jamais de question interactive : un timer n'a
                                # personne pour répondre
                                "GIT_SSH_COMMAND": os.environ.get("GIT_SSH_COMMAND")
                                or "ssh -o BatchMode=yes -o ConnectTimeout=10"})
    except subprocess.TimeoutExpired:
        return {**etat, "resultat": "injoignable", "detail": f"délai dépassé ({DELAI} s)"}
    if r.returncode != 0:
        return {**etat, "resultat": "injoignable", "detail": (r.stderr or "").strip()[:200]}
    versions = [tuple(int(x) for x in m.groups())
                for m in (TAG.search(l) for l in r.stdout.splitlines()) if m]
    if not versions:
        return {**etat, "resultat": "sans version", "succes": etat["date"]}
    derniere = max(versions)
    return {**etat, "succes": etat["date"], "amont": texte(derniere),
            "resultat": "plus récente" if locale and derniere > locale else "à jour"}


def ecrire(chemin: Path, etat: dict, precedent: dict | None) -> None:
    # Un échec garde la date du DERNIER succès : c'est elle qui dit depuis
    # quand on ne sait plus.
    if "succes" not in etat and precedent and precedent.get("succes"):
        etat["succes"] = precedent["succes"]
        if precedent.get("amont"):
            etat["amont_connu"] = precedent["amont"]
    chemin.parent.mkdir(parents=True, exist_ok=True)
    provisoire = chemin.with_suffix(".json.part")
    provisoire.write_text(json.dumps(etat, ensure_ascii=False, indent=2), encoding="utf-8")
    provisoire.replace(chemin)


def lire_etat(chemin: Path) -> dict | None:
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def lire(chemin: Path, maintenant: datetime) -> tuple[int, str]:
    """Le briefing : aucun appel à git, aucun réseau."""
    etat = lire_etat(chemin)
    if not etat or etat.get("resultat") in (None, "sans amont", "sans index"):
        return 0, ""
    if etat["resultat"] == "plus récente":
        if etat.get("source") == "paquet":
            return 1, (f"🆕 v{etat['amont']} est disponible (tu es en {etat['locale']}) — "
                       "quand tu veux : pipx upgrade brain-cortex, puis brain init <nom> <dossier> "
                       "(les gestes autour : docs/mettre-a-jour.md)")
        return 1, (f"🆕 v{etat['amont']} est disponible (tu es en {etat['locale']}) — "
                   f"quand tu veux : {PAGE}")
    succes = etat.get("succes")
    if succes:
        vu = datetime.strptime(succes, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if maintenant - vu <= SANS_NOUVELLES:
            return 0, ""
        return 1, (f"🆕 mises à jour : pas de vérification réussie depuis le "
                   f"{vu.strftime('%d/%m')} ({etat['resultat']})")
    return 1, f"🆕 mises à jour : l'amont n'a jamais répondu ({etat['resultat']})"


def main() -> int:
    brain, remote, chemin = racines()
    maintenant = datetime.now(timezone.utc)
    if "--lire" in sys.argv[1:]:
        code, ligne = lire(chemin, maintenant)
        if ligne:
            print(ligne)
        return code
    programme = programme_a_part()
    etat = verifier_paquet(programme, brain, maintenant) if programme else verifier(brain, remote, maintenant)
    ecrire(chemin, etat, lire_etat(chemin))
    dit = {
        "sans amont": f"pas de remote `{remote}` — rien à comparer (le brain source, ou un fork qui ne suit pas l'amont)",
        "sans index": "servi par le paquet, sans index gardé par pipx (installé depuis un fichier ?) — rien à comparer",
        "injoignable": f"amont injoignable : {etat.get('detail', '')}",
        "sans version": "l'amont ne porte aucune version vX.Y.Z",
        "à jour": f"à jour : {etat['locale']} (amont {etat.get('amont')})",
        "plus récente": f"v{etat.get('amont')} disponible — tu es en {etat['locale']}",
    }[etat["resultat"]]
    print(dit)
    # Le timer ne rougit que s'il n'a pas pu lire l'amont.
    return 1 if etat["resultat"] == "injoignable" else 0


if __name__ == "__main__":
    sys.exit(main())
