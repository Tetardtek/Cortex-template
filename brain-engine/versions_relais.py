"""Les versions par le moteur : ce qui est publié, ce qui partirait, où en est chaque machine.

L'interface (R4, la vue « Version ») aide l'owner à décider de publier. Ce qu'il faut savoir
était éparpillé : le dernier tag du gabarit (le clone `brain-template/`), le registre des
paquets, les commits du tronc depuis `programme/vX.Y.Z`, les notes du CHANGELOG, la version
de chaque machine. Ce module les lit ; il ne publie rien, ne pousse rien, ne tague rien —
ces gestes restent ceux de l'owner (runbooks/publier-le-gabarit.md).

Lecture seule. Le seul accès réseau est le registre (lu sans jeton), gardé 5 minutes et
relevé en tâche de fond : la réponse n'attend jamais la forge. Chaque partie illisible se
dit (`null` et une raison), jamais « à jour » par défaut.
"""
from __future__ import annotations

import os
import re
import subprocess
import urllib.request
from pathlib import Path

from programme_relais import _garde

PAQUET = 'brain-cortex'
TAG = re.compile(r'^v(\d+)\.(\d+)\.(\d+)$')


def _git(depot: Path, *args: str, timeout: float = 5) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(['git', *args], capture_output=True, text=True, timeout=timeout,
                              cwd=str(depot))
    except (OSError, subprocess.TimeoutExpired):
        return None


def _cle(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split('.'))


def publiee(gabarit: Path) -> tuple[dict | None, str | None]:
    """Le dernier tag `vX.Y.Z` du clone du gabarit : sa date, son commit, signé ou non."""
    if not (gabarit / '.git').exists():
        return None, f"pas de clone du gabarit ici ({gabarit.name}/ absent)"
    r = _git(gabarit, 'tag', '--list', 'v*')
    if r is None or r.returncode != 0:
        return None, "les tags du gabarit ne se lisent pas"
    tags = sorted((t for t in r.stdout.split() if TAG.match(t)), key=lambda t: _cle(t[1:]))
    if not tags:
        return None, "aucun tag vX.Y.Z dans le clone du gabarit"
    tag = tags[-1]
    d = _git(gabarit, 'log', '-1', '--format=%h%x1f%cI', tag)
    commit, date = (d.stdout.strip().split('\x1f') + [None, None])[:2] if d and d.returncode == 0 else (None, None)
    # `git tag -v` : 0 = signature bonne. Sans la configuration des signataires (un bac à
    # sable, une autre machine), la vérification ne se fait pas : ce n'est pas « non signé ».
    v = _git(gabarit, 'tag', '-v', tag)
    if v is None:
        signe, signe_raison = None, "vérification impossible"
    elif v.returncode == 0:
        signe, signe_raison = True, None
    elif 'allowedSignersFile' in v.stderr or 'gpg.ssh' in v.stderr:
        signe, signe_raison = None, "les signataires ne sont pas déclarés ici (gpg.ssh.allowedSignersFile)"
    else:
        signe, signe_raison = False, (v.stderr.strip().splitlines() or ['signature absente ou invalide'])[-1]
    return {'version': tag[1:], 'tag': tag, 'commit': commit, 'date': date,
            'signe': signe, 'signe_raison': signe_raison}, None


def adresse_du_registre(gabarit: Path) -> str | None:
    """Le registre des paquets de la forge qui porte le gabarit, déduit de son remote
    (`git@forge:owner/depot.git` ou `https://forge/owner/depot`) — rien d'écrit en dur, ce
    module part au gabarit. `BRAIN_REGISTRE_PAQUETS` le choisit autrement."""
    choisi = os.environ.get('BRAIN_REGISTRE_PAQUETS')
    if choisi:
        return choisi.rstrip('/')
    r = _git(gabarit, 'remote', 'get-url', 'origin')
    if r is None or r.returncode != 0:
        return None
    m = re.match(r'^(?:git@([^:]+):|https?://(?:[^@/]+@)?([^/]+)/)([^/]+)/', r.stdout.strip())
    if not m:
        return None
    return f"https://{m.group(1) or m.group(2)}/api/packages/{m.group(3)}/pypi"


def _lire_registre(base: str) -> dict:
    """Les versions que le registre sert — l'index simple, lu sans jeton."""
    url = f"{base}/simple/{PAQUET}/"
    try:
        with urllib.request.urlopen(url, timeout=8) as rep:
            page = rep.read().decode('utf-8', 'replace')
    except Exception as exc:                                       # noqa: BLE001
        return {'versions': None, 'raison': f"registre injoignable ({type(exc).__name__})"}
    trouvees = set(re.findall(rf'{PAQUET.replace("-", "[-_]")}-(\d+\.\d+\.\d+)', page, re.I))
    return {'versions': sorted(trouvees, key=_cle), 'raison': None}


def registre(gabarit: Path) -> tuple[dict | None, str | None]:
    base = adresse_du_registre(gabarit)
    if base is None:
        return None, "pas de forge connue pour le registre (le clone du gabarit n'a pas de remote lisible)"
    lu = _garde(f'registre:{base}', lambda: _lire_registre(base), attente=None)
    if lu is None:
        return None, 'relevé du registre en cours — la réponse arrive dans quelques secondes'
    if lu['versions'] is None:
        return None, lu['raison']
    versions = lu['versions']
    return {'derniere': versions[-1] if versions else None, 'versions': versions[-5:]}, None


PR = re.compile(r"^Merge pull request '(.*)' \(#(\d+)\)")


def depuis(racine: Path, version: str | None) -> tuple[dict | None, str | None]:
    """Les commits du tronc depuis `programme/vX.Y.Z`, la première ligne de chaque fusion."""
    if not version:
        return None, "pas de version publiée à laquelle comparer"
    base = f'programme/v{version}'
    r = _git(racine, 'log', '--first-parent', '--format=%h%x1f%s', f'{base}..HEAD')
    if r is None or r.returncode != 0:
        return None, f"le tag {base} ne se lit pas dans ce brain"
    liste = []
    for ligne in r.stdout.splitlines():
        sha, _, sujet = ligne.partition('\x1f')
        m = PR.match(sujet)
        liste.append({'sha': sha, 'titre': m.group(1) if m else sujet,
                      'pr': int(m.group(2)) if m else None})
    # Une nouveauté (`feat:`) parmi TOUS les commits de l'intervalle : de quoi proposer une
    # version mineure plutôt qu'un correctif. Une proposition, que l'owner tranche.
    tous = _git(racine, 'log', '--format=%s', f'{base}..HEAD')
    nouveaute = bool(tous and any(s.startswith('feat') for s in tous.stdout.splitlines()))
    return {'commits': len(liste), 'liste': liste, 'nouveaute': nouveaute}, None


def changelog(programme: Path, version: str | None) -> tuple[str | None, str | None]:
    """Les notes plus récentes que la version publiée, lues à la source : le `changelog:` de
    `brain-compose.yml` (`wiki/CHANGELOG.md` en est GÉNÉRÉ, et peut retarder — il était resté
    à la 3.6.8 quand la 3.6.9 était publiée, mesuré le 29/10). `None` et la raison sinon."""
    import yaml
    f = programme / 'brain-compose.yml'
    try:
        entrees = (yaml.safe_load(f.read_text(encoding='utf-8')) or {}).get('changelog') or []
    except (OSError, yaml.YAMLError) as exc:
        return None, f"le changelog de brain-compose.yml ne se lit pas ({type(exc).__name__})"
    lues = [e for e in entrees if isinstance(e, dict) and TAG.match(f"v{e.get('version', '')}")]
    if not lues:
        return None, "aucune entrée de version dans le changelog de brain-compose.yml"
    garder = sorted((e for e in lues if not version or _cle(str(e['version'])) > _cle(version)),
                    key=lambda e: _cle(str(e['version'])), reverse=True)
    if not garder:
        derniere = max(lues, key=lambda e: _cle(str(e['version'])))['version']
        return None, (f"aucune entrée après {version} dans le changelog de brain-compose.yml "
                      f"(la plus récente : {derniere}) — les notes sont à écrire")
    return '\n\n'.join(f"## {e['version']} — {e.get('date') or '?'}\n\n{e.get('notes') or ''}".rstrip()
                         for e in garder), None


def prochaine(version: str | None, nouveaute: bool) -> str | None:
    if not version:
        return None
    a, b, c = _cle(version)
    return f'{a}.{b + 1}.0' if nouveaute else f'{a}.{b}.{c + 1}'


def etat(racine: Path, locale: dict, programme: Path | None = None) -> dict:
    """Tout, sauf les machines (le serveur les ajoute : il connaît les pairs)."""
    gabarit = Path(os.environ.get('GABARIT_DEPOT') or racine / 'brain-template')
    p, p_raison = publiee(gabarit)
    version = p['version'] if p else None
    reg, reg_raison = registre(gabarit)
    d, d_raison = depuis(racine, version)
    c, c_raison = changelog(programme or racine, version)
    return {
        # Où se lancent les gestes du runbook : le brain, et le clone du gabarit (`None` : il n'est
        # pas sur cette machine). Chemins absolus : l'interface ne code aucun chemin.
        'racines': {'brain': str(racine.resolve()),
                    'gabarit': str(gabarit.resolve()) if (gabarit / '.git').exists() else None},
        'publiee': p, 'publiee_raison': p_raison,
        'registre': reg, 'registre_raison': reg_raison,
        'locale': locale,
        'depuis': d, 'depuis_raison': d_raison,
        'changelog': c, 'changelog_raison': c_raison,
        'prochaine': prochaine(version, bool(d and d['nouveaute'])) if d and d['commits'] else None,
    }
