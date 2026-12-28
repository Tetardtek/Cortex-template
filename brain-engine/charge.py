"""La charge d'une machine, mesurée — ce que les pilotes jugeaient à l'œil.

La règle « au plus 2 tâches lourdes en tout » vient de deux kills d'oomd
(26/10, le terminal tué pendant des compilations). Elle est juste, mais c'est
une règle d'expérience : chaque pilote regardait `pgrep rustc` et `free`.

Le noyau mesure déjà la vraie limite : la **pression** (PSI), le temps où les
processus attendent une ressource. C'est elle qu'oomd surveille avant de tuer.
Ce module la lit, avec ce qu'il faut autour pour décider : la mémoire
disponible, la charge, les processus lourds, les derniers kills d'oomd.

── Lire sans rien créer ────────────────────────────────────────────────────

Tout se lit dans `racine` (`/proc` par défaut) : les tests passent un dossier
de fichiers factices, jamais la vraie machine. L'historique est un fichier de
lignes JSON que SEUL le relevé écrit (`ecrire_releve`) ; la lecture d'un
fichier absent le dit (`None`), elle ne le crée pas — une sonde de lecture qui
crée ce qu'elle lit, le brain l'a payé trois fois.

── Pourquoi un fichier local, et pas Dolt ──────────────────────────────────

Tranché par l'owner : ce sont des mesures d'une machine, pas des
décisions. Un relevé toutes les 30 s n'a rien à faire dans une base versionnée
et partagée. Le fichier vit hors du brain (`~/.local/state/brain/`), un tampon
de quelques jours qui se taille lui-même.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Les noms d'une compilation : le compilateur, ses éditeurs de liens.
COMPILATION = frozenset({
    'rustc', 'cc1', 'cc1plus', 'ld', 'ld.gold', 'ld.lld', 'ld.bfd', 'mold', 'lld',
    'clang', 'clang++', 'gcc', 'g++',
})
# Ce qui lance une compilation : une « tâche lourde » au sens de la règle, c'est un
# de ceux-là — un `cargo build` lance un `rustc` par crate, en parallèle.
CONSTRUCTEURS = frozenset({'cargo', 'make', 'gmake', 'ninja', 'cmake', 'qmake6', 'qmake', 'meson'})
# Un processus « lourd » : au moins autant de mémoire résidente, quel que soit son nom.
LOURD_MO = 500
# 3 jours à un relevé toutes les 30 s.
GARDER = 3 * 24 * 120


def fichier_historique() -> Path:
    """Le fichier de l'historique. `BRAIN_CHARGE_FICHIER` le déplace (les essais)."""
    choisi = os.environ.get('BRAIN_CHARGE_FICHIER')
    if choisi:
        return Path(choisi)
    etat = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local' / 'state')
    return Path(etat) / 'brain' / 'charge.jsonl'


def lire_pression(racine: Path) -> dict | None:
    """La PSI de `cpu`, `memory` et `io` : `{memoire: {some: {avg10, avg60, avg300}, full: …}, …}`.

    `None` si le noyau ne l'expose pas (noyau sans PSI, conteneur) : on ne
    l'invente pas à zéro — une pression absente n'est pas une pression nulle.
    """
    noms = {'cpu': 'cpu', 'memory': 'memoire', 'io': 'disque'}
    pression = {}
    for fichier, nom in noms.items():
        try:
            texte = (racine / 'pressure' / fichier).read_text()
        except OSError:
            return None
        lignes = {}
        for ligne in texte.splitlines():
            genre, *champs = ligne.split()
            valeurs = dict(c.split('=', 1) for c in champs)
            lignes[genre] = {k: float(valeurs[k]) for k in ('avg10', 'avg60', 'avg300')}
        pression[nom] = lignes
    return pression


def lire_memoire(racine: Path) -> dict:
    """La mémoire en Mo, depuis `meminfo` : totale, disponible, swap utilisé."""
    kio = {}
    for ligne in (racine / 'meminfo').read_text().splitlines():
        cle, _, reste = ligne.partition(':')
        if cle in ('MemTotal', 'MemAvailable', 'SwapTotal', 'SwapFree'):
            kio[cle] = int(reste.split()[0])
    return {'totale_mo': kio['MemTotal'] // 1024,
            'disponible_mo': kio['MemAvailable'] // 1024,
            'swap_total_mo': kio.get('SwapTotal', 0) // 1024,
            'swap_utilise_mo': (kio.get('SwapTotal', 0) - kio.get('SwapFree', 0)) // 1024}


def lire_charge(racine: Path, coeurs: int) -> dict:
    """La charge moyenne (1, 5, 15 min), et rapportée aux cœurs."""
    un, cinq, quinze = (float(x) for x in (racine / 'loadavg').read_text().split()[:3])
    return {'coeurs': coeurs, 'moyenne': [un, cinq, quinze],
            'par_coeur': round(un / coeurs, 2) if coeurs else None}


def processus_lourds(racine: Path) -> list[dict]:
    """Les compilations en cours, et tout processus d'au moins `LOURD_MO` résidents.

    Le plus gros d'abord. Un processus qui disparaît pendant la lecture est
    ignoré : `/proc` bouge pendant qu'on le parcourt.
    """
    trouves = []
    for dossier in racine.iterdir():
        if not dossier.name.isdigit():
            continue
        try:
            nom, rss_kio, _ = _lire_processus(dossier)
        except (OSError, ValueError):
            continue
        compilation = nom in COMPILATION
        if compilation or rss_kio >= LOURD_MO * 1024:
            trouves.append({'pid': int(dossier.name), 'nom': nom,
                            'rss_mo': rss_kio // 1024, 'compilation': compilation})
    trouves.sort(key=lambda p: -p['rss_mo'])
    return trouves


def _lire_processus(dossier: Path) -> tuple[str, int, int]:
    """(nom, VmRSS en Kio, PPid) d'un processus de `/proc`."""
    nom = (dossier / 'comm').read_text().strip()
    rss_kio, parent = 0, 0
    for ligne in (dossier / 'status').read_text().splitlines():
        if ligne.startswith('VmRSS:'):
            rss_kio = int(ligne.split()[1])
        elif ligne.startswith('PPid:'):
            parent = int(ligne.split()[1])
    return nom, rss_kio, parent


def constructions(racine: Path, lourds: list[dict]) -> int:
    """Combien de constructions distinctes portent les compilations en cours."""
    return len(_constructeurs(racine, lourds))


def _constructeurs(racine: Path, lourds: list[dict]) -> set:
    """Les constructions distinctes en cours : le pid de chacune (`'sccache'` pour le serveur).

    On remonte de chaque compilateur jusqu'au plus haut `cargo`, `make`, `ninja`…
    de sa chaîne de parents.

    **sccache** : son serveur tourne à part (enfant de systemd, pas de cargo), et
    c'est lui qui lance les `rustc` d'un build mis en cache. Compter ces `rustc`
    un par un donnait 10 « constructions » pour un seul `cargo build` (mesuré le
    28/10). Une compilation sous le serveur compte donc pour le serveur ; et si des
    constructeurs délèguent en ce moment à sccache (un `cargo` qui a un enfant
    `sccache`), ce sont EUX les constructions, et le serveur ne compte plus à part.
    Une compilation sans constructeur ni sccache (un `rustc` lancé seul) compte
    pour une.
    """
    vues, servis = set(), False
    for p in lourds:
        if not p['compilation']:
            continue
        pid, constructeur, serveur = p['pid'], None, None
        for _ in range(32):                     # une chaîne de parents, jamais une boucle
            try:
                nom, _, parent = _lire_processus(racine / str(pid))
            except (OSError, ValueError):
                break
            if nom in CONSTRUCTEURS:
                constructeur = pid              # le plus haut constructeur de la chaîne
            elif nom == 'sccache' and serveur is None:
                serveur = pid
            if parent <= 1:
                break
            pid = parent
        if constructeur:
            vues.add(constructeur)
        elif serveur:
            servis = True
        else:
            vues.add(p['pid'])
    if servis:
        delegants = _delegants_a_sccache(racine)
        if delegants:
            vues |= delegants
        else:
            vues.add('sccache')
    return vues


def _delegants_a_sccache(racine: Path) -> set[int]:
    """Les constructeurs qui ont en ce moment un enfant `sccache` (le client)."""
    noms, delegants = {}, set()
    enfants = []
    for dossier in racine.iterdir():
        if not dossier.name.isdigit():
            continue
        try:
            nom, _, parent = _lire_processus(dossier)
        except (OSError, ValueError):
            continue
        noms[int(dossier.name)] = nom
        if nom == 'sccache':
            enfants.append(parent)
    for parent in enfants:
        if noms.get(parent) in CONSTRUCTEURS:
            delegants.add(parent)
    return delegants


def _en_utc(horodatage: str) -> str:
    """Une heure de journalctl (`2026-10-26T08:46:21+01:00`, ou `+0100`) en UTC sans fuseau,
    comme toutes les dates du moteur (`2026-10-26T07:46:21`). Illisible : rendue telle quelle."""
    texte = horodatage
    if len(texte) >= 5 and texte[-5] in '+-' and texte[-4:].isdigit():
        texte = texte[:-2] + ':' + texte[-2:]          # +0100 → +01:00 (Python < 3.11)
    try:
        quand = datetime.fromisoformat(texte)
    except ValueError:
        return horodatage
    if quand.tzinfo:
        quand = quand.astimezone(timezone.utc)
    return quand.strftime('%Y-%m-%dT%H:%M:%S')


def kills_oomd(depuis_heures: int = 24) -> list[dict] | None:
    """Les cgroups qu'oomd a marqués pour les tuer, d'après son journal.

    `None` si le journal ne se lit pas (pas de journalctl, pas d'oomd) : on ne
    sait pas, ce n'est pas « aucun kill ».
    """
    try:
        sortie = subprocess.run(
            ['journalctl', '-u', 'systemd-oomd', '--since', f'-{depuis_heures}h',
             '-o', 'short-iso', '--no-pager', '-q'],
            capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if sortie.returncode != 0:
        return None
    kills = []
    for ligne in sortie.stdout.splitlines():
        # La forme réelle (journal systemd) : « Marked <cgroup> for killing due to memory
        # pressure for <slice> being 76.34% > 50.00% for > 20s … ». « Considered 40 cgroups for
        # killing » n'est PAS un kill, et contient pourtant « for kill ».
        if 'Marked ' not in ligne or ' for kill' not in ligne:
            continue
        cible = ligne.split('Marked ', 1)[1].split(' for kill', 1)[0]
        raison = ligne.split(' due to ', 1)[1].strip() if ' due to ' in ligne else None
        kills.append({'quand': _en_utc(ligne.split(' ', 1)[0]), 'cgroup': cible, 'raison': raison})
    return kills


# ── La charge par session ───────────────────────────────────────────
#
# Chaque processus lancé par une session Claude Code hérite de son identifiant
# (`CLAUDE_CODE_SESSION_ID`) — celui que le claim porte (`agent_session`). Le
# processus `claude` lui-même ne le porte pas : il se rattache par ses enfants.
#
# 🔴 L'environnement d'un processus peut porter des secrets. On n'en lit QUE cette
# variable : le reste du fichier n'est ni gardé, ni rendu, ni journalisé, et la
# valeur ne sort que si elle a la forme d'un identifiant (sinon : hors session).

# Les mêmes variables que `scripts/lib/session_agent.py`, dans le même ordre : un test les compare.
VARIABLES_DE_SESSION = (b'CLAUDE_CODE_SESSION_ID=', b'CODEX_THREAD_ID=', b'ANTIGRAVITY_CONVERSATION_ID=')
FORME_DE_SESSION = re.compile(r'^[0-9A-Za-z-]{8,64}$')
# Le processus d'une session Claude Code (son nom dans /proc/<pid>/comm).
CLAUDE = 'claude'
# Le dernier relevé du temps CPU de chaque processus, pour un pourcentage entre deux lectures.
_CPU_PRECEDENT: dict = {'quand': None, 'ticks': {}}


def _session_du_processus(dossier: Path) -> str | None:
    """L'identifiant de session d'un processus, et rien d'autre de son environnement."""
    try:
        brut = (dossier / 'environ').read_bytes()
    except OSError:
        return None
    lues = {}
    for entree in brut.split(b'\0'):
        for variable in VARIABLES_DE_SESSION:
            if entree.startswith(variable):
                lues.setdefault(variable, entree[len(variable):].decode('ascii', 'replace'))
    valeur = next((lues[v] for v in VARIABLES_DE_SESSION if lues.get(v)), None)
    del brut
    return valeur if valeur and FORME_DE_SESSION.match(valeur) else None


def _ticks_cpu(dossier: Path) -> int:
    """Le temps CPU d'un processus (utime + stime, en tops d'horloge)."""
    champs = (dossier / 'stat').read_text().rsplit(')', 1)[1].split()
    return int(champs[11]) + int(champs[12])


def par_session(racine: Path, lourds: list[dict], coeurs: int, maintenant: float | None = None) -> dict:
    """La place de chaque session : ses processus, sa mémoire, son CPU, ses constructions.

    `sessions` : par identifiant. `claude_partages` : un processus `claude` dont les enfants
    portent plusieurs identifiants (ses serveurs MCP gardent celui de son lancement) — le
    moteur le rattache à celle qui a un claim ouvert. `hors_session` : le reste.
    `cpu_pct` : entre cette lecture et la précédente (`None` à la première).
    """
    maintenant = time.monotonic() if maintenant is None else maintenant
    tops = os.sysconf('SC_CLK_TCK') if hasattr(os, 'sysconf') else 100
    procs = {}
    for dossier in racine.iterdir():
        if not dossier.name.isdigit():
            continue
        try:
            nom, rss_kio, parent = _lire_processus(dossier)
            ticks = _ticks_cpu(dossier)
        except (OSError, ValueError, IndexError):
            continue
        procs[int(dossier.name)] = {'nom': nom, 'rss_kio': rss_kio, 'parent': parent, 'ticks': ticks,
                                    'session': _session_du_processus(dossier)}
    precedent, dt = _CPU_PRECEDENT['ticks'], None
    if _CPU_PRECEDENT['quand'] is not None and maintenant > _CPU_PRECEDENT['quand']:
        dt = maintenant - _CPU_PRECEDENT['quand']
    _CPU_PRECEDENT.update(quand=maintenant, ticks={pid: p['ticks'] for pid, p in procs.items()})

    def cpu(pid):
        if dt is None or pid not in precedent:
            return 0.0
        return max(0, procs[pid]['ticks'] - precedent[pid]) / tops / dt * 100

    # Le processus `claude` prend la session de ses enfants.
    enfants: dict[int, set] = {}
    for p in procs.values():
        if p['session']:
            enfants.setdefault(p['parent'], set()).add(p['session'])
    partages = []
    for pid, p in procs.items():
        if p['session'] is None and p['nom'] == CLAUDE:
            vues = enfants.get(pid, set())
            if len(vues) == 1:
                p['session'] = next(iter(vues))
            elif vues:
                partages.append({'pid': pid, 'rss_mo': p['rss_kio'] // 1024,
                                 'cpu_pct': round(cpu(pid), 1) if dt else None,
                                 'sessions': sorted(vues)})
                p['partage'] = True

    sessions: dict[str, dict] = {}
    hors = {'processus': 0, 'rss_mo': 0, 'cpu_pct': 0.0}
    for pid, p in procs.items():
        if p.get('partage'):
            continue
        cible = sessions.setdefault(p['session'], {'processus': 0, 'rss_mo': 0, 'cpu_pct': 0.0,
                                                   'constructions': 0}) if p['session'] else hors
        cible['processus'] += 1
        cible['rss_mo'] += p['rss_kio']
        cible['cpu_pct'] += cpu(pid)
    for c in [*sessions.values(), hors]:
        c['rss_mo'] //= 1024
        c['cpu_pct'] = round(c['cpu_pct'], 1) if dt else None
    for constructeur in _constructeurs(racine, lourds):
        session = procs.get(constructeur, {}).get('session') if isinstance(constructeur, int) else None
        if session in sessions:
            sessions[session]['constructions'] += 1
    return {'sessions': sessions, 'claude_partages': partages, 'hors_session': hors,
            'coeurs': coeurs}


def instantane(racine: Path = Path('/proc'), coeurs: int | None = None,
               avec_oomd: bool = True, avec_sessions: bool = False) -> dict:
    """La charge de cette machine, maintenant."""
    coeurs = coeurs or os.cpu_count() or 0
    lourds = processus_lourds(racine)
    return {
        'quand': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S'),
        'charge': lire_charge(racine, coeurs),
        'memoire': lire_memoire(racine),
        'pression': lire_pression(racine),
        'lourds': lourds,
        'compilations': sum(1 for p in lourds if p['compilation']),
        'constructions': constructions(racine, lourds),
        'kills_oomd_24h': kills_oomd() if avec_oomd else None,
        'par_session': par_session(racine, lourds, coeurs) if avec_sessions else None,
    }


def releve(etat: dict) -> dict:
    """Une ligne d'historique : le compact d'un instantané, sans la liste des processus."""
    pression = etat['pression'] or {}

    def avg10(nom, genre='some'):
        return pression.get(nom, {}).get(genre, {}).get('avg10')
    return {
        'quand': etat['quand'],
        'charge_1': etat['charge']['moyenne'][0],
        'memoire_dispo_mo': etat['memoire']['disponible_mo'],
        'swap_utilise_mo': etat['memoire']['swap_utilise_mo'],
        'pression_memoire_some': avg10('memoire'),
        'pression_memoire_full': avg10('memoire', 'full'),
        'pression_cpu_some': avg10('cpu'),
        'pression_disque_some': avg10('disque'),
        'compilations': etat['compilations'],
        'constructions': etat['constructions'],
        'lourds': len(etat['lourds']),
    }


def ecrire_releve(ligne: dict, fichier: Path, garder: int = GARDER) -> None:
    """Ajoute une ligne, puis taille le fichier à ses `garder` dernières lignes.

    La taille passe par un fichier voisin renommé : un lecteur ne voit jamais
    un historique à moitié écrit.
    """
    fichier.parent.mkdir(parents=True, exist_ok=True)
    with open(fichier, 'a') as f:
        f.write(json.dumps(ligne, ensure_ascii=False) + '\n')
    lignes = fichier.read_text().splitlines()
    if len(lignes) > garder:
        voisin = fichier.with_suffix('.taille')
        voisin.write_text('\n'.join(lignes[-garder:]) + '\n')
        voisin.replace(fichier)


def lire_historique(fichier: Path, depuis: datetime | None = None,
                    limite: int = 2880) -> list[dict] | None:
    """Les relevés depuis `depuis` (UTC), au plus `limite`, les plus récents gardés.

    `None` si le fichier n'existe pas : le relevé ne tourne pas sur cette
    machine — à dire, jamais à confondre avec un historique vide.
    """
    if not fichier.exists():
        return None
    seuil = depuis.strftime('%Y-%m-%dT%H:%M:%S') if depuis else ''
    garde = []
    for ligne in fichier.read_text().splitlines():
        try:
            r = json.loads(ligne)
        except ValueError:
            continue
        if r.get('quand', '') >= seuil:
            garde.append(r)
    return garde[-limite:]


def depuis_texte(texte: str | None, defaut_heures: int = 24) -> datetime:
    """`?depuis=` : une date ISO (UTC), ou un nombre d'heures (`6h`). Par défaut, 24 h."""
    if not texte:
        return datetime.now(timezone.utc) - timedelta(hours=defaut_heures)
    if texte.endswith('h') and texte[:-1].isdigit():
        return datetime.now(timezone.utc) - timedelta(hours=int(texte[:-1]))
    quand = datetime.fromisoformat(texte.rstrip('Z'))
    return quand if quand.tzinfo else quand.replace(tzinfo=timezone.utc)
