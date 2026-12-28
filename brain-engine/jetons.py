"""La consommation de jetons, par session : relue des journaux de Claude Code.

Chaque réponse du modèle porte son `usage` dans le journal de sa session
(`~/.claude/projects/<dossier>/<session>.jsonl`) : jetons d'entrée, de sortie, de
cache créés et lus, le modèle, l'heure. Le nom du fichier est l'identifiant de la
session, celui que son claim porte (`agent_session`). Les sous-agents écrivent
dans `<dossier>/<session>/subagents/*.jsonl` : comptés avec leur session.

── Ce qu'on lit, et rien d'autre ───────────────────────────────────────────

Un journal porte tout ce qui a traversé la session, secrets compris s'il y en a
eu. On n'en garde que : l'heure, le modèle, les quatre compteurs de `usage`,
l'identifiant de la réponse, et pour un compactage son déclencheur et ses tailles
avant / après. Aucun texte, aucun chemin de fichier lu, aucun outil.

── Une réponse, plusieurs lignes ───────────────────────────────────────────

Claude Code écrit une réponse en autant de lignes qu'elle a de blocs, chacune
avec le même `usage` (mesuré le 30/10 : 6 398 lignes pour 3 079 réponses, les
copies toujours voisines). On compte une réponse par identifiant (`message.id`),
jamais une ligne.

── Lire sans tout relire ───────────────────────────────────────────────────

Le relevé garde, par fichier, où il s'était arrêté (octet, inode) et ses propres
totaux ; il ne lit que la suite, ligne complète par ligne complète. Un fichier
remplacé ou raccourci est recompté de zéro — ses totaux à lui seuls, jamais
ajoutés deux fois. L'état vit hors du brain (`~/.local/state/brain/jetons.json`).
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

# Un relevé, au plus : le premier lit des Go de journaux, les suivants la suite.
PERIODE = 5 * 60
COMPTEURS = ('entree', 'sortie', 'cache_cree', 'cache_lu')
_USAGE = {'input_tokens': 'entree', 'output_tokens': 'sortie',
          'cache_creation_input_tokens': 'cache_cree', 'cache_read_input_tokens': 'cache_lu'}
# 2 : sans les réponses `<synthetic>` — l'état d'avant se recompte en entier.
# 3 : la méta de chaque sous-agent (description, type, modèle demandé) gardée avec ses totaux.
VERSION = 3
# Les messages que Claude Code écrit lui-même (une erreur d'API, une interruption) : modèle
# `<synthetic>`, aucun jeton. Ils ne sont pas des réponses.
SYNTHETIQUE = '<synthetic>'

_ETAT: dict = {'releve': None, 'en_cours': False, 'erreur': None, 't': 0.0}
_VERROU = threading.Lock()


def racine_par_defaut() -> Path:
    base = os.environ.get('CLAUDE_CONFIG_DIR') or str(Path.home() / '.claude')
    return Path(base) / 'projects'


def fichier_etat_par_defaut() -> Path:
    etat = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local' / 'state')
    return Path(etat) / 'brain' / 'jetons.json'


def _session_du_fichier(racine: Path, f: Path) -> str | None:
    """`<dossier>/<session>.jsonl` → session ; `<dossier>/<session>/subagents/x.jsonl` → session."""
    rel = f.relative_to(racine).parts
    if len(rel) == 2:
        return f.stem
    if len(rel) == 4 and rel[2] == 'subagents':
        return rel[1]
    return None


def journaux(racine: Path) -> list[tuple[Path, str, bool]]:
    """Les journaux sous `racine` : (fichier, session, sous-agent ?)."""
    if not racine.is_dir():
        return []
    vus = []
    for f in sorted(racine.glob('*/*.jsonl')) + sorted(racine.glob('*/*/subagents/*.jsonl')):
        s = _session_du_fichier(racine, f)
        if s:
            vus.append((f, s, len(f.relative_to(racine).parts) == 4))
    return vus


def _meta(f: Path) -> dict | None:
    """Trois champs de `agent-<id>.meta.json`, rien d'autre : la description (120 signes), le type, le modèle demandé."""
    try:
        brut = json.loads(f.with_name(f.stem + '.meta.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(brut, dict):
        return None
    d, t, m = (brut.get(k) for k in ('description', 'agentType', 'model'))
    return {'description': d[:120] if isinstance(d, str) else None,
            'type': t if isinstance(t, str) else None,
            'modele_demande': m if isinstance(m, str) else None}


def _vide() -> dict:
    return {'heures': {}, 'compactages': [], 'reponses': 0}


def _extraire(ligne: bytes) -> dict | None:
    """D'une ligne de journal, seulement ce qu'on compte — ou None. Le reste n'est jamais gardé."""
    if b'"usage"' not in ligne and b'compact_boundary' not in ligne:
        return None
    try:
        e = json.loads(ligne)
    except ValueError:
        return None
    if not isinstance(e, dict):
        return None
    quand = e.get('timestamp') if isinstance(e.get('timestamp'), str) else None
    if e.get('type') == 'system' and e.get('subtype') == 'compact_boundary':
        cm = e.get('compactMetadata') if isinstance(e.get('compactMetadata'), dict) else {}
        nombre = lambda v: v if isinstance(v, int) and not isinstance(v, bool) else None
        declencheur = cm.get('trigger') if cm.get('trigger') in ('auto', 'manual') else None
        return {'compactage': {'quand': quand, 'declencheur': declencheur,
                               'avant': nombre(cm.get('preTokens')), 'apres': nombre(cm.get('postTokens'))}}
    m = e.get('message')
    if e.get('type') != 'assistant' or not isinstance(m, dict) or not isinstance(m.get('usage'), dict):
        return None
    u = m['usage']
    compte = {nom: (u.get(cle) if isinstance(u.get(cle), int) else 0) for cle, nom in _USAGE.items()}
    modele = m.get('model') if isinstance(m.get('model'), str) else '?'
    if modele == SYNTHETIQUE:
        return None                                        # un message de Claude Code, pas du modèle
    ident = m.get('id') if isinstance(m.get('id'), str) else None
    return {'reponse': {'id': ident, 'quand': quand, 'modele': modele[:64], **compte}}


def _ajouter(totaux: dict, r: dict) -> None:
    heure = (r['quand'] or '')[:13] or '?'                 # 2026-10-30T11 (UTC)
    case = totaux['heures'].setdefault(heure, {}).setdefault(r['modele'], [0, 0, 0, 0, 0])
    for i, nom in enumerate(COMPTEURS):
        case[i] += r[nom]
    case[4] += 1
    totaux['reponses'] += 1


def lire_la_suite(f: Path, suivi: dict | None) -> dict:
    """Le suivi d'un fichier, avancé jusqu'à sa dernière ligne complète."""
    st = f.stat()
    if suivi is None or suivi.get('ino') != st.st_ino or st.st_size < suivi.get('pos', 0):
        suivi = {'ino': st.st_ino, 'pos': 0, 'dernier_id': None, 'totaux': _vide()}
    if st.st_size == suivi['pos']:
        return suivi
    with open(f, 'rb') as fh:                             # ligne par ligne : un journal fait des centaines de Mo
        fh.seek(suivi['pos'])
        for ligne in fh:
            if not ligne.endswith(b'\n'):
                break                                      # une ligne en cours d'écriture
            suivi['pos'] += len(ligne)
            x = _extraire(ligne)
            if x is None:
                continue
            if 'compactage' in x:
                suivi['totaux']['compactages'].append(x['compactage'])
                continue
            r = x['reponse']
            if r['id'] is not None and r['id'] == suivi['dernier_id']:
                continue                                   # la même réponse, un autre bloc
            suivi['dernier_id'] = r['id']
            _ajouter(suivi['totaux'], r)
    return suivi


def relever(racine: Path, etat: dict | None) -> dict:
    """Le relevé avancé : chaque journal lu depuis où on s'était arrêté."""
    if not etat or etat.get('version') != VERSION:
        etat = {'version': VERSION, 'fichiers': {}}
    fichiers = {}
    for f, session, sous_agent in journaux(racine):
        cle = str(f)
        try:
            suivi = lire_la_suite(f, etat['fichiers'].get(cle))
        except OSError:
            continue                                       # parti entre-temps : on le laisse
        fichiers[cle] = {**suivi, 'session': session, 'sous_agent': sous_agent}
        if sous_agent:
            # La méta ne se relit que tant qu'on ne l'a pas : un sous-agent connu ne la change plus.
            avant = etat['fichiers'].get(cle) or {}
            fichiers[cle]['meta'] = avant.get('meta') or _meta(f)
    # Un journal effacé garde ses totaux : la dépense a eu lieu.
    for cle, suivi in etat['fichiers'].items():
        fichiers.setdefault(cle, suivi)
    return {'version': VERSION, 'fichiers': fichiers,
            'date': datetime.now(timezone.utc).isoformat(timespec='seconds')}


def _fusion(a: list, b: list) -> list:
    return [x + y for x, y in zip(a, b)]


def par_session(releve: dict) -> dict[str, dict]:
    """Les fichiers d'une même session (le principal, ses sous-agents) additionnés."""
    sessions: dict[str, dict] = {}
    for cle, suivi in releve.get('fichiers', {}).items():
        s = sessions.setdefault(suivi['session'], {'heures': {}, 'compactages': [], 'reponses': 0,
                                                   'sous_agents': 0, 'workers': []})
        t = suivi['totaux']
        s['reponses'] += t['reponses']
        s['compactages'] += t['compactages']
        s['sous_agents'] += 1 if suivi.get('sous_agent') else 0
        if suivi.get('sous_agent'):
            s['workers'].append((cle, suivi))
        for heure, modeles in t['heures'].items():
            for modele, case in modeles.items():
                h = s['heures'].setdefault(heure, {})
                h[modele] = _fusion(h.get(modele, [0, 0, 0, 0, 0]), case)
    return sessions


def _worker(cle: str, suivi: dict, depuis: str | None) -> dict | None:
    """Un sous-agent : sa méta, ses modèles vus, son total — sur les mêmes heures que sa session."""
    heures = {h: m for h, m in suivi['totaux']['heures'].items() if not depuis or h >= depuis[:13]}
    cases: dict[str, list] = {}
    for modeles in heures.values():
        for modele, case in modeles.items():
            cases[modele] = _fusion(cases.get(modele, [0, 0, 0, 0, 0]), case)
    if not cases:
        return None
    meta = suivi.get('meta') or {}
    ident = Path(cle).stem
    return {'id': ident[6:] if ident.startswith('agent-') else ident,
            'description': meta.get('description'), 'type': meta.get('type'),
            'modele_demande': meta.get('modele_demande'), 'modeles': sorted(cases),
            'total': _total(cases.values()), 'debut': min(heures), 'fin': max(heures)}


def _poids(t: dict) -> int:
    return t['entree'] + t['sortie'] + t['cache_cree'] + t['cache_lu']


def _total_liste(cases) -> list:
    t = [0, 0, 0, 0, 0]
    for c in cases:
        t = _fusion(t, c)
    return t


def _total(cases) -> dict:
    t = _total_liste(cases)
    return {**dict(zip(COMPTEURS, t[:4])), 'reponses': t[4]}


def resume(releve: dict, *, depuis: str | None = None, claims: dict[str, dict] | None = None) -> dict:
    """Ce que rend la route : par session, par jour, par projet — depuis une heure UTC (`AAAA-MM-JJTHH`)."""
    claims = claims or {}
    sessions, jours, projets = [], {}, {}
    for sid, s in par_session(releve).items():
        heures = {h: m for h, m in s['heures'].items() if not depuis or h >= depuis[:13]}
        compactages = [c for c in s['compactages'] if not depuis or (c['quand'] or '') >= depuis]
        if not heures and not compactages:
            continue
        par_modele: dict[str, list] = {}
        for modeles in heures.values():
            for modele, case in modeles.items():
                par_modele[modele] = _fusion(par_modele.get(modele, [0, 0, 0, 0, 0]), case)
        for h, modeles in heures.items():
            j = jours.setdefault(h[:10], [0, 0, 0, 0, 0])
            jours[h[:10]] = _fusion(j, _total_liste(modeles.values()))
        c = claims.get(sid) or {}
        total = _total(par_modele.values())
        # Un claim sans projet (les pilotes du brain d'avant la colonne) se range d'après son scope
        # (`pilote/brain` → `brain`) : seule une session SANS claim reste « sans projet ».
        projet = c.get('projet') or (c.get('scope') or '').rsplit('/', 1)[-1] or None
        p = projets.setdefault(projet or '', {'projet': projet, 'sessions': 0, **{k: 0 for k in COMPTEURS},
                                             'reponses': 0})
        p['sessions'] += 1
        for k in (*COMPTEURS, 'reponses'):
            p[k] += total[k]
        sessions.append({
            'agent_session': sid,
            'claim': c.get('claim'), 'projet': projet, 'scope': c.get('scope'), 'type': c.get('type'),
            'parent': c.get('parent'), 'autres_claims': c.get('autres_claims') or [],
            'debut': min(heures) if heures else None, 'fin': max(heures) if heures else None,
            'total': total,
            'par_modele': {m: _total([case]) for m, case in sorted(par_modele.items())},
            'compactages': sorted(compactages, key=lambda x: x['quand'] or ''),
            'sous_agents': s['sous_agents'],
            'workers': sorted(filter(None, (_worker(k, v, depuis) for k, v in s['workers'])),
                              key=lambda w: (-_poids(w['total']), w['id'])),
        })
    sessions.sort(key=lambda x: -(x['total']['entree'] + x['total']['sortie'] + x['total']['cache_cree']
                                  + x['total']['cache_lu']))
    return {
        'sessions': sessions,
        'par_jour': [{'jour': j, **_total([c])} for j, c in sorted(jours.items())],
        'par_projet': sorted(projets.values(), key=lambda p: -(p['entree'] + p['sortie'] + p['cache_cree']
                                                               + p['cache_lu'])),
        'releve_le': releve.get('date'),
    }


def _charger(chemin: Path) -> dict | None:
    try:
        return json.loads(chemin.read_text())
    except (OSError, ValueError):
        return None


def _ecrire(chemin: Path, releve: dict) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix('.tmp')
    tmp.write_text(json.dumps(releve, separators=(',', ':')))
    os.replace(tmp, chemin)


def etat(racine: Path | None = None, fichier: Path | None = None, *, periode: int = PERIODE) -> dict:
    """Le dernier relevé ; en relance un en tâche de fond s'il a plus de `periode` secondes."""
    racine = racine or racine_par_defaut()
    fichier = fichier or fichier_etat_par_defaut()
    with _VERROU:
        if _ETAT['releve'] is None:
            _ETAT['releve'] = _charger(fichier)
        vieux = _ETAT['t'] == 0.0 or time.monotonic() - _ETAT['t'] > periode
        if vieux and not _ETAT['en_cours']:
            _ETAT['en_cours'] = True
            avant = _ETAT['releve']

            def tourner():
                try:
                    r, err = relever(racine, avant), None
                    _ecrire(fichier, r)
                except Exception as exc:                    # noqa: BLE001 — dit, jamais avalé
                    r, err = None, f"{type(exc).__name__}: {exc}"
                with _VERROU:
                    if r is not None:
                        _ETAT['releve'] = r
                    _ETAT.update(en_cours=False, erreur=err, t=time.monotonic())
            threading.Thread(target=tourner, name='jetons-releve', daemon=True).start()
        return {'releve': _ETAT['releve'], 'releve_en_cours': _ETAT['en_cours'], 'erreur': _ETAT['erreur']}


# ── Les limites de l'abonnement ─────────────────────────────────────
#
# L'outil d'Omarchy (`omarchy-agent-usage-update`) demande lui-même à Anthropic où en sont la
# session (5 h) et la semaine, et l'écrit dans un fichier local. On n'en lit que trois choses :
# `limits` (libellé, pourcentage, remise à zéro), `tierLabel` (le forfait), `updatedAt`. Jamais
# d'identifiant, jamais d'appel au service : ce fichier, ou rien.

def fichier_limites_par_defaut() -> Path:
    etat = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local' / 'state')
    return Path(etat) / 'omarchy' / 'agents' / 'usage' / 'claude.json'


def limites(fichier: Path | None = None) -> dict:
    """`{forfait, mis_a_jour, limites: [{libelle, fraction, remise}]}` (`fraction` : 0,81 = 81 %) ;
    `{manque}` sans fichier lisible."""
    fichier = fichier or fichier_limites_par_defaut()
    try:
        brut = json.loads(fichier.read_text())
    except OSError:
        return {'manque': "l'outil d'Omarchy n'a rien écrit (omarchy-agent-usage-update)"}
    except ValueError:
        return {'manque': "le relevé d'Omarchy est illisible"}
    if not isinstance(brut, dict):
        return {'manque': "le relevé d'Omarchy est illisible"}
    texte = lambda v: v[:64] if isinstance(v, str) else None  # noqa: E731
    lignes = []
    for l in brut.get('limits') if isinstance(brut.get('limits'), list) else []:
        if not isinstance(l, dict):
            continue
        pct = l.get('percent')
        lignes.append({'libelle': texte(l.get('label')),
                       'fraction': float(pct) if isinstance(pct, (int, float)) and not isinstance(pct, bool) else None,
                       'remise': texte(l.get('resetsAt'))})
    return {'forfait': texte(brut.get('tierLabel')), 'mis_a_jour': texte(brut.get('updatedAt')), 'limites': lignes}

