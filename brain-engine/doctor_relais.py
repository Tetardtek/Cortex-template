"""Le doctor par le moteur — le lancer, lire son dernier rapport.

`brain doctor` prend plusieurs minutes et écrit du texte : une ligne par contrôle,
`✅` / `❌` / `⏭️`, son nom, sa durée, son message. L'interface veut le lancer d'un clic et
lire le résultat sans terminal.

── Ce qu'il garde, et où ────────────────────────────────────────────────────

Un fichier d'état local (`~/.local/state/brain/doctor.json`, hors du brain) : le
dernier rapport, PARSÉ. La sortie brute n'est jamais servie — un message de
contrôle peut citer un chemin ou un nom ; on ne sert que les lignes de contrôle.

── Un seul à la fois ────────────────────────────────────────────────────────

Le fichier dit `en_cours` et le pid du doctor. Un second lancement pendant qu'il
tourne est refusé ; un doctor dont le processus a disparu (moteur redémarré) se
dit `interrompu`, il ne reste pas « en cours » pour toujours.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

LIGNE = re.compile(r"^\s+(✅|❌|⏭️|⏭)\s+(.+?)\s{2,}(\d+(?:\.\d+)?)s\s{2,}(.*)$")
ETATS = {'✅': 'ok', '❌': 'rouge', '⏭️': 'abstention', '⏭': 'abstention'}
_verrou = threading.Lock()


def fichier_etat() -> Path:
    choisi = os.environ.get('BRAIN_DOCTOR_ETAT')
    if choisi:
        return Path(choisi)
    etat = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local' / 'state')
    return Path(etat) / 'brain' / 'doctor.json'


def _maintenant() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')


def parser(sortie: str) -> list[dict]:
    """Les lignes de contrôle d'une sortie du doctor ; le reste (titres, résumés) est ignoré."""
    controles = []
    for ligne in sortie.splitlines():
        m = LIGNE.match(ligne)
        if m:
            controles.append({'nom': m.group(2).strip(), 'etat': ETATS[m.group(1)],
                              'duree_s': float(m.group(3)), 'message': m.group(4).strip()})
    return controles


def _ecrire(etat: dict) -> None:
    f = fichier_etat()
    f.parent.mkdir(parents=True, exist_ok=True)
    voisin = f.with_suffix('.tmp')
    voisin.write_text(json.dumps(etat, ensure_ascii=False, indent=1), encoding='utf-8')
    voisin.replace(f)


def _vivant(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


VIDE = {'en_cours': False, 'lance_le': None, 'fini_le': None, 'duree_s': None,
        'verdict': None, 'derives': None, 'controles': [], 'interrompu': False}


def lire() -> dict:
    """Le dernier rapport, ou VIDE s'il n'a jamais tourné. Un doctor « en cours » dont le
    processus a disparu se dit interrompu. Ne crée rien."""
    f = fichier_etat()
    if not f.exists():
        return dict(VIDE)
    try:
        etat = json.loads(f.read_text(encoding='utf-8'))
    except ValueError:
        return {**VIDE, 'illisible': True}
    if etat.get('en_cours') and not _vivant(etat.get('pid')):
        etat.update(en_cours=False, interrompu=True)
    etat.pop('pid', None)
    return etat


def lancer(commande: list[str], cwd: Path) -> bool:
    """Lance le doctor en tâche de fond. `False` s'il tourne déjà."""
    with _verrou:
        actuel = lire()
        if actuel.get('en_cours'):
            return False
        debut = time.monotonic()
        lance_le = _maintenant()
        proc = subprocess.Popen(commande, cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        _ecrire({**VIDE, 'en_cours': True, 'lance_le': lance_le, 'pid': proc.pid,
                 'controles': actuel.get('controles', [])})

    def attendre():
        sortie, _ = proc.communicate()
        controles = parser(sortie or '')
        _ecrire({'en_cours': False, 'lance_le': lance_le, 'fini_le': _maintenant(),
                 'duree_s': round(time.monotonic() - debut, 1),
                 'verdict': 'vert' if proc.returncode == 0 else 'rouge',
                 'derives': sum(1 for c in controles if c['etat'] == 'rouge'),
                 'controles': controles, 'interrompu': False})

    threading.Thread(target=attendre, daemon=True).start()
    return True
