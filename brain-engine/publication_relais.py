"""Les essais de publication par le moteur — les lancer, lire leur verdict.

Avant de publier une version, `runbooks/publier-le-gabarit.md` joue trois essais :
`sync-template.sh --rendre` (le gabarit tel qu'il partirait), `essai-fork.sh` (un fork neuf
s'installe), `essai-maj.sh` (un fork rempli reçoit la version, intact). L'interface (R4, la vue
« Version ») les lance d'un clic et lit leur verdict. Rien n'est poussé, tagué ni publié ici :
ces gestes restent ceux de l'owner.

── Où ils tournent ──────────────────────────────────────────────────────────

Un dossier de travail sur le disque (`~/.local/state/brain/publication-essais/`) : jamais
`/tmp` ni un tmpfs (un quota partagé : un essai qui le remplit fait tomber les autres
sessions), jamais sous le brain (l'indexeur le lirait). Les scripts y mettent leurs bacs
(`TMPDIR`). Il est effacé à la fin, et l'état dit qu'il l'a été.

Les ports des bacs sont choisis libres à chaque lancement (`ESSAI_PORT_*`) : jamais ceux de
la prod, jamais celui d'un tunnel vers un pair.

── Un seul à la fois, et pas sur une machine saturée ────────────────────────

Un essai est une tâche lourde (il installe un fork). Il est refusé si un autre tourne, et
si la machine est déjà chargée : trois constructions, moins de 4 Go disponibles, ou une
pression mémoire au-dessus de 10 %. Un essai dont le processus a disparu (moteur redémarré)
se dit `interrompu`.

── Ce qui est servi ─────────────────────────────────────────────────────────

Le verdict de chaque étape, sa durée, et la fin de son journal — une ligne qui nomme un mot
de passe, un secret, un jeton ou une clé est masquée, jamais servie.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

ETAPES = ('rendu', 'fork', 'maj')
NOMS = {'rendu': 'le gabarit tel qu\'il partirait (sync-template.sh --rendre)',
        'fork': 'un fork neuf s\'installe (essai-fork.sh)',
        'maj': 'un fork rempli reçoit la version, intact (essai-maj.sh)'}
DELAI_ETAPE = 45 * 60
LIGNES_JOURNAL = 12
LIGNES_ECHEC = 8
SENSIBLE = re.compile(r'passw|secret|token|jeton|\bkey\b|cl[ée] priv', re.I)

CONSTRUCTIONS_MAX = 3
DISPONIBLE_MIN_MO = 4096
PRESSION_MAX = 10.0

_verrou = threading.Lock()


def _etat_dir() -> Path:
    return Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local' / 'state') / 'brain'


def fichier_etat() -> Path:
    return Path(os.environ.get('BRAIN_PUBLICATION_ETAT') or _etat_dir() / 'publication-essais.json')


def dossier_de_travail() -> Path:
    return Path(os.environ.get('BRAIN_PUBLICATION_DOSSIER') or _etat_dir() / 'publication-essais')


def _maintenant() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')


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


def _vide() -> dict:
    return {'en_cours': False, 'lance_le': None, 'fini_le': None, 'duree_s': None,
            'verdict': None, 'interrompu': False, 'nettoye': None,
            'etapes': [{'nom': e, 'quoi': NOMS[e], 'etat': 'non_lancee', 'duree_s': None,
                        'note': None, 'journal': []} for e in ETAPES]}


def lire() -> dict:
    """Le dernier passage, ou un état vide. Un essai « en cours » dont le processus a
    disparu se dit interrompu. Ne crée rien."""
    f = fichier_etat()
    if not f.exists():
        return _vide()
    try:
        etat = json.loads(f.read_text(encoding='utf-8'))
    except ValueError:
        return {**_vide(), 'illisible': True}
    if etat.get('en_cours') and not _vivant(etat.get('pid')):
        etat.update(en_cours=False, interrompu=True)
    etat.pop('pid', None)
    return etat


def journal(sortie: str) -> list[str]:
    """Les lignes en échec (`❌`, `🚨`), puis la fin de la sortie ; les lignes sensibles
    masquées. La fin seule cachait le contrôle manqué : `essai-fork.sh` dit « 44 tenus,
    1 manqué » à la dernière ligne, et l'échec quarante lignes plus haut (mesuré le 29/10)."""
    lignes = [l.rstrip() for l in sortie.splitlines() if l.strip()]
    echecs = [l for l in lignes if '❌' in l or '🚨' in l][:LIGNES_ECHEC]
    fin = [l for l in lignes[-LIGNES_JOURNAL:] if l not in echecs]
    garde = echecs + (['…'] if echecs and fin else []) + fin
    return ['(ligne masquée : elle nomme un secret)' if SENSIBLE.search(l) else l for l in garde]


def effacer(dossier: Path) -> bool:
    """Efface le dossier de travail, et dit s'il a disparu. Un fork d'essai garde son
    `noyau/` en lecture seule (la posture du noyau) : `rmtree` seul échouait en silence
    (mesuré le 29/10) — les dossiers redeviennent inscriptibles d'abord."""
    if dossier.exists():
        for racine, dossiers, _ in os.walk(dossier):
            for d in [racine, *(os.path.join(racine, x) for x in dossiers)]:
                try:
                    os.chmod(d, 0o700)
                except OSError:
                    pass
        shutil.rmtree(dossier, ignore_errors=True)
    return not dossier.exists()


def sature(instantane: dict) -> str | None:
    """Pourquoi la machine est trop chargée pour un essai ; `None` si elle ne l'est pas."""
    constructions = instantane.get('constructions') or 0
    if constructions >= CONSTRUCTIONS_MAX:
        return f'{constructions} constructions tournent déjà — un essai serait la tâche lourde de trop'
    dispo = (instantane.get('memoire') or {}).get('disponible_mo')
    if dispo is not None and dispo < DISPONIBLE_MIN_MO:
        return f'{dispo} Mo de mémoire disponible — moins de {DISPONIBLE_MIN_MO} Mo'
    pression = (((instantane.get('pression') or {}).get('memoire') or {}).get('some') or {}).get('avg10')
    if pression is not None and pression > PRESSION_MAX:
        return f'pression mémoire à {pression} % — au-dessus de {PRESSION_MAX} %'
    return None


def ports_libres(n: int = 3) -> list[int]:
    """`n` ports libres sur la boucle locale, choisis par le système."""
    prises, ports = [], []
    try:
        for _ in range(n):
            s = socket.socket()
            s.bind(('127.0.0.1', 0))
            prises.append(s)
            ports.append(s.getsockname()[1])
    finally:
        for s in prises:
            s.close()
    return ports


def _version_du_rendu(rendu: Path) -> str | None:
    try:
        m = re.search(r'^version:\s*"?([0-9][0-9.]*)"?', (rendu / 'brain-compose.yml')
                      .read_text(encoding='utf-8'), re.M)
    except OSError:
        return None
    return m.group(1) if m else None


def _tags_publies(gabarit: Path) -> list[str]:
    try:
        r = subprocess.run(['git', 'tag', '-l', 'v*', '--sort=-v:refname'], capture_output=True,
                           text=True, timeout=10, cwd=str(gabarit))
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [t for t in r.stdout.split() if re.match(r'^v\d+\.\d+\.\d+$', t)]


def commandes(programme: Path, racine: Path, travail: Path) -> tuple[list[tuple[str, list[str]]], Path]:
    """Les trois étapes, dans l'ordre, et le clone du gabarit (ce que `maj` compare)."""
    scripts = programme / 'scripts'
    rendu = travail / 'rendu'
    gabarit = Path(os.environ.get('GABARIT_DEPOT') or racine / 'brain-template')
    return [('rendu', ['bash', str(scripts / 'sync-template.sh'), '--rendre', str(rendu)]),
            ('fork', ['bash', str(scripts / 'essai-fork.sh'), str(rendu)]),
            ('maj', ['bash', str(scripts / 'essai-maj.sh'), str(rendu)])], gabarit


def _depuis_pour_maj(rendu: Path, gabarit: Path) -> tuple[list[str], str | None]:
    """`--depuis` quand la version du rendu est déjà la dernière publiée."""
    version = _version_du_rendu(rendu)
    tags = _tags_publies(gabarit)
    if version and tags and tags[0] == f'v{version}':
        if len(tags) > 1:
            return ['--depuis', tags[1]], (f'version pas encore montée (le rendu est {tags[0]}, '
                                           f'déjà publiée) : éprouvé depuis {tags[1]}')
    return [], None


def lancer(programme: Path, racine: Path, instantane: dict) -> tuple[bool, str | None]:
    """Lance les essais en tâche de fond. `(False, raison)` si un essai tourne déjà ou si
    la machine est saturée."""
    raison = sature(instantane)
    if raison:
        return False, raison
    with _verrou:
        if lire().get('en_cours'):
            return False, 'un essai de publication tourne déjà'
        travail = dossier_de_travail()
        # Un reste d'un essai interrompu : ce dossier n'appartient qu'à cet outil.
        effacer(travail)
        (travail / 'tmp').mkdir(parents=True, exist_ok=True)
        lance_le = _maintenant()
        etat = {**_vide(), 'en_cours': True, 'lance_le': lance_le, 'pid': os.getpid()}
        _ecrire(etat)

    def derouler():
        debut = time.monotonic()
        p_moteur, p_mcp, p_dolt = ports_libres()
        env = {**os.environ, 'TMPDIR': str(travail / 'tmp'), 'ESSAI_PORT_MOTEUR': str(p_moteur),
               'ESSAI_PORT_MCP': str(p_mcp), 'ESSAI_PORT_DOLT': str(p_dolt)}
        etapes, gabarit = commandes(programme, racine, travail)
        echec = False
        try:
            for i, (nom, cmd) in enumerate(etapes):
                if echec:
                    break
                note = None
                if nom == 'maj':
                    extra, note = _depuis_pour_maj(travail / 'rendu', gabarit)
                    cmd = cmd + extra
                etat['etapes'][i].update(etat='en_cours', note=note)
                t0 = time.monotonic()
                try:
                    proc = subprocess.Popen(cmd, cwd=str(racine), env=env, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, text=True)
                    etat['pid'] = proc.pid
                    _ecrire(etat)
                    sortie, _ = proc.communicate(timeout=DELAI_ETAPE)
                    code = proc.returncode
                except subprocess.TimeoutExpired:
                    proc.kill()
                    sortie, code = (proc.communicate()[0] or '') + f'\n(arrêté au bout de {DELAI_ETAPE // 60} min)', -1
                except OSError as exc:
                    sortie, code = f'non lancé : {exc}', -1
                etat['etapes'][i].update(etat='ok' if code == 0 else 'rouge',
                                         duree_s=round(time.monotonic() - t0, 1),
                                         journal=journal(sortie or ''))
                echec = code != 0
                etat['pid'] = os.getpid()
                _ecrire(etat)
        finally:
            nettoye = effacer(travail)
            etat.update(en_cours=False, fini_le=_maintenant(),
                        duree_s=round(time.monotonic() - debut, 1),
                        verdict='rouge' if echec else 'vert', nettoye=nettoye)
            etat.pop('pid', None)
            _ecrire(etat)

    threading.Thread(target=derouler, daemon=True).start()
    return True, None
