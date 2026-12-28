#!/usr/bin/env python3
# brain-distribuable: oui
"""Les satellites de CETTE machine sont-ils là, et à jour ? — `satellites.yml`.

    brain satellites               état de chaque dépôt (lecture seule)
    brain satellites --tirer       met à jour en avance rapide ce qui est derrière
    brain satellites --cloner      clone les satellites déclarés et absents
    brain satellites --taire       le .gitignore du dossier tait ses satellites (`vue.py --satellites`)
    brain satellites --discret     ne dire que ce qui ne va pas
    brain-satellites.py --check    l'état, pour le doctor : 0 à jour, 1 sinon

Le verbe `brain satellites` ; `--pull` et `--quiet`, les noms d'avant, restent
des alias hors de l'aide.

Ce qui pourrirait en silence sans lui : **une machine qui boote sur un état
révolu.** Le 27/09, le laptop avait `profil/` en retard de 30 commits — il
bootait sans les règles de travail du jour — et rien ne le disait : aucun
mécanisme ne mettait un satellite à jour hors de l'installation.

Le brain lui-même est compté avec ses satellites : il était en retard aussi.

── Ce qu'il mesure, par dépôt ──────────────────────────────────────────────

    à jour      la tête locale est celle de l'amont
    derrière    l'amont a des commits que la machine n'a pas     → --pull
    devant      des commits locaux jamais poussés — l'autre machine ne les
                verra pas
    divergé     les deux
    absent      déclaré pour cette machine, pas sur le disque (ou
                un dossier vide)                                  → --cloner
                (depuis son `url:`, sinon la forge du brain + `depot:`)
    pas un dépôt  un dossier AVEC du contenu à la place : jamais écrasé
    non déclaré un dépôt sous le brain que rien ne déclare : ni la liste, ni le
                `.gitignore` du dossier — compté à part     → le déclarer, ou le ranger
    sans amont  une branche qui ne suit rien (le dossier d'un brain servi par le
                paquet : son état voulu, ses données restent ici)

Un dépôt que le `.gitignore` du dossier tait est un satellite du dossier — la règle du
doctor (`niveaux.py`) : chez un brain servi par le paquet, les satellites standards sont
déclarés par le programme, et `satellites.yml` ne liste que les siens. Il est mesuré et
tiré comme les autres.

Un arbre modifié (« en cours ») est dit, jamais rougi : c'est du travail.

── Lecture seule, vraiment ─────────────────────────────────────────────────

L'état et `--check` interrogent l'amont par `git ls-remote` : ni `fetch`, ni
référence distante réécrite. Seul `--pull` récupère, et il n'avance qu'en
AVANCE RAPIDE (`merge --ff-only`) : jamais un dépôt devant ou divergé, et git
refuse de lui-même si un fichier modifié sur le disque serait écrasé.

Injoignable (réseau, forge) : le dépôt s'abstient. Si aucun ne répond, le
contrôle entier s'abstient — un vert qui n'a rien mesuré est pire qu'un rouge.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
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


BRAIN = _racine_des_donnees()   # la data
DELAI = 20  # secondes par appel réseau


# Au boot, personne ne répond à une question : un identifiant HTTPS manquant ou
# une clé d'hôte inconnue ferait ATTENDRE git jusqu'au délai. Il échoue à la
# place, et le dépôt est dit injoignable. Une commande ssh déjà réglée est gardée.
# Et git parle anglais : `motif_du_refus` lit ses messages, un git traduit
# le rendrait muet sans une erreur.
SANS_QUESTION = {"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "LANGUAGE": "",
                 "GIT_SSH_COMMAND": os.environ.get("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")}


def git(depot: Path, *args: str, delai: int = DELAI) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(depot), *args], capture_output=True,
                          text=True, timeout=delai, env={**os.environ, **SANS_QUESTION})


def lire_yaml(chemin: Path) -> dict:
    import yaml
    return yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}


def machine_courante(brain: Path) -> str | None:
    f = brain / "brain-compose.local.yml"
    return lire_yaml(f).get("machine") if f.is_file() else None


def base_de_la_forge(brain: Path, declaree: str | None = None) -> str | None:
    """L'URL du brain sans son nom : chaque machine garde son transport. Sans remote
    `origin` (un brain servi par le paquet : son dossier est un dépôt à lui, souvent sans
    amont), la forge déclarée en tête de `satellites.yml` (`forge:`)."""
    r = git(brain, "remote", "get-url", "origin")
    url = r.stdout.strip()
    if r.returncode == 0 and "/" in url:
        return url.rsplit("/", 1)[0]
    return str(declaree).rstrip("/") if declaree else None


def etat(depot: Path) -> tuple[str, str]:
    """(état, détail) d'un dépôt présent. Ne récupère rien."""
    r = git(depot, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if r.returncode != 0:
        return "sans amont", git(depot, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    distant, _, branche = r.stdout.strip().partition("/")
    tete = git(depot, "rev-parse", "HEAD").stdout.strip()
    try:
        r = git(depot, "ls-remote", distant, f"refs/heads/{branche}")
    except subprocess.TimeoutExpired:
        return "injoignable", f"{distant}/{branche} — délai dépassé"
    if r.returncode != 0 or not r.stdout.strip():
        return "injoignable", f"{distant}/{branche}"
    amont = r.stdout.split()[0]
    sale = bool(git(depot, "status", "--porcelain", "--untracked-files=no").stdout.strip())
    note = " · en cours" if sale else ""
    note += "" if branche == "main" else f" · branche {branche}"
    if amont == tete:
        return "à jour", note.lstrip(" ·")
    connu = git(depot, "cat-file", "-e", f"{amont}^{{commit}}").returncode == 0
    if not connu:
        return "derrière", f"l'amont a des commits non récupérés{note}"
    devant = int(git(depot, "rev-list", "--count", f"{amont}..HEAD").stdout or 0)
    derriere = int(git(depot, "rev-list", "--count", f"HEAD..{amont}").stdout or 0)
    if devant and derriere:
        return "divergé", f"{devant} devant, {derriere} derrière{note}"
    if devant:
        return "devant", f"{devant} commit(s) jamais poussé(s){note}"
    return "derrière", f"{derriere} commit(s){note}"


def mettre_a_jour(depot: Path) -> tuple[bool, str]:
    """Avance rapide seulement. Git refuse s'il écraserait un fichier modifié."""
    try:
        if git(depot, "fetch", "-q", delai=120).returncode != 0:
            return False, "fetch échoué"
    except subprocess.TimeoutExpired:
        return False, "fetch — délai dépassé"
    r = git(depot, "merge", "-q", "--ff-only", "@{u}", delai=120)
    if r.returncode != 0:
        return False, motif_du_refus(r.stderr)
    return True, "mis à jour"


def motif_du_refus(stderr: str) -> str:
    """Ce qui bloque, dit utilement. La dernière ligne de git est « Aborting » :
    elle ne dit ni quoi ni pourquoi. Les fichiers qu'il protège, si."""
    lignes = [l.strip() for l in stderr.splitlines() if l.strip()]
    fichiers = [l for l in lignes if not l.endswith((".", ":")) and not l.startswith(
        ("error", "fatal", "hint", "Please", "Aborting"))]
    if "overwritten" in stderr and fichiers:
        return f"modifié ici ET dans l'amont — à commiter d'abord : {', '.join(fichiers[:4])}" \
               + (f" (+{len(fichiers) - 4})" if len(fichiers) > 4 else "")
    return next((l for l in lignes if l.startswith(("error", "fatal"))), lignes[0] if lignes else "refusé")


def vide_ou_absent(dossier: Path) -> bool:
    """Absent, ou dossier vide — `git clone` accepte un dossier vide. Le laptop
    avait un `wiki/` vide depuis son installation : il le restait."""
    return not dossier.exists() or (dossier.is_dir() and not any(dossier.iterdir()))


def emplacement(brain: Path, cle: str, declaration: dict | None) -> Path:
    """Où vit le dépôt : sous le brain, à sa clé — ou ailleurs, à son `chemin:`.

    `chemin:` sert un dépôt dont le brain dépend sans le contenir : `myeline`,
    le CORE, vit hors du brain par décision (PATHS.md). Sans lui dans la liste,
    une machine pouvait tirer un brain qui attend un CORE plus récent que le sien
    — et son moteur ne démarrait plus (1/10). Absolu ou `~`, jamais relatif :
    relatif à quoi, sinon ?
    """
    chemin = (declaration or {}).get("chemin")
    if not chemin:
        return brain / cle
    lieu = Path(os.path.expanduser(str(chemin)))
    if not lieu.is_absolute():
        raise SystemExit(f"❌ satellites.yml : `{cle}` a un chemin relatif ({chemin}) — "
                         "absolu ou `~/…` seulement")
    return lieu


def depots_presents(brain: Path) -> set[str]:
    """Les dépôts git sous le brain (deux niveaux), hors le brain lui-même."""
    return {str(g.parent.relative_to(brain)) for motif in ("*/.git", "*/*/.git")
            for g in brain.glob(motif)}


def tu_par_le_dossier(brain: Path, chemin: str) -> bool:
    """Le `.gitignore` du brain tait ce dépôt : un satellite du dossier (la règle du doctor)."""
    return git(brain, "check-ignore", "-q", chemin).returncode == 0


def programme_a_part() -> bool:
    """Le programme est installé à part (la marque) : le dossier du brain n'a pas d'amont."""
    return (Path(__file__).resolve().parent.parent / ".cortex-programme").exists()


def main() -> int:
    p = argparse.ArgumentParser(prog="brain satellites", description="Les satellites de cette machine")
    p.add_argument("--brain", type=Path, default=BRAIN, help=argparse.SUPPRESS)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--tirer", dest="pull", action="store_true",
                      help="avancer ce qui est derrière (avance rapide seulement)")
    mode.add_argument("--cloner", action="store_true", help="cloner les satellites déclarés et absents")
    mode.add_argument("--taire", action="store_true",
                      help="le .gitignore du dossier tait ses satellites (programme installé à part)")
    # Hors de l'aide : le contrat du doctor, et les noms d'avant le verbe.
    mode.add_argument("--check", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--pull", dest="pull", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--discret", dest="quiet", action="store_true", help="ne dire que ce qui ne va pas")
    p.add_argument("--json", action="store_true",
                   help="l'état en JSON (une ligne par dépôt) — pour le moteur et l'interface")
    p.add_argument("--quiet", dest="quiet", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args()
    brain = a.brain.resolve()

    if a.taire:
        # Le geste vit dans `vue.py` : le verbe le délègue, et
        # `brain vue --satellites` en reste l'alias.
        return subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "vue.py"), "--satellites"],
                              env={**os.environ, "BRAIN_ROOT": str(brain)}).returncode

    liste = brain / "satellites.yml"
    if not liste.is_file():
        print(f"SKIP {liste.name} absent — aucune liste de satellites déclarée.")
        return 0
    ici = machine_courante(brain)
    if not ici:
        print("SKIP `machine:` absent de brain-compose.local.yml — impossible de "
              "savoir quels satellites concernent cette machine.")
        return 0
    registre = lire_yaml(liste)
    declares = registre.get("satellites") or {}
    miens = {c: d for c, d in declares.items() if ici in (d or {}).get("machines", [])}
    if not miens:
        # Presque toujours une faute de nom : une machine s'est déclarée sous un
        # autre nom que celui de la liste (`portable-perso` quand elle attendait `laptop`).
        connues = sorted({m for d in declares.values() for m in (d or {}).get("machines", [])})
        print(f"❌ aucun satellite déclaré pour `{ici}` — machines connues : "
              f"{', '.join(connues)}. Vérifier `machine:` dans brain-compose.local.yml.")
        return 1

    if a.cloner:
        # Les manquants d'abord : l'URL ne sert qu'à cloner. Elle était exigée avant,
        # et un brain sans remote `origin` dont chaque satellite est là lisait « l'URL du
        # brain est illisible » puis « satellites incomplets » (laptop, 8/10).
        manquants = [c for c in miens if vide_ou_absent(emplacement(brain, c, miens[c]))]
        if not manquants:
            # Rien à cloner : succès sans un mot. Un dossier rempli sans dépôt git n'est
            # jamais écrasé — il se dit, c'est à l'humain.
            sans_depot = [c for c in miens if not (emplacement(brain, c, miens[c]) / ".git").exists()]
            for c in sans_depot:
                print(f"  ❌ {c:<16} un dossier avec du contenu, sans dépôt git — ni cloné ni écrasé")
            return 1 if sans_depot else 0
        # L'adresse d'un satellite : son `url:` s'il en déclare une — un brain sur une forge,
        # ses satellites sur une autre (issue #24) —, sinon la forge du brain et son `depot:`.
        # La forge n'est exigée que pour les manquants sans `url:`.
        sans_url = [c for c in manquants if not (miens[c] or {}).get("url")]
        base = base_de_la_forge(brain, registre.get("forge")) if sans_url else None
        if sans_url and not base:
            print(f"❌ {len(sans_url)} satellite(s) à cloner — {', '.join(sans_url)} — "
                  "et aucune forge d'où les cloner : le brain n'a pas de remote `origin`, et "
                  "`satellites.yml` ne déclare pas `forge:`.")
            print("   → git remote add origin <URL du brain>   (les satellites sont ses voisins sur la forge)")
            print("   → ou, en tête de satellites.yml : forge: <URL de la forge sans le nom du dépôt>")
            print("   → ou, pour un satellite ailleurs : url: <URL complète de son dépôt>")
            return 1
        for c in manquants:
            url = miens[c].get("url") or f"{base}/{miens[c]['depot']}.git"
            r = subprocess.run(["git", "clone", "-q", url, str(emplacement(brain, c, miens[c]))],
                               capture_output=True, text=True, timeout=600,
                               env={**os.environ, **SANS_QUESTION})
            print(f"  {'✅' if r.returncode == 0 else '❌'} {c:<16} {url}"
                  + ("" if r.returncode == 0 else f" — {r.stderr.strip()[-120:]}"))
        return 0 if all((emplacement(brain, c, miens[c]) / ".git").exists() for c in miens) else 1

    lignes: list[tuple[str, str, str]] = []
    hors_liste = sorted(depots_presents(brain) - set(declares))
    du_dossier = [c for c in hors_liste if tu_par_le_dossier(brain, c)]
    inconnus = [c for c in hors_liste if c not in du_dossier]
    for chemin in [".", *miens, *du_dossier]:
        if chemin == ".":
            depot = brain
        elif chemin in du_dossier:
            depot = brain / chemin
        else:
            depot = emplacement(brain, chemin, miens[chemin])
        if vide_ou_absent(depot):
            lignes.append((chemin, "absent", "→ brain satellites --cloner"))
            continue
        if not (depot / ".git").exists():
            # Un dossier qui a du contenu n'est jamais écrasé : c'est à l'humain.
            lignes.append((chemin, "pas un dépôt", "le dossier a du contenu — à voir à la main"))
            continue
        e, d = etat(depot)
        if chemin == "." and e == "sans amont" and programme_a_part():
            e, d = "local", "servi par le paquet : le dossier n'a pas d'amont, ses données restent ici"
        elif chemin in du_dossier:
            d = f"{d}  (tu par le .gitignore du dossier)".strip()
        if a.pull and e == "derrière":
            ok, d = mettre_a_jour(depot)
            e = "à jour" if ok else "bloqué"
        lignes.append((chemin, e, d))
    for chemin in inconnus:
        lignes.append((chemin, "non déclaré", "ni dans satellites.yml, ni tu par le .gitignore"))

    if a.json:
        print(json.dumps([{"nom": c, "etat": e, "detail": d} for c, e, d in lignes], ensure_ascii=False))
        return 0
    signes = {"à jour": "✅", "local": "✅", "injoignable": "⏭️"}
    injoignables = sum(e == "injoignable" for _, e, _ in lignes)
    interroges = [l for l in lignes if l[1] not in ("absent", "non déclaré")]
    # Les dérives se comptent parmi les dépôts attendus ; un dépôt que rien ne déclare
    # se dit à part — « 12 dépôt(s) sur 4 » mêlait les deux (le laptop, 15/10).
    derives = [l for l in lignes if l[1] not in ("à jour", "local", "injoignable", "non déclaré")]
    if interroges and injoignables == len(interroges):
        print(f"SKIP forge injoignable — {injoignables} dépôt(s) sans réponse, rien mesuré.")
        return 0

    for chemin, e, d in lignes:
        if a.quiet and e in ("à jour", "local", "injoignable"):
            continue
        nom = "brain" if chemin == "." else chemin
        print(f"  {signes.get(e, '❌')} {nom:<16} {e:<12} {d}")
    total = len(miens) + len(du_dossier) + 1
    if derives:
        print(f"❌ {len(derives)} dépôt(s) sur {total} ne sont pas à jour sur `{ici}`"
              + (f" ({injoignables} injoignable(s))" if injoignables else ""))
        if not a.pull:
            print("   → brain satellites --tirer   (et --cloner pour un absent)")
    elif not a.quiet or injoignables:
        print(f"✅ les {total} dépôts de `{ici}` sont à jour"
              + (f" — {injoignables} injoignable(s), non mesuré(s)" if injoignables else ""))
    if inconnus:
        print(f"❌ et {len(inconnus)} dépôt(s) que rien ne déclare : {', '.join(inconnus)}")
        print("   → le déclarer dans satellites.yml (ou le taire : brain satellites --taire), ou le ranger")
    return 1 if derives or inconnus else 0


if __name__ == "__main__":
    sys.exit(main())
