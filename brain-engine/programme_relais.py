"""L'état du programme par le moteur : à jour, sain — sans lancer de commande.

L'interface (R4, la vue « Le brain ») montre si le brain est à jour. Les réponses existent
déjà, dans des outils qui gardent leur logique : la version (`brain-compose.yml`), le
relevé quotidien des versions de l'amont (`maj-disponible.json`, écrit par
`brain-maj.timer`), l'état des satellites (`brain satellites --json`), et la
comparaison des unités systemd (`brain-engine.sh unites`). Ce module les appelle ;
il ne recopie aucune de leurs règles.

Chaque partie illisible se dit (`null` et une raison) : jamais « tout va bien » par
défaut. Les satellites interrogent la forge (une dizaine de secondes) : la réponse
se garde 5 minutes.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

CACHE_SECONDES = 300
_cache: dict[str, tuple[float, object]] = {}
_en_cours: set[str] = set()
_verrou = threading.Lock()


def _garde(cle: str, calcul, attente=(None, 'relevé en cours — la réponse arrive dans quelques secondes')):
    """La dernière valeur, sans jamais faire attendre l'appelant : un relevé lent (les
    satellites interrogent la forge, une dizaine de secondes) part en tâche de fond. Le
    premier appel rend `attente` ; un relevé vieilli est servi, et rafraîchi derrière.
    Mesuré le 28/10 : un appel bloquant dépassait le délai du client (l'interface, 5 s)."""
    deja = _cache.get(cle)
    frais = deja and time.monotonic() - deja[0] < CACHE_SECONDES
    if not frais:
        with _verrou:
            lancer = cle not in _en_cours
            if lancer:
                _en_cours.add(cle)
        if lancer:
            def relever():
                try:
                    _cache[cle] = (time.monotonic(), calcul())
                finally:
                    with _verrou:
                        _en_cours.discard(cle)
            threading.Thread(target=relever, daemon=True).start()
    return deja[1] if deja else attente


def version(programme: Path, racine: Path) -> dict:
    """La version déclarée du programme, et le dernier commit des données."""
    declaree = None
    try:
        m = re.search(r'^version:\s*"?([0-9][0-9.]*)"?', (programme / 'brain-compose.yml')
                      .read_text(encoding='utf-8'), re.M)
        declaree = m.group(1) if m else None
    except OSError:
        pass
    commit = None
    try:
        r = subprocess.run(['git', 'log', '-1', '--format=%h %s'], capture_output=True, text=True,
                           timeout=3, cwd=str(racine))
        commit = (r.stdout.strip() or None) if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {'declaree': declaree, 'commit': commit}


def maj() -> tuple[dict | None, str | None]:
    """Le dernier relevé de `brain-maj.timer`, tel quel ; `(None, raison)` s'il manque."""
    choisi = os.environ.get('BRAIN_MAJ_ETAT')
    base = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local' / 'state')
    f = Path(choisi) if choisi else base / 'brain' / 'maj-disponible.json'
    if not f.exists():
        return None, "aucun relevé des versions de l'amont (brain-maj.timer n'a pas encore tourné ici)"
    try:
        return json.loads(f.read_text(encoding='utf-8')), None
    except ValueError:
        return None, f'{f.name} illisible'


def satellites(programme: Path, racine: Path) -> tuple[list | None, str | None]:
    """`brain satellites --json`, gardé 5 minutes ; `(None, raison)` s'il ne répond pas en JSON."""
    def calcul():
        try:
            r = subprocess.run([sys.executable, str(programme / 'scripts' / 'brain-satellites.py'),
                                '--brain', str(racine), '--json'],
                               capture_output=True, text=True, timeout=90)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, f'brain satellites ne répond pas ({type(exc).__name__})'
        try:
            return json.loads(r.stdout), None
        except ValueError:
            premiere = (r.stdout or r.stderr).strip().splitlines()[:1]
            return None, premiere[0] if premiere else 'brain satellites : sortie vide'
    return _garde('satellites', calcul)


def unites(programme: Path) -> tuple[dict | None, str | None]:
    """`brain-engine.sh unites` : `a_jour` et les unités qui diffèrent ; `(None, raison)` sinon."""
    def calcul():
        try:
            r = subprocess.run(['bash', str(programme / 'scripts' / 'brain-engine.sh'), 'unites'],
                               capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, f'brain-engine.sh unites ne répond pas ({type(exc).__name__})'
        texte = re.sub(r'\x1b\[[0-9;]*m', '', r.stdout + r.stderr)
        m = re.search(r"unités d'une autre version, ou installées avec d'autres réglages : (.+)", texte)
        if m:
            return {'a_jour': False, 'ecarts': m.group(1).split()}, None
        if 'unités : celles de cette version' in texte:
            return {'a_jour': True, 'ecarts': []}, None
        return None, "pas d'unités systemd de ce brain à comparer ici"
    return _garde('unites', calcul)


def etat(programme: Path, racine: Path) -> dict:
    m, m_raison = maj()
    s, s_raison = satellites(programme, racine)
    u, u_raison = unites(programme)
    v = version(programme, racine)
    return {'version': v['declaree'], 'commit': v['commit'], 'maj': m, 'maj_raison': m_raison,
            'satellites': s, 'satellites_raison': s_raison,
            'unites': u, 'unites_raison': u_raison}
