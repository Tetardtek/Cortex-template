"""La place sur le disque, par projet : ses dépôts, ses worktrees, ses compilations.

Un disque plein fait tomber une compilation (« No space left on device »), et les
autres sessions avec elle. Rien ne l'annonce, et personne ne sait quels worktrees
vivent encore.

── Deux mesures, deux coûts ────────────────────────────────────────────────

- **La place libre** (`statvfs`) : instantanée, lue à chaque appel.
- **L'inventaire** (`du` sur des centaines de Go) : mesuré en tâche de fond, sous
  `nice` et `ionice`, au plus une fois par `PERIODE` ; on rend la dernière mesure,
  datée, et si une mesure tourne.

Un dépôt est un dossier qui porte un `.git` (dossier) à la racine ou dans un
groupe (`<racine>/<groupe>/<dépôt>`). Ses worktrees viennent de
`git worktree list`, où qu'ils soient. Pour chacun : sa branche, si elle est
déjà dans la branche par défaut du dépôt (`fusionnee`), les sessions qui y
travaillent (un processus dont le dossier courant est dedans, rattaché à sa
session par `charge._session_du_processus` — rien d'autre de l'environnement),
et ses dossiers de compilation (`target`, `cible*`, `node_modules`).

Les dossiers de compilation d'une session vivent sous
`<racine>/compilations/<sess_id>/` : un par claim, nommé d'après lui
(`brain cible`). L'inventaire les mesure à part, chacun avec son claim ; le moteur
dit lequel n'a plus de session vivante.

**Ce module ne supprime rien.** Il dit ce qui *pourrait* partir — un worktree
fusionné qu'aucune session ne tient, une compilation — et l'owner décide.

── Lire sans rien créer ────────────────────────────────────────────────────

Tout se lit sous `racine` et dans `proc` (des dossiers factices pour les tests) ;
les commandes git sont en lecture seule (`worktree list`, `rev-parse`,
`merge-base`), sans `fetch`.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import charge

# Une mesure de l'inventaire, au plus : du sur des centaines de Go coûte.
PERIODE = 30 * 60
# Au-delà, la place libre est une alerte (« En ce moment »). Proposé à 90 %.
SEUIL_ALERTE_PCT = 90
COMPILATIONS = ("target", "node_modules")
PREFIXES_COMPILATION = ("cible",)
DU_DELAI = 900
# Les dossiers de compilation des sessions, un par claim, sous la racine.
COMPILATIONS_DE_SESSION = 'compilations'
FORME_CLAIM = re.compile(r'^sess-[0-9A-Za-z][0-9A-Za-z._-]{0,120}$')

_ETAT: dict = {'mesure': None, 'en_cours': False, 'erreur': None}
_VERROU = threading.Lock()


def _go(octets: int | None) -> float | None:
    return None if octets is None else round(octets / 1e9, 1)


def place(racine: Path) -> dict:
    """La place du disque qui porte `racine` — le chemin réel, jamais `~`."""
    st = os.statvfs(racine)
    # Comme `df` : l'occupé, ce qui est libre POUR NOUS (sans la réserve de root), et le pourcentage
    # occupé / (occupé + disponible).
    total = st.f_blocks * st.f_frsize
    utilise = (st.f_blocks - st.f_bfree) * st.f_frsize
    libre = st.f_bavail * st.f_frsize
    utilise_pct = round(100 * utilise / (utilise + libre), 1) if utilise + libre else None
    return {'chemin': str(racine), 'total_go': _go(total), 'utilise_go': _go(utilise), 'libre_go': _go(libre),
            'utilise_pct': utilise_pct,
            'seuil_pct': SEUIL_ALERTE_PCT, 'alerte': utilise_pct is not None and utilise_pct >= SEUIL_ALERTE_PCT}


def memes_partitions(racine: Path, mountinfo: Path = Path('/proc/self/mountinfo')) -> list[str]:
    """Les autres points de montage de la partition qui porte `racine` : ce qui l'occupe aussi,
    hors de la racine. `~/Dev` peut n'être qu'un sous-dossier d'une partition montée entière
    ailleurs : ce qui y vit resterait invisible à l'inventaire."""
    try:
        dev = os.stat(racine).st_dev
        majeur_mineur = f"{os.major(dev)}:{os.minor(dev)}"
        cibles = []
        for ligne in mountinfo.read_text().splitlines():
            champs = ligne.split()
            if len(champs) > 4 and champs[2] == majeur_mineur and champs[4] != str(racine):
                cibles.append(champs[4].replace('\\040', ' '))
        return sorted(set(cibles))
    except OSError:
        return []


def taille(chemin: Path, *, du=None) -> int | None:
    """Les octets sous `chemin`, sur ce seul système de fichiers ; `None` si la mesure échoue."""
    if du is not None:
        return du(chemin)
    try:
        r = subprocess.run(['nice', '-n', '19', 'ionice', '-c3', 'du', '-sbx', str(chemin)],
                           capture_output=True, text=True, timeout=DU_DELAI)
        return int(r.stdout.split()[0]) if r.stdout.strip() else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _git(depot: Path, *args) -> subprocess.CompletedProcess:
    return subprocess.run(['git', '-C', str(depot), *args], capture_output=True, text=True, timeout=30)


def _est_depot(d: Path) -> bool:
    return d.is_dir() and not d.is_symlink() and (d / '.git').is_dir()


def depots(racine: Path) -> list[Path]:
    """Les dépôts principaux (un `.git` dossier) : à la racine, dans un groupe
    (`<racine>/<groupe>/<dépôt>`), et rangés dans un dépôt (les satellites du brain)."""
    trouves = []
    for d in sorted(racine.iterdir()):
        if not d.is_dir() or d.is_symlink() or not os.access(d, os.R_OK):
            continue
        if _est_depot(d):
            trouves.append(d)
        for s in sorted(d.iterdir()):
            if _est_depot(s):
                trouves.append(s)
    return trouves


def worktrees(depot: Path) -> list[dict]:
    """`git worktree list --porcelain` : le principal d'abord, puis les autres."""
    r = _git(depot, 'worktree', 'list', '--porcelain')
    if r.returncode != 0:
        return [{'chemin': depot, 'branche': None, 'principal': True}]
    sortie, courant = [], None
    for ligne in r.stdout.splitlines():
        if ligne.startswith('worktree '):
            courant = {'chemin': Path(ligne[9:]), 'branche': None, 'principal': not sortie}
            sortie.append(courant)
        elif ligne.startswith('branch ') and courant is not None:
            courant['branche'] = ligne[7:].removeprefix('refs/heads/')
    return sortie


def _defaut(depot: Path) -> str | None:
    """La branche par défaut du dépôt : `origin/HEAD`, sinon `main`, `master`."""
    r = _git(depot, 'rev-parse', '--abbrev-ref', 'origin/HEAD')
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    for nom in ('origin/main', 'origin/master', 'main', 'master'):
        if _git(depot, 'rev-parse', '--verify', '--quiet', nom).returncode == 0:
            return nom
    return None


def fusionnee(depot: Path, chemin: Path, defaut: str | None) -> bool | None:
    """Le HEAD du worktree est-il déjà dans la branche par défaut ? `None` : on ne sait pas."""
    if defaut is None or not chemin.exists():
        return None
    r = subprocess.run(['git', '-C', str(chemin), 'merge-base', '--is-ancestor', 'HEAD', defaut],
                       capture_output=True, timeout=30)
    return {0: True, 1: False}.get(r.returncode)


def propre(chemin: Path) -> bool | None:
    """Aucune modification en cours (ni suivie, ni nouvelle) ? `None` : on ne sait pas."""
    if not chemin.exists():
        return None
    r = subprocess.run(['git', '-C', str(chemin), 'status', '--porcelain', '--untracked-files=normal'],
                       capture_output=True, text=True, timeout=60)
    return None if r.returncode != 0 else not r.stdout.strip()


def sessions_par_dossier(proc: Path) -> dict[str, set[str]]:
    """Pour chaque dossier courant d'un processus de session : les sessions qui y sont."""
    vus: dict[str, set[str]] = {}
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            cwd = os.readlink(d / 'cwd')
        except OSError:
            continue
        sid = charge._session_du_processus(d)
        if sid:
            vus.setdefault(cwd, set()).add(sid)
    return vus


def _tenue_par(chemin: Path, vus: dict[str, set[str]]) -> list[str]:
    c = str(chemin)
    return sorted({s for d, ss in vus.items() if d == c or d.startswith(c + '/') for s in ss})


def _compilations(chemin: Path, du) -> list[dict]:
    """Les dossiers de compilation d'un arbre, à sa racine et un niveau plus bas."""
    if not chemin.is_dir():
        return []
    niveaux = [chemin] + [x for x in chemin.iterdir()
                          if x.is_dir() and not x.is_symlink() and not x.name.startswith('.')]
    trouves = []
    for niveau in niveaux:
        try:
            enfants = list(niveau.iterdir())
        except OSError:
            continue
        for x in enfants:
            if x.is_dir() and not x.is_symlink() and (x.name in COMPILATIONS
                                                      or x.name.startswith(PREFIXES_COMPILATION)):
                trouves.append({'chemin': str(x), 'taille_go': _go(taille(x, du=du))})
    return trouves


def inventaire(racine: Path, *, proc: Path = Path('/proc'), du=None) -> dict:
    """La mesure complète — lente : à lancer en tâche de fond (`etat`)."""
    debut = time.monotonic()
    vus = sessions_par_dossier(proc)
    projets, couverts = [], set()
    for depot in depots(racine):
        defaut = _defaut(depot)
        arbres = []
        for w in worktrees(depot):
            chemin = Path(w['chemin'])
            couverts.add(str(chemin))
            arbres.append({'chemin': str(chemin), 'branche': w['branche'], 'principal': w['principal'],
                           'existe': chemin.exists(),
                           'taille_go': _go(taille(chemin, du=du)) if chemin.exists() else None,
                           'fusionnee': None if w['principal'] else fusionnee(depot, chemin, defaut),
                           'propre': None if w['principal'] else propre(chemin),
                           'tenue_par': _tenue_par(chemin, vus),
                           'compilations': _compilations(chemin, du) if chemin.exists() else []})
        autres = arbres[1:]
        projets.append({'nom': depot.name, 'chemin': str(depot), 'defaut': defaut, 'worktrees': arbres,
                        # Pourrait partir : fusionné, propre, et aucune session n'y travaille. Un
                        # worktree neuf (sans commit) est « fusionné » : propre et tenu le protègent.
                        'pourrait_partir': [a['chemin'] for a in autres
                                            if a['fusionnee'] and a['propre'] and not a['tenue_par']]})
    # Un arbre rangé DANS un autre (un worktree dans son dépôt, un satellite dans le brain) est
    # compté dans la taille du contenant : on l'en retire, pour ne rien compter deux fois.
    tous = [a for p in projets for a in p['worktrees'] if a['taille_go'] is not None]
    for a in tous:
        dedans = sum(b['taille_go'] for b in tous if b is not a and b['chemin'].startswith(a['chemin'] + '/')
                     and not any(c is not a and c is not b and b['chemin'].startswith(c['chemin'] + '/')
                                 and c['chemin'].startswith(a['chemin'] + '/') for c in tous))
        a['taille_go'] = round(a['taille_go'] - dedans, 1)
    for p in projets:
        p['taille_go'] = round(sum(a['taille_go'] or 0 for a in p['worktrees']), 1)
    # Le reste : tout dossier qui n'est ni un dépôt ni un worktree — un dossier de compilation
    # partagé, un worktree que git ne connaît plus, des archives. On descend dans un dossier qui
    # CONTIENT des arbres connus (un groupe, `…-worktrees/`) ; un dossier qui n'en contient aucun
    # se mesure en entier. Sans cette descente, une grande part du disque n'est comptée nulle part.
    autres = []

    def reste(d: Path, profondeur: int) -> None:
        for x in sorted(d.iterdir()) if os.access(d, os.R_OK) else []:
            if not x.is_dir() or x.is_symlink() or str(x) in couverts:
                continue
            contient = any(c.startswith(str(x) + '/') for c in couverts)
            if contient and profondeur < 4:
                reste(x, profondeur + 1)
            elif not contient:
                autres.append({'chemin': str(x), 'taille_go': _go(taille(x, du=du)),
                               'tenue_par': _tenue_par(x, vus), 'depot_git': (x / '.git').exists()})
    # Les dossiers de compilation des sessions : à part, chacun avec son claim.
    de_session = []
    dossier = racine / COMPILATIONS_DE_SESSION
    if dossier.is_dir() and not dossier.is_symlink():
        couverts.add(str(dossier))
        for x in sorted(dossier.iterdir()):
            if x.is_dir() and not x.is_symlink():
                de_session.append({'chemin': str(x), 'claim': x.name if FORME_CLAIM.match(x.name) else None,
                                   'taille_go': _go(taille(x, du=du)), 'tenue_par': _tenue_par(x, vus)})
    reste(racine, 0)
    projets.sort(key=lambda p: -(p['taille_go'] or 0))
    autres.sort(key=lambda a: -(a['taille_go'] or 0))
    de_session.sort(key=lambda a: -(a['taille_go'] or 0))
    total = round(sum(p['taille_go'] for p in projets) + sum(a['taille_go'] or 0 for a in autres)
                  + sum(a['taille_go'] or 0 for a in de_session), 1)
    return {'quand': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'),
            'duree_s': round(time.monotonic() - debut, 1), 'total_go': total, 'projets': projets, 'autres': autres,
            'compilations_de_session': de_session}


def dossier_de_compilation(racine: Path, claim: str) -> Path:
    """Le dossier de compilation d'un claim : `<racine>/compilations/<claim>`. Refuse un nom qui
    n'a pas la forme d'un claim (rien ne sort de `compilations/`)."""
    if not FORME_CLAIM.match(claim or '') or '..' in claim:
        raise ValueError(f"claim illisible : {claim!r}")
    return racine / COMPILATIONS_DE_SESSION / claim


def etat(racine: Path, *, periode: int = PERIODE, mesurer=inventaire) -> dict:
    """La place (maintenant) et le dernier inventaire ; relance une mesure en tâche de fond si la
    dernière a plus de `periode` secondes et qu'aucune ne tourne."""
    with _VERROU:
        derniere = _ETAT['mesure']
        vieille = derniere is None or time.monotonic() - _ETAT.get('t', 0) > periode
        if vieille and not _ETAT['en_cours']:
            _ETAT['en_cours'] = True

            def tourner():
                try:
                    m, err = mesurer(racine), None
                except Exception as exc:                    # noqa: BLE001 — dit, jamais avalé
                    m, err = None, f"{type(exc).__name__}: {exc}"
                with _VERROU:
                    if m is not None:
                        _ETAT.update(mesure=m, t=time.monotonic())
                    _ETAT.update(en_cours=False, erreur=err)
            threading.Thread(target=tourner, name='disque-inventaire', daemon=True).start()
        lieu = place(racine)
        inv = _ETAT['mesure']
        # Ce que la partition porte hors de la racine : occupé − inventorié.
        if inv is not None and lieu['utilise_go'] is not None:
            lieu['hors_racine_go'] = round(max(0.0, lieu['utilise_go'] - inv['total_go']), 1)
        lieu['autres_montages'] = memes_partitions(racine)
        return {'place': lieu, 'inventaire': inv, 'mesure_en_cours': _ETAT['en_cours'], 'erreur': _ETAT['erreur']}
