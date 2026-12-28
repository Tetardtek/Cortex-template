#!/usr/bin/env python3
"""
brain-engine/server.py — Brain-as-a-Service BE-4
Expose la recherche sémantique via HTTP (FastAPI + uvicorn).

Usage :
  python3 brain-engine/server.py                  → port 7700 (défaut)
  BRAIN_PORT=8080 python3 brain-engine/server.py  → port custom
  BRAIN_BIND=0.0.0.0 python3 brain-engine/server.py → écoute le réseau (défaut : 127.0.0.1)

Tokens (MYSECRETS) :
  BRAIN_TOKEN_OWNER   → zones public + work + kernel  (toi, sessions locales)
  BRAIN_TOKEN_MCP     → zones public + work           (Claude via MCP)
  BRAIN_TOKEN_PUBLIC  → zone public seule             (bot, démo externe)
  BRAIN_TOKEN         → alias owner (compat BE-3)

Zones :
  public  → focus.md, wiki/, agents/, infrastructure/
  work    → todo/, projets/, handoffs/, workspace/
  kernel  → profil/, KERNEL.md, contexts/
  (private → jamais indexé — profil/capital.md, objectifs.md...)

Autorisation (BRAIN-072 — plus de paliers commerciaux) :
  check_auth(token) → role (_TOKEN_MAP) → scopes (_SCOPE_ACCESS)
  PUT /brain/{path} autorise PAR ZONE : invariant refuse, kernel exige le scope
  `kernel` plus un claim BSI ouvert, le reste exige `work` et respecte les locks.

Level 2 localhost trust (_is_localhost) :
  BSI endpoints → bypass auth depuis 127.0.0.1

Endpoints :
  GET  /health                       → statut + uptime + version
  GET  /state                        → env fondamental dérivé (systemd, pm2, git)
  GET  /boot                         → zones brain + queries initiales
  GET  /search?q=                    → RAG sémantique
  GET  /agents                       → liste agents disponibles
  GET  /workflows                    → ce qui avance en autonomie (palier b)
  GET  /visualize                    → coordonnées 3D UMAP
  PUT  /brain/{path}                 → écriture fichier brain + reindex
  POST /ambient/notify               → diffuse un évènement aux clients /ws
  GET  /bsi/claims                    → liste claims BSI (liste plate)
  GET  /bsi/claims?include_peers=true  → {claims, peers_injoignables} — un OBJET
  POST /bsi/claims                    → créer un claim BSI dans la base (`entree` : l'entrée de la file confiée, exigée avec `parent_sess`)
                                        un claim déjà ouvert est rendu tel quel, rien n'est écrit (`deja_ouvert`, `expires_at`)
  PATCH /bsi/claims/{sess_id}         → update claim (status, close, result)
  GET  /bsi/locks                     → liste locks actifs
  POST /bsi/locks                     → acquérir un lock fichier
  DELETE /bsi/locks/{filepath}        → libérer un lock fichier
  GET  /bsi/network                   → vue réseau BSI (peers + claims agrégés)
  WS   /ws                           → WebSocket temps réel

L'autorisation se lit dans chaque route : `check_auth` → scopes du RÔLE du porteur
(owner, mcp, public), plus la confiance localhost des routes BSI. Les étiquettes
[free]/[PRO] qui suivaient chaque route décrivaient les paliers commerciaux,
supprimés par BRAIN-072, et la route /tier n'existe plus.
"""

import os
import sys
import re
import time
import hashlib
import json
import logging
import http.client
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import shutil
import threading
import fcntl
import asyncio
from fastapi import FastAPI, Header, HTTPException, Query, Body, WebSocket, Request
from fastapi.responses import JSONResponse
from fastapi.websockets import WebSocketDisconnect

try:
    import yaml
    _YAML_AVAILABLE = True
except ImportError:
    _YAML_AVAILABLE = False

# Import moteur RAG depuis le même répertoire
sys.path.insert(0, str(Path(__file__).parent))
from rag import run_boot_queries, run_single_query
from search import RechercheIndisponible
from reveil_reserve import Reservations

# ── Config ─────────────────────────────────────────────────────────────────────

BRAIN_PORT = int(os.getenv('BRAIN_PORT') or 7700)


def adresse_ecoute() -> str:
    """L'adresse où le moteur écoute : la machine seule, sauf choix explicite.

    `BRAIN_BIND` (la même variable pour le MCP) choisit une autre adresse —
    `0.0.0.0` pour tout le réseau. Avant, `0.0.0.0` était écrit en dur et
    ouvrait le port au réseau local, quand tous les clients mesurés étaient
    locaux (tranché par l'owner le 7/10)."""
    return os.getenv('BRAIN_BIND') or '127.0.0.1'


# Zones accessibles par rôle
_SCOPE_ACCESS: dict[str, list[str]] = {
    'owner':  ['public', 'kernel', 'instance', 'satellite', 'work'],
    'mcp':    ['public', 'work', 'instance', 'satellite'],
    'public': ['public'],
}

# Résolution token → rôle (dernière valeur gagne si conflit)
_TOKEN_MAP: dict[str, str] = {}
for _env, _role in [
    ('BRAIN_TOKEN',        'owner'),   # compat BE-3 — alias owner
    ('BRAIN_TOKEN_OWNER',  'owner'),
    ('BRAIN_TOKEN_MCP',    'mcp'),
    ('BRAIN_TOKEN_PUBLIC', 'public'),
]:
    _val = os.getenv(_env)
    if _val:
        _TOKEN_MAP[_val] = _role

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('brain-engine')

# ── Rôles ──────────────────────────────────────────────────────────────────────
#
# BRAIN-072 : le TierGate est retiré. Ce qui disparaît, ce sont les PALIERS
# COMMERCIAUX (free / featured / pro / full) et leur validation réseau contre
# un service de validation distant — arrêté des deux côtés.
#
# Ce qui reste, et qu'il ne faut pas confondre : les RÔLES (`owner`, `mcp`,
# `public`) portés par `_TOKEN_MAP` et traduits en scopes par `_SCOPE_ACCESS`.
# C'est eux qui font tenir l'autorisation par zone de `brain_put`.
#
# Les deux chaînes coexistaient et se contredisaient : pour un même token,
# `check_auth` répondait `mcp` et l'ancien `get_tier_from_request` répondait
# `free`. La contradiction se règle par soustraction, pas par arbitrage.


def role_from_token(authorization: str | None) -> str:
    """Rôle du porteur, pour la trace d'audit. Jamais pour autoriser.

    L'autorisation passe par `check_auth` → scopes. Cette fonction ne sert qu'à
    savoir *qui* a écrit, ce qui rend une trace exploitable.
    """
    if not authorization or not authorization.startswith('Bearer '):
        return 'anonyme'
    token = authorization.removeprefix('Bearer ').strip()
    return _TOKEN_MAP.get(token, 'inconnu') if token else 'anonyme'


# Uptime tracking
_START_TIME: float = time.time()

# WebSocket clients
_ws_clients: list[WebSocket] = []

# Deux racines, une source : `racines.py`. BRAIN_ROOT est la DATA —
# reçue par la variable du même nom, sinon le parent du programme.
from racines import DONNEES as BRAIN_ROOT, PROGRAMME, CACHE as _CACHE, A_PART as _A_PART, annonce as _annonce_racines
# La frontière d'un verrou, écrite une fois dans le CORE.
from core.bsi import SESS_ID, VERROU_ACTIF
log.info(_annonce_racines())
DB_PATH    = Path(os.getenv('BRAIN_DB_PATH') or str(BRAIN_ROOT / 'brain.db'))
BRAIN_MODE = os.getenv('BRAIN_MODE') or 'owner'  # 'owner' (full) | 'prod' | 'satellite' (kernel en lecture) | 'template' (read-only) | 'demo' (vitrine)


def _readonly_guard():
    """Bloque les endpoints write/session en mode template ou demo."""
    if BRAIN_MODE in ('template', 'demo'):
        raise HTTPException(status_code=403, detail='not available on this instance')


app = FastAPI(title='Brain-as-a-Service', version='BE-4', docs_url='/api-docs')


class _SansJetonResteLocal:
    """Sans jeton configuré, le moteur ne répond qu'à la machine elle-même.

    La règle du MCP, tranchée par l'owner le 28/09. `check_auth` rend
    les trois zones à qui n'a pas de jeton quand aucun n'est configuré — l'état
    d'un fork neuf. Le moteur écoutait alors sur 0.0.0.0 : sans cette garde,
    toute machine du réseau local lisait le corpus et écrivait. Il écoute
    désormais sur 127.0.0.1 par défaut ; la garde reste, pour qui
    choisit une autre adresse (`BRAIN_BIND`). Elle couvre HTTP et WebSocket,
    fichiers servis compris ; avec des jetons, rien ne change.

    `X-Forwarded-For` présent = un proxy relaie quelqu'un d'autre : pas local
    (la règle de `_is_localhost`)."""

    _BOUCLE = ('127.0.0.1', '::1')

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] in ('http', 'websocket') and not _TOKEN_MAP:
            client = (scope.get('client') or ('',))[0]
            relaye = any(k == b'x-forwarded-for' for k, _ in scope.get('headers', []))
            if client not in self._BOUCLE or relaye:
                if scope['type'] == 'websocket':
                    await send({'type': 'websocket.close', 'code': 1008})
                    return
                await JSONResponse(status_code=403, content={
                    'detail': 'aucun jeton configuré : le moteur ne répond qu\'à la machine locale'
                })(scope, receive, send)
                return
        await self.app(scope, receive, send)


app.add_middleware(_SansJetonResteLocal)

# ── Montage brain-ui static (si build disponible) ────────────────────────────

# L'interface voyage avec le programme, pas avec la data.
_UI_DIST = PROGRAMME.parent / 'brain-ui' / 'dist'
if _UI_DIST.is_dir():
    from fastapi.staticfiles import StaticFiles
    app.mount('/ui', StaticFiles(directory=str(_UI_DIST), html=True), name='brain-ui')
    log.info('brain-ui monté sur /ui depuis %s', _UI_DIST)


# ── Level 2 — localhost frictionless ───────────────────────────────────────────

def _is_localhost(request: Request) -> bool:
    """True si la requête vient de localhost — Level 2 agents (frictionless).
    Si X-Forwarded-For présent → vient d'Apache proxy → pas localhost trust.
    """
    if request is None:
        return False
    if request.headers.get('x-forwarded-for'):
        return False
    client_host = request.client.host if request.client else ''
    result = client_host in ('127.0.0.1', '::1', 'localhost')
    if result:
        log.debug('level2 local bypass: %s', request.url.path)
    return result


# ── Auth ───────────────────────────────────────────────────────────────────────

def check_auth(authorization: str | None) -> list[str]:
    """
    Vérifie le header Authorization: Bearer <token>.
    Retourne la liste des scopes autorisés pour ce token.
    Si aucun token configuré : auth désactivée (dev local) → accès total.

    « Accès total » rendait `['public', 'work', 'kernel']` — la même liste
    recopiée que `/boot` portait avant d'être corrigée, et qui avait dérivé de
    la même façon : ni `instance` (projets/, focus.md) ni `satellite` (workspace/,
    handoffs/, learning/). `/search` sans jeton ne les voyait pas (audit du
    wiki, 29/09). Sans jeton, le middleware ne laisse passer que la machine
    elle-même : c'est l'owner, et il voit ce que `_SCOPE_ACCESS` lui déclare.
    """
    if not _TOKEN_MAP:
        return list(_SCOPE_ACCESS['owner'])  # dev local — accès total
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(status_code=401, detail='Authorization header requis')
    token = authorization.removeprefix('Bearer ').strip()
    role  = _TOKEN_MAP.get(token)
    if not role:
        raise HTTPException(status_code=403, detail='Token invalide')
    return _SCOPE_ACCESS[role]


# ── Routes ─────────────────────────────────────────────────────────────────────

@app.get('/health')
def health():
    """Sanity check — vérifie que le moteur répond."""
    uptime = int(time.time() - _START_TIME)
    try:
        import db as brain_db
        indexed = brain_db.count('embeddings', 'indexed = 1')
        result = {'status': 'ok', 'indexed': indexed, 'uptime': uptime}
        result.update(brain_db.info())
        return result
    except Exception as e:
        return JSONResponse(status_code=503, content={'status': 'error', 'detail': str(e), 'uptime': uptime})


# ── Docs — les pages de docs/, servies au dashboard ───────────────────────────────

@app.get('/docs')
def docs_list():
    """Les pages de docs/*.md, avec leur libellé, groupe et ordre déclarés.

    Chaque page les DÉCLARE dans son frontmatter (`label`, `groupe`, `ordre`).

    Une table de libellés vivait ici, devinée depuis le nom du fichier. Elle
    annonçait encore les vues par palier commercial — `vue-free`, `vue-pro`… —
    trois semaines après leur suppression, et renommer une page cassait sa place
    dans la barre latérale. La page dit elle-même où elle va."""
    docs_dir = BRAIN_ROOT / 'docs'
    if not docs_dir.is_dir():
        return {'docs': []}

    results = []
    for f in sorted(docs_dir.glob('*.md')):
        if f.name == 'README.md':
            continue
        meta = _doc_frontmatter(f)
        results.append({
            'name': f.stem,
            'label': str(meta.get('label') or f.stem.replace('-', ' ').capitalize()),
            'group': str(meta.get('groupe') or 'Guides'),
            'order': _ordre(meta.get('ordre')),
            'path': f'/docs/{f.name}',
            'size': f.stat().st_size,
            'modified': datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).isoformat(),
        })
    results.sort(key=lambda d: (d['order'], d['name']))
    return {'docs': results}


def _ordre(valeur) -> float:
    """`ordre: 3`, `ordre: "3"` ou `1.5` — un nombre ; le reste (absent, `true`) en fin."""
    if isinstance(valeur, bool):
        return 999
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return 999


def _doc_frontmatter(chemin: Path) -> dict:
    """Le frontmatter d'une page — `{}` s'il n'y en a pas ou s'il est illisible."""
    texte = chemin.read_text(encoding='utf-8')
    m = re.match(r'^---\n([\s\S]*?)\n---\n', texte)
    if not m or not _YAML_AVAILABLE:
        return {}
    try:
        meta = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}
    return meta if isinstance(meta, dict) else {}


@app.get('/docs/{filename}')
def docs_read(filename: str):
    """Retourne le contenu brut d'un fichier docs/*.md."""
    # Sécurité : pas de path traversal
    if '/' in filename or '..' in filename:
        raise HTTPException(status_code=400, detail='Nom de fichier invalide')
    target = BRAIN_ROOT / 'docs' / filename
    if not target.exists() or not target.suffix == '.md':
        raise HTTPException(status_code=404, detail=f'{filename} introuvable')
    content = target.read_text(encoding='utf-8')
    # Strip frontmatter
    content = re.sub(r'^---[\s\S]*?---\n*', '', content)
    return JSONResponse(content={'name': target.stem, 'content': content})


@app.get('/search')
def search(
    q:             str        = Query(..., description='Requête en langage naturel'),
    top:           int        = Query(5,   description='Nombre de résultats'),
    full:          bool       = Query(False, description='Chunks complets (défaut: compact)'),
    mode:          str        = Query('develop', description='develop | service (réservé)'),
    authorization: str | None = Header(None),
):
    scopes = check_auth(authorization)
    log.info('search q=%r top=%d full=%s scopes=%s', q, top, full, scopes)

    try:
        results = run_single_query(q, top_k=top, allowed_scopes=scopes)
    except RechercheIndisponible as panne:
        # 503, pas 200 vide : la recherche n'a pas eu lieu.
        raise HTTPException(status_code=503, detail=f"recherche indisponible — {panne}. {panne.conseil()}")

    return _format_results(results, full=full, mode=mode)


@app.get('/boot')
def boot(
    full:          bool       = Query(False, description='Chunks complets (défaut: compact)'),
    mode:          str        = Query('develop', description='develop | service (réservé)'),
    authorization: str | None = Header(None),
    request:       Request    = None,
):
    if _is_localhost(request):
        # ── Localhost EST l'owner, et l'owner voit ses cinq zones ─────
        #
        # Cette liste valait `['public', 'work', 'kernel']` — trois scopes sur
        # cinq, recopiés à la main à côté de `_SCOPE_ACCESS` qui les déclare.
        # Mesuré le 05/09 : le boot en local voyait **1 950 chunks sur 5 719**,
        # soit un tiers du brain. Manquaient `instance` — `focus.md`, `projets/`,
        # `PATHS.md`, `now.md` — et `satellite` — `toolkit/`, `todo/`,
        # `handoffs/`, `intentions/`, `learning/`.
        #
        # Ce n'est pas une restriction voulue : `role_from_token` et la docstring
        # de `brain_get` disent tous deux « localhost = owner ». C'est une
        # sixième déclaration du même fait, et elle avait dérivé des cinq autres.
        # On la dérive maintenant de la seule qui fait autorité.
        scopes = list(_SCOPE_ACCESS['owner'])
    else:
        scopes = check_auth(authorization)
    log.info('boot full=%s scopes=%s', full, scopes)

    try:
        results = run_boot_queries(allowed_scopes=scopes)
    except RechercheIndisponible as panne:
        raise HTTPException(status_code=503, detail=f"recherche indisponible — {panne}. {panne.conseil()}")

    return _format_results(results, full=full, mode=mode)


def _load_catalog(agents_dir: Path) -> dict:
    """
    Charge agents/CATALOG.yml — fichier GÉNÉRÉ depuis le frontmatter des agents
    (myeline/tools/agent_registry.py). Retourne
    {agent_id: {classification, distributable, description, hold}}.

    Le catalogue ne détient plus aucune donnée qui lui soit propre : il est
    dérivé, donc il ne peut pas diverger des fichiers qu'il décrit. L'ancien
    couple {tier, export} est supprimé — `tier` était une barrière commerciale
    (BRAIN-072), `export` un booléen maintenu à la main qui contredisait le
    frontmatter sur 22 des 73 entrées partagées.
    """
    catalog_path = agents_dir / 'CATALOG.yml'
    if not catalog_path.exists():
        return {}
    data = _load_yaml_file(catalog_path)
    if not data or not isinstance(data.get('agents'), list):
        return {}
    return {
        entry['id']: {
            'classification': entry.get('classification', 'programme'),
            'distributable':  bool(entry.get('distributable', True)),
            'description':    entry.get('description') or '',
            'hold':           entry.get('hold'),
        }
        for entry in data['agents']
        if isinstance(entry, dict) and 'id' in entry
    }


@app.get('/agents')
def agents_list(
    authorization: str | None = Header(None),
    request:       Request    = None,
):
    """Liste les agents, avec leur classification dérivée depuis agents/CATALOG.yml.

    Plus de filtrage par tier (BRAIN-072) : la liste est la même pour tous. Ce
    qu'un agent est — programme, privé ou état — se dérive de `scope` + `writer`,
    et `distributable` de sa classification plus l'absence de `hold`.
    """
    if not _is_localhost(request):
        check_auth(authorization)  # zones=['public'] — tout token valide suffit

    log.info('agents_list')

    agents_dir = BRAIN_ROOT / 'agents'
    tier_map   = _parse_agents_tier_map(agents_dir / 'AGENTS.md')
    catalog    = _load_catalog(agents_dir)
    result     = []

    for md_file in sorted(agents_dir.glob('*.md')):
        # Index et méta-fichiers (`_conventions`, gabarits) ne sont pas des agents.
        # Même règle que myeline/tools/agent_registry.py, sinon les deux divergent.
        if md_file.name == 'AGENTS.md' or md_file.stem.startswith('_'):
            continue
        fm = _parse_frontmatter(md_file)
        if not fm:
            continue
        agent_id = fm.get('name') or md_file.stem

        # Plus de filtrage par tier (BRAIN-072). Le catalogue étant généré depuis
        # ces mêmes fichiers, aucun agent ne peut en être absent : une entrée
        # manquante signale un catalogue périmé, pas un agent à cacher.
        cat_entry = catalog.get(agent_id)
        if cat_entry is None:
            log.warning('agent %s absent du CATALOG généré — régénérer', agent_id)
            cat_entry = {'classification': 'programme', 'distributable': True,
                         'description': '', 'hold': None}

        info  = tier_map.get(agent_id, {})
        brain = fm.get('brain', {}) if isinstance(fm.get('brain'), dict) else {}
        result.append({
            'id':             agent_id,
            'label':          agent_id,
            'classification': cat_entry['classification'],
            'distributable':  cat_entry['distributable'],
            'hold':           cat_entry['hold'],
            'status':         fm.get('status', 'active'),
            # Toujours une liste : `domain` est parfois une chaîne (« brain », trois agents le
            # 28/10), et l'interface, qui suit le contrat, ne lisait plus `coach`.
            'triggers':       _en_liste(brain.get('triggers') or fm.get('domain') or []),
            'scope':          brain.get('scope', 'project'),
            'created':        info.get('created', ''),
            'description':    cat_entry['description'] or fm.get('description', ''),
        })

    return result


def _en_liste(valeur) -> list:
    """Une valeur de frontmatter en liste : une chaîne seule devient une liste d'un élément."""
    if isinstance(valeur, (list, tuple)):
        return list(valeur)
    return [valeur] if valeur else []


def _source_d_un_fichier(chemin: Path) -> tuple[str, str]:
    """(source, chemin relatif au brain) : `agents/` est une vue de liens vers `noyau/agents/`
    et `instance/agents/` — on suit le lien pour dire où l'agent s'écrit vraiment."""
    reel = chemin.resolve()
    try:
        rel = reel.relative_to(BRAIN_ROOT.resolve()).as_posix()
    except ValueError:
        return 'programme', reel.name          # un programme installé à part (le paquet)
    return (rel.split('/', 1)[0] if '/' in rel else 'agents'), rel


@app.get('/agents/{agent_id}')
def agents_un(
    agent_id:      str,
    authorization: str | None = Header(None),
    request:       Request    = None,
):
    """Un agent : sa ligne de `/agents`, d'où il vient (`noyau`, `instance`, ou `assemblé` par
    `brain vue`), son contenu tel que la vue le montre, son complément d'instance, et
    `a_editer` : les VRAIS fichiers à modifier (jamais la vue assemblée, régénérée). Un
    identifiant n'est jamais un chemin : il se cherche dans la liste."""
    ligne = next((a for a in agents_list(authorization, request) if a['id'] == agent_id), None)
    if ligne is None:
        raise HTTPException(status_code=404, detail=f'agent inconnu : {agent_id}')
    agents_dir = BRAIN_ROOT / 'agents'
    fichier = None
    for md_file in sorted(agents_dir.glob('*.md')):
        if md_file.name == 'AGENTS.md' or md_file.stem.startswith('_'):
            continue
        fm = _parse_frontmatter(md_file)
        if fm and (fm.get('name') or md_file.stem) == agent_id:
            fichier = md_file
            break
    if fichier is None:
        raise HTTPException(status_code=404, detail=f'agent inconnu : {agent_id}')
    source, chemin = _source_d_un_fichier(fichier)
    # Un agent ASSEMBLÉ (`brain vue` : la base du noyau + un complément d'instance) est un
    # vrai fichier de la vue, régénéré : on ne l'édite jamais, on édite ses sources.
    base = BRAIN_ROOT / 'noyau' / 'agents' / f'{fichier.stem}.md'
    if not fichier.is_symlink() and base.is_file():
        source = 'assemblé'
    complement = None
    for c in (BRAIN_ROOT / 'instance' / 'agents' / f'{fichier.stem}.complement.md',
              agents_dir / f'{fichier.stem}.complement.md'):
        if c.is_file():
            c_source, c_chemin = _source_d_un_fichier(c)
            complement = {'source': c_source, 'chemin': c_chemin,
                          'contenu': c.read_text(encoding='utf-8')}
            break
    if source == 'assemblé':
        a_editer = [{'source': 'noyau', 'chemin': f'noyau/agents/{fichier.stem}.md'}]
    else:
        a_editer = [{'source': source, 'chemin': chemin}]
    if complement:
        a_editer.append({'source': complement['source'], 'chemin': complement['chemin']})
    return {**ligne, 'source': source, 'chemin': chemin,
            'contenu': fichier.read_text(encoding='utf-8'), 'complement': complement,
            'a_editer': a_editer}


# `GET /teams` — retirée le 2/10 : elle lisait `teams/*.yml`,
# des presets d'équipes de mars que rien n'appelait — ni brain-ui, ni le MCP, ni
# un script — et qui ne partaient pas au gabarit : chez un fork, une liste vide
# qui ne disait pas pourquoi. Les presets sont dans `teams/archive/`.


@app.get('/workflows')
def workflows_list(
    authorization: str | None = Header(None),
    request: Request = None,
):
    """Ce qui avance EN AUTONOMIE — le résumé du palier b (BRAIN-079).

    Réaffectée le 30/09 : elle rendait les claims portant
    un `workflow` ou un `satellite_type`, colonnes que rien n'écrit (0 sur 627,
    mesuré le 27/09) — donc toujours `[]`, alors que `brain_workflows` est un
    réflexe de début de session. Les « workflows actifs », depuis BRAIN-079, ce
    sont les passes du palier c : ce que `dev/autonome` porte, les PR qui
    attendent un verdict.

    Le moteur reste NEUTRE : la commande qui produit ce résumé se déclare dans
    la config locale (`BRAIN_RESUME_AUTONOMIE_CMD`, `.env.local`) et rend du
    JSON `{"projets": [...], "note": ...}` ; sans elle, le kanban livré avec le
    moteur (`doctor/kanban.py`). Sans source, ou si elle
    échoue, la route répond quand même — 200, `projets` vide, et la `note` dit
    pourquoi : un vide qui se tait se confond avec « rien n'avance ».
    """
    if _is_localhost(request):
        scopes = ['work', 'kernel', 'public']
    else:
        scopes = check_auth(authorization)
    if 'work' not in scopes:
        raise HTTPException(status_code=403, detail='Zone work requise')
    log.info('workflows_list scopes=%s', scopes)
    return _resume_autonomie()


def _resume_autonomie() -> dict:
    import shlex
    commande = (os.environ.get('BRAIN_RESUME_AUTONOMIE_CMD') or '').strip()
    # Sans déclaration, le kanban que le doctor livre avec le moteur, sur CE
    # brain — un brain installé n'a rien à écrire, ni à réécrire.
    livre = PROGRAMME / 'doctor' / 'kanban.py'
    if commande:
        argv = shlex.split(commande)
    elif livre.is_file():
        argv = [sys.executable, str(livre), 'resume', '--brain', str(BRAIN_ROOT), '--json']
    else:
        return {'projets': [], 'note': 'aucune source déclarée (BRAIN_RESUME_AUTONOMIE_CMD), '
                                       'ni kanban livré (brain-engine/doctor/)'}
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {'projets': [], 'note': f'la source ne répond pas ({type(exc).__name__})'}
    if r.returncode != 0:
        return {'projets': [], 'note': f'la source a échoué (sortie {r.returncode})'}
    try:
        donnees = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {'projets': [], 'note': 'la source ne rend pas de JSON lisible'}
    if not isinstance(donnees, dict) or not isinstance(donnees.get('projets'), list):
        return {'projets': [], 'note': 'la source ne rend pas {"projets": [...]}'}
    return {'projets': donnees['projets'], 'note': donnees.get('note')}


# `POST /workflows/create` — retirée le 30/09 (BRAIN-079) : elle ouvrait un claim
# portant la colonne `workflow`, que plus rien ne lit, et aucune interface ne
# l'appelait. Le lancement d'agents passe par le palier c.


def _as_utc(valeur):
    """Datetime naif de la base → aware UTC. Les colonnes du brain sont en UTC
    depuis la bascule du 02/09 ; sans le fuseau explicite, la comparaison retomberait sur
    l'heure locale et rendrait un ecart de deux heures."""
    if valeur is None:
        return None
    return valeur.replace(tzinfo=timezone.utc) if valeur.tzinfo is None else valeur


def _cache_generated_at(cache_path: Path):
    """Horodatage du cache viz, ou None s'il est illisible."""
    try:
        brut = __import__('json').loads(cache_path.read_text()).get('generated_at')
        return _as_utc(datetime.fromisoformat(brut)) if brut else None
    except Exception as exc:
        log.warning('visualize: horodatage du cache illisible (%s) — %s',
                    cache_path.name, exc)
        return None


def _cache_point_count(cache_path: Path):
    """Nombre de points que le cache viz porte, ou None s'il est illisible."""
    try:
        points = __import__('json').loads(cache_path.read_text()).get('points')
        return len(points) if isinstance(points, list) else None
    except Exception as exc:
        log.warning('visualize: cache illisible pour le comptage (%s) — %s',
                    cache_path.name, exc)
        return None


@app.get('/visualize')
def visualize(
    request:       Request,
    zone:          str       = Query('all'),
    force:         bool      = Query(False),
    authorization: str | None = Header(None),
):
    """Retourne les coordonnées 3D UMAP des embeddings brain. Cache JSON regénéré si stale."""
    # Les scopes viennent de l'authentification, plus d'un palier commercial.
    scopes = _SCOPE_ACCESS['owner'] if _is_localhost(request) else check_auth(authorization)

    # Le cache etait indexe par palier commercial. Il l'est desormais par
    # l'ensemble des scopes visibles — ce qui determine reellement le contenu.
    cache_key  = '-'.join(sorted(scopes)) or 'public'
    # `brain-engine/` de la data — ou `.cache/` quand le programme est à part : là,
    # `brain-engine/` est un lien vers le programme, qui ne s'écrit pas.
    cache_dir = _CACHE if _A_PART else BRAIN_ROOT / 'brain-engine'
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f'viz_cache_{cache_key}.json'

    import db as brain_db
    need_regen  = force or not cache_path.exists()
    index_maj   = None
    if not need_regen:
        # La peremption se lit dans la DONNEE, pas sur le systeme de fichiers.
        #
        # En sqlite, la comparaison portait sur le FICHIER de base, dont le mtime
        # bougeait a chaque ecriture. La migration Dolt a pointe la meme ligne
        # vers un REPERTOIRE, dont le mtime ne bouge pas quand Dolt ecrit dans ses
        # sous-dossiers : fige au 28 avril, il rendait `need_regen` definitivement
        # faux. Le signal etait mort sans que rien le dise — c'est ce qui a laisse
        # le cache du 24 mars etre servi cinq mois.
        row = brain_db.query_one('SELECT MAX(updated_at) m FROM embeddings')
        index_maj = row['m'] if row else None
        genere = _cache_generated_at(cache_path)
        if index_maj is not None and genere is not None:
            need_regen = _as_utc(index_maj) > genere
        elif index_maj is not None:
            # Cache sans horodatage lisible : on ne peut pas dater sa fraicheur,
            # donc on ne fait pas semblant.
            need_regen = True

        # Une SUPPRESSION n'avance pas MAX(updated_at) — le detecteur ne voyait
        # que les ecritures. La purge des chemins sortis du corpus a
        # retire 2 427 chunks d'un coup : sans ce second signal, le cache aurait
        # continue de tracer des points qui n'existent plus, et rien ne l'aurait
        # dit. On compare donc aussi le compte, sur le meme predicat que la
        # regeneration.
        if not need_regen:
            marques = ','.join('%s' for _ in scopes)
            ligne = brain_db.query_one(
                'SELECT COUNT(*) n FROM embeddings WHERE indexed = 1'
                f' AND `vector` IS NOT NULL AND scope IN ({marques})', tuple(scopes))
            attendu = int(ligne['n']) if ligne else None
            observe = _cache_point_count(cache_path)
            if attendu is not None and observe is not None and attendu != observe:
                log.info('visualize: cache a %s points, index a %s — regeneration',
                         observe, attendu)
                need_regen = True

    regen_error: str | None = None
    if need_regen:
        try:
            import struct as _struct
            import numpy as _np
            import umap as _umap

            if not brain_db.table_exists('embeddings'):
                raise HTTPException(status_code=503, detail='embeddings not indexed — run migrate.py')

            # `get_raw_connection()` etait refuse en mode Dolt : la regeneration
            # echouait a chaque appel depuis la migration, et la route servait le
            # cache du 24 mars en repondant 200. Elle passe par la couche commune.
            placeholders = ','.join('%s' for _ in scopes)
            rows = brain_db.query(
                'SELECT filepath, title, scope, `vector`, chunk_text FROM embeddings'
                f' WHERE indexed = 1 AND `vector` IS NOT NULL AND scope IN ({placeholders})',
                tuple(scopes)
            )
            if not rows:
                raise RuntimeError(f'aucun chunk indexe pour les scopes {sorted(scopes)}')

            vecs = [_struct.unpack(f'{len(r["vector"])//4}f', r['vector']) for r in rows]
            X    = _np.array(vecs, dtype=_np.float32)

            t0      = __import__('time').time()
            reducer = _umap.UMAP(n_components=3, n_neighbors=15, min_dist=0.1, random_state=42, verbose=False)
            coords  = reducer.fit_transform(X)
            elapsed = __import__('time').time() - t0

            points = [
                {
                    'id':      r['filepath'],
                    'path':    r['filepath'],
                    'zone':    r['scope'] or 'unknown',
                    'label':   r['title'] or Path(r['filepath']).stem,
                    'excerpt': (r['chunk_text'] or '')[:200],
                    'x': float(coords[i, 0]),
                    'y': float(coords[i, 1]),
                    'z': float(coords[i, 2]),
                }
                for i, r in enumerate(rows)
            ]
            cache_data = {
                'points':       points,
                'generated_at': datetime.now(timezone.utc).isoformat(),
                'cached':       False,
                'umap_params':  {'n_components': 3, 'n_neighbors': 15, 'min_dist': 0.1},
                'elapsed_s':    round(elapsed, 1),
            }
            cache_path.write_text(__import__('json').dumps(cache_data))
            log.info('visualize: cache regenerated %d points in %.1fs', len(points), elapsed)
        except Exception as exc:
            log.error('visualize regen failed: %s', exc)
            if not cache_path.exists():
                raise HTTPException(status_code=503, detail=f'UMAP generation failed: {exc}')
            # Le cache de repli est servi, mais la reponse le dit. Sans ce champ,
            # la vue Cosmos affichait des donnees de mars en se croyant fraiche.
            regen_error = str(exc)

    raw = __import__('json').loads(cache_path.read_text())
    points = raw.get('points', [])
    if zone != 'all':
        points = [p for p in points if p.get('zone') == zone]

    reponse = {**raw, 'points': points, 'cached': True}
    if index_maj is not None:
        reponse['index_updated_at'] = str(index_maj)
    if regen_error:
        # `stale` est ce qui manquait : la vue Cosmos affichait des positions du
        # 24 mars sans rien qui distingue « a jour » de « ce qu'on a pu sauver ».
        reponse['stale']       = True
        reponse['regen_error'] = regen_error
    return reponse


def _unites_systemd(run=subprocess.run) -> list[dict]:
    """Les unités utilisateur du brain (`brain-*`, `dolt-*`) et leur état.

    Le moteur, le MCP, la base, l'indexation et les sauvegardes tournent sous
    systemd (`brain-engine.sh install systemd`) : `/state` ne lisait que pm2,
    absent, et ne montrait donc aucun service (audit du wiki, 29/09).
    Lecture seule. Sans systemd utilisateur, une liste vide.
    """
    try:
        r = run(['systemctl', '--user', 'list-units', '--all', '--plain', '--no-legend',
                 'brain-*', 'dolt-*'], capture_output=True, text=True, timeout=5)
    except Exception as exc:
        log.warning('state systemd error: %s', exc)
        return []
    if r.returncode != 0:
        return []
    unites = []
    for ligne in r.stdout.splitlines():
        champs = ligne.split(None, 4)
        if len(champs) < 4 or champs[1] != 'loaded':
            continue
        unites.append({'name': champs[0], 'active': champs[2], 'sub': champs[3]})
    return unites


@app.get('/state')
def state_get(request: Request = None):
    """
    Environnement fondamental dérivé — Layer 2 uniquement.
    Unités systemd + pm2 s'il y en a + git version + ports. Jamais mis en
    cache, toujours frais.
    """
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail='Layer 2 only — localhost requis')

    # pm2 status
    pm2_procs = []
    try:
        result = subprocess.run(['pm2', 'jlist'], capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            for proc in json.loads(result.stdout):
                env = proc.get('pm2_env', {})
                pm2_procs.append({
                    'name':    proc.get('name', '?'),
                    'status':  env.get('status', 'unknown'),
                    'uptime':  env.get('pm_uptime'),
                    'restarts': env.get('restart_time', 0),
                })
    except Exception as exc:
        log.warning('state pm2 error: %s', exc)

    # Version brain (dernier commit)
    brain_version = ''
    try:
        r = subprocess.run(
            ['git', 'log', '-1', '--oneline'],
            capture_output=True, text=True, timeout=3, cwd=str(BRAIN_ROOT)
        )
        if r.returncode == 0:
            brain_version = r.stdout.strip()
    except Exception:
        pass

    import socket
    return {
        'hostname':      socket.gethostname(),
        'brain_version': brain_version,
        'systemd':       _unites_systemd(),
        'pm2':           pm2_procs,
        'ports': {
            'brain_engine': BRAIN_PORT,
            'brain_mcp':    int(os.getenv('BRAIN_MCP_PORT') or 7701),
        },
    }


# `GET /infra` et `GET /logs/{project}` sont retirés (29/09) : ils ne lisaient
# que pm2, absent quand le moteur tourne sous systemd, et `/infra` renvoyait une
# liste de services écrite en dur — Apache, Gitea — qui ne tournent pas chez un
# fork. Personne ne les appelait (ni brain-ui, ni le MCP, ni un script). L'état
# des services : `GET /state`, qui lit systemd.


# ── Zones d'écriture ───────────────────────────────────────────────────────────
# Synchronisé avec KERNEL.md (`preflight-check.sh`, qui en portait une copie,
# est archivé depuis le 30/09 — lisible dans `brain-archive`).

# Invariants : jamais écrits par l'API. CLAUDE.md exige une confirmation humaine
# explicite pour ces fichiers — une requête HTTP ne peut pas la fournir.
#
# Ces listes ne servent qu'au REPLI de `_write_zone` (`NIVEAUX.yml` absent ou
# illisible, `yaml` ou le CORE manquants). Elles recopient chaque entrée racine
# que `NIVEAUX.yml` met en zone kernel ou invariant, jamais moins : un repli
# plus permissif que la source laissait `noyau/`, `contexts/`, `docs/`… et
# `NIVEAUX.yml` lui-même s'écrire sans claim. Une entrée kernel ajoutée à
# `NIVEAUX.yml` se recopie ici, sinon `TestLeRepliDesZonesSuitNiveaux` rougit.
# `instance/`, `workspace/`, `projets/` restent libres : la surcharge et la donnée.
KERNEL_INVARIANT: frozenset[str] = frozenset({
    'KERNEL.md', 'CLAUDE.md', 'PATHS.md', 'brain-constitution.md', 'BRAIN-INDEX.md',
    'NIVEAUX.yml',
})

KERNEL_ZONE_PREFIXES: tuple[str, ...] = (
    'agents/', 'contexts/', 'docs/', 'gabarit/', 'noyau/', 'profil/', 'scripts/',
    'skills/', 'toolkit/', 'vie/', 'wiki/',
)
# `ARCHITECTURE.md` et `LICENSE.md` : la vitrine que le gabarit publie à sa racine,
# que le `NIVEAUX.yml` d'un fork déclare en programme. Cette source ne les déclare
# pas : c'est la synchro du gabarit qui les ajoute au `NIVEAUX.yml` rendu. Ce qui
# tient la copie alignée : `TestNiveauxDuGabarit`, qui rend le gabarit et joue ce
# repli, celui du rendu, contre chaque entrée kernel ou invariant du `NIVEAUX.yml`
# rendu. La copie reste en dur : un repli sert quand `NIVEAUX.yml` est illisible,
# il ne peut pas dépendre d'un fichier.
KERNEL_ZONE_FILES: frozenset[str] = frozenset({
    'brain-compose.yml', 'brain-compose.local.yml.example', 'kernel.lock', 'LICENSE',
    'MYSECRETS.example', 'README.md', 'ARCHITECTURE.md', 'LICENSE.md',
})


def _resolve_in_brain(path: str) -> Path:
    """Résout un chemin et garantit qu'il reste sous BRAIN_ROOT.

    `is_relative_to` compare les composants du chemin. Un `startswith` textuel
    acceptait un dossier frère partageant le préfixe — `…/Brain-evil` passait.
    """
    root   = BRAIN_ROOT.resolve()
    target = (root / path).resolve()
    if target != root and not target.is_relative_to(root):
        raise HTTPException(status_code=403, detail='path traversal interdit')
    return target


# ── Les zones viennent du CORE —, branché le 11/09 ─────────────────
#
# Ces trois listes écrites à la main — cinq invariants, trois préfixes, un
# fichier — décrivaient la même règle que `scripts/hooks/pre-commit-zone`, et
# les deux ne disaient pas la même chose. Mesuré sur les 792 fichiers suivis :
#
#     kernel pour le HOOK   306        kernel pour l'API   229
#     ecart 77, dans UN SEUL SENS — l'API etait strictement plus permissive
#
# `docs/`, `contexts/` (les manifests de session), `workflows/`, `teams/` et
# quatre fichiers racine étaient gardés au commit et pas à l'écriture HTTP. Et
# `NIVEAUX.yml` — le fichier qui GOUVERNE les zones — n'était pas invariant
# pour l'API, tandis que `CLAUDE.md` l'était sans exister à la racine.
#
# Les deux gardes dérivent désormais de la même source, `NIVEAUX.yml`, par le
# même code. Identiques par CONSTRUCTION, plus par vérification.
_ZONES_CACHE: dict = {}


def _declarations_niveaux() -> tuple[dict, dict]:
    """`NIVEAUX.yml` tel qu'il est écrit — rien n'est dérivé ici.

    Mis en cache sur (mtime, taille) : une écriture est rare, mais relire et
    parser le YAML à chaque `PUT` serait un coût gratuit. Le cache se périme
    quand le fichier change, pas après un délai — il ne sert que s'il peut
    prouver sa fraîcheur.
    """
    src = BRAIN_ROOT / 'NIVEAUX.yml'
    try:
        st = src.stat()
        cle = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}, {}
    if _ZONES_CACHE.get('cle') == cle:
        return _ZONES_CACHE['niveaux'], _ZONES_CACHE['exceptions']
    if not _YAML_AVAILABLE:
        return {}, {}
    try:
        d = yaml.safe_load(src.read_text(encoding='utf-8')) or {}
    except Exception as exc:                                   # noqa: BLE001
        log.warning('NIVEAUX.yml illisible (%s) — repli sur les listes en dur', exc)
        return {}, {}
    niveaux, exceptions = {}, {}
    for bloc in d.values():
        if not isinstance(bloc, dict):
            continue
        for nom, val in bloc.items():
            if isinstance(val, dict):
                if val.get('niveau'):
                    niveaux[nom] = val['niveau']
                if val.get('zone'):
                    exceptions[nom] = val['zone']
            elif val:
                niveaux[nom] = val
    _ZONES_CACHE.update(cle=cle, niveaux=niveaux, exceptions=exceptions)
    return niveaux, exceptions


def _write_zone(rel_path: str) -> str:
    """'invariant' | 'kernel' | 'libre' — dérivé du chemin, jamais déclaré.

    La dérivation vient de `core.zones`, qui REÇOIT ce que `NIVEAUX.yml`
    déclare. Le CORE ne connaît que deux zones — `kernel` et `instance` — et
    l'invariant est propre à cette porte : il ne dit pas « qui peut écrire »
    mais « personne, par l'API ». On l'obtient en interrogeant le CORE sur un
    registre réduit aux seuls invariants, plutôt qu'en recopiant sa règle du
    préfixe le plus long.

    Repli sur les listes en dur si `NIVEAUX.yml` ou le CORE sont indisponibles :
    une garde qui s'effondre parce qu'un paquet manque laisserait tout passer.
    """
    niveaux, exceptions = _declarations_niveaux()
    if niveaux:
        try:
            from core.zones import KERNEL, Registre
        except ImportError:
            pass
        else:
            invariants = Registre(
                niveaux={c: n for c, n in niveaux.items() if n == 'invariant'})
            if invariants.zone(rel_path) == KERNEL:
                return 'invariant'
            zone = Registre(niveaux=niveaux, exceptions=exceptions).zone(rel_path)
            return 'kernel' if zone == KERNEL else 'libre'

    # Repli — les listes en dur, conservées pour ça et pour rien d'autre. Elles
    # couvrent tout ce que `NIVEAUX.yml` met en kernel ou invariant.
    if rel_path in KERNEL_INVARIANT:
        return 'invariant'
    if rel_path in KERNEL_ZONE_FILES or rel_path.startswith(KERNEL_ZONE_PREFIXES):
        return 'kernel'
    return 'libre'


def _open_claims() -> list[dict]:
    """Claims BSI ouverts. Une lecture impossible refuse l'écriture, jamais l'inverse."""
    try:
        return brain_db.query(
            "SELECT sess_id, scope FROM claims WHERE status = 'open' ORDER BY opened_at DESC"
        )
    except Exception as exc:
        log.error('claims illisibles: %s', exc)
        raise HTTPException(status_code=503, detail='claims illisibles — écriture refusée')


def _foreign_lock(rel_path: str, holder: str | None) -> dict | None:
    """Lock actif tenu par quelqu'un d'autre, sur n'importe quelle machine du
    réseau, ou None."""
    try:
        rows = brain_db.verrous_du_reseau("filepath = %s", (rel_path,))
    except Exception as exc:
        log.error('locks illisibles: %s', exc)
        raise HTTPException(status_code=503, detail='locks illisibles — écriture refusée')
    return next((r for r in rows if r['holder'] != holder), None)


@app.get('/brain/{path:path}')
async def brain_get(
    request:       Request,
    path:          str,
    authorization: str | None = Header(None),
):
    """Lit un fichier brain. Localhost = owner, sinon auth requise.

    La zone privée (`embed.PRIVATE_PATHS` : `profil/identity/`, `vie/`…) ne se
    lit qu'en owner. Le reste suit les zones du rôle (`_SCOPE_ACCESS`), comme
    l'écriture. Jusqu'au 1/10, tout jeton valide — `mcp`, `public`
    — lisait tout `.md` : l'indexeur protégeait ces chemins, la lecture directe
    non. Une seule liste pour les deux, jugée sur le chemin RÉSOLU : un détour
    (`agents/../profil/identity/…`) ne la contourne pas.
    """
    owner = True
    scopes = _SCOPE_ACCESS['owner']
    if not _is_localhost(request):
        scopes = check_auth(authorization)  # jeton valide, ou 401/403
        # Le rôle lu dans `_TOKEN_MAP` après validation — pas `role_from_token`,
        # qui ne sert qu'à la trace et le dit.
        jeton = (authorization or '').removeprefix('Bearer ').strip()
        owner = not _TOKEN_MAP or _TOKEN_MAP.get(jeton) == 'owner'

    safe = _resolve_in_brain(path)
    if not owner:
        import embed
        rel = safe.relative_to(BRAIN_ROOT.resolve()).as_posix()
        if embed.is_private(rel):
            raise HTTPException(status_code=403, detail='zone privée — owner seulement')
        # Hors zone privée, la lecture suit les zones du rôle, comme l'écriture
        # (tranché le 1/10) : `public` → `public`, `mcp` → tout sauf `kernel`.
        if embed.resolve_scope(rel, BRAIN_ROOT) not in scopes:
            raise HTTPException(status_code=403, detail='zone hors de la portée du jeton')
    if not safe.exists() or not safe.is_file():
        raise HTTPException(status_code=404, detail=f'{path} introuvable')
    if not safe.suffix == '.md':
        raise HTTPException(status_code=403, detail='seuls les fichiers .md sont lisibles')

    content = safe.read_text(encoding='utf-8')
    return {'path': path, 'content': content, 'size': len(content)}


@app.put('/brain/{path:path}')
async def brain_put(
    request:       Request,
    path:          str,
    body:          dict       = Body(...),
    authorization: str | None = Header(None),
):
    """
    Écrit ou met à jour un document brain.

    L'écriture passe par les gardes que le brain possédait déjà mais que cette
    route ne consultait pas :

      invariant  KERNEL.md, NIVEAUX.yml, PATHS.md… → refus systématique
      kernel     le programme (noyau/, agents/, contexts/, docs/…), profil/,
                 scripts/ → claim BSI ouvert requis
      libre      le reste → lock BSI respecté

    La zone d'un chemin se dérive de `NIVEAUX.yml` (`_write_zone`) : ces lignes
    n'en donnent que des exemples, pas la liste.

    body: { content: str, sess_id?: str }  — ou en-tête `X-Brain-Session`.
    """
    _readonly_guard()
    scopes = check_auth(authorization)
    target = _resolve_in_brain(path)
    root   = BRAIN_ROOT.resolve()
    if target == root or target.is_dir():
        raise HTTPException(status_code=422, detail='chemin de fichier requis')
    rel  = str(target.relative_to(root))
    zone = _write_zone(rel)

    # 1. Les invariants ne s'écrivent pas par l'API — CLAUDE.md exige une
    #    confirmation humaine explicite, qu'une requête HTTP ne peut pas donner.
    if zone == 'invariant':
        raise HTTPException(
            status_code=403,
            detail=f'{rel} est un invariant kernel — édition humaine en session, jamais par l\'API',
        )

    # 1ter. Un satellite n'écrit pas le kernel. Sa posture le déclare
    #       (`kernel_write: false`) ; `serve.py` la lit et lance le moteur en
    #       `satellite`. Le refus vient du moteur, plus de la session qu'il
    #       restreint — et il passe avant le jeton, le claim et la base.
    if zone == 'kernel' and BRAIN_MODE == 'satellite':
        raise HTTPException(
            status_code=403,
            detail=f'instance satellite — la zone kernel s\'écrit sur le master, pas ici ({rel})',
        )

    # 1bis. Autorisation PAR ZONE, et non globale. Le rôle `mcp` a les scopes
    #       public/work/instance/satellite mais pas `kernel` : il peut donc
    #       écrire de la data, jamais le programme. C'est ce qui empêche l'agent
    #       qui écrit d'hériter des droits du système qu'il modifie.
    required_scope = 'kernel' if zone == 'kernel' else 'work'
    if required_scope not in scopes:
        raise HTTPException(
            status_code=403,
            detail=f'zone {zone} : scope `{required_scope}` requis pour écrire {rel}',
        )

    content = body.get('content', '')
    if not content:
        raise HTTPException(status_code=422, detail='content requis')

    sess_id = body.get('sess_id') or (request.headers.get('x-brain-session') if request else None)

    # 2. Zone kernel : un claim BSI ouvert est obligatoire. Pas de claim, pas
    #    d'écriture — c'est la discipline que le brain s'impose déjà au boot.
    if zone == 'kernel':
        claims = _open_claims()
        if not claims:
            raise HTTPException(
                status_code=409,
                detail=f'aucun claim BSI ouvert — écriture kernel refusée sur {rel}',
            )
        known = {c['sess_id']: (c['scope'] or '') for c in claims}
        if sess_id:
            if sess_id not in known:
                raise HTTPException(status_code=409, detail=f'claim {sess_id} non ouvert')
        elif len(known) > 1:
            raise HTTPException(
                status_code=409,
                detail=f'{len(known)} claims ouverts — préciser sess_id',
            )
        else:
            sess_id = next(iter(known))
        # Le scope reste informatif : son vocabulaire n'est pas normalisé
        # (« pilote/veille-repo » ne s'exprime pas en chemins). Tracé, pas opposé.
        log.info('brain_put kernel sess=%s scope=%r path=%s', sess_id, known[sess_id], rel)

    # 3. Un lock actif tenu par un autre bloque l'écriture, kernel ou non.
    lock = _foreign_lock(rel, sess_id)
    if lock:
        raise HTTPException(
            status_code=409,
            detail=f"lock détenu par {lock['holder']} jusqu'à {lock['expires_at']}",
        )

    # Écriture. Un fork `noyau: lecture` a son `noyau/` en lecture seule (posé par
    # `brain vue`) et un moteur qui écrit : le système de fichiers refuse, et la
    # route rendait une 500. Elle dit pourquoi, et où écrire.
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')
    except PermissionError:
        if rel.split('/', 1)[0] == 'noyau':
            raise HTTPException(
                status_code=403,
                detail=f'ce brain lit son noyau (noyau: lecture) — {rel} ne s\'écrit pas ici : '
                       f'écris dans instance/ (instance/{rel.split("/", 1)[1]}, ou un complément '
                       f'.complement.md) ; le noyau se reçoit par brain maj',
            )
        raise HTTPException(status_code=403,
                            detail=f'{rel} : écriture refusée par le système de fichiers')
    # Trace d'audit : sans identité de l'écrivain, on sait quoi a changé mais
    # pas qui l'a changé — la moitié inutile de l'information.
    writer = 'localhost' if _is_localhost(request) else role_from_token(authorization)
    log.info('brain_put zone=%s role=%s sess=%s path=%s (%d bytes)',
             zone, writer, sess_id or 'none', rel, len(content))

    # Signal reindex — par la FILE, plus par un sous-processus.
    #
    # Le defaut historique vaut d'etre garde en memoire : ceci pointait sur
    # `index.py` depuis le 17/03, un fichier qui n'a jamais existe. `Popen`
    # reussit (il fork), donc la route repondait `reindex: true` pendant que
    # l'enfant mourait sur un « can't open file ». Le cron de 6 h rattrapait
    # l'index, ce qui a masque la panne pendant six mois.
    #
    # La file rend ce defaut-la impossible : il n'y a plus de chemin a viser,
    # plus d'interpreteur a supposer, et un echec du worker se journalise au
    # lieu de mourir dans un processus que personne ne regarde.
    reindex_triggered = _demander_reindex(rel)

    # Broadcast WebSocket — les clients rechargent le point modifié
    await _broadcast({
        'type':    'brain:updated',
        'payload': {'path': path, 'reindex': reindex_triggered,
                    'zone': zone, 'sess_id': sess_id},
    })

    return {'ok': True, 'path': path, 'reindex': reindex_triggered}


# ── Ambient Brain ──────────────────────────────────────────────────────────────

@app.post('/ambient/notify')
async def ambient_notify(
    body:          dict       = Body(...),
    authorization: str | None = Header(None),
    request:       Request    = None,
):
    """Diffuse un évènement aux clients WebSocket — un compagnon de bureau qui écoute `/ws`, par exemple.

    Le nom vient du daemon Ambient, qui l'appelait le premier. Le daemon est
    archivé ; la route reste, c'est le canal par lequel le brain parle à ce qui
    écoute `/ws`.
    """
    _readonly_guard()
    if not _is_localhost(request):
        # La gate tier etait ici le seul controle pour le non-localhost : la
        # retirer sans rien mettre ouvrirait la route. Scope `work` requis.
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='zone work requise')
    event = {
        'type':    body.get('type', 'ambient:event'),
        'context': body.get('context', ''),
        'message': body.get('message', ''),
        'level':   body.get('level', 'info'),
        'ts':      body.get('ts', ''),
    }
    log.info('ambient_notify context=%s msg=%s', event['context'], event['message'])
    await _broadcast(event)
    return {'ok': True}


# ── WebSocket ──────────────────────────────────────────────────────────────────

@app.websocket('/ws')
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket temps réel — les événements BSI (claims, verrous) et ceux de `/ambient/notify`.

    La boucle locale passe ; le réseau montre un jeton, comme sur les autres
    routes. Mesuré le 30/09 : la route acceptait n'importe qui et lui
    rediffusait identifiants de session, scopes, chemins verrouillés et corps
    des `PATCH` de claims — à tout appareil du réseau local."""
    if not _is_localhost(websocket):
        # Un jeton valide ne suffit pas : ce qui est diffusé ici (signaux entiers, claims, file)
        # est ce que les routes `/bsi/…` ne rendent qu'à la zone `work`. Un jeton `public`
        # recevait par `/ws` ce que `GET /bsi/signals` lui refuse (relevé le 23/12).
        try:
            zones = check_auth(websocket.headers.get('authorization'))
        except HTTPException:
            zones = []
        if 'work' not in zones:
            await websocket.close(code=1008)
            return
    await websocket.accept()
    _ws_clients.append(websocket)
    try:
        while True:
            await websocket.receive_text()  # keepalive ping
    except WebSocketDisconnect:
        _ws_clients.remove(websocket)


async def _broadcast(payload: dict) -> None:
    """Broadcast JSON à tous les clients WebSocket connectés.

    Sauf un signal de brouillon (`sig-brouillon-…`), quel que soit le geste qui l'annonce (nouveau,
    accusé, suivi) : son message porte le numéro et la version d'un brouillon que seuls son auteur
    et ses invitées voient."""
    if str(payload.get('type') or '').startswith('bsi:signal:') \
            and str((payload.get('payload') or {}).get('sig_id') or '').startswith(PREFIXE_DES_BROUILLONS):
        return
    import json as _json
    dead = []
    for ws in list(_ws_clients):
        try:
            await ws.send_text(_json.dumps(payload))
        except Exception:
            dead.append(ws)
    for ws in dead:
        if ws in _ws_clients:
            _ws_clients.remove(ws)


# ── BSI endpoints (BRAIN-036) ────────────────────────────────────────────────

import db as brain_db

# ── BSI peers — chargement depuis brain-compose.local.yml ─────────────────

def _nom_de_la_machine() -> str:
    """Le nom de cette machine (`machine:` de brain-compose.local.yml), sinon `local`.

    Écrit une fois : `/bsi/claims` et `/bsi/network` portaient chacun sa copie du
    même bloc, et `/bsi/signals` comme `bsi:claim:open` en auraient fait quatre (28/10)."""
    compose_local = BRAIN_ROOT / 'brain-compose.local.yml'
    if compose_local.exists() and _YAML_AVAILABLE:
        try:
            with open(compose_local) as f:
                return (yaml.safe_load(f) or {}).get('machine', 'local')
        except Exception:
            pass
    return 'local'


def _load_peers() -> list[dict]:
    """Charge les peers actifs depuis brain-compose.local.yml."""
    compose_local = BRAIN_ROOT / 'brain-compose.local.yml'
    if not compose_local.exists():
        return []
    try:
        if _YAML_AVAILABLE:
            with open(compose_local) as f:
                data = yaml.safe_load(f) or {}
        else:
            return []
        peers = data.get('peers', {})
        return [
            {'name': name, 'url': p.get('url', '')}
            for name, p in peers.items()
            if isinstance(p, dict) and p.get('active', False)
        ]
    except Exception as exc:
        log.warning('peers load error: %s', exc)
        return []


def _noms_des_peers() -> list[str]:
    """Les noms de tous les peers déclarés, actifs ou non : une machine éteinte reste une
    machine connue."""
    compose_local = BRAIN_ROOT / 'brain-compose.local.yml'
    if not compose_local.exists() or not _YAML_AVAILABLE:
        return []
    try:
        with open(compose_local) as f:
            peers = (yaml.safe_load(f) or {}).get('peers') or {}
        return [nom for nom, p in peers.items() if isinstance(p, dict)]
    except Exception as exc:
        log.warning('peers load error: %s', exc)
        return []


def _fetch_peer_claims(peer_url: str, timeout: float = 2.0) -> list[dict] | None:
    """Claims d'un peer. `None` = injoignable ; `[]` = joignable, aucun claim.

    🔴 Cette fonction rendait `[]` dans les DEUX cas. `bsi_network` testait
    pourtant `if peer_claims is not None and isinstance(..., list)` pour
    décider `online` / `offline` : une liste vide passe les deux conditions,
    donc **la branche `offline` n'était atteignable par aucune valeur**.

    Un peer éteint s'affichait `online, claims_open: 0` — exactement comme un
    peer allumé sans session en cours. Les deux états les plus différents du
    réseau BSI se ressemblaient trait pour trait. Mesuré le 15/09 sur un peer
    pointé vers un port mort ; `laptop` est dans ce cas tous les jours.

    C'est le motif déjà écrit dans `collaboration.md` : *une métrique qui n'a
    jamais rien enregistré ressemble à une métrique à zéro.*

    Le `log.debug` devient `log.warning` : un peer déclaré `active` qui ne
    répond pas n'est pas un détail de mise au point.
    """
    try:
        req = urllib.request.Request(f"{peer_url.rstrip('/')}/bsi/claims")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            recu = json.loads(resp.read())
            # Un peer qui répond autre chose qu'une liste est aussi inutilisable
            # qu'un peer muet — et le dire `online` serait aussi faux.
            return recu if isinstance(recu, list) else None
    except Exception as exc:                                # noqa: BLE001
        log.warning('peer %s injoignable (%s: %s) — non consulté',
                    peer_url, type(exc).__name__, exc)
        return None

## _bsi_conn() supprimé — remplacé par brain_db.query/execute (db.py)


# ── Focus ─────────────────────────────────────────────────────────────────────

@app.get('/fiches')
def fiches_liste(
    projet:        str | None = Query(None),
    chantier:      str | None = Query(None),
    sections:      bool       = Query(False),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Les fiches du backlog, ouvertes et closes, lues dans leurs index générés.

    `?projet=` : un seul projet. Chaque fiche : `fiche`, `projet`, `titre`, `etat`
    (la cellule de l'index), `livree`, `en_pause`, `mandat` (la fiche numéro 0 d'un projet,
    marquée « ◆ » : ni ouverte ni livrée), `origine`. `?sections=true` : en plus,
    les sections convenues de chaque fiche (`sections`, `null` hors d'une fiche éclatée).
    Lues sur la branche de la forge du dépôt des fiches, pas dans sa copie.

    `?chantier=` : les fiches d'un chantier — celles de son projet (ou d'un sous-projet,
    `<chantier>-…`) et celles qu'une entrée de la file marquée de ce chantier porte. Chaque
    fiche ajoute `par` (`projet` ou `file`) et, par la file, `entree` (l'id de l'entrée).
    """
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import fiches_en_cours
    par_la_file = None
    if chantier:
        try:
            par_la_file = _file_du_moteur().fiches_du_chantier(chantier)
        except Exception as exc:                            # noqa: BLE001 — sans la file : le projet seul
            log.warning('fiches du chantier : la file ne se lit pas : %s', exc)
    return fiches_en_cours.toutes(BRAIN_ROOT, projet, avec_sections=sections,
                                  chantier=chantier, par_la_file=par_la_file)


@app.get('/fiches/{fiche}')
def fiches_une(
    fiche:         str,
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Une fiche, son texte (`texte: null` si elle n'est pas éclatée en fichier) et sa `version`.
    Un mandat rend en plus `le_mandat` (ses places et leur état)."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import fiches_en_cours
    trouvee = fiches_en_cours.corps(BRAIN_ROOT, fiche)
    if trouvee is None:
        raise HTTPException(status_code=404, detail=f'fiche inconnue : {fiche}')
    return _fiche_et_son_mandat(trouvee)


def _places_tenues() -> tuple[dict | None, object, dict]:
    """(les claims ouverts lus ici, « ce claim vit-il ailleurs ? », les reprises). Une lecture qui
    échoue ne fait pas tomber la fiche et ne ment pas : `None`, et les places nommées se disent
    `inconnue`. La posture de la machine se résout UNE fois par appel : illisible, on ne la
    redemande pas pour chaque place (elle peut lancer un processus). Les reprises :
    `{claim fermé: claim ouvert}` quand la même conversation (`agent_session`) a rouvert un claim —
    ce que le moteur atteste, jamais un nom qui se ressemble."""
    ouverts, reprises = None, {}
    try:
        bsi = _bsi_du_reseau()
        claims = bsi.ouverts()
        ouverts = {c.sess_id: {'projet': c.projet, 'client': c.client} for c in claims}
        for c in claims:
            if c.agent_session:
                for ancien in bsi.anciens_de_la_session(c.agent_session):
                    reprises.setdefault(ancien, c.sess_id)
    except Exception as exc:                                   # noqa: BLE001 — la fiche se lit quand même
        log.warning('mandat : claims ouverts illisibles (%s)', type(exc).__name__)
        if ouverts is None:
            reprises = {}
    posture = {'illisible': False}

    def ailleurs(sess_id: str) -> bool:
        if posture['illisible']:
            return True
        try:
            return not _claim_d_ici(sess_id)
        except Exception:                                      # noqa: BLE001 — on ne sait pas
            posture['illisible'] = True
            return True
    return ouverts, ailleurs, reprises


def _fiche_et_son_mandat(trouvee: dict) -> dict:
    """La fiche, sa `version` (l'empreinte de son TEXTE seul), et pour un mandat `le_mandat` : le
    livrable, ce qui bloque, le chantier qu'il sert (`sert`), les places et leur état calculé —
    et `servi_par`, les chantiers dont le mandat dit servir celui-ci (un seul niveau ; `null` :
    on n'a pas su les lire). Un en-tête
    mal formé ne cache pas la fiche : `le_mandat: null` et `mandat_illisible` dit pourquoi."""
    import fiches_en_cours
    texte = trouvee.get('texte')
    rendue = {**trouvee, 'version': fiches_en_cours.version(texte) if texte is not None else None}
    if not trouvee.get('mandat') or texte is None:
        return rendue
    try:                                                       # `null` : on n'a pas su le lire — pas « personne »
        rendue['servi_par'] = fiches_en_cours.servi_par(BRAIN_ROOT, trouvee['projet'])
    except Exception as exc:                                   # noqa: BLE001 — la fiche se lit quand même
        log.warning('mandat : chantiers servants illisibles (%s)', type(exc).__name__)
        rendue['servi_par'] = None
    try:
        mandat = fiches_en_cours.lire_mandat(texte)
    except fiches_en_cours.MandatRefuse as refus:
        return {**rendue, 'le_mandat': None, 'mandat_illisible': str(refus)}
    ouverts, ailleurs, reprises = _places_tenues()
    return {**rendue, 'le_mandat': fiches_en_cours.etat_des_places(
        mandat, trouvee['projet'], ouverts, ailleurs, reprises)}


@app.get('/fiches/mandat/forme')
def fiches_forme_d_un_mandat(
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Ce que CE moteur sait lire et composer d'un mandat : les champs d'une place, les rôles, les
    harnais qu'une place peut souhaiter, les états qu'il calcule. Un écran y prend ses menus, et
    n'envoie pas un champ que le moteur perdrait. Absente (404) : le moteur ne connaît pas les
    mandats."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import fiches_en_cours
    return {'champs_du_mandat': list(fiches_en_cours.CLES_DU_MANDAT),
            'champs_d_une_place': list(fiches_en_cours.CHAMPS_D_UNE_PLACE),
            'roles': list(fiches_en_cours.ROLES), 'harnais': list(fiches_en_cours.HARNAIS),
            'etats_d_une_place': list(fiches_en_cours.ETATS_D_UNE_PLACE)}


@app.post('/fiches/{fiche}/mandat/composer')
def fiches_composer_le_mandat(
    fiche:         str,
    body:          dict       = Body(...),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Le texte ENTIER d'une fiche de mandat avec les places qu'on lui propose — sans rien écrire.

    Corps : `version` (celle qu'on a lue) et `le_mandat` (`livrable`, `bloque`, `sert`, `places` —
    le même nom et la même forme que dans la lecture ; un `etat_de_la_place` reçu est ignoré ;
    `sert` absent ou `null` : la fiche garde le sien ; le projet de la fiche : refus). Rend
    `texte` et la `version` lue. Un écran compare ce texte à celui qu'il affiche, puis l'enregistre
    par le geste d'écriture d'une fiche. `issue` dit un refus, jamais la phrase : `perime` (409, la
    fiche a changé depuis la lecture), `refusee` (422, le mandat est mal formé, `detail` dit quoi).
    Rien n'est écrit dans tous les cas : `rien_ecrit: true`. Sous le garde du mode comme toute
    route qui n'est pas une lecture : c'est le premier pas d'une écriture."""
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import fiches_en_cours
    trouvee = fiches_en_cours.corps(BRAIN_ROOT, fiche)
    if trouvee is None or trouvee.get('texte') is None:
        raise HTTPException(status_code=404, detail=f'fiche inconnue : {fiche}')
    if not trouvee.get('mandat'):
        return JSONResponse(status_code=422, content={
            'issue': 'refusee', 'rien_ecrit': True, 'detail': "cette fiche n'est pas un mandat"})
    lue = fiches_en_cours.version(trouvee['texte'])
    if body.get('version') != lue:
        return JSONResponse(status_code=409, content={
            'issue': 'perime', 'rien_ecrit': True, 'version': lue,
            'detail': 'la fiche a changé depuis ta lecture — relis-la'})
    try:
        texte = fiches_en_cours.composer_mandat(trouvee['texte'], body.get('le_mandat'), trouvee['projet'])
    except fiches_en_cours.MandatRefuse as refus:
        return JSONResponse(status_code=422, content={
            'issue': 'refusee', 'rien_ecrit': True, 'detail': str(refus)})
    return {'fiche': fiche, 'texte': texte, 'version': lue, 'rien_ecrit': True}


@app.get('/focus')
def focus_generated(
    request:       Request     = None,
    authorization: str | None  = Header(None),
):
    """Le focus : le cap (à la main), les fiches en cours (calculées), la dernière session.

    Plus d'intentions depuis le 4/10 : un seul système, les fiches."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')

    result = {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'cap': None,
        'en_cours': [],
        'last_session': None,
    }

    # Cap (human file)
    cap_path = BRAIN_ROOT / 'brain' / 'cap.md'
    if cap_path.exists():
        try:
            content = cap_path.read_text(encoding='utf-8')
            # Strip header and comment lines
            lines = [l for l in content.split('\n')
                     if l.strip() and not l.startswith('#') and not l.startswith('>')]
            result['cap'] = '\n'.join(lines)
        except Exception:
            pass

    # Les fiches en cours — calculées des PR fusionnées, jamais déclarées
    try:
        import fiches_en_cours
        result['en_cours'] = fiches_en_cours.en_cours(BRAIN_ROOT, limite=5)
    except Exception as exc:
        log.warning('focus : les fiches en cours ne se calculent pas : %s', exc)

    # Last session from claims
    try:
        last = brain_db.query_one("""
            SELECT sess_id, type, project, opened_at, closed_at, duration_min, result, energy
            FROM claims WHERE status = 'closed'
            ORDER BY closed_at DESC LIMIT 1
        """)
        result['last_session'] = last
    except Exception:
        pass

    return result


# ── Intentions — retirées le 4/10 ─────────────────────────────────────
# `/intentions` et `/intentions/{id}` servaient la table `intentions`, que seules
# des consignes d'agents tenaient à jour. Le travail se suit dans les fiches, et
# « en cours » se calcule (`fiches_en_cours.py`, dans `/focus`). La table reste,
# gelée : son historique est dans Dolt.


# Ce que `GET /bsi/claims` AJOUTE à la ligne gardée d'un claim : des valeurs recalculées à
# chaque lecture, à partir d'autre chose que ce claim, et jamais écrites avec lui. Le moteur les
# DÉCLARE ici — le contrat commun compare deux lectures d'un claim, et ne tolère de différence
# que sur ce qui est nommé (`bsi.claim.fermeture-unique`, version 2). Une clé de plus posée par
# la route se déclare ici, avec ce dont elle est calculée : un essai refuse toute clé rendue
# qui n'est ni une colonne de la table ni une de celles-ci.
ANNOTATIONS_D_UN_CLAIM = {
    '_source': ("la machine qui tient le claim : le nom de la machine du moteur qui répond, ou la "
                "branche de la machine satellite dont la ligne vient — jamais une colonne du claim"),
    'contexte': ("ce que la session qui porte le claim a dit d'elle-même à ce moteur (remplissage, "
                 "« prête à compacter », battement du guetteur) : gardé en mémoire du processus, "
                 "absent tant qu'elle n'a rien dit, perdu à l'arrêt du moteur"),
    'guetteur_attendu_depuis': ("posée sur UN claim par session : le plus ancien de ses claims ouverts "
                                "sur cette machine — donc calculée d'après ses AUTRES claims ; sa valeur "
                                "est le plus récent de l'ouverture de ce claim et du démarrage du moteur"),
}


@app.get('/bsi/claims')
def bsi_claims_list(
    status:        str | None  = Query(None),
    include_peers: bool        = Query(False),
    request:       Request     = None,
    authorization: str | None  = Header(None),
):
    """Liste les claims BSI depuis la base.

    Deux formes de réponse, selon `include_peers` :

        sans le parametre   [ {claim}, {claim}, ... ]        une liste plate
        ?include_peers=true { "claims": [...],
                              "peers_injoignables": [...] }  un objet

    La seconde porte les peers qui n'ont pas répondu. Sans elle, un appelant ne
    distinguait pas « le laptop n'a aucune session » de « le laptop est
    éteint » — les deux rendaient les mêmes claims locaux, sans un mot.
    """
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')

    # Local claims — ceux de cette base, et ceux que chaque machine satellite a
    # ouverts sur SA branche (BRAIN-078) : chaque machine fait foi pour ses lignes.
    if status:
        local_claims = brain_db.claims_du_reseau("status = %s", (status,))
    else:
        local_claims = brain_db.claims_du_reseau()
    local_claims.sort(key=lambda c: c.get('opened_at') or '', reverse=True)

    # Tag local claims with instance
    machine_name = _nom_de_la_machine()

    for c in local_claims:
        c['_source'] = c.pop('_branche', None) or machine_name
        # Le remplissage du contexte de la session, et « prête à compacter » : en mémoire, dit
        # par sa status line et par elle-même ; absent tant qu'elle n'a rien dit.
        if c.get('sess_id') in _CONTEXTE:
            c['contexte'] = _CONTEXTE[c['sess_id']]
    _guetteurs_attendus(local_claims, machine_name)

    if not include_peers:
        return local_claims

    # Fetch peer claims
    #
    # `_fetch_peer_claims` rend `None` pour un peer injoignable, là où il
    # rendait `[]` — sans quoi la boucle ci-dessous itérerait sur `None`.
    #
    # 🔴 **La forme de la réponse change avec `include_peers`, et c'est voulu.**
    # Sans le paramètre, elle reste une liste plate : c'est le contrat que le
    # Dashboard, `_fetch_peer_claims` et les contrôles consomment, et rien ne
    # bouge pour eux.
    #
    # Avec, elle devient un objet qui porte AUSSI les peers muets. Une liste
    # plate n'avait pas de place pour « le laptop n'a pas répondu », et un
    # appelant ne distinguait donc pas « le laptop n'a aucune session » de
    # « le laptop est éteint » — les deux rendaient les mêmes claims locaux.
    #
    # Deux formes pour une route se défendent mal en général. Ici la raison
    # tient : `include_peers=true` ne pose pas la même question. Elle demande
    # l'état d'un RÉSEAU, pas d'une machine, et un réseau doit pouvoir répondre
    # « voici ce que j'ai, et voici qui n'a pas répondu ». Décidé le 16/09 par
    # L'owner, après audit : aucun appelant n'utilisait ce mode, donc la dette se
    # soldait sans casse — et ne pas la solder l'aurait laissée à celui qui
    # aurait écrit le premier appelant.
    all_claims = list(local_claims)
    injoignables = []
    for peer in _load_peers():
        peer_claims = _fetch_peer_claims(peer['url'])
        if peer_claims is None:
            injoignables.append(peer['name'])
            continue
        for c in peer_claims:
            c['_source'] = peer['name']
            if status and c.get('status') != status:
                continue
            all_claims.append(c)

    # `peers_injoignables` est toujours présent, même vide — pour la même raison
    # que dans `POST /bsi/locks` : un champ qui n'apparaît que dans le mauvais
    # cas oblige l'appelant à distinguer « absent parce que tout va bien » de
    # « absent parce que je parle à une vieille version ».
    return {'claims': all_claims, 'peers_injoignables': injoignables}


@app.get('/bsi/network')
def bsi_network(
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Vue réseau BSI — état de chaque peer + claims open agrégés."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')

    # Local
    local_open = brain_db.count('claims', "status = 'open'")
    local_total = brain_db.count('claims')

    machine_name = _nom_de_la_machine()

    nodes = [{
        'name': machine_name,
        'url': f'http://localhost:{BRAIN_PORT}',
        'status': 'online',
        'claims_open': local_open,
        'claims_total': local_total,
    }]

    # Peers
    for peer in _load_peers():
        peer_claims = _fetch_peer_claims(peer['url'])
        # Ce test était déjà écrit ainsi — il était simplement inatteignable :
        # `_fetch_peer_claims` rendait `[]` sur échec, et une liste vide passe
        # les deux conditions. La branche `offline` ci-dessous n'a jamais servi.
        # C'est la fonction qui a été corrigée, pas ce test : il disait la
        # bonne chose depuis le début, à une source qui ne savait pas répondre.
        if peer_claims is not None and isinstance(peer_claims, list):
            open_count = sum(1 for c in peer_claims if c.get('status') == 'open')
            nodes.append({
                'name': peer['name'],
                'url': peer['url'],
                'status': 'online',
                'claims_open': open_count,
                'claims_total': len(peer_claims),
            })
        else:
            nodes.append({
                'name': peer['name'],
                'url': peer['url'],
                'status': 'offline',
                'claims_open': 0,
                'claims_total': 0,
            })

    return {'nodes': nodes, 'peer_count': len(nodes)}


# ── La file de reindexation — ───────────────────────────────────────
#
# `PUT /brain/{path}` lancait `python3 embed.py --file` en sous-processus. Deux
# capacites declarees `core` en heritaient un mecanisme `sousproc`, et un CORE
# portable ne peut pas supposer un interpreteur et un fichier a un chemin.
#
# ⚠️ Le fork etait NON BLOQUANT, a dessein : la reindexation lit, decoupe, et
# fait un aller-retour vers Ollama par chunk. L'appeler en ligne dans la route
# rendrait `PUT` lent a proportion du fichier. Le remplacer par un import nu
# aurait donc corrige le mecanisme en cassant la latence.
#
# D'ou une FILE : la route depose un chemin et rend la main ; un worker unique
# la vide en appelant `embed.run()` **en bibliotheque**.
#
# Pourquoi `embed.run` et pas une reimplementation : c'est le MEME code que la
# passe complete. L'equivalence est acquise par construction, pas prouvee puis
# esperee — et `embed.py` porte la politique de corpus, qui appartient a
# l'instance. Le CORE, lui, calcule deja dedans depuis le branchement du 11/09
# (`core.indexation.par_sections`).
#
# Le worker est UNIQUE a dessein : deux reindexations concurrentes se
# disputeraient Ollama et la meme table. Et la file DEDOUBLONNE : dix ecritures
# du meme fichier avant que le worker ne se reveille valent une reindexation.

_FILE_REINDEX: asyncio.Queue | None = None
_REINDEX_EN_ATTENTE: set[str] = set()


async def _worker_reindex() -> None:
    """Vide la file, un fichier a la fois, hors du chemin de la requete."""
    assert _FILE_REINDEX is not None
    while True:
        rel = await _FILE_REINDEX.get()
        try:
            # `embed.run` ecrit sur stdout : on le detourne vers le journal,
            # sinon la sortie du serveur devient illisible et l'echec muet.
            import contextlib
            import io

            import embed
            tampon = io.StringIO()
            def _indexer():
                with contextlib.redirect_stdout(tampon):
                    embed.run(target_file=rel)
            # Bloquant par nature : dans un thread, pour ne pas figer la boucle
            # d'evenements pendant les appels a Ollama.
            await asyncio.to_thread(_indexer)
            sortie = tampon.getvalue().strip()
            log.info('reindex %s — %s', rel,
                     sortie.replace('\n', ' | ')[:300] or 'rien a faire')
        except Exception as exc:                           # noqa: BLE001
            # Une reindexation qui echoue ne doit pas tuer le worker : le
            # fichier suivant merite sa chance, et le cron rattrapera.
            log.error('reindex %s a echoue (%s: %s) — le cron rattrapera',
                      rel, type(exc).__name__, exc)
        finally:
            _REINDEX_EN_ATTENTE.discard(rel)
            _FILE_REINDEX.task_done()


def _demarrer_worker_reindex() -> None:
    """Cree la file et son worker, au premier besoin.

    Demarrage PARESSEUX, et non un `@app.on_event('startup')` — pour deux
    raisons mesurees le 11/09 :

    1. `on_event` est deprecie dans FastAPI ; le remplacant, `lifespan`, se
       passe a `FastAPI(...)`, donc trente lignes plus haut que ce worker.
    2. 🔴 `tools/parite_capacites.py` a REFUSE le decorateur : son extracteur
       de routes voyait `on_event` comme un verbe HTTP inconnu et s'est arrete
       net — « les routes qui l'utilisent ne sont ni comptees ni refusees :
       elles n'existent pour personne ». Il avait raison de ne pas deviner.

    Paresseux marche aussi hors serveur : un test qui appelle
    `_demander_reindex` obtient sa file sans monter de cycle de vie.
    """
    global _FILE_REINDEX
    if _FILE_REINDEX is not None:
        return
    _FILE_REINDEX = asyncio.Queue()
    asyncio.get_running_loop().create_task(_worker_reindex())
    log.info('file de reindexation prete — plus de sous-processus')


def _demander_reindex(rel: str) -> bool:
    """Depose un chemin dans la file. `False` si elle n'a pas pu etre creee.

    Rend `False` plutot que de lever : une reindexation manquee est rattrapee
    par le cron, une exception ferait echouer une ecriture DEJA FAITE sur le
    disque — on repondrait 500 pour un fichier correctement ecrit.
    """
    try:
        _demarrer_worker_reindex()
    except RuntimeError:                 # pas de boucle d'evenements ici
        log.error('reindex impossible hors boucle asyncio — %s', rel)
        return False
    if rel in _REINDEX_EN_ATTENTE:
        return True                      # deja en file : un passage suffit
    _REINDEX_EN_ATTENTE.add(rel)
    _FILE_REINDEX.put_nowait(rel)
    return True


def _deriver_session() -> None:
    """Fait naître la session avec le claim —,.

    Repris de `scripts/bsi-claim.sh`, où il vit depuis le 05/09, parce qu'une
    porte gouvernée doit produire le **même effet** que la porte qu'elle
    remplace. Sans lui, basculer le script sur cette route serait une perte.

    Rien ne planifie `migrate.py` — ni cron, ni timer, vérifié le 05/09. La
    table `sessions` ne se remplit qu'au moment où un claim s'ouvre.

    **Le claim est le point critique : s'il est écrit, la session peut
    attendre.** Un échec de dérivation ne fait donc pas échouer la requête — mais
    il se plaint. `migrate_sessions_backend` attrape ses propres erreurs et les
    imprime sur stdout, qu'on détourne : sans le ré-émetteur ci-dessous, un
    échec passerait inaperçu, exactement le défaut que ce mécanisme traque.
    """
    import contextlib
    import io
    try:
        import migrate
        tampon = io.StringIO()
        with contextlib.redirect_stdout(tampon):
            total = migrate.migrate_sessions_backend()
        if not total:
            sortie = tampon.getvalue().strip()
            if sortie:
                log.warning('derivation de session : %s', sortie)
    except Exception as exc:                               # noqa: BLE001
        log.error('session non dérivée (%s: %s) — `python3 brain-engine/'
                  'migrate.py` la rattrapera', type(exc).__name__, exc)


def _claim_deja_ouvert(sess_id: str, body: dict) -> dict | None:
    """La réponse d'une ouverture qui trouve le claim DÉJÀ ouvert — `None` sinon.

    Rien n'est écrit, rien n'est annoncé : ni l'échéance, ni l'ouverture, ni le
    scope ne bougent. La réponse rend ce que la base PORTE (`project`, `client`,
    `expires_at`) et dit ce qu'elle a fait de ce que l'appel transmettait — une
    identité ou une entrée demandée et jetée en silence ressemblerait à une
    identité ou à un lien enregistrés. Prolonger est un autre geste
    (`POST /bsi/claims/touch`).

    UNE lecture, filtrée sur l'état : demander « est-il ouvert ? » puis relire la ligne
    rendait `deja_ouvert` sur un claim fermé entre les deux (mesuré en relecture).
    """
    ligne = brain_db.depot().query_one(
        "SELECT * FROM claims WHERE sess_id = %s AND status = 'open'", (sess_id,))
    if ligne is None:
        return None
    transmise = body.get('agent_session') or None
    if transmise is None:
        identite = 'non transmise'
    elif ligne.get('agent_session') == transmise:
        identite = 'enregistree'
    else:
        identite = 'claim déjà ouvert : identité inchangée'
    echeance = ligne.get('expires_at')
    log.info('bsi_claims_create sess_id=%s deja_ouvert', sess_id)
    return {'ok': True, 'sess_id': sess_id, 'project': ligne.get('project'),
            'deja_ouvert': True,
            'expires_at': str(echeance) if echeance is not None else None,
            'overlap': [], 'identite': identite, 'client': ligne.get('client'),
            'entree': None,
            'executant': ('non demandé' if body.get('entree') is None
                          else 'claim déjà ouvert : lien inchangé')}


@app.post('/bsi/claims')
async def bsi_claims_create(
    body:          dict       = Body(...),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Crée un claim BSI dans la base."""
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'kernel' not in scopes:
            raise HTTPException(status_code=403, detail='Zone kernel requise (owner only)')

    sess_id = body.get('sess_id')
    if not sess_id:
        raise HTTPException(status_code=422, detail='sess_id requis')

    # ── La RÈGLE vient du CORE, le SCHÉMA reste à l'instance — ───────
    #
    # Branché le 11/09, une fois `myeline-core` installé en paquet. Cette route
    # écrivait sans rien vérifier : ni la forme de l'identifiant, ni le
    # chevauchement de scope, ni le projet. `scripts/bsi-claim.sh` le faisait,
    # elle non — deux portes sur la même table, deux comportements.
    #
    # `core.bsi` porte les trois, avec 39 garanties, et décide **exactement**
    # comme le shell : vérifié le 11/09 sur huit cas de conflit, le seul écart
    # (un `scope` NULL) étant impossible — la colonne est `NOT NULL`.
    #
    # Ce qui n'est PAS délégué : l'écriture elle-même. `core.bsi.ouvre()` écrit
    # dix colonnes, cette table en porte seize — `handoff_level`, `instance`,
    # `parent_sess`, `satellite_*`, `theme_branch` sont des notions de CETTE
    # installation, pas du programme. Les déléguer les ferait disparaître.
    #
    # C'est la frontière que Myéline sépare : le CORE dit **ce qui est permis**,
    # l'instance dit **ce qu'elle range**.
    from core.bsi import BSI, valide, projet_depuis_scope

    try:
        sess_id = valide(sess_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    scope = body.get('scope', '')
    zone  = body.get('zone')

    # Le verrou voit aussi les machines satellites (BRAIN-078).
    bsi = BSI(brain_db.depot(), ouverts_du_reseau=brain_db.ouverts_du_reseau)

    # Un identifiant qu'un claim FERMÉ (ou archivé) porte déjà : refusé. Le
    # `REPLACE INTO` plus bas l'écrasait sans un mot — résultat, durée,
    # filiation perdus. Continuer ce travail = un nouvel identifiant avec
    # `parent_sess` vers l'ancien. La règle est au CORE.
    refus = bsi.deja_utilise(sess_id)
    if refus is not None:
        raise HTTPException(status_code=409, detail=str(refus))

    # ── Un claim DÉJÀ ouvert se rend tel quel, sans rien écrire — ──
    #
    # Le `REPLACE INTO` réécrivait la ligne entière : rejouer la création d'un
    # claim prolongé à 36 h le ramenait à 24 h, à identifiant constant (mesuré
    # en relecture sur SQLite et sur Dolt). `BSI.ouvre` rend le claim
    # sans y toucher ; la route fait désormais de même, et le DIT
    # (`deja_ouvert`) avec ce que la base porte — pas ce que l'appel demandait.
    # Avant le verrou : un claim ne se bloque pas lui-même.
    deja = _claim_deja_ouvert(sess_id, body)
    if deja is not None:
        return deja

    bloquant = bsi.conflit(scope, zone or 'project')
    if bloquant is not None and bloquant.sess_id == sess_id:
        # Le verrou nomme CE claim : une ouverture concurrente du même identifiant est passée
        # entre le contrôle ci-dessus et lui (zone kernel, mesuré en relecture sur SQLite et
        # Dolt). On relit la base d'ICI : ouvert chez nous, il se rend ; s'il n'y est pas,
        # c'est un homonyme d'une autre machine, et le refus tient.
        deja = _claim_deja_ouvert(sess_id, body)
        if deja is not None:
            return deja
    if bloquant is not None:
        raise HTTPException(
            status_code=409,
            detail=f'scope verrouillé par {bloquant.sess_id} ({bloquant.scope}) '
                   f'— fermer ce claim, ou choisir un autre scope',
        )

    # ── Ce qui se chevauche sans bloquer, et qu'il faut DIRE — ───────
    #
    # `conflit()` répond « qui bloque » ; hors zone kernel il rend None, et la
    # route se taisait. `scripts/bsi-claim.sh`, lui, affichait
    # « ⚠️ SCOPE OVERLAP détecté » avec les deux identifiants.
    #
    # 🔴 Basculer le script sur cette route l'aurait donc fait **perdre
    # l'avertissement** — et aucune comparaison d'écritures ne l'aurait montré,
    # puisque les deux écrivent exactement la même ligne. Trouvé en relisant ce
    # que les deux portes DISENT, pas seulement ce qu'elles écrivent.
    chevauchements = [
        {'sess_id': c.sess_id, 'scope': c.scope}
        for c in bsi.recouvrements(scope) if c.sess_id != sess_id
    ]

    # Auto-extraction du projet (BRAIN-046 + BRAIN-047). La route ne l'écrivait
    # pas du tout : tout claim ouvert par HTTP arrivait sans projet.
    projet = projet_depuis_scope(scope, body.get('project'))

    # ── L'enum `handoff_level`, lu dans le schéma et jamais recopié ──────────
    #
    # Ajouté le 11/09 pour étape 4. `scripts/bsi-claim.sh` valide ce
    # niveau depuis le 05/09 ; la route, non. Or **MySQL comme Dolt avalent une
    # valeur hors enum en chaîne vide, sans erreur** — un claim ouvert par HTTP
    # avec un niveau fautif perdait son handoff en silence.
    #
    # L'enum se LIT dans la base plutôt que de se recopier ici : une règle
    # dupliquée dérive de sa source. Le coût est nul dans le cas nominal —
    # `handoff_level` est rarement passé, et sans lui on ne lit rien.
    handoff = body.get('handoff_level')
    if handoff is not None:
        try:
            col = brain_db.query("SHOW COLUMNS FROM claims LIKE 'handoff_level'")
            permis = re.findall(r"'([^']*)'", str(col[0]['Type'])) if col else []
        except Exception:                                  # noqa: BLE001
            permis = []
        if permis and handoff not in permis:
            raise HTTPException(
                status_code=422,
                detail=f'handoff_level invalide : {handoff!r} — attendu '
                       f'{" | ".join(permis)}. Une valeur hors enum est avalée '
                       f'en chaîne vide, sans erreur.',
            )
        if not permis:
            log.warning('enum handoff_level illisible — %r accepté sans contrôle',
                        handoff)

    # ── L'entrée de la file qu'on confie à ce claim — ─────────────
    #
    # Un pilote qui lance un worker lui confie l'entrée qu'il a prise : le moteur sait alors
    # qui travaille vraiment sur quoi (`GET /file` rend les exécutants de chaque entrée). Jugée
    # AVANT d'écrire le claim : une entrée inconnue (404), à venir (« prends-la d'abord »),
    # faite ou retirée (409) refuse l'ouverture — un worker lancé sur une entrée fausse
    # travaillerait relié à rien. La règle est au CORE (`File.confiable`).
    #
    # Et deux gardes au geste, dont le refus dit quoi faire : un worker (un
    # `parent_sess`) s'ouvre SUR une entrée (422 sans elle) ; et son pilote la TIENT — prise par
    # le claim parent, ou par un claim de la même session Claude Code (un pilote repris après
    # un plantage a un nouveau claim) — sinon 409. Une règle portée par la mémoire du modèle
    # dérive ; celle-ci se tient seule.
    entree_id = body.get('entree')
    parent = body.get('parent_sess') or None
    from core.file import entree_exigee
    _geste_de_file(lambda: entree_exigee(parent, entree_id))
    fichier = None
    if entree_id is not None:
        fichier = _file_du_moteur()
        siens = _claims_de_la_meme_session(parent) if parent else []
        _geste_de_file(lambda: fichier.confiable(entree_id, pilote=parent, claims_du_pilote=siens))

    now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    ttl_hours = body.get('ttl_hours', 4)

    # ── La session qui porte le claim — BRAIN-077, ─────────────────
    #
    # `agent_session` n'est écrit que si la base porte la colonne. Sinon le
    # claim s'ouvre comme avant, et la réponse le DIT (`identite`) : une
    # identité transmise et jetée en silence ressemblerait à une identité
    # enregistrée, et la fermeture croirait pouvoir s'y fier.
    agent_session = body.get('agent_session') or None
    if agent_session is None:
        identite = 'non transmise'
    elif bsi.porte_identite:
        identite = 'enregistree'
    else:
        identite, agent_session = 'base sans colonne agent_session', None
    col_identite = ', agent_session' if agent_session else ''
    val_identite = ', %s' if agent_session else ''

    # ── L'outil d'où elle est lancée — ─────────────────────────────
    #
    # `client` (`claude-code`, `codex`…) suit la règle de l'identité : écrit si la base porte
    # la colonne, sinon jeté — et la réponse dit ce qui a été gardé. Un CORE d'avant ne
    # connaît pas `porte_client` : rien n'est écrit.
    client = body.get('client') or None
    if client is not None and not isinstance(client, str):
        raise HTTPException(status_code=422, detail='client : un nom d\'outil (claude-code, codex…)')
    if client and not getattr(bsi, 'porte_client', False):
        client = None
    col_identite += ', client' if client else ''
    val_identite += ', %s' if client else ''

    # INSERT, plus REPLACE : l'absence vient d'être vérifiée, et une ouverture
    # concurrente du même identifiant doit échouer — pas écraser.
    #
    # L'écriture SEULE est sous le rattrapage ; son commit Dolt vient après, à part. Ensemble
    # (`commit_msg`), un journal qui tombait APRÈS l'insertion passait pour une ouverture
    # perdue : la route relisait sa propre ligne et répondait `deja_ouvert`, sans annonce ni
    # session — mesuré en relecture sur un Dolt jetable.
    try:
        brain_db.execute(f"""
        INSERT INTO claims
                (sess_id, type, scope, status, opened_at, handoff_level,
                 ttl_hours, expires_at, instance, parent_sess,
                 satellite_type, satellite_level, theme_branch, zone, mode, project,
                 story_angle{col_identite})
            VALUES (%s, %s, %s, %s, %s, %s, %s, DATE_ADD(%s, INTERVAL %s HOUR), %s, %s, %s, %s, %s, %s, %s, %s, %s{val_identite})
        """, (
            sess_id,
            body.get('type', 'work'),
            scope,
            body.get('status', 'open'),
            body.get('opened_at', now),
            body.get('handoff_level'),
            ttl_hours,
            body.get('opened_at', now), ttl_hours,
            body.get('instance'),
            body.get('parent_sess'),
            body.get('satellite_type'),
            body.get('satellite_level'),
            body.get('theme_branch'),
            zone,
            body.get('mode'),
            projet,
            # Dernière colonne que `bsi-claim.sh` écrivait et pas la route —
            # l'angle narratif de la session.
            body.get('story_angle'),
        ) + ((agent_session,) if agent_session else ()) + ((client,) if client else ()))
    except Exception:                                      # noqa: BLE001
        # L'INSERTION a levé — son commit n'est pas en cause, il vient après. Le cas attendu :
        # perdue contre une ouverture concurrente du même identifiant ; le claim existe, on
        # le rend. (Reste un cas non distingué : une réponse SQL perdue APRÈS une insertion
        # réussie relirait aussi sa propre ligne — non mesuré, dit en relecture.) S'il a été FERMÉ entre le contrôle et l'écriture, c'est
        # le refus de l'identifiant déjà utilisé. Toute autre panne remonte telle quelle.
        deja = _claim_deja_ouvert(sess_id, body)
        if deja is not None:
            return deja
        refus = bsi.deja_utilise(sess_id)
        if refus is not None:
            raise HTTPException(status_code=409, detail=str(refus))
        raise
    brain_db.journaliser(f'claim ouvert : {sess_id}', ['claims'])
    log.info('bsi_claims_create sess_id=%s', sess_id)

    # ── La session naît avec le claim ───────────────────────────────────────
    #
    # Rien ne planifie `migrate.py` — ni cron, ni timer, vérifié le 05/09. La
    # table `sessions` ne se remplit donc qu'au moment où un claim s'ouvre, et
    # `bsi-claim.sh` le fait depuis. La route, non : un claim ouvert par
    # HTTP ne faisait naître aucune session, et le contrôle « registres en base »
    # rougissait dessus.
    #
    # C'est le prérequis de la bascule du script : une porte
    # gouvernée doit produire le MÊME effet que la porte qu'elle remplace,
    # sinon la bascule est une perte.
    #
    # On appelle la dérivation de `migrate.py` plutôt que de recopier son
    # INSERT : elle porte le `CAST(handoff_level AS CHAR)` sans lequel Dolt
    # écrit l'index de l'enum au lieu de son littéral — ce défaut-là a déjà
    # coûté 118 `'1'` le 05/09.
    _deriver_session()

    # Le lien entrée → claim, une fois le claim écrit. Une base sans `file_executants` ouvre le
    # claim quand même et le DIT (`executant`) — comme l'identité : un lien demandé et jeté en
    # silence ressemblerait à un lien gardé.
    if fichier is None:
        executant = 'non demandé'
    else:
        from core.file import RefusDeFile, TablesAbsentes
        try:
            fichier.confier(entree_id, sess_id, pilote=parent, claims_du_pilote=siens)
            executant = 'enregistre'
            _noter_l_ancien_chemin(fichier, entree_id, sess_id, agent_session)
        except TablesAbsentes:
            executant = 'base sans la table file_executants'
        except RefusDeFile as exc:          # l'entrée a bougé entre le contrôle et l'écriture
            executant = f'non gardé : {exc}'
        log.info('bsi_claims_create sess_id=%s entree=%s executant=%s', sess_id, entree_id, executant)

    # L'événement porte ce qu'il faut pour AFFICHER la session sans relire la liste :
    # L'interface (R0, 28/10) la rangeait sous « machine non transmise », type deviné du
    # sess_id. Les trois premiers champs ne changent pas — le compagnon les lit.
    await _broadcast({
        'type': 'bsi:claim:open',
        'payload': {'sess_id': sess_id, 'scope': scope, 'status': 'open',
                    'type': body.get('type', 'work'), 'opened_at': body.get('opened_at', now),
                    'ttl_hours': ttl_hours, 'project': projet,
                    'parent_sess': body.get('parent_sess'), '_source': _nom_de_la_machine()},
    })

    # `overlap` est toujours présent, vide ou non : un champ qui n'apparaît que
    # parfois se lit mal, et l'appelant finit par ne plus le regarder.
    if fichier is not None:
        await _annoncer_la_file(fichier)
    return {'ok': True, 'sess_id': sess_id, 'project': projet,
            'deja_ouvert': False,
            'overlap': chevauchements, 'identite': identite, 'client': client,
            'entree': int(entree_id) if fichier is not None else None, 'executant': executant}


def _duree_du_claim(opened_at) -> int | None:
    """Minutes écoulées depuis l'ouverture — la métrique de BRAIN-046.

    Même calcul que `scripts/bsi-claim.sh:cmd_close`, et même précaution, pour
    la même raison mesurée le 22/08 : le backend rend un `datetime`, pas une
    chaîne. `strptime` levait alors `TypeError`, qu'un `except: pass` avalait —
    43 claims fermés, 43 sans durée, et rien ne le disait. On accepte donc les
    deux formes, et un échec se plaint.

    Les dates sont stockées en UTC ; un datetime naïf le sous-entend.
    """
    if not opened_at:
        return None
    try:
        if isinstance(opened_at, datetime):
            ouvert = opened_at
        else:
            ouvert = datetime.strptime(str(opened_at)[:19], '%Y-%m-%d %H:%M:%S')
        if ouvert.tzinfo is None:
            ouvert = ouvert.replace(tzinfo=timezone.utc)
        return max(1, int((datetime.now(timezone.utc) - ouvert).total_seconds() / 60))
    except (ValueError, TypeError) as err:
        log.warning('duree non calculee (%s: %s) — opened_at=%r',
                    type(err).__name__, err, opened_at)
        return None


# L'énergie de clôture a TROIS niveaux (BRAIN-046) — tranché par l'owner le
# 29/09. Rien ne le vérifiait : mesuré le même jour, une vingtaine de valeurs en
# base (« 5 », « high », « 4 », « haute », « 9 », « energized »…), aucune série
# comparable. `bsi-claim.sh` normalise de la même façon ; la route est l'autorité,
# pour tout écrivain qui ne passerait pas par le script.
_ENERGIES = {
    'high': 'high', 'h': 'high', 'haute': 'high', 'haut': 'high',
    'medium': 'medium', 'm': 'medium', 'moyenne': 'medium', 'moyen': 'medium',
    'low': 'low', 'l': 'low', 'basse': 'low', 'bas': 'low',
}


def _energie(valeur):
    """`high` / `medium` / `low`, ou None si absente — sinon 422."""
    if valeur is None:
        return None
    n = _ENERGIES.get(str(valeur).strip().lower())
    if n is None:
        raise HTTPException(
            status_code=422,
            detail=f"energy « {valeur} » refusée — trois niveaux : high / medium / low")
    return n


@app.patch('/bsi/claims/{sess_id}')
async def bsi_claims_update(
    sess_id:       str,
    body:          dict       = Body(...),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Met à jour un claim BSI (status, result, close).

    Enrichie le 15/09 pour : `cmd_open` est passé par le moteur le
    11/09, `cmd_close` non, et la route ne savait pas écrire ce qu'une
    fermeture porte. Mesuré avant de toucher quoi que ce soit, par
    `workspace/scratch/banc-bsi-claim/equivalence_close.py` :

        le script écrit   status, closed_at, result, duration_min,
                          energy, intention, tags, deliverables      8 champs
        la route écrivait status, closed_at                          2 champs
        perdus en basculant                                          6

    Les six manquants portent toute la métabolisation de fin de session
    (BRAIN-046). Basculer sans eux n'aurait rien levé : le claim se serait
    fermé correctement, et la métrique aurait disparu — exactement ce qui
    s'est produit le 22/08, 43 claims sur 43 sans durée.
    """
    # 🔴 Cette route était la SEULE des huit routes d'écriture à ne pas
    # appeler `_readonly_guard()` — mesuré le 15/09, 7 sur 8 l'avaient. Sans
    # conséquence sur une instance `prod`, où le garde laisse tout passer ;
    # sur un template ou une démo publiés, elle était la seule écriture
    # ouverte de tout le serveur.
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'kernel' not in scopes:
            raise HTTPException(status_code=403, detail='Zone kernel requise (owner only)')

    if 'energy' in body:
        body['energy'] = _energie(body['energy'])

    # `closed_at` reçu n'est JAMAIS écrit, sur aucun claim : le moteur date seul. Il n'est ni
    # un champ de fin (`CHAMPS_DE_FIN`) ni un champ retenu plus bas.
    if body.get('status') == 'closed':
        return await _fermer_un_claim(sess_id, body)

    # ── Hors fermeture ──────────────────────────────────────────────────────
    #
    # Un claim FERMÉ ne se réécrit plus par cette route : ni rouvert (`status`), ni son
    # résultat ni sa durée remplacés — mesuré en relecture le 24/12, neuf PATCH : fermé
    # → `status=open` → fermé rendait 200/200/200 et deux annonces. Les annotations
    # (`health_score`, `energy`, `tags`…) restent permises après coup : on protège le fait,
    # on n'interdit pas d'annoter. La condition est DANS l'écriture, pas seulement lue avant.
    existing = brain_db.query_one("SELECT sess_id, status FROM claims WHERE sess_id = %s", (sess_id,))
    if not existing:
        raise HTTPException(status_code=404, detail=f'Claim {sess_id} introuvable')
    # Seuls les champs RETENUS s'écrivent, se journalisent et s'annoncent : un `sess_id` glissé
    # dans le corps faisait annoncer la mise à jour d'un AUTRE claim que celui du chemin
    # (relevé en relecture, 24/12).
    retenus = {field: body[field] for field in (
        'status', 'health_score', 'context_at_close', 'result_status', 'result_json',
        'mode', 'result', 'duration_min', 'energy', 'intention', 'tags', 'deliverables') if field in body}
    updates, values = [f"{field} = %s" for field in retenus], list(retenus.values())
    if not updates:
        raise HTTPException(status_code=422, detail='Aucun champ à mettre à jour')
    du_fait = sorted(set(retenus) & set(CHAMPS_DU_FAIT))
    refus = HTTPException(
        status_code=409,
        detail=f"Claim {sess_id} fermé : {', '.join(du_fait)} ne se réécri"
               f"{'ven' if len(du_fait) > 1 else ''}t plus — une fermeture est un fait")
    if du_fait and existing.get('status') == 'closed':
        raise refus
    garde = " AND status <> 'closed'" if du_fait else ""
    try:
        brain_db.execute(f"UPDATE claims SET {', '.join(updates)} WHERE sess_id = %s{garde}",
                         tuple(values) + (sess_id,),
                         commit_msg=f'claim maj : {sess_id} ({", ".join(retenus)})')
    except Exception as exc:                                       # noqa: BLE001
        raise _ecriture_refusee(sess_id, retenus, exc) from exc
    if du_fait:
        # Fermé entre la lecture et l'écriture : la garde n'a rien laissé écrire. Relu, parce
        # que le compte des lignes ne se lit pas sur les deux stockages.
        apres = brain_db.query_one("SELECT status FROM claims WHERE sess_id = %s", (sess_id,))
        if apres and apres.get('status') == 'closed':
            raise refus
    log.info('bsi_claims_update sess_id=%s fields=%s', sess_id, list(retenus))
    await _broadcast({
        'type': f'bsi:claim:{retenus.get("status", "update")}',
        'payload': {**retenus, 'sess_id': sess_id},
    })
    return {'ok': True, 'sess_id': sess_id}


# Ce qu'une fermeture FIXE, et qu'on ne réécrit plus sur un claim fermé.
CHAMPS_DU_FAIT = ('status', 'result', 'duration_min')


def _ecriture_refusee(sess_id: str, champs: dict, exc: Exception) -> HTTPException:
    """Le 422 d'une valeur que la base refuse —, mesuré le 24/09 : une erreur de la
    base remontait en « 500 » sans un mot. 422 et non 500 : la donnée envoyée est refusée par
    le schéma, ce n'est pas une panne. Les longueurs sont jointes parce que « trop long » sans
    dire de combien fait perdre un quart d'heure.

    🔴 RIEN du message de la base ne sort, ni dans la réponse ni dans le journal : il recopie
    la valeur refusée, et `result` comme `intention` portent ce qu'une session a produit. Le
    masque d'avant (tout littéral long entre apostrophes) ne tenait pas : une apostrophe DANS
    la valeur le coupait, et Dolt cite sans guillemets fiables (mesuré en relecture
    sur Dolt 2.5.1, 24/12). On dit les champs et leurs longueurs, et le type de l'erreur.
    Ni « resté ouvert » : cette phrase servait aussi pour l'annotation d'un claim FERMÉ."""
    tailles = {k: len(v) for k, v in champs.items() if isinstance(v, str)}
    log.warning('bsi_claims_update REFUSE sess_id=%s champs=%s : %s', sess_id, tailles,
                type(exc.__cause__ or exc).__name__)
    # Où va la prose : `result` est une étiquette (55 claims mesurés, 45 caractères au plus
    # long). 26/09 : on garde la contrainte plutôt que d'élargir la colonne.
    indice = (" `result` est une etiquette (varchar 64) : la prose va dans"
              " `deliverables` ou `story_angle`, qui sont des `text`."
              if len(str(champs.get('result') or '')) > 64 else "")
    return HTTPException(
        status_code=422,
        detail=(f"ecriture refusee par la base. Longueurs envoyees : {tailles}. "
                f"Rien n'est ecrit pour {sess_id}.{indice}"))


def _auteur_de_la_fermeture(bsi, fermeture, body: dict) -> dict:
    """Ce qu'on dit de l'auteur d'une fermeture, et à qui.

    Aucune ligne, ou une ligne sans auteur (un claim fermé avant la table, un écrivain sans
    identité) : `inconnu` — jamais le titulaire par défaut. Un auteur connu n'est dit qu'à un
    appelant qui se RÉSOUT au registre : une session qui porte un claim ouvert, ou le
    titulaire du claim visé (qui vient de fermer son seul claim n'en a plus d'ouvert —
    relevé par Antigravity). Sinon `non_divulgue` : la boucle locale seule n'est pas un droit.

    ⚠️ `par` est déclaré, pas prouvé : le même filet que partout dans ce moteur, pas une
    barrière. Qui a le droit de savoir reste à régler."""
    if not fermeture.auteur:
        return {'genre': 'inconnu'}
    appelant = body.get('par') or body.get('agent_session')
    titulaire = (brain_db.query_one("SELECT agent_session FROM claims WHERE sess_id = %s",
                                    (fermeture.sess_id,)) or {}).get('agent_session') \
        if bsi.porte_identite else None
    if appelant and (bsi.claim_de_la_session(appelant) or appelant == titulaire):
        return {'genre': 'connu', 'claim': fermeture.auteur}
    return {'genre': 'non_divulgue'}


def _date_dite(valeur):
    """La date PERSISTÉE, dite comme `GET /bsi/claims` la rend — la valeur relue, encodée par
    le même chemin, sans la reformater : une réponse qui dirait une autre forme que la liste
    ferait deux dates pour un seul fait (le vérificateur du contrat compare les deux)."""
    from fastapi.encoders import jsonable_encoder
    return jsonable_encoder(valeur)


def _fermer_par_le_core(sess_id: str, *, demandeur=None, meme_si_autre=False, champs=None,
                        duree_min=None, **options):
    """`BSI.fermer`, puis le commit Dolt confiné aux deux tables quand CETTE tentative a fermé.
    Le seul passage vers la fermeture pour les routes de ce moteur."""
    from core.bsi import BSI, FERME
    bsi = BSI(brain_db.depot())
    fermeture = bsi.fermer(sess_id, demandeur=demandeur, meme_si_autre=meme_si_autre,
                           champs=champs, duree_min=duree_min, **options)
    if fermeture.issue == FERME and brain_db.BACKEND == 'dolt':
        try:
            brain_db._dolt_commit(f'bsi: claim ferme {sess_id}'
                                  + (f' ({fermeture.resultat})' if fermeture.resultat else ''),
                                  ['claims', 'claim_fermetures'] if fermeture.inscrite else ['claims'])
        except Exception as exc:                                   # noqa: BLE001
            # La fermeture est VALIDÉE : un commit d'historique manqué ne la défait pas, et ne
            # devient pas un échec rendu à l'appelant. Il se plaint.
            log.error('fermeture de %s validée, commit Dolt manqué : %s', sess_id, exc)
    return bsi, fermeture


async def _fermer_un_claim(sess_id: str, body: dict) -> dict:
    """La fermeture d'un claim par `PATCH … {status: closed}` — les formes du contrat commun
    (`bsi.claim.fermeture-unique`, celles du second moteur).

        fermé              200  ok, sess_id, duration_min, issue: ferme, closed_at
        déjà fermé         409  detail, issue: deja_ferme, closed_at, auteur_de_la_fermeture
        état incompatible  409  detail
        absent             404  detail
        entrée refusée     422  detail
        incident           503  detail, rien_ecrit — vrai : rien de CE geste n'est écrit, rejouable
                                si aucune tentative antérieure ne reste incertaine ;
                                faux : issue inconnue, relire avant de rejouer

    `rien_ecrit` est celui que le CORE a établi (`IncidentDeFermeture.rien_ecrit`), rendu tel
    quel à la racine — la règle commune des deux moteurs (`contrat/formes.yml`, `rien_ecrit`).

    Le moteur date seul. L'annonce part APRÈS la preuve, une fois, avec les valeurs PERSISTÉES ;
    rien pour un « déjà fermé », un refus ou un incident."""
    from core.bsi import (ABSENT, CHAMPS_DE_FIN, DEJA_FERME, FERME, ClaimDUneAutreSession,
                          EntreeRefusee, IdentifiantInvalide, IncidentDeFermeture)
    champs = {k: body[k] for k in CHAMPS_DE_FIN if k in body}
    try:
        bsi, f = _fermer_par_le_core(sess_id, demandeur=body.get('par'),
                                     meme_si_autre=bool(body.get('meme_si_autre')),
                                     champs=champs, duree_min=body.get('duration_min'))
    except ClaimDUneAutreSession as exc:
        raise HTTPException(
            status_code=409,
            detail=f"{sess_id} appartient à une autre session d'agent ({exc.sienne}) — le fermer "
                   f"d'ici fermerait le travail d'une session vivante. Levée : --pas-le-mien") from exc
    except EntreeRefusee as exc:
        raise _ecriture_refusee(sess_id, champs, exc) from exc
    except IncidentDeFermeture as exc:
        log.error('bsi_claims_update INCIDENT %s', exc)
        return JSONResponse(status_code=503, content={'detail': str(exc), 'rien_ecrit': exc.rien_ecrit})
    except IdentifiantInvalide as exc:
        raise HTTPException(status_code=404, detail=f'Claim {sess_id} introuvable') from exc

    if f.issue == ABSENT:
        raise HTTPException(status_code=404, detail=f'Claim {sess_id} introuvable')
    if f.issue == DEJA_FERME:
        return JSONResponse(status_code=409, content={
            'detail': f"Claim {sess_id} déjà closed — une fermeture ne se rejoue pas",
            'issue': 'deja_ferme', 'closed_at': _date_dite(f.ferme_le),
            'auteur_de_la_fermeture': _auteur_de_la_fermeture(bsi, f, body)})
    if f.issue != FERME:
        raise HTTPException(status_code=409,
                            detail=f"Claim {sess_id} déjà {f.etat} — une fermeture ne se rejoue pas")
    log.info('bsi_claims_update sess_id=%s ferme par=%s', sess_id, f.auteur)
    ferme_le = _date_dite(f.ferme_le)
    await _broadcast({
        'type': 'bsi:claim:closed',
        'payload': {'sess_id': sess_id, 'status': 'closed', 'result': f.resultat,
                    'closed_at': ferme_le, 'duration_min': f.duree_min},
    })
    return {'ok': True, 'sess_id': sess_id, 'duration_min': f.duree_min,
            'issue': 'ferme', 'closed_at': ferme_le}


def _instant_utc(valeur):
    """Une date de la base comme un INSTANT UTC, sans fuseau — ou `None` si elle est absente ou
    illisible. Lit ce que les deux stockages rendent ou gardent : une date (Dolt), ou un texte
    (SQLite) avec espace ou « T », avec ou sans « Z », avec ou sans décalage (« -02:00 »)."""
    if isinstance(valeur, datetime):
        return valeur.astimezone(timezone.utc).replace(tzinfo=None) if valeur.tzinfo else valeur
    if not valeur:
        return None
    try:
        lu = datetime.fromisoformat(str(valeur).strip().replace('Z', '+00:00').replace(' ', 'T', 1))
    except ValueError:
        return None
    return lu.astimezone(timezone.utc).replace(tzinfo=None) if lu.tzinfo else lu


# La durée qu'une session peut choisir au renouvellement de son claim, en heures. Une borne, pas
# une durée de vie : au-delà, on renouvelle de nouveau.
HEURES_CHOISIES_MAX = 48


@app.post('/bsi/claims/{sess_id}/echeance')
async def bsi_claims_echeance(
    sess_id:       str,
    body:          dict       = Body(default={}),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Une session choisit la prochaine échéance de SON claim (tranché de l'owner).

    `heures` : de 1 à `HEURES_CHOISIES_MAX`. `agent_session` : qui la demande — ce doit être la
    session du claim. Le TTL du claim ne change pas : c'est cette échéance-ci qui est posée, pas
    une règle pour la suite. Ni un mandat, ni une autorisation de plus.

    Une route À PART du signe de vie (`touch`), et non un champ de plus sur lui : un moteur d'avant
    ignorait ce champ, appliquait un signe de vie ordinaire et rendait un succès — la commande
    croyait avoir posé 36 h et en laissait 4 (reproduit en relecture). Ici, un moteur d'avant
    répond qu'il ne connaît pas la route, sans rien écrire.
    """
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'kernel' not in scopes:
            raise HTTPException(status_code=403, detail='Zone kernel requise (owner only)')
    body = body or {}
    agent = body.get('agent_session')
    heures = body.get('heures')
    if type(heures) is not int or not 1 <= heures <= HEURES_CHOISIES_MAX:
        raise HTTPException(status_code=422, detail=(
            f"echeance : `heures` est un entier de 1 à {HEURES_CHOISIES_MAX}"))
    if not isinstance(agent, str) or not agent:
        raise HTTPException(status_code=422, detail=(
            "echeance : dire qui la demande (agent_session) — on ne choisit que l'échéance de son "
            "propre claim"))
    from core.bsi import BSI
    if not BSI(brain_db.depot()).porte_identite:
        raise HTTPException(status_code=409, detail=(
            "echeance : cette base ne dit pas à quelle session appartient un claim — une "
            "durée choisie n'y est pas possible"))
    sien = brain_db.query(
        "SELECT sess_id, ttl_hours, agent_session FROM claims "
        "WHERE status = 'open' AND sess_id = %s", (sess_id,))
    if not sien:
        return {'ok': True, 'touches': [], 'detail': 'aucun claim ouvert à prolonger'}
    pas_le_sien = HTTPException(status_code=409, detail=(
        f"{sess_id} n'est pas rattaché à cette session d'agent (à une autre, ou à aucune) : on ne "
        "choisit que l'échéance de son propre claim — l'échéance demandée n'y est pas posée"))
    # Le titulaire se contrôle DÈS cette lecture, et pas seulement dans la condition d'écriture :
    # si le titulaire vient de poser la même durée dans la même seconde, un tiers verrait à la
    # relecture la valeur qu'il demandait sans l'avoir écrite (contre-exemple d'une relecture).
    if sien[0].get('agent_session') != agent:
        raise pas_le_sien
    # Le titulaire fait partie de la CONDITION d'écriture : entre la lecture ci-dessus et cette
    # ligne, le claim a pu être rattaché à une autre session ou fermé (reproduit en
    # relecture sur deux connexions). Et l'issue se RELIT avant d'annoncer : le nombre de lignes
    # ne dit rien sur Dolt, et un succès sur zéro ligne annonçait « open » un claim fermé.
    #
    # Ce qui se relit, c'est la VALEUR écrite, pas le titulaire : relire seulement à qui le claim
    # appartient ne prouve pas que CETTE écriture a eu lieu. Un rattachement entre l'écriture et
    # la relecture faisait dire « rien n'est changé » après avoir posé l'échéance, et l'inverse
    # faisait annoncer une échéance jamais écrite (vu en relecture, deux connexions). L'échéance
    # est donc calculée ici, à la seconde, et la réponse dit ce que la base en garde.
    echeance = (datetime.now(timezone.utc) + timedelta(hours=heures)).replace(tzinfo=None, microsecond=0)
    brain_db.execute(
        "UPDATE claims SET expires_at = %s "
        "WHERE status = 'open' AND sess_id = %s AND agent_session = %s",
        (echeance.strftime('%Y-%m-%d %H:%M:%S'), sess_id, agent))
    apres = brain_db.query(
        "SELECT status, agent_session, expires_at FROM claims WHERE sess_id = %s", (sess_id,))
    if not apres or apres[0].get('status') != 'open':
        return {'ok': True, 'touches': [], 'detail': 'aucun claim ouvert à prolonger'}
    if _instant_utc(apres[0].get('expires_at')) != echeance:
        # L'échéance du claim n'est pas celle demandée : l'écriture a été refusée (le claim n'était
        # pas le sien à cet instant), ou une autre l'a remplacée depuis. Jamais un succès.
        if apres[0].get('agent_session') != agent:
            raise pas_le_sien
        raise HTTPException(status_code=409, detail=(
            f"{sess_id} : l'échéance demandée n'est pas celle que le claim porte à la relecture "
            "(écriture refusée, ou remplacée entre-temps) — relire `brain sessions` avant de redemander"))
    log.info('bsi_claims_touch sess_id=%s heures=%d (choisies)', sess_id, heures)
    await _broadcast({'type': 'bsi:claim:touch', 'payload': {'sess_id': sess_id, 'status': 'open'}})
    reponse = {'ok': True, 'touches': [{'sess_id': sess_id, 'ttl_hours': sien[0]['ttl_hours'] or 4,
                                        'heures_choisies': heures}]}
    if apres[0].get('agent_session') != agent:
        # Le claim a changé de main avant la relecture. On dit ce qui se LIT — l'échéance est celle
        # demandée — sans prétendre savoir quelle écriture l'a posée.
        reponse['detail'] = ("le claim porte l'échéance demandée ; il est depuis rattaché à une "
                             "autre session")
    return reponse


@app.post('/bsi/claims/touch')
async def bsi_claims_touch(
    body:          dict       = Body(default={}),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Repousse l'expiration des claims ouverts — le signe de vie du BSI.

    étape 5. `cmd_touch` écrivait `expires_at` en direct ; c'est une
    **horloge**, et une horloge appartient à celui qui détient la base.

    Une route dédiée plutôt qu'un champ de plus sur `PATCH` : `touch` ne dit
    pas *« écris cette date »*, il dit *« je suis vivant »*. Laisser l'appelant
    calculer la date lui ferait porter une règle — `ttl_hours` du claim — qu'il
    n'a pas à connaître, et deux appelants la calculeraient tôt ou tard
    différemment.

    Le hook `post-commit` appelle à chaque commit, et la route repousse ce
    qu'on lui NOMME : un claim (`sess_id`), ou les claims d'une session d'agent
    (`agent_session`). Rien de nommé → 422.

    Jusqu'au 27/09, « rien de nommé » voulait dire « tous les claims ouverts » :
    le signe de vie d'une session servait à toutes, les mortes comprises — un
    claim abandonné depuis la veille n'expirait jamais tant qu'une autre session
    commitait. C'était juste avant qu'un claim connaisse sa session (BRAIN-077) ;
    depuis, on sait lequel est vivant.

    ⚠️ **Sans commit Dolt, délibérément**. Le working set est
    partagé et durable : la valeur est visible des autres processus tout de
    suite. Un commit par `touch` ajouterait 3,7 Ko à chaque commit git, pour un
    compteur.

    **Un signe de vie ne raccourcit jamais une échéance.** Le hook `post-commit`
    appelle à chaque commit : sans cette règle, le premier commit après un
    renouvellement de 24 h ramenait l'échéance à maintenant + TTL.
    """
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'kernel' not in scopes:
            raise HTTPException(status_code=403, detail='Zone kernel requise (owner only)')

    sess_id = (body or {}).get('sess_id')
    agent = (body or {}).get('agent_session')
    where, params = "status = 'open'", ()
    if sess_id:
        where += " AND sess_id = %s"
        params = (sess_id,)
    elif agent:
        where += " AND agent_session = %s"
        params = (agent,)
    else:
        raise HTTPException(
            status_code=422,
            detail="touch : nommer le claim (sess_id) ou la session (agent_session) "
                   "— un signe de vie ne vaut que pour celui qui le donne")

    if 'heures' in (body or {}):
        raise HTTPException(status_code=422, detail=(
            "touch : un signe de vie ne choisit pas de durée — POST /bsi/claims/{sess_id}/echeance"))

    ouverts = brain_db.query(
        f"SELECT sess_id, ttl_hours, expires_at FROM claims WHERE {where}", params)
    if not ouverts:
        return {'ok': True, 'touches': [], 'detail': 'aucun claim ouvert à prolonger'}

    # Jamais en arrière : l'échéance ne bouge que si maintenant + TTL la dépasse. La comparaison
    # se fait ICI, sur des instants UTC — pas en SQL : sur SQLite la colonne est du texte, et
    # « 2026-12-24T01:47:56Z » se range APRÈS « 2026-12-24 09:00:00 » ; un claim expiré ne se
    # prolongeait plus, un décalage horaire raccourcissait (vu en relecture).
    # Une échéance absente ou ILLISIBLE se repose : on ne garde pas ce qu'on ne sait pas lire.
    maintenant = datetime.now(timezone.utc).replace(tzinfo=None)
    for c in ouverts:
        echeance = _instant_utc(c.get('expires_at'))
        if echeance is not None and echeance >= maintenant + timedelta(hours=int(c.get('ttl_hours') or 4)):
            continue
        # … et l'écriture ne vaut que si l'échéance est ENCORE celle qu'on vient de lire : une durée
        # choisie posée entre cette lecture et cette ligne ne doit pas être écrasée par le TTL
        # (entrelacement relevé en relecture). Elle a bougé : on ne touche à rien.
        # La cible de l'appel reste dans la condition : un signe de vie donné par SESSION ne
        # prolonge pas un claim rattaché à une autre entre la lecture et l'écriture.
        lue = c.get('expires_at')
        if lue is None:
            brain_db.execute(
                "UPDATE claims SET expires_at = DATE_ADD(UTC_TIMESTAMP(), INTERVAL COALESCE(ttl_hours, 4) HOUR) "
                f"WHERE {where} AND sess_id = %s AND expires_at IS NULL", params + (c['sess_id'],))
        else:
            brain_db.execute(
                "UPDATE claims SET expires_at = DATE_ADD(UTC_TIMESTAMP(), INTERVAL COALESCE(ttl_hours, 4) HOUR) "
                f"WHERE {where} AND sess_id = %s AND expires_at = %s", params + (c['sess_id'], lue))

    # Ce qu'on DIT touché et ouvert est ce qui se RELIT ouvert après l'écriture — plus la liste
    # lue avant. Un claim fermé (ou rattaché ailleurs) entre cette lecture et l'écriture n'a pas
    # été prolongé, la condition de l'UPDATE y veille ; mais la réponse le rendait « touché » et
    # l'annonce le disait `open` APRÈS son `closed` — un client qui suit les annonces le
    # rouvrait à l'écran (mesuré en relecture sur Dolt, route et repli, 24/12).
    encore = {r['sess_id'] for r in brain_db.query(f"SELECT sess_id FROM claims WHERE {where}", params)}
    ouverts = [c for c in ouverts if c['sess_id'] in encore]

    log.info('bsi_claims_touch sess_id=%s agent=%s touches=%d',
             sess_id or '-', (agent or '-')[:8], len(ouverts))

    # L'échéance a bougé : le dire. Le compagnon ne relit la liste que sur
    # un `bsi:claim:*` — sans cet événement, il annonçait « EXPIRÉ » un claim
    # que ce `touch` venait de prolonger (5/10).
    for c in ouverts:
        await _broadcast({'type': 'bsi:claim:touch',
                          'payload': {'sess_id': c['sess_id'], 'status': 'open'}})

    return {'ok': True,
            'touches': [{'sess_id': c['sess_id'], 'ttl_hours': c['ttl_hours'] or 4}
                        for c in ouverts]}


@app.post('/bsi/claims/close-stale')
async def bsi_claims_close_stale(
    body:          dict       = Body(default={}),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Ferme les claims restés ouverts au-delà de leur expiration.

    étape 5. Une route dédiée, et non une boucle de `PATCH` côté
    appelant : le critère — *qu'est-ce qu'un claim oublié ?* — est une règle du
    BSI, pas une affaire de client. Deux clients qui la porteraient finiraient
    par ne pas fermer les mêmes claims.

    🔴 **L'UPDATE ferme EXACTEMENT ce que le SELECT a listé**, par `sess_id`.
    C'est la correction de : les deux requêtes portaient chacune leur
    critère temporel, le SELECT depuis l'EXPIRATION et l'UPDATE depuis
    l'OUVERTURE. Une session touchée il y a cinq minutes n'était pas listée et
    était fermée quand même. Fermer par identifiants supprime la divergence par
    construction — il n'y a plus deux critères à tenir d'accord.

    `min_hours` relève le seuil sans toucher au `ttl_hours` de chaque claim :
    l'appel manuel garde le TTL nominal, l'appel automatisé ne ferme que ce qui
    est certainement un oubli. **Une session longue n'est pas un oubli** — dix
    claims `pilote` de 9,6 h à 76,8 h ont été fermés à tort avant.
    """
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'kernel' not in scopes:
            raise HTTPException(status_code=403, detail='Zone kernel requise (owner only)')

    min_hours = (body or {}).get('min_hours')
    if min_hours is not None:
        try:
            min_hours = int(min_hours)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422,
                                detail=f'min_hours attend un entier, reçu : {min_hours!r}')
        seuil_sql, seuil_params = "%s", (min_hours,)
        seuil_txt = f'expiré depuis > {min_hours}h'
    else:
        seuil_sql, seuil_params = "COALESCE(ttl_hours, 4)", ()
        seuil_txt = 'expiré depuis > TTL du claim'

    # Qui ferme en lot ? Sans identité de session, sur la boucle locale, c'est l'owner par
    # absence — sauf la tâche quotidienne, qui porte son mandat et ne ferme que les vrais oublis.
    # Temps 1 : rien n'est refusé ; une fermeture en lot sans marque ni mandat est notée.
    if _is_localhost(request) and not (body or {}).get('agent_session'):
        oublis = min_hours is not None and min_hours >= HEURES_DU_MANDAT_DE_FERMETURE
        _owner_par_absence(request, MANDAT_FERMER_LES_OUBLIES if oublis else None)

    # Le temps se mesure depuis l'EXPIRATION, pas depuis l'ouverture :
    # `expires_at` est repoussé par `touch` à chaque commit, ce qui en fait un
    # signe de vie. Mesurer depuis `opened_at` ne pourrait que grandir.
    stale = brain_db.query(f"""
        SELECT sess_id, expires_at, TIMESTAMPDIFF(MINUTE, opened_at, UTC_TIMESTAMP()) AS age_min
        FROM claims
        WHERE status = 'open'
          AND TIMESTAMPDIFF(HOUR,
                COALESCE(expires_at,
                         DATE_ADD(opened_at, INTERVAL COALESCE(ttl_hours,4) HOUR)),
                UTC_TIMESTAMP()) > {seuil_sql}
    """, seuil_params)

    if not stale:
        return {'ok': True, 'fermes': [], 'seuil': seuil_txt}

    # Chaque claim par LA fonction de fermeture du CORE — sa transaction, son geste, sans auteur
    # (personne n'agit : le temps a passé). Plus d'UPDATE en lot : il fermait sans rien inscrire,
    # et la fermeture « écrite une fois » ne tenait que pour la route.
    #
    # `si_expire_le` : l'échéance LUE en choisissant le claim est dans l'écriture. Un signe de
    # vie entre le choix et l'écriture, et rien n'est écrit — le claim n'est pas fermé pour une
    # péremption qui n'est plus vraie. L'âge rendu reste celui de la liste.
    from core.bsi import FERME, EntreeRefusee, IdentifiantInvalide, IncidentDeFermeture
    fermes, ecartes = [], []
    for c in stale:
        try:
            _, f = _fermer_par_le_core(c['sess_id'], champs={'result': 'stale-auto-closed'},
                                       duree_min=c['age_min'], meme_si_autre=True,
                                       si_expire_le=c.get('expires_at'))
        except (IncidentDeFermeture, EntreeRefusee, IdentifiantInvalide) as exc:
            # Un vieux claim dont l'identifiant n'a pas la forme d'aujourd'hui ne casse pas le
            # lot : il est dit, les autres se ferment (relevé par Antigravity).
            log.error('close-stale : %s', exc)
            ecartes.append({'sess_id': c['sess_id'], 'issue': 'incident'})
            continue
        if f.issue != FERME:
            # Fermé proprement par un autre, ranimé, mis en pause : on ne le compte pas fermé
            # par ce passage, et on le dit — avant, l'écart ne se voyait qu'en SQLite.
            ecartes.append({'sess_id': c['sess_id'], 'issue': f.issue})
            continue
        fermes.append({'sess_id': c['sess_id'], 'age_min': c['age_min']})
        await _broadcast({'type': 'bsi:claim:closed',
                          'payload': {'sess_id': c['sess_id'], 'status': 'closed',
                                      'result': f.resultat, 'closed_at': _date_dite(f.ferme_le),
                                      'duration_min': f.duree_min}})
    if ecartes:
        log.warning('close-stale : %d claim(s) liste(s), %d ferme(s) — %s', len(stale), len(fermes), ecartes)
    log.info('bsi_claims_close_stale fermes=%d seuil=%s', len(fermes), seuil_txt)
    return {'ok': True, 'seuil': seuil_txt, 'fermes': fermes,
            **({'non_fermes': ecartes} if ecartes else {})}


# ── Les signaux — lus par le CORE, servis à l'interface (28/10) ──────────────────
#
# La lecture et la règle de l'orphelin vivent dans `core.bsi` : la route n'en est
# qu'une porte, comme `bsi-signal.sh inbox`. Même forme que `/bsi/claims` — une
# liste plate, ou `{signals, peers_injoignables}` avec `include_peers` — pour qu'un
# client n'apprenne qu'une seule forme. Écrire et accuser restent au script.

def _iso(valeur):
    """Une date comme `/bsi/claims` la rend (`2026-10-28T08:05:12`) — et lisible par
    `json.dumps`, que `_broadcast` utilise : un `datetime` brut y lèverait, et le
    client serait retiré comme s'il était mort."""
    return valeur.isoformat() if isinstance(valeur, datetime) else valeur


def _signal_en_json(g) -> dict:
    return {'sig_id': g.sig_id, 'from_sess': g.de, 'to_sess': g.pour, 'type': g.type,
            'projet': g.projet, 'payload': g.message, 'state': g.etat,
            'created_at': _iso(g.cree_le), 'delivered_at': _iso(g.livre_le),
            'orphelin': g.orphelin, '_source': _nom_de_la_machine(),
            # Adressé à un claim fermé que la même session a rouvert : le nouveau le relève.
            'repris_par': getattr(g, 'repris_par', None),
            # Un signal qui en corrige un autre : son identifiant, lu en tête du message.
            'corrige': (_CORRIGE.match(g.message or '') or [None, None])[1],
            # Qui l'a vu, pris, traité ; vide sur une base sans `signal_etats`.
            'suivis': [{'etat': x.etat, 'par': x.par, 'quand': _iso(x.quand), 'lien': x.lien}
                       for x in getattr(g, 'suivis', ())]}


_CORRIGE = re.compile(r'^↺ corrige (sig-[A-Za-z0-9._-]+) : ')
# Ce que la réponse d'un accusé dit du GESTE, en plus du signal — jamais diffusé avec lui.
CLES_DE_L_ISSUE = ('issue', 'auteur_d_origine')


def _issue_de_l_accuse(g, fait: bool) -> dict:
    """L'issue de CET accusé, pour celui qui l'a fait : `traite` si son écriture a fait passer
    le signal, `deja_traite` sinon, avec l'auteur d'origine (cas `bsi.accuse.repete` du contrat
    commun aux deux moteurs). `fait` vient de l'écriture même (`BSI.accuser_et_dire`) : rien
    n'est déduit ici de l'ordre des appels ni de l'état relu.

    L'auteur d'origine se lit dans la ligne `traite` du suivi, jamais dans l'appelant :
    - un claim, un seul : `{genre: connu, claim}` ;
    - aucune ligne, ou plusieurs qu'on ne sait pas départager : `{genre: inconnu}`, sans nom ;
    - un auteur qui n'est PAS un claim (l'owner par sa marque, l'instance par repli) : le champ
      est omis — hors du cas, sa forme reste à décider, et le ranger sous `claim` ferait passer
      l'owner ou une machine pour une session. Il reste lisible au suivi (`suivis`).
    `non_divulgue` n'est jamais rendu : qui a le droit de connaître l'auteur n'est pas encore
    écrit, et le suivi le rend déjà à tout appelant."""
    if fait:
        return {'issue': 'traite'}
    auteurs = [x.par for x in getattr(g, 'suivis', ()) if x.etat == 'traite']
    if len(auteurs) != 1:
        return {'issue': 'deja_traite', 'auteur_d_origine': {'genre': 'inconnu'}}
    if not SESS_ID.match(auteurs[0]):
        return {'issue': 'deja_traite'}
    return {'issue': 'deja_traite', 'auteur_d_origine': {'genre': 'connu', 'claim': auteurs[0]}}


def _l_owner_signe(request, body: dict) -> bool:
    """L'owner signe-t-il CE geste sur un signal ? Sa marque, sur la boucle locale, et rien
    d'autre qui nomme un auteur : ni `agent_session`, ni `par`. Une session qui se nomme agit
    sous son claim, même si la marque traîne dans sa requête — jamais de cumul."""
    return (request is not None and _is_localhost(request) and _l_owner_se_declare(request)
            and not body.get('agent_session') and not body.get('par'))


def _plus_tenu_ici(sig_id: str) -> HTTPException:
    return HTTPException(status_code=403, detail=(
        f"{sig_id} n'est pas tenu par cette machine : l'owner ne signe d'ici que les signaux "
        "d'ici — l'accuser depuis la machine qui le tient"))


def _auteur_owner(bsi, sig_id: str) -> str:
    """`owner@<machine>` pour un signal tenu ICI, sur une base qui garde l'auteur — sinon un
    refus dit, avant toute écriture et avant tout transfert : le pair qui tient un signal ne
    reconnaît que les claims ouverts, il signerait de SON instance un geste de l'owner d'ici ;
    et une base sans `signal_etats` accuserait sans garder qui. La route garde cette décision
    jusqu'au bout : un signal retiré entre cette vérification et le geste (un archivage) est
    refusé de même, il ne part pas chez le pair."""
    if bsi.signal(sig_id) is None:
        raise _plus_tenu_ici(sig_id)
    if not bsi.suit_les_signaux:
        raise HTTPException(status_code=409, detail=(
            "cette base n'a pas encore la table signal_etats : le geste de l'owner n'y laisserait "
            "aucun auteur — la mettre à jour"))
    return _owner_ici()


def _auteur_du_suivi(bsi, body: dict, route: str = '') -> str:
    """Qui pose un état sur un signal — jamais pris tel que l'appelant l'envoie.

    La session (`agent_session`) par son claim ; sinon un `par` qui nomme une session ouverte
    du RÉSEAU (un peer qui porte l'accusé d'une de ses sessions) ; sinon l'instance de ce
    moteur — un REPLI, compté cas par cas tant qu'il n'est pas fermé. L'instance
    illisible : refus. Plus aucun geste ne passe sans auteur."""
    agent = body.get('agent_session')
    par = bsi.claim_de_la_session(agent)
    if par:
        return par
    if body.get('par') and body['par'] in bsi._ids_ouverts():
        return body['par']
    try:
        instance = _mon_instance()
    except (SystemExit, Exception):                         # noqa: BLE001 — instance.py se plaint par SystemExit
        raise HTTPException(status_code=500, detail="l'identité de cette instance est illisible : "
                                                    "aucun auteur à noter, rien n'est fait") from None
    _noter_le_repli('session_sans_claim' if agent else 'par_non_resolu' if body.get('par') else 'sans_identite',
                    route, sans_suivi=not bsi.suit_les_signaux)
    return instance


PREFIXE_DES_BROUILLONS = 'sig-brouillon-'


def _signal_de_brouillon(sig_id) -> bool:
    return str(sig_id or '').startswith(PREFIXE_DES_BROUILLONS)


def _destinataire_du_brouillon(request, body: dict, sig_id: str, inconnu: str):
    """Le signal de brouillon `sig_id`, pour SON destinataire seulement — sinon le 404 de l'inconnu.

    Son identifiant se devine (`…-inv<n>-ver<v>`) : le connaître ne donne aucun droit. Seule la
    session dont un claim ouvert de cette machine EST le destinataire le marque ou l'accuse ; hors
    de la boucle locale, sans identité, sous un autre claim (même parent, même projet, pilote,
    marque de l'owner), le signal « n'existe pas » — la même réponse qu'un identifiant inventé, et
    jamais de portage à un pair. Le claim destinataire fermé : le signal reste en attente, personne
    ne le reprend à sa place. 🔴 `agent_session` est déclarée, pas prouvée : ce garde arrête
    l'erreur et la devinette entre sessions qui coopèrent, pas un menteur local."""
    refus = HTTPException(status_code=404, detail=inconnu)
    agent = (body or {}).get('agent_session')
    if not _is_localhost(request) or not isinstance(agent, str) or not agent.strip():
        raise refus
    bsi = _bsi_du_reseau()
    try:
        g = bsi.signal(sig_id)
        if g is None:
            raise refus
        miens = {c.sess_id for c in bsi.de_la_session(agent) if _claim_d_ici(c.sess_id)}
    except HTTPException:
        raise
    except Exception as exc:                                  # noqa: BLE001
        log.warning('signal de brouillon : destinataire invérifiable (%s)', type(exc).__name__)
        raise HTTPException(status_code=503, detail=BROUILLON_INVERIFIABLE, headers=_A_REESSAYER)
    if g.pour not in miens:
        raise refus
    return bsi, g


# Ce qu'une réponse « occupé » ne porte jamais, même nul ou vide : rien du signal, ni de qui
# le traite. `_source` y nomme le pair qui a répondu, jamais un auteur.
# La même liste que le banc du moteur Rust et que la commande d'accusé (`scripts/bsi-signal.sh`) :
# tout ce que `_signal_en_json` peut rendre, et ce qui nomme un auteur ou un état.
CHAMPS_QU_UN_OCCUPE_NE_PORTE_PAS = frozenset({
    'sig_id', 'state', 'auteur_d_origine', 'auteur', 'suivis', 'payload', 'from_sess', 'to_sess', 'type',
    'created_at', 'delivered_at', 'corrige', 'projet', 'orphelin', 'repris_par', 'agent_session', 'claim',
    'par', 'etat'})


def _objet_sans_doublon(paires: list) -> dict:
    """Un objet JSON dont une clé revient deux fois n'est pas lu : `json` garderait la DERNIÈRE,
    et `{"issue": "traite", "issue": "occupe"}` passerait pour un occupé (trouvé par le pilote
    du moteur Rust, 27 réponses simulées). Vaut à toute profondeur."""
    cles = [c for c, _ in paires]
    if len(cles) != len(set(cles)):
        raise ValueError('clé répétée dans la réponse')
    return dict(paires)


def _porter_au_peer(chemin: str, corps: dict, *, occupe: bool = False) -> dict | None:
    """None seulement si tous les pairs confirment l'absence. Une panne peut
    survenir après écriture, donc ne pas annoncer un échec certain ni rejouer.

    `occupe` (l'accusé seul le demande) : un pair qui répond 503 avec `issue: occupe` ET
    `rien_ecrit: true` dans son corps tient le signal et le dit — `_OccupeChezUnPair`, sans
    interroger les pairs suivants. Un 503 nu, qui ne porte que l'un des deux, qui porte un champ
    du signal, ou qui vient APRÈS un pair incertain : incertain, on n'en déduit rien."""
    incertain = False
    sig_id = urllib.parse.unquote(chemin.split('/')[-2])
    for peer in _load_peers():
        try:
            req = urllib.request.Request(
                f"{peer['url'].rstrip('/')}{chemin}", data=bytes(json.dumps(corps), 'utf-8'),
                method='POST', headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=3) as resp:
                recu = json.loads(resp.read())
                if recu.get('sig_id') != sig_id:
                    raise ValueError('réponse sans le signal attendu')
                return {**recu, '_source': peer['name']}
        except Exception as exc:                            # noqa: BLE001
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 404:
                # Un ancien moteur peut aussi répondre 404 sur la route elle-même.
                try:
                    with exc:
                        detail = json.loads(exc.read()).get('detail')
                except (ValueError, OSError, AttributeError, http.client.HTTPException):
                    detail = None
                if detail == f'signal inconnu ici et chez les peers : {sig_id}':
                    continue
            if occupe and isinstance(exc, urllib.error.HTTPError) and exc.code == 503:
                try:
                    with exc:
                        dit = json.loads(exc.read(), object_pairs_hook=_objet_sans_doublon)
                except (ValueError, OSError, AttributeError, http.client.HTTPException):
                    dit = None
                # Rendu à l'appelant seulement si RIEN n'est incertain avant lui : un pair précédent
                # a pu écrire puis perdre sa réponse, et « rien écrit » serait alors faux pour la
                # requête entière (contre-exemple du pilote du moteur Rust). Un 404 d'absence
                # prouvée avant lui ne gêne pas. Et un « occupé » qui porte un champ du signal,
                # même nul, n'en est pas un : il reste incertain.
                if (not incertain and isinstance(dit, dict) and dit.get('issue') == 'occupe'
                        and dit.get('rien_ecrit') is True and not (set(dit) & CHAMPS_QU_UN_OCCUPE_NE_PORTE_PAS)):
                    raise _OccupeChezUnPair(peer['name']) from None
            incertain = True
            log.info('peer %s : %s non confirmé (%s)', peer['name'], chemin, exc)
    if incertain:
        raise HTTPException(status_code=503, detail=(
            "Action non confirmée par les pairs. Relever les signaux avant de réessayer."))
    return None


# Un peer qui répond `404` sur la route : joignable, mais d'une version d'avant
# les signaux. Ce n'est ni « muet » ni « aucun signal » (28/10, le laptop).
PAS_DE_ROUTE = 'pas-de-route'


def _fetch_peer_signals(peer_url: str, state: str, to: list[str] | None,
                        timeout: float = 2.0) -> list[dict] | str | None:
    """Les signaux d'un peer. `None` = injoignable, ou réponse inutilisable — jamais `[]`,
    pour la même raison que `_fetch_peer_claims` : un peer muet n'est pas un peer vide.
    `PAS_DE_ROUTE` = il a répondu `404` : joignable, mais son moteur n'a pas la route."""
    from urllib.parse import urlencode
    params = [('state', state)] + [('to', d) for d in (to or [])]
    try:
        req = urllib.request.Request(f"{peer_url.rstrip('/')}/bsi/signals?{urlencode(params)}")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            recu = json.loads(resp.read())
            # Une liste d'OBJETS, ou rien : un `[null]` passait, et la route tombait en lisant
            # le premier élément — la boîte locale perdue avec (mesuré en relecture).
            if isinstance(recu, list) and all(isinstance(g, dict) for g in recu):
                return recu
            log.warning('peer %s : signaux non lus (réponse sans la forme attendue)', peer_url)
            return None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return PAS_DE_ROUTE
        log.warning('peer %s : signaux non lus (HTTP %s)', peer_url, exc.code)
        return None
    except Exception as exc:                                # noqa: BLE001
        log.warning('peer %s : signaux non lus (%s: %s)', peer_url, type(exc).__name__, exc)
        return None


def _bsi_du_reseau():
    from core.bsi import BSI
    return BSI(brain_db.depot(), ouverts_du_reseau=brain_db.ouverts_du_reseau)


def _forge(lire):
    """Une lecture de la forge, ses refus dits en clair, sans jamais le jeton."""
    import forge_relais
    try:
        return lire(forge_relais)
    except forge_relais.SansJeton as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get('/forge/pulls')
def forge_pulls(
    projet:        str | None = Query(None),
    etat:          str        = Query('open'),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Les PR des projets, lues sur la forge par le moteur (lecture seule, cache 60 s).

    `{pulls, forges_injoignables}` — une forge muette se dit, jamais « aucune PR ».
    `503` tant qu'aucun jeton de lecture n'est déclaré (`BRAIN_FORGE_JETON`).
    """
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    return _forge(lambda f: f.pulls(BRAIN_ROOT, projet, etat))


@app.get('/forge/issues')
def forge_issues(
    projet:        str | None = Query(None),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Les issues ouvertes des projets, avec la fiche qu'elles portent (`[ATL-8] …`)."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    return _forge(lambda f: f.issues(BRAIN_ROOT, projet))


# ── Le doctor par le moteur — le lancer, lire son dernier rapport ─────

def _commande_doctor() -> list[str]:
    """`brain doctor`, celui de ce programme — le même que dans un terminal."""
    return ['bash', str(PROGRAMME.parent / 'scripts' / 'brain'), 'doctor']


@app.get('/doctor')
def doctor_lire(
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Le dernier rapport du doctor : `{en_cours, lance_le, fini_le, duree_s, verdict,
    derives, controles: [{nom, etat, duree_s, message}], interrompu}` — parsé, jamais la
    sortie brute ; `null` partout s'il n'a jamais tourné."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import doctor_relais
    return doctor_relais.lire()


@app.post('/doctor', status_code=202)
def doctor_lancer(
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Lance le doctor en tâche de fond (plusieurs minutes) ; `409` s'il tourne déjà."""
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import doctor_relais
    if not doctor_relais.lancer(_commande_doctor(), BRAIN_ROOT):
        raise HTTPException(status_code=409, detail='le doctor tourne déjà')
    return {'lance': True}


@app.get('/programme')
def programme_etat(
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """L'état du programme : la version, le dernier relevé des versions de l'amont, les
    satellites, les unités systemd — chaque partie illisible à `null` avec sa raison."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import programme_relais
    return {**programme_relais.etat(PROGRAMME.parent, BRAIN_ROOT), 'instance': _nom_d_instance(),
            '_source': _nom_de_la_machine()}


def _nom_d_instance() -> str | None:
    """Le nom que `brain init <nom>` attend : la partie avant `@` de `_mon_instance()`.
    `None` si l'instance ne se lit pas — jamais un nom deviné."""
    try:
        return _mon_instance().split('@', 1)[0] or None
    except Exception:                                       # noqa: BLE001
        return None


def _fetch_peer_programme(peer_url: str, timeout: float = 3.0) -> dict | str | None:
    """Le `/programme` d'un peer : `None` = injoignable ; `PAS_DE_ROUTE` = il répond `404`
    (un moteur plus ancien que R4). La règle de `_fetch_peer_charge`."""
    try:
        req = urllib.request.Request(f"{peer_url.rstrip('/')}/programme")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            recu = json.loads(resp.read())
            return recu if isinstance(recu, dict) else None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return PAS_DE_ROUTE
        log.warning('peer %s : programme non lu (HTTP %s)', peer_url, exc.code)
        return None
    except Exception as exc:                                # noqa: BLE001
        log.warning('peer %s : programme non lu (%s: %s)', peer_url, type(exc).__name__, exc)
        return None


@app.get('/versions')
def versions_etat(
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Ce qui est publié, ce qui partirait, la version de chaque machine — pour décider de
    publier. Lecture seule : rien ne se pousse, ne se tague ni ne se publie ici."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import programme_relais
    import versions_relais
    v = programme_relais.version(PROGRAMME.parent, BRAIN_ROOT)
    locale = {'version': v['declaree'], 'commit': v['commit']}
    etat = versions_relais.etat(BRAIN_ROOT, locale, PROGRAMME.parent)
    # `joignable` : une machine injoignable n'est pas « en retard » — on ne sait rien d'elle ;
    # un moteur sans /programme répond, et il est antérieur à R4.
    machines = [{'nom': _nom_de_la_machine(), **locale, 'instance': _nom_d_instance(),
                 'joignable': True, 'raison': None}]
    for peer in _load_peers():
        recu = _fetch_peer_programme(peer['url'])
        if recu is None:
            machines.append({'nom': peer['name'], 'version': None, 'commit': None,
                             'instance': None, 'joignable': False, 'raison': 'injoignable'})
        elif recu is PAS_DE_ROUTE:
            machines.append({'nom': peer['name'], 'version': None, 'commit': None, 'instance': None,
                             'joignable': True,
                             'raison': "son moteur n'a pas /programme (antérieur à R4)"})
        else:
            machines.append({'nom': peer['name'], 'version': recu.get('version'),
                             'commit': recu.get('commit'), 'instance': recu.get('instance'),
                             'joignable': True, 'raison': None})
    return {**etat, 'machines': machines, '_source': _nom_de_la_machine()}


@app.get('/publication/essais')
def publication_essais_lire(
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Le dernier passage des essais de publication : `{en_cours, lance_le, fini_le, duree_s,
    verdict, interrompu, nettoye, etapes: [{nom, quoi, etat, duree_s, note, journal}]}`."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import publication_relais
    return publication_relais.lire()


@app.post('/publication/essais', status_code=202)
def publication_essais_lancer(
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Lance les essais de publication en tâche de fond (le rendu, un fork neuf, un fork qui
    reçoit la version). Rien n'est poussé, tagué ni publié. `409` si un essai tourne déjà ou
    si la machine est saturée."""
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import charge
    import publication_relais
    lance, raison = publication_relais.lancer(PROGRAMME.parent, BRAIN_ROOT, charge.instantane())
    if not lance:
        raise HTTPException(status_code=409, detail=raison)
    return {'lance': True}


# ── La charge de la machine — mesurée, pas jugée à l'œil ────────────
#
# La lecture vit dans `charge.py` (des fonctions sur `/proc`, testables sur des
# fichiers factices) ; la route n'en est que la porte. Elle ne crée rien : le
# fichier d'historique, seul le relevé (`brain charge --relever`) l'écrit.

def _fetch_peer_charge(peer_url: str, timeout: float = 3.0) -> dict | str | None:
    """La charge d'un peer. `None` = injoignable ; `PAS_DE_ROUTE` = il répond `404`
    (un moteur plus ancien que la route) — la règle de `_fetch_peer_signals`."""
    try:
        req = urllib.request.Request(f"{peer_url.rstrip('/')}/machine/charge")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            recu = json.loads(resp.read())
            return recu if isinstance(recu, dict) else None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return PAS_DE_ROUTE
        log.warning('peer %s : charge non lue (HTTP %s)', peer_url, exc.code)
        return None
    except Exception as exc:                                # noqa: BLE001
        log.warning('peer %s : charge non lue (%s: %s)', peer_url, type(exc).__name__, exc)
        return None


def _sessions_et_leurs_claims(mesure: dict | None) -> dict | None:
    """La charge par session (`charge.par_session`), chaque session avec son claim.

    Une liste, la plus lourde d'abord : `agent_session`, `claim` (`None` : aucun claim ouvert
    ne la porte), ses mesures. Un processus `claude` partagé entre plusieurs identifiants (ses
    serveurs MCP gardent celui de son lancement) va à celle qui a un claim ouvert, s'il n'y en
    a qu'une ; sinon il reste dans `claude_partages`. Les processus de ses autres identifiants
    sans claim (ses serveurs MCP, lancés avant une reprise) la rejoignent :
    `identifiants_de_lancement`. Un worker qui tourne dans le processus de
    son pilote compte avec le pilote : rien ne les distingue dans /proc."""
    if mesure is None:
        return None
    # Les claims ouverts, lus une fois ; plusieurs pour une session (un pilote ouvre aussi ceux
    # de ses workers) : le plus ancien, le sien — la règle de `BSI.claim_de_la_session`.
    claims: dict[str, str] = {}
    try:
        for c in sorted(_bsi_du_reseau().ouverts(), key=lambda c: str(c.ouvert_le or '')):
            if c.agent_session:
                claims.setdefault(c.agent_session, c.sess_id)
    except Exception as exc:                                # noqa: BLE001 — sans base : sans claims
        log.warning('charge par session : claims illisibles : %s', exc)
    sessions = {sid: {**m, 'agent_session': sid, 'claim': claims.get(sid)}
                for sid, m in mesure['sessions'].items()}
    restants = []
    for p in mesure['claude_partages']:
        avec_claim = [sid for sid in p['sessions'] if sessions.get(sid, {}).get('claim')]
        if len(avec_claim) == 1:
            s = sessions[avec_claim[0]]
            s['processus'] += 1
            s['rss_mo'] += p['rss_mo']
            if s['cpu_pct'] is not None and p['cpu_pct'] is not None:
                s['cpu_pct'] = round(s['cpu_pct'] + p['cpu_pct'], 1)
            # Ses serveurs MCP gardent l'identifiant de son lancement (une session reprise en a
            # changé) : ce n'est pas une autre session, ils comptent avec elle.
            for sid in p['sessions']:
                if sid != s['agent_session'] and sid in sessions and not sessions[sid]['claim']:
                    lancement = sessions.pop(sid)
                    for k in ('processus', 'rss_mo', 'constructions'):
                        s[k] += lancement[k]
                    if s['cpu_pct'] is not None and lancement['cpu_pct'] is not None:
                        s['cpu_pct'] = round(s['cpu_pct'] + lancement['cpu_pct'], 1)
                    s.setdefault('identifiants_de_lancement', []).append(sid)
        else:
            restants.append(p)
    return {'sessions': sorted(sessions.values(), key=lambda s: -s['rss_mo']),
            'claude_partages': restants, 'hors_session': mesure['hors_session']}


@app.get('/machine/charge')
def machine_charge(
    include_peers: bool       = Query(False),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """La charge de cette machine : CPU, mémoire, pression (PSI), processus lourds, kills d'oomd.

    `pression: null` — le noyau ne l'expose pas (≠ pression nulle) ;
    `kills_oomd_24h: null` — journal illisible (≠ aucun kill). Avec
    `include_peers`, `{machines, peers_injoignables, peers_sans_route}`.
    """
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import charge
    ici = {**charge.instantane(avec_sessions=True), '_source': _nom_de_la_machine()}
    ici['par_session'] = _sessions_et_leurs_claims(ici.get('par_session'))
    if not include_peers:
        return ici
    machines, injoignables, sans_route = [ici], [], []
    for peer in _load_peers():
        recu = _fetch_peer_charge(peer['url'])
        if recu is None:
            injoignables.append(peer['name'])
        elif recu == PAS_DE_ROUTE:
            sans_route.append(peer['name'])
        else:
            machines.append({**recu, '_source': peer['name']})
    return {'machines': machines, 'peers_injoignables': injoignables,
            'peers_sans_route': sans_route}


def _racine_du_disque() -> Path:
    """La racine qu'on inventorie : `disque.racine` de brain-compose.local.yml, sinon le dossier
    qui porte le brain (celui des dépôts et de leurs compilations)."""
    compose_local = BRAIN_ROOT / 'brain-compose.local.yml'
    if compose_local.exists() and _YAML_AVAILABLE:
        try:
            with open(compose_local) as f:
                r = ((yaml.safe_load(f) or {}).get('disque') or {}).get('racine')
            if r:
                return Path(os.path.expanduser(str(r))).resolve()
        except Exception:                                   # noqa: BLE001 — illisible : le défaut
            pass
    return BRAIN_ROOT.resolve().parent


def _fetch_peer_disque(peer_url: str, timeout: float = 3.0) -> dict | str | None:
    """Le disque d'un peer — la règle de `_fetch_peer_charge`."""
    try:
        req = urllib.request.Request(f"{peer_url.rstrip('/')}/machine/disque")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            recu = json.loads(resp.read())
            return recu if isinstance(recu, dict) else None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return PAS_DE_ROUTE
        log.warning('peer %s : disque non lu (HTTP %s)', peer_url, exc.code)
        return None
    except Exception as exc:                                # noqa: BLE001
        log.warning('peer %s : disque non lu (%s: %s)', peer_url, type(exc).__name__, exc)
        return None


def _disque_avec_claims(etat: dict) -> dict:
    """Chaque session qui tient un arbre, rattachée à son claim ouvert : `tenue_par`
    devient `[{agent_session, claim}]`."""
    claims: dict[str, str] = {}
    try:
        for c in sorted(_bsi_du_reseau().ouverts(), key=lambda c: str(c.ouvert_le or '')):
            if c.agent_session:
                claims.setdefault(c.agent_session, c.sess_id)
    except Exception as exc:                                # noqa: BLE001 — sans base : sans claims
        log.warning('disque : claims illisibles : %s', exc)
    inv = etat.get('inventaire')
    if inv:
        de_session = inv.get('compilations_de_session') or []
        for arbre in [a for p in inv['projets'] for a in p['worktrees']] + inv['autres'] + de_session:
            arbre['tenue_par'] = [{'agent_session': s, 'claim': claims.get(s)} for s in arbre['tenue_par']]
        # Le dossier de compilation d'un claim : son claim vit-il encore ? Fermé, et
        # personne dedans : il pourrait partir. Un claim inconnu de la base ne se juge pas.
        statuts = _statut_des_claims([c['claim'] for c in de_session if c['claim']])
        for c in de_session:
            statut = statuts.get(c['claim'])
            c['claim_statut'] = statut
            c['pourrait_partir'] = statut is not None and statut != 'open' and not c['tenue_par']
        # Un dossier gardé ne « pourrait » plus partir, tant que la garde tient.
        # Une garde expirée se montre encore (« expirée »), mais ne protège plus.
        gardes = _gardes_ici()
        tenues = {c for c, g in gardes.items() if not g['expiree']}
        for arbre in [a for p in inv['projets'] for a in p['worktrees']] + inv['autres'] + de_session:
            arbre['garde'] = gardes.get(arbre['chemin'])
            if arbre['chemin'] in tenues and 'pourrait_partir' in arbre:
                arbre['pourrait_partir'] = False
        for p in inv['projets']:
            p['pourrait_partir'] = [c for c in p['pourrait_partir'] if c not in tenues]
        etat['gardes'] = sorted(gardes.values(), key=lambda g: g['chemin'])
    return etat


def _gardes_ici() -> dict[str, dict]:
    """Les gardes de cette machine, par chemin. Sans base, ou sans la table : aucune."""
    try:
        lignes = brain_db.query("SELECT chemin, pourquoi, par, posee_le, expire_le FROM gardes WHERE machine = %s",
                                (_nom_de_la_machine(),))
    except Exception as exc:                                # noqa: BLE001 — sans table : sans gardes
        log.warning('disque : gardes illisibles : %s', exc)
        return {}
    maintenant = datetime.utcnow()
    date = lambda d: d.strftime('%Y-%m-%dT%H:%M:%S') if hasattr(d, 'strftime') else d  # noqa: E731
    return {l['chemin']: {'chemin': l['chemin'], 'pourquoi': l['pourquoi'], 'par': l['par'],
                          'posee_le': date(l['posee_le']), 'expire_le': date(l['expire_le']),
                          # Une garde ponctuelle (un worker) expire ; une garde de long terme, jamais.
                          'expiree': hasattr(l['expire_le'], 'strftime') and l['expire_le'] <= maintenant}
            for l in lignes}


def _qui_garde(request, body: dict | None) -> str:
    """Une session qui a un claim ouvert (un pilote), ou l'owner sans session derrière."""
    _readonly_guard()
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail='boucle locale seulement')
    agent = (body or {}).get('agent_session')
    if not agent:
        return _owner_par_absence(request)
    sess = _bsi_du_reseau().claim_de_la_session(agent)
    if not sess:
        raise HTTPException(status_code=403, detail='une garde se pose depuis une session qui a un claim ouvert')
    return sess


def _chemin_gardable(brut) -> Path:
    """Un dossier réel sous la racine des dépôts, jamais la racine elle-même."""
    if not isinstance(brut, str) or not brut.strip():
        raise HTTPException(status_code=400, detail='chemin : le dossier à garder')
    racine = _racine_du_disque()
    chemin = Path(os.path.realpath(os.path.expanduser(brut.strip())))
    if chemin == racine or racine not in chemin.parents:
        raise HTTPException(status_code=400, detail=f'hors de la racine des dépôts ({racine}) : {chemin}')
    if not chemin.is_dir():
        raise HTTPException(status_code=404, detail=f"pas un dossier : {chemin}")
    return chemin


@app.post('/machine/garde')
def machine_garde(body: dict = Body(default={}), request: Request = None):
    """Garder un dossier : un worktree, un dossier de compilation qu'un pilote réutilisera.
    Il n'est plus « pourrait partir » tant que la garde tient ; rien ne s'efface de toute façon.
    `{chemin, pourquoi, jours?}` : avec `jours`, une garde ponctuelle (un worker) qui expire seule ;
    sans, une garde de long terme, jusqu'à ce qu'on la lève. Une session (`agent_session`) signe par
    son claim, l'owner par `owner@<machine>`. Une garde déjà posée est remplacée."""
    _readonly_guard()
    par = _qui_garde(request, body)
    chemin = _chemin_gardable((body or {}).get('chemin'))
    pourquoi = str((body or {}).get('pourquoi') or '').strip()
    if not pourquoi or len(pourquoi) > 500:
        raise HTTPException(status_code=400, detail='pourquoi : à dire, 500 caractères au plus')
    jours = (body or {}).get('jours')
    if jours is not None and (isinstance(jours, bool) or not isinstance(jours, int) or not 1 <= jours <= 365):
        raise HTTPException(status_code=400, detail='jours : un entier de 1 à 365 — sans : une garde de long terme')
    posee = datetime.utcnow().replace(microsecond=0)
    expire = posee + timedelta(days=jours) if jours else None
    # Mise à jour, ou ajout : le schéma SQLite d'un fork ne porte pas la clé composée.
    machine, message = _nom_de_la_machine(), f'garde : {chemin.name} par {par}'
    if str(chemin) in _gardes_ici():
        brain_db.execute("UPDATE gardes SET pourquoi = %s, par = %s, posee_le = %s, expire_le = %s "
                         "WHERE machine = %s AND chemin = %s",
                         (pourquoi, par, posee, expire, machine, str(chemin)), commit_msg=message)
    else:
        brain_db.execute("INSERT INTO gardes (machine, chemin, pourquoi, par, posee_le, expire_le) "
                         "VALUES (%s, %s, %s, %s, %s, %s)",
                         (machine, str(chemin), pourquoi, par, posee, expire), commit_msg=message)
    return {'chemin': str(chemin), 'pourquoi': pourquoi, 'par': par,
            'expire_le': expire.strftime('%Y-%m-%dT%H:%M:%S') if expire else None}


@app.post('/machine/garde/lever')
def machine_garde_lever(body: dict = Body(default={}), request: Request = None):
    """Lever une garde : l'owner, ou la session dont le claim l'a posée."""
    _readonly_guard()
    par = _qui_garde(request, body)
    brut = (body or {}).get('chemin')
    if not isinstance(brut, str) or not brut.strip():
        raise HTTPException(status_code=400, detail='chemin : le dossier gardé')
    chemin = os.path.realpath(os.path.expanduser(brut.strip()))
    garde = _gardes_ici().get(chemin)
    if garde is None:
        raise HTTPException(status_code=404, detail=f'aucune garde sur {chemin}')
    if not par.startswith('owner@') and garde['par'] != par:
        raise HTTPException(status_code=403, detail=f"posée par {garde['par']} : elle seule, ou l'owner, la lève")
    brain_db.purge("DELETE FROM gardes WHERE machine = %s AND chemin = %s", (_nom_de_la_machine(), chemin),
                   reason=f'garde levée : {Path(chemin).name} par {par}')
    return {'chemin': chemin, 'levee_par': par}


def _statut_des_claims(sess_ids: list[str]) -> dict[str, str]:
    """Le statut de chaque claim nommé (`open`, `closed`…), lu en base ; absent : inconnu."""
    if not sess_ids:
        return {}
    try:
        lignes = brain_db.query(
            f"SELECT sess_id, status FROM claims WHERE sess_id IN ({', '.join(['%s'] * len(sess_ids))})",
            tuple(sess_ids))
    except Exception as exc:                                # noqa: BLE001 — sans base : inconnus
        log.warning('disque : statut des claims illisible : %s', exc)
        return {}
    return {l['sess_id']: l['status'] for l in lignes}


@app.post('/machine/cible')
def machine_cible(body: dict = Body(default={}), request: Request = None):
    """Le dossier de compilation d'un claim ouvert : `<racine>/compilations/<sess_id>/`,
    créé s'il manque. `claim` le nomme ; sinon le claim de la session (`agent_session`). Boucle
    locale seulement. Rend `{chemin, claim}` — pour `CARGO_TARGET_DIR=$(brain cible)`."""
    _readonly_guard()
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail='boucle locale seulement')
    import disque
    claim = (body or {}).get('claim')
    ouverts = {c.sess_id for c in _bsi_du_reseau().ouverts()}
    if claim is None:
        claim = _bsi_du_reseau().claim_de_la_session((body or {}).get('agent_session'))
        if claim is None:
            raise HTTPException(status_code=409, detail='aucun claim ouvert pour cette session : '
                                                        'en ouvrir un, ou nommer le claim (--claim)')
    if claim not in ouverts:
        raise HTTPException(status_code=409, detail=f'claim non ouvert : {claim!r} — un dossier de '
                                                    'compilation suit un claim vivant')
    try:
        chemin = disque.dossier_de_compilation(_racine_du_disque(), claim)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    reprendre = (body or {}).get('reprendre')
    if reprendre:
        return _reprendre_la_compilation(disque, claim, chemin, reprendre, ouverts)
    chemin.mkdir(parents=True, exist_ok=True)
    return {'chemin': str(chemin), 'claim': claim}


def _reprendre_la_compilation(disque, claim: str, chemin: Path, ancien: str, ouverts: set) -> dict:
    """Le dossier d'un claim fini passe au suivant, cache chaud : renommé, rien de recompilé.
    Refusé si l'ancien claim vit encore, ou si une session travaille dedans — deux compilations ne
    partagent jamais un dossier. Une garde suit le dossier."""
    try:
        source = disque.dossier_de_compilation(_racine_du_disque(), ancien)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if ancien in ouverts:
        raise HTTPException(status_code=409, detail=f'{ancien} est encore ouvert : son dossier sert encore')
    if not source.is_dir():
        raise HTTPException(status_code=404, detail=f"{ancien} n'a pas de dossier de compilation")
    dedans = disque._tenue_par(source, disque.sessions_par_dossier(Path('/proc')))
    if dedans:
        raise HTTPException(status_code=409, detail=f'une session travaille dans {source} : pas maintenant')
    if chemin.exists():
        if any(chemin.iterdir()):
            raise HTTPException(status_code=409, detail=f'{claim} a déjà un dossier de compilation non vide')
        chemin.rmdir()
    source.rename(chemin)
    try:
        brain_db.execute("UPDATE gardes SET chemin = %s WHERE machine = %s AND chemin = %s",
                         (str(chemin), _nom_de_la_machine(), str(source)))
    except Exception as exc:                                # noqa: BLE001 — sans table : rien à suivre
        log.warning('cible : garde non suivie : %s', exc)
    return {'chemin': str(chemin), 'claim': claim, 'repris_de': ancien}


@app.get('/machine/disque')
def machine_disque(
    include_peers: bool       = Query(False),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """La place sur le disque des dépôts, par projet : la place libre (maintenant), et le
    dernier inventaire — dépôts, worktrees, compilations, qui les tient, ce qui pourrait partir —
    mesuré en tâche de fond, au plus toutes les 30 minutes. Rien ne s'efface ici.

    `inventaire: null` et `mesure_en_cours: true` : la première mesure tourne. Avec `include_peers`,
    `{machines, peers_injoignables, peers_sans_route}`."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import copy
    import disque
    ici = {**_disque_avec_claims(copy.deepcopy(disque.etat(_racine_du_disque()))),
           '_source': _nom_de_la_machine()}
    if not include_peers:
        return ici
    machines, injoignables, sans_route = [ici], [], []
    for peer in _load_peers():
        recu = _fetch_peer_disque(peer['url'])
        if recu is None:
            injoignables.append(peer['name'])
        elif recu == PAS_DE_ROUTE:
            sans_route.append(peer['name'])
        else:
            machines.append({**recu, '_source': peer['name']})
    return {'machines': machines, 'peers_injoignables': injoignables, 'peers_sans_route': sans_route}


def _claims_des_sessions(sessions: list[str]) -> dict[str, dict]:
    """Le claim de chaque session Claude Code (`agent_session`), ouvert ou fermé — le plus récent.
    Sans base : aucun claim, les sessions restent comptées."""
    if not sessions:
        return {}
    try:
        lignes = brain_db.query(
            "SELECT sess_id, agent_session, scope, type, project, parent_sess, opened_at FROM claims"
            f" WHERE agent_session IN ({', '.join(['%s'] * len(sessions))}) ORDER BY opened_at",
            tuple(sessions))
    except Exception as exc:                                # noqa: BLE001 — sans base : sans claims
        log.warning('jetons : claims illisibles : %s', exc)
        return {}
    # Un pilote ouvre les claims de ses workers (`--parent`) : ils portent SA session. Celle-ci se
    # rattache à son claim racine — celui dont le parent n'est pas un claim de la même session —,
    # le plus récent s'il y en a plusieurs (un claim rouvert après un plantage). Les autres :
    # `autres_claims`.
    par_session: dict[str, list[dict]] = {}
    for l in lignes:
        par_session.setdefault(l['agent_session'], []).append(l)
    rattaches = {}
    for sid, claims in par_session.items():
        siens = {c['sess_id'] for c in claims}
        racines = [c for c in claims if c['parent_sess'] not in siens] or claims
        c = racines[-1]
        rattaches[sid] = {'claim': c['sess_id'], 'scope': c['scope'], 'type': c['type'],
                          'projet': c['project'], 'parent': c['parent_sess'],
                          'autres_claims': sorted(siens - {c['sess_id']})}
    return rattaches


def _fetch_peer_jetons(peer_url: str, depuis: str | None, timeout: float = 3.0) -> dict | str | None:
    """Les jetons d'un peer — la règle de `_fetch_peer_charge`."""
    try:
        q = f"?depuis={urllib.parse.quote(depuis)}" if depuis else ''
        req = urllib.request.Request(f"{peer_url.rstrip('/')}/machine/jetons{q}")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            recu = json.loads(resp.read())
            return recu if isinstance(recu, dict) else None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return PAS_DE_ROUTE
        log.warning('peer %s : jetons non lus (HTTP %s)', peer_url, exc.code)
        return None
    except Exception as exc:                                # noqa: BLE001
        log.warning('peer %s : jetons non lus (%s: %s)', peer_url, type(exc).__name__, exc)
        return None


_FORME_DEPUIS = re.compile(r'^\d{4}-\d{2}-\d{2}(T\d{2})?$')


@app.get('/machine/jetons')
def machine_jetons(
    depuis:        str | None = Query(None),
    include_peers: bool       = Query(False),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """La consommation de jetons de cette machine, relue des journaux de Claude Code : par
    session (rattachée à son claim) avec ses `workers` (un par sous-agent : description, type, modèle
    demandé et modèles vus, total, période), par jour, par projet ; les compactages de chaque session ; les
    limites de l'abonnement (session, semaine), lues dans le relevé local de l'outil d'Omarchy.
    `depuis` : `AAAA-MM-JJ` ou `AAAA-MM-JJTHH`, en UTC. Rien du texte des journaux n'en sort.

    Relu en tâche de fond, au plus toutes les 5 minutes (la suite seulement). `releve_le: null` et
    `releve_en_cours: true` : le premier relevé tourne. Avec `include_peers`,
    `{machines, peers_injoignables, peers_sans_route}`."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    if depuis is not None and not _FORME_DEPUIS.match(depuis):
        raise HTTPException(status_code=400, detail="depuis : AAAA-MM-JJ ou AAAA-MM-JJTHH (UTC)")
    import jetons
    e = jetons.etat()
    releve = e['releve'] or {}
    sessions = sorted({s['session'] for s in releve.get('fichiers', {}).values()})
    ici = {**jetons.resume(releve, depuis=depuis, claims=_claims_des_sessions(sessions)),
           'limites': jetons.limites(),
           'releve_en_cours': e['releve_en_cours'], 'erreur': e['erreur'], '_source': _nom_de_la_machine()}
    if not include_peers:
        return ici
    machines, injoignables, sans_route = [ici], [], []
    for peer in _load_peers():
        recu = _fetch_peer_jetons(peer['url'], depuis)
        if recu is None:
            injoignables.append(peer['name'])
        elif recu == PAS_DE_ROUTE:
            sans_route.append(peer['name'])
        else:
            machines.append({**recu, '_source': peer['name']})
    return {'machines': machines, 'peers_injoignables': injoignables, 'peers_sans_route': sans_route}


@app.get('/machine/charge/historique')
def machine_charge_historique(
    depuis:        str | None = Query(None),
    limite:        int        = Query(2880, ge=1, le=20000),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Les relevés de cette machine depuis `depuis` (date ISO UTC, ou `6h`) — 24 h par défaut.

    `releves: null` : le relevé ne tourne pas ici (aucun fichier) — ce n'est
    pas un historique vide. Rien n'est créé par cette lecture.
    """
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    import charge
    try:
        seuil = charge.depuis_texte(depuis)
    except ValueError:
        raise HTTPException(status_code=400, detail=f'depuis illisible : {depuis}')
    return {'releves': charge.lire_historique(charge.fichier_historique(), seuil, limite),
            '_source': _nom_de_la_machine()}


@app.get('/bsi/signals')
def bsi_signals_list(
    state:         str               = Query('pending'),
    to:            list[str] | None  = Query(None),
    include_peers: bool              = Query(False),
    request:       Request           = None,
    authorization: str | None        = Header(None),
):
    """Les signaux entre sessions — `pending` par défaut, `all` pour tous les états.

    `to` (répétable) : seulement ces destinataires, instances ou sessions. Chaque
    signal dit s'il est `orphelin` : en attente, adressé à une session qu'aucun
    claim ouvert ne porte dans le réseau — personne ne le relèvera. On le montre,
    on ne l'accuse pas.

    Sans `to`, la liste ne montre aucun signal de brouillon (`sig-brouillon-…`) : son message
    et son identifiant nomment un brouillon que seuls son auteur et ses invitées voient
   . 🔴 Limite : cette route ne connaît pas son appelant — qui NOMME un destinataire
    lit son courrier, brouillons compris. (Le guetteur d'une session, lui, ne passe pas par cette
    route : il lit la table des signaux en base — la fermer ne fermerait pas la lecture.) Hors de
    la boucle locale, aucun signal de brouillon n'est rendu, nommé ou non ; ni celui d'un pair.
    """
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    try:
        signaux = _bsi_du_reseau().signaux(etat=None if state == 'all' else state, pour=to)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not to or not _is_localhost(request):      # hors de la boucle locale, un brouillon n'existe pas
        signaux = [g for g in signaux if not _signal_de_brouillon(g.sig_id)]
    locaux = [_signal_en_json(g) for g in signaux]
    if not include_peers:
        return locaux

    # `peers_injoignables` toujours présent, même vide — la règle de `/bsi/claims`.
    # `peers_sans_route` aussi : ces peers répondent, leurs signaux restent inconnus.
    tous, injoignables, sans_route = list(locaux), [], []
    for peer in _load_peers():
        recus = _fetch_peer_signals(peer['url'], state, to)
        if recus is None:
            injoignables.append(peer['name'])
            continue
        if recus == PAS_DE_ROUTE:
            sans_route.append(peer['name'])
            continue
        for g in recus:
            # Un brouillon ne quitte pas sa machine : ce qu'un pair d'avant ce filtre rendrait est
            # écarté À LA RÉCEPTION, nommé ou non. Les signaux d'ici portent déjà leur `_source`
            # (cette machine) : les trier après coup sur `_source` effaçait aussi les locaux.
            if _signal_de_brouillon(g.get('sig_id')):
                continue
            g['_source'] = peer['name']
            tous.append(g)
    return {'signals': tous, 'peers_injoignables': injoignables, 'peers_sans_route': sans_route}


def _mon_instance() -> str:
    """`<nom>@<machine>` — la règle unique de `scripts/lib/instance.py`, celle de `bsi-signal.sh`."""
    import importlib.util
    src = PROGRAMME.parent / 'scripts' / 'lib' / 'instance.py'
    spec = importlib.util.spec_from_file_location('_brain_instance', src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.instance(BRAIN_ROOT / 'brain-compose.local.yml')


# Le client de brain signaux attend le moteur 5 s avant de se rabattre sur la base.
# Un réveil ne doit pas lui faire émettre le même signal deux fois.
DELAI_REVEIL = 2
# Ce que CE moteur déclare de la durée pendant laquelle il garde une publication sous sa clé
# (cas `bsi.signal.publie-une-fois` du contrat : la garantie « le même envoi rejoué ne crée
# rien » vaut tant que la publication est gardée, et le moteur dit jusqu'à quand). La règle est
# celle de `scripts/brain-conciergerie.sh` : elle archive un signal TRAITÉ créé depuis plus de
# sept jours, et retire sa clé avec lui. Un essai tient ce texte d'accord avec le script.
RETENTION_DES_CLES = ("tant que le signal n'est pas archivé : un signal en attente garde sa clé sans limite ; "
                      "un signal traité est archivé, et sa clé retirée avec lui, une fois créé depuis plus de "
                      "sept jours (la conciergerie du brain, quand elle passe)")
# Le temps que la route peut attendre le dépôt, tout compris. 🔴 Il reste SOUS le délai de la
# commande (`bsi-signal.sh`, `urlopen(…, timeout=5)`) : au-dessus, elle écrit le signal elle-même
# et il existe deux fois — reproduit le 20/12 avec un dépôt de 6 s. Un test compare les deux.
BUDGET_DU_REVEIL = DELAI_REVEIL + 1
# 🔴 Un message déposé est indistinguable d'un message de l'owner : il commence par le dire.
MARQUE_DU_REVEIL = "[déposé par le brain, pas par l'owner]"
# Les clients qu'on réveille par un dépôt, parmi ceux qui n'ont pas de guetteur. Un test garde le
# partage : tout client sans guetteur est ici, ou dans `CLIENTS_SANS_REVEIL` — sourd, mais su.
CLIENTS_REVEILLES = frozenset({'codex'})
_AUTRE_MACHINE = re.compile(r'\.[a-z][a-z0-9-]*$')
# Ce qui entre dans le texte déposé : un identifiant, rien d'autre.
_METADONNEE_LISIBLE = re.compile(r'^[A-Za-z0-9._@-]{1,128}$')


def _lisible(valeur) -> str:
    return valeur if valeur and _METADONNEE_LISIBLE.fullmatch(valeur) else '?'


_SUFFIXE_D_ICI: list = []                 # lu une fois : la posture ne change pas sous un moteur qui tourne


class _PostureIllisible(Exception):
    """Le script de posture est là et n'a pas répondu : on ne sait pas quelle machine on est."""


def _suffixe_des_claims_d_ici() -> str | None:
    """Le suffixe que porte un claim ouvert sur CETTE machine — la règle de `bsi-claim.sh`
    (`suffixe_de_machine`), refaite ici et pas devinée : une instance en posture replica-nomad
    suffixe ses identifiants par `.<machine>` (`machine:` de brain-compose.local.yml) ; un master,
    ou un fork sans `posture-gate-check.sh`, ne suffixe rien. Elle ne dépend pas de l'endroit où la
    base est rangée : une replica peut écrire sur une branche du fixe, ou dans sa propre base.

    🔴 Lance un processus : jamais dans la boucle du moteur, toujours sous le budget du réveil.
    Un script présent qui ne répond pas (code non nul, sortie vide, délai) lève `_PostureIllisible`
    et rien n'est gardé : se croire master sur une panne, c'est réveiller le fixe depuis une replica
    et refuser ses propres claims — pour toute la vie du moteur. Le prochain signal réessaie."""
    if not _SUFFIXE_D_ICI:
        garde = BRAIN_ROOT / 'scripts' / 'posture-gate-check.sh'
        if not garde.is_file():
            suffixe = None                # un fork : pas de posture, pas de suffixe
        else:
            try:
                # Le `PATH` d'un service peut être étroit : bash par son chemin s'il n'y est pas.
                p = subprocess.run([shutil.which('bash') or '/bin/bash', str(garde), '--posture'],
                                   capture_output=True, text=True, timeout=DELAI_REVEIL,
                                   stdin=subprocess.DEVNULL)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise _PostureIllisible(type(exc).__name__) from exc
            posture = p.stdout.strip()
            if p.returncode != 0 or not posture:
                raise _PostureIllisible(f'code {p.returncode}')
            machine = _nom_de_la_machine()
            suffixe = (machine if machine and machine != 'local' else 'replica') \
                if posture == 'replica-nomad' else None
        _SUFFIXE_D_ICI.append(suffixe)
    return _SUFFIXE_D_ICI[0]


def _claim_d_ici(sess_id: str) -> bool:
    """Ce claim est-il de CETTE machine ? Sur le fixe un suffixe dit « ailleurs » ; sur une replica,
    c'est son absence. Le suffixe se compare à celui de cette machine, il ne se juge pas seul."""
    m = _AUTRE_MACHINE.search(sess_id or '')
    return (m.group(0)[1:] if m else None) == _suffixe_des_claims_d_ici()


def _hors_machine(sess_id: str) -> dict | None:
    """Hors de la boucle, avant toute réservation, la posture peut lancer un processus."""
    try:
        d_ici = _claim_d_ici(sess_id)
    except _PostureIllisible as exc:
        log.warning('réveil : posture de cette machine illisible (%s)', exc)
        return {'etat': 'non_tente', 'raison': 'posture de cette machine illisible'}
    if not d_ici:
        return {'etat': 'non_tente', 'raison': "claim d'une autre machine"}
    return None


def _reveiller_s_il_est_d_ici(sess_id: str, thread: str, sig_id: str, emetteur: str, limite: float) -> dict:
    """Hors de la boucle : la machine d'abord (un processus), le dépôt ensuite. `limite` : l'instant
    (`time.monotonic`) où la route aura cessé d'attendre — passé, rien n'est déposé : la réponse a
    déjà dit « échoué », un dépôt tardif la démentirait."""
    refus = _hors_machine(sess_id)
    if refus is not None:
        return refus
    return _deposer_reveil(thread, sig_id, emetteur, limite)


# Ce qu'on garde entre la fin du processus et l'instant où la route cesse d'attendre.
MARGE_DU_REVEIL = 0.1


def _moyen_de_reveil() -> tuple[str | None, dict | None]:
    """Avant la prise, seuls un chemin non absolu ou une recherche infructueuse
    disent le moyen absent. Un chemin absolu déclaré ne se teste pas ici.
    Le fichier peut manquer au lancement, ce sera un échec après la prise.
    """
    # systemd ne charge pas le profil du terminal. Un chemin absolu déclaré prime,
    # sinon chercher dans le PATH du service puis les installations utilisateur.
    binaire = os.environ.get('BRAIN_CODEX_BIN')
    if binaire and not os.path.isabs(binaire):
        return None, {'etat': 'echoue', 'raison': 'BRAIN_CODEX_BIN doit être absolu'}
    if not binaire:
        local = Path.home() / '.local'
        chemin = os.pathsep.join([os.environ.get('PATH') or os.defpath, str(local / 'bin'),
                                  str(local / 'share/mise/shims')])
        binaire = shutil.which('codex', path=chemin)
    if not binaire:
        return None, {'etat': 'echoue', 'raison': 'codex introuvable'}
    return binaire, None


def _deposer_reveil(thread: str, sig_id: str, emetteur: str, limite: float | None = None) -> dict:
    """Hors de la boucle du moteur. Seules les métadonnées entrent ici, jamais le contenu.

    `limite` : l'instant (`time.monotonic`) où la route cesse d'attendre. Le processus n'a que ce
    qui reste jusque-là — `wait_for` rend la main à la route, il n'arrête pas ce fil : sans cela,
    après une posture lente, le dépôt partait APRÈS la réponse « échoué » (reproduit par la revue
    croisée, 20/12). ⚠️ Un délai dépassé dit que le processus a été arrêté, pas qu'il n'avait rien
    déposé : « échoué » veut dire « non confirmé », le signal reste à relever."""
    binaire, echec = _moyen_de_reveil()
    if echec is not None:
        return echec
    texte = (f"{MARQUE_DU_REVEIL} Un signal t'attend : {_lisible(sig_id)}, de {_lisible(emetteur)}. "
             "Relève ton courrier : brain signaux")
    return _lancer_reveil(binaire, thread, texte, limite)


def _lancer_reveil(binaire: str, thread: str, texte: str, limite: float | None) -> dict:
    delai = DELAI_REVEIL
    if limite is not None:
        reste = limite - time.monotonic() - MARGE_DU_REVEIL
        if reste <= 0:
            return {'etat': 'echoue', 'raison': 'délai dépassé'}
        delai = min(DELAI_REVEIL, reste)
    try:
        r = subprocess.run([binaire, 'queue', '--thread', thread, '--message', texte],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=delai)
    except subprocess.TimeoutExpired:
        return {'etat': 'echoue', 'raison': 'délai dépassé'}
    except FileNotFoundError:
        return {'etat': 'echoue', 'raison': 'codex introuvable'}
    except OSError as exc:
        return {'etat': 'echoue', 'raison': f"lancement impossible ({type(exc).__name__})"}
    if r.returncode:
        return {'etat': 'echoue', 'raison': f"codex queue : code {r.returncode}"}
    return {'etat': 'depose'}


_RESERVATIONS = Reservations()


def _reveil_reserve_actif() -> bool:
    """Ne pas activer en service à cette étape. Sans libération ni relance,
    une réservation prise le reste, même si le premier dépôt a échoué.
    """
    return os.environ.get('BRAIN_REVEIL_RESERVE') == '1'


def _preparer_reveil_public(destinataire: str, fil: str) -> tuple[str | None, dict | None]:
    """Le fil de préparation ne peut rien prendre, même s'il survit à la requête."""
    refus = _hors_machine(destinataire)
    if refus is not None:
        return None, refus
    generation = _RESERVATIONS.generation_tenue(destinataire, fil, 'publique')
    if generation is not None:
        return None, {'etat': 'regroupe', 'generation': generation}
    return _moyen_de_reveil()


async def _reveil_public_reserve(destinataire: str, fil: str) -> dict:
    """Un budget pour les deux travaux bloquants. Entre les deux, seule la route
    prend en mémoire, sans point de suspension. Elle connaît ainsi sa génération
    même si le fil du dépôt ne lui rend pas la main avant la fin du budget.
    """
    limite = time.monotonic() + BUDGET_DU_REVEIL
    cle = (destinataire, fil, 'publique')
    generation = None

    async def tenter():
        nonlocal generation
        binaire, recu = await asyncio.to_thread(_preparer_reveil_public, destinataire, fil)
        if recu is not None:
            return recu
        if time.monotonic() + MARGE_DU_REVEIL >= limite:
            return {'etat': 'echoue', 'raison': 'délai dépassé'}
        try:
            # Une publication concurrente a pu prendre la case pendant la recherche.
            issue, valeur = _RESERVATIONS.prendre(*cle)
        except ValueError:
            return {'etat': 'echoue', 'raison': 'génération indisponible'}
        if issue == 'regroupe':
            return {'etat': 'regroupe', 'generation': valeur}
        generation = valeur
        texte = (f"{MARQUE_DU_REVEIL} Du courrier t'attend. Relève-le et libère ce réveil : "
                 f"brain signaux --liberer {_lisible(generation)}")
        return await asyncio.to_thread(_lancer_reveil, binaire, fil, texte, limite)

    try:
        recu = await asyncio.wait_for(tenter(), timeout=BUDGET_DU_REVEIL)
    except asyncio.TimeoutError:
        recu = {'etat': 'echoue', 'raison': 'délai dépassé'}
    except Exception as exc:
        log.warning("réveil public impossible (%s)", type(exc).__name__)
        recu = {'etat': 'echoue', 'raison': 'réveil indisponible'}
    if generation is None:
        return recu
    action = _RESERVATIONS.fin_de_tentative(*cle, generation, 'initiale', recu['etat'] == 'depose')
    if action == 'relancer':
        log.warning("réveil public non confirmé, relance due mais pas encore mise en œuvre")
    return {**recu, 'generation': generation}


async def _reveiller_destinataire(g, *, reserver: bool = False) -> dict:
    """Un claim local ouvert, jamais son successeur ni le propre fil de l'émetteur."""
    if '@' in g.pour:
        return {'etat': 'non_tente', 'raison': 'instance'}
    if g.de == g.pour:
        return {'etat': 'non_tente', 'raison': 'même émetteur et destinataire'}
    ouverts = {c.sess_id: c for c in _bsi_du_reseau().ouverts()}
    cible = ouverts.get(g.pour)
    if cible is None:
        return {'etat': 'non_tente', 'raison': 'aucun claim local ouvert'}
    if cible.client not in CLIENTS_REVEILLES:
        return {'etat': 'non_tente', 'raison': 'client non pris en charge'}
    if not cible.agent_session or not cible.agent_session.strip():
        return {'etat': 'non_tente', 'raison': 'sans identité'}
    if cible.agent_session.startswith('-'):
        return {'etat': 'non_tente', 'raison': 'identité invalide'}
    source = ouverts.get(g.de)
    if source and source.agent_session == cible.agent_session:
        return {'etat': 'non_tente', 'raison': 'même conversation'}
    if reserver:
        return await _reveil_public_reserve(g.pour, cible.agent_session)
    # La machine et le dépôt, hors de la boucle et sous UN budget : lire la posture lance un
    # processus, et la route ne l'attend pas plus que le reste. Borner aussi l'attente si tous
    # les threads sont occupés.
    depot = asyncio.to_thread(_reveiller_s_il_est_d_ici, g.pour, cible.agent_session, g.sig_id, g.de,
                              time.monotonic() + BUDGET_DU_REVEIL)
    try:
        return await asyncio.wait_for(depot, timeout=BUDGET_DU_REVEIL)
    except asyncio.TimeoutError:
        return {'etat': 'echoue', 'raison': 'délai dépassé'}


async def _signal_cree(g) -> dict:
    """Après insertion uniquement. Une réannonce /annonce ne dépose rien.

    Avec la réservation publique, le reçu donne la génération pour chaque dépôt
    tenté et pour chaque regroupement sur une réservation déjà prise.
    """
    signal = _signal_en_json(g)
    await _broadcast({'type': 'bsi:signal:new', 'payload': signal})
    try:
        if _reveil_reserve_actif():
            reveil = await _reveiller_destinataire(g, reserver=True)
        else:
            reveil = await _reveiller_destinataire(g)
    except Exception as exc:
        # Le signal existe déjà. Ne pas inciter le client à le réémettre.
        log.warning("réveil de %s impossible (%s)", g.sig_id, type(exc).__name__)
        reveil = {'etat': 'echoue', 'raison': 'réveil indisponible'}
    return {**signal, 'reveil': reveil}


@app.post('/bsi/signals')
async def bsi_signal_emettre(
    body:          dict       = Body(...),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Émet un signal (`to`, `type`, `payload`, `projet`, `agent_session`) et l'annonce sur `/ws`.

    `cle`, facultative (tranché de l'owner) : une valeur que l'appelant choisit,
    unique par intention d'envoi. Avec elle le même envoi rejoué ne crée rien. La réponse dit
    l'issue dans un champ, comme `contrat/formes.yml` la nomme :
    `issue: publie` (cet appel a créé le signal) · `deja_publie` (un succès : rien n'est refait,
    `sig_id` est celui de la publication d'origine) · `conflit` (409 : la clé tient un autre envoi,
    ni `sig_id` ni `garantie`). `garantie: cle | aucune` — sans clé, aucune, et chaque envoi publie.
    L'annonce et le réveil ne partent que pour `publie` ; ailleurs `reveil.etat` vaut `non_tente`.
    Une clé vide, blanche, pas un texte ou trop longue : 400. Une clé alors que cette base ne les
    garde pas : 501 — jamais une publication « sans garantie » à la place.

    Le champ reveil décrit le dépôt après création (depose, non_tente ou echoue avec raison).
    Un échec du réveil laisse le signal en attente, sans nouvel envoi.

    L'émetteur n'est jamais pris tel que l'appelant l'envoie : `de` n'est retenu que
    s'il nomme une session OUVERTE de cette machine ; sinon, c'est l'instance du
    moteur (`<nom>@<machine>`), comme `bsi-signal.sh send`.
    """
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    body = body or {}
    # Les TYPES d'abord, avant toute résolution : un destinataire, un message, un projet ou un
    # émetteur qui n'est pas un texte faisait tomber la route en 500 (relevé en relecture).
    for champ, facultatif in (('to', False), ('type', False), ('payload', False), ('projet', True),
                              ('de', True), ('agent_session', True)):
        valeur = body.get(champ)
        if not (isinstance(valeur, str) or (facultatif and valeur is None)):
            raise HTTPException(status_code=400, detail=f"`{champ}` : un texte est attendu")
    bsi = _bsi_du_reseau()
    # Sans `de`, la session Claude Code qui écrit (`agent_session`) signe par son claim :
    # 644 signaux sur 644 étaient signés de l'instance, l'émetteur perdu (29/10).
    de = body.get('de') or bsi.claim_de_la_session(body.get('agent_session'))
    ouvertes = {c.sess_id for c in bsi.ouverts()} if de else set()
    if de in ouvertes:
        emetteur = de
    else:
        try:
            emetteur = _mon_instance()
        except (SystemExit, Exception) as exc:              # noqa: BLE001 — instance.py se plaint par SystemExit
            raise HTTPException(status_code=500,
                                detail=f"l'identité de cette instance est illisible : {exc}")
    return await _publier_et_rendre('bsi_signal_emettre', bsi, de=emetteur, pour=body.get('to') or '',
                                    type_=body.get('type') or '', payload=body.get('payload') or '',
                                    projet=body.get('projet'), cle=body.get('cle'))


async def _publier_et_rendre(route: str, bsi, **envoi):
    """La publication d'un signal et sa réponse, les mêmes pour une émission et pour un rappel :
    `issue` (`publie`, `deja_publie`, `conflit` en 409) et `garantie` (`cle`, `aucune`), les refus
    (400 forme ou clé, 422 valeur refusée par la base, 501 base sans clés), l'incident (503 avec
    `rien_ecrit`), l'annonce et le réveil pour un `publie` seulement."""
    from core.bsi import (CONFLIT, PUBLIE, CapaciteAbsente, CleInvalide, EntreeRefusee,
                          IncidentDePublication)
    try:
        p = await asyncio.to_thread(bsi.publier, **envoi)
    except CapaciteAbsente as exc:
        raise HTTPException(status_code=501, detail=str(exc))
    except EntreeRefusee as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ValueError as exc:                               # dont CleInvalide
        raise HTTPException(status_code=400, detail=str(exc))
    except IncidentDePublication as exc:
        # Pas d'issue prouvée : ni annonce ni réveil. `rien_ecrit` dit si le rejeu est sûr sans
        # condition ; sinon il l'est AVEC LA MÊME CLÉ, et c'est lui qui dira l'issue.
        log.error("%s INCIDENT : %s", route, exc)
        return JSONResponse(status_code=503, content={'detail': str(exc), 'rien_ecrit': exc.rien_ecrit})
    sans_reveil = {'reveil': {'etat': 'non_tente'}}
    if p.issue == CONFLIT:
        return JSONResponse(status_code=409, content={
            'issue': CONFLIT, **sans_reveil,
            'detail': "cette clé de publication tient déjà un autre envoi : rien n'est publié"})
    if p.issue != PUBLIE:                                   # déjà publié : un succès, rien n'est refait
        return {**_signal_en_json(p.signal), 'issue': p.issue, 'garantie': p.garantie, **sans_reveil}
    # Le signal EST publié : rien de ce qui suit ne doit rendre une erreur à sa place. Une annonce
    # qui tombe après la validation donnait 500 — l'appelant croyait à un refus, avec une ligne
    # écrite (reproduit en relecture). On rend la publication, et on dit le réveil manqué.
    try:
        suite = await _signal_cree(p.signal)
    except Exception as exc:                                # noqa: BLE001
        log.error("%s : %s publié, annonce impossible (%s)", route, p.sig_id, type(exc).__name__)
        suite = {**_signal_en_json(p.signal), 'reveil': {'etat': 'echoue', 'raison': 'annonce indisponible'}}
    return {**suite, 'issue': p.issue, 'garantie': p.garantie}


def _accuse_occupe() -> type[BaseException]:
    """L'exception du CORE quand le verrou de l'accusé n'est pas obtenu (Dolt, verrou nommé commun
    aux deux moteurs). Un CORE d'avant ne la porte pas : une classe que rien ne lève, pour que ce
    moteur tourne devant les deux."""
    import core.bsi as _bsi
    return getattr(_bsi, 'AccuseOccupe', _JamaisLevee)


class _JamaisLevee(Exception):
    """Tient la place d'une exception que le CORE installé ne connaît pas encore."""


def _accuse_en_cours_ailleurs(*, tenu: bool = False, source: str | None = None) -> JSONResponse:
    """503, comme le moteur Rust : ni annonce sur `/ws`, ni transfert à un pair, rien du signal, de
    son contenu ni de qui tiendrait le verrou. Dans tous les cas cet appel n'a rien écrit.

    `tenu` : le verrou est tenu par un autre appel, À COUP SÛR (le serveur l'a dit) — alors, et
    alors seulement, `issue: occupe` (tranché de l'owner ; le champ et sa valeur
    convenus entre les deux moteurs). Sinon pas d'issue : on ne sait pas pourquoi le verrou
    manque, et la réponse n'affirme rien d'un autre. `source` : le pair qui l'a dit, quand
    l'accusé lui a été porté."""
    corps = {'detail': "Verrou non obtenu. Cet appel n'a rien écrit. Relever les signaux avant de réessayer.",
             'rien_ecrit': True}
    if tenu is True:
        corps = {'issue': 'occupe', **corps}
        if source:
            corps['_source'] = source
    return JSONResponse(status_code=503, content=corps)


class _OccupeChezUnPair(Exception):
    """Le pair qui tient le signal a répondu `issue: occupe`, `rien_ecrit: true` — dit par LUI,
    dans son corps, jamais déduit d'un 503 nu."""

    def __init__(self, source: str) -> None:
        self.source = source
        super().__init__(source)


@app.post('/bsi/signals/{sig_id}/accuser')
async def bsi_signal_accuser(
    sig_id:        str,
    body:          dict | None = Body(None),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """`pending` → `delivered`, et `bsi:signal:accuse` sur `/ws`.

    Un signal vit chez son émetteur : absent ici, l'accusé est porté au peer qui le
    tient (sa même route), comme `bsi-signal.sh ack`. Nulle part : 404.
    `agent_session` : qui l'accuse, noté `traite` au suivi. La marque de l'owner, seule
    (boucle locale, ni `agent_session` ni `par`) : `owner@<machine>`, pour un signal tenu ici
    seulement — 403 sinon, jamais de transfert. Sans rien : l'instance, par un repli compté
    (`GET /bsi/auteurs-par-repli`). Aucun accusé ne passe plus sans auteur.

    La réponse dit l'issue du geste : `issue` vaut `traite` pour le seul appel qui a fait la
    transition, `deja_traite` pour tout autre, avec `auteur_d_origine` (`_issue_de_l_accuse`).
    L'annonce ne part que pour un `traite` — une par traitement réel. Un signal de brouillon
    garde son régime : ni issue de traitement (`traite`, `deja_traite`), ni annonce.

    Sur Dolt, le verrou de l'accusé non obtenu : 503, `rien_ecrit` vrai, sans annonce ni
    transfert. Tenu par un autre appel à coup sûr : `issue: occupe` — une réponse qui n'affirme
    rien du sort du signal, et ne porte rien de lui. Sinon (le serveur ne dit pas pourquoi) :
    pas d'issue. Dans les deux cas, relever les signaux avant de rejouer. Ce refus vaut pour TOUT
    accusé, celui d'un signal de brouillon compris : lui aussi peut recevoir `issue: occupe`.
    """
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    body = body or {}
    if _signal_de_brouillon(sig_id):          # son destinataire seul, signé de SON claim ; rien sur /ws
        inconnu = f'signal inconnu ici et chez les peers : {sig_id}'
        bsi, g = await asyncio.to_thread(_destinataire_du_brouillon, request, body, sig_id, inconnu)
        try:
            g = bsi.accuser(sig_id, par=g.pour)
        except _accuse_occupe() as exc:
            return _accuse_en_cours_ailleurs(tenu=getattr(exc, 'tenu', False))
        if g is None:
            raise HTTPException(status_code=404, detail=inconnu)
        return _signal_en_json(g)
    bsi = _bsi_du_reseau()
    owner = _l_owner_signe(request, body)
    par = _auteur_owner(bsi, sig_id) if owner else _auteur_du_suivi(bsi, body, 'accuser')
    try:
        g, fait = bsi.accuser_et_dire(sig_id, par=par)
    except _accuse_occupe() as exc:
        return _accuse_en_cours_ailleurs(tenu=getattr(exc, 'tenu', False))
    if g is not None:
        recu = {**_signal_en_json(g), **_issue_de_l_accuse(g, fait)}
    elif owner:                               # disparu depuis la vérification : jamais de transfert
        raise _plus_tenu_ici(sig_id)
    else:
        # La réponse du pair, relayée telle quelle. Un pair d'avant ne dit pas l'issue : on ne
        # la lui invente pas, et on n'annonce pas une transition que rien ne prouve — les
        # autres clients l'apprendront à leur prochain relevé.
        try:
            recu = _porter_au_peer(f"/bsi/signals/{urllib.parse.quote(sig_id)}/accuser", {'par': par},
                                   occupe=True)
        except _OccupeChezUnPair as exc:
            return _accuse_en_cours_ailleurs(tenu=True, source=exc.source)
        if recu is None:
            raise HTTPException(status_code=404, detail=f'signal inconnu ici et chez les peers : {sig_id}')
    # Une annonce par traitement réel, et le signal seul : l'issue appartient à qui a fait le geste.
    if recu.get('issue') == 'traite':
        await _broadcast({'type': 'bsi:signal:accuse',
                          'payload': {k: v for k, v in recu.items() if k not in CLES_DE_L_ISSUE}})
    return recu


@app.post('/bsi/signals/{sig_id}/suivi')
async def bsi_signal_suivi(
    sig_id:        str,
    body:          dict       = Body(...),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Pose `vu` ou `en_cours` (avec `lien` : une PR, une fiche) sur un signal, et
    `bsi:signal:suivi` sur `/ws`. Qui le pose : `agent_session`, comme l'accusé.

    Absent ici : porté au peer qui le tient. Nulle part : 404. Une base sans
    `signal_etats` (pas encore à jour) : 409, qui le dit.
    """
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    body = body or {}
    etat, lien = body.get('etat') or '', body.get('lien')
    if _signal_de_brouillon(sig_id):          # son destinataire seul, signé de SON claim ; rien sur /ws
        inconnu = f'signal inconnu ici et chez les peers : {sig_id}'
        # Hors de la boucle : à froid, la machine d'un claim se lit par un sous-processus.
        bsi, g = await asyncio.to_thread(_destinataire_du_brouillon, request, body, sig_id, inconnu)
        try:
            g = bsi.marquer(sig_id, etat, g.pour, lien=lien)
        except ValueError as exc:
            raise HTTPException(status_code=409 if 'signal_etats' in str(exc) else 400, detail=str(exc))
        if g is None:                             # disparu entre la vérification et la marque
            raise HTTPException(status_code=404, detail=inconnu)
        return _signal_en_json(g)
    bsi = _bsi_du_reseau()
    owner = _l_owner_signe(request, body)
    par = _auteur_owner(bsi, sig_id) if owner else _auteur_du_suivi(bsi, body, 'suivi')
    g = None
    if owner or bsi.signal(sig_id) is not None:
        try:
            g = bsi.marquer(sig_id, etat, par, lien=lien)
        except ValueError as exc:
            code = 409 if 'signal_etats' in str(exc) else 400
            raise HTTPException(status_code=code, detail=str(exc))
    if g is not None:
        recu = _signal_en_json(g)
    elif owner:                               # disparu depuis la vérification : jamais de transfert
        raise _plus_tenu_ici(sig_id)
    else:
        if etat not in ('vu', 'en_cours'):
            raise HTTPException(status_code=400, detail=f"état de suivi inconnu : {etat!r}")
        recu = _porter_au_peer(f"/bsi/signals/{urllib.parse.quote(sig_id)}/suivi",
                               {'etat': etat, 'lien': lien, 'par': par})
        if recu is None:
            raise HTTPException(status_code=404, detail=f'signal inconnu ici et chez les peers : {sig_id}')
    await _broadcast({'type': 'bsi:signal:suivi', 'payload': recu})
    return recu


# ── Le contexte des sessions ─────────────────────────────────────────
#
# Choisir le bon moment pour compacter une session coûte à l'owner : il ne devrait pas avoir à
# le calculer. La status line de chaque session dit son
# remplissage ; la session dit quand elle est prête (PR rendue, rien en cours, reprise à
# jour). En mémoire seulement : une donnée de l'instant, perdue au redémarrage du moteur,
# redite au prochain affichage.

_CONTEXTE: dict[str, dict] = {}
SEUIL_CONTEXTE = 70
# Le battement des guetteurs ne survit pas à un redémarrage du moteur : on ne l'attend
# que depuis ce moment-là, jamais depuis l'ouverture d'un claim plus ancien.
_DEMARRAGE = datetime.now(timezone.utc)


# Les outils qui ne peuvent pas tenir de guetteur : rien ne les réveille quand une commande de
# fond se termine (Codex, lu dans sa doc le 18/12 — non éprouvé). L'interface n'a donc pas à dire
# « pas de guetteur » d'une session qui ne peut pas en avoir : elle relève à chaque message.
# Un claim sans `client` (ancien, ou d'avant la colonne) reste attendu, comme avant.
CLIENTS_SANS_GUETTEUR = frozenset({'codex'})
# Ceux d'entre eux qu'on ne sait pas encore réveiller par un dépôt : dits ici, pour qu'un outil
# de plus soit rangé d'un côté ou de l'autre — réveillé, ou sourd et su. Un test le garde.
CLIENTS_SANS_REVEIL = frozenset()


def _guetteurs_attendus(claims: list[dict], machine: str) -> None:
    """Pose `guetteur_attendu_depuis` sur le claim dont CE moteur attend le battement d'un
    guetteur : ouvert, de cette machine (un claim d'un peer bat chez lui), porté par une
    session, et le plus ancien qu'elle porte — celui qui reçoit son battement
    (`claim_de_la_session`) ; les claims de ses workers, ouverts par elle, n'en attendent
    pas. La date : l'ouverture, ou le démarrage du moteur s'il est plus récent. L'interface en
    tire « pas de guetteur depuis N min »."""
    # « Le plus ancien » par LA clé du CORE (`cle_d_anciennete` : l'instant d'ouverture, puis
    # l'identifiant) — la même que `claim_de_la_session`. Avant, à date d'ouverture égale, le
    # claim désigné était celui que la base rendait en premier : deux lectures des mêmes lignes
    # désignaient deux claims (reproduit en relecture, 24/12). L'instant est lu en
    # entier, fuseau compris ; une date illisible n'invente pas un début d'attente.
    #
    # Les filtres passent AVANT le tri : l'auteur d'un geste se choisit parmi tous les claims
    # ouverts d'une session, le guetteur parmi les seuls éligibles — les deux peuvent donc
    # désigner des claims différents, et c'est voulu.
    from core.bsi import cle_d_anciennete
    eligibles: dict[str, list] = {}
    for c in claims:
        agent = c.get('agent_session')
        if c.get('status') != 'open' or c.get('_source') != machine or not agent:
            continue
        if c.get('client') in CLIENTS_SANS_GUETTEUR:
            continue                          # rien ne le réveille : on n'attend pas son battement
        if cle_d_anciennete(c)[0]:
            continue                          # ouverture illisible : pas de début d'attente à dire
        eligibles.setdefault(agent, []).append(c)
    for candidats in eligibles.values():
        c = min(candidats, key=cle_d_anciennete)
        ouvert = cle_d_anciennete(c)[1]
        c['guetteur_attendu_depuis'] = max(ouvert, _DEMARRAGE).strftime('%Y-%m-%dT%H:%M:%SZ')


@app.post('/bsi/sessions/contexte')
async def bsi_session_contexte(
    body:    dict    = Body(...),
    request: Request = None,
):
    """`{ agent_session, pct? , pret? , guetteur? }` : le remplissage du contexte d'une session (0-100),
    et `pret` (la raison, ou `false` pour retirer) — « bon moment pour compacter ». La
    session est lue par son claim. Boucle locale seulement.
    `guetteur` (`continu` ou `sort`) : le battement de son guetteur, à chaque relevé — vivant
    tant qu'il bat, et l'interface le voit. `arrete` : il est sorti en tenant la place —
    L'interface n'attend pas que son battement vieillisse.

    Le remplissage qui retombe de plus de 20 points (compactée) retire « prête ».
    `bsi:session:contexte` sur /ws quand « prête » change, ou que le remplissage passe
    une dizaine au-delà du seuil."""
    _readonly_guard()
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail='boucle locale seulement')
    body = body or {}
    sess = _bsi_du_reseau().claim_de_la_session(body.get('agent_session'))
    if not sess:
        raise HTTPException(status_code=404, detail='aucun claim ouvert ne porte cette session')
    pct, pret, guetteur = body.get('pct'), body.get('pret'), body.get('guetteur')
    if pct is not None and (isinstance(pct, bool) or not isinstance(pct, int) or not 0 <= pct <= 100):
        raise HTTPException(status_code=400, detail='pct : un entier de 0 à 100')
    maintenant = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    avant = _CONTEXTE.get(sess, {'pct': None, 'pret': None})
    nouveau = {**avant, 'maj': maintenant}
    if pct is not None:
        nouveau['pct'] = pct
        if avant.get('pct') is not None and pct < avant['pct'] - 20:
            nouveau['pret'] = None
    if pret is not None:
        nouveau['pret'] = ({'raison': str(pret).strip()[:200], 'quand': maintenant}
                           if pret not in (False, '') else None)
    # Le battement du guetteur : sa forme et l'heure ; vivant tant qu'il bat.
    if guetteur is not None:
        # `arrete` : le guetteur qui sort en tenant encore la place.
        if guetteur not in ('continu', 'sort', 'arrete'):
            raise HTTPException(status_code=400, detail="guetteur : 'continu', 'sort' ou 'arrete'")
        nouveau['guetteur'] = {'forme': guetteur, 'vu': maintenant}
    _CONTEXTE[sess] = nouveau
    bande = lambda d: (d.get('pct') or 0) // 10 if (d.get('pct') or 0) >= SEUIL_CONTEXTE else -1
    if (bool(nouveau.get('pret')) != bool(avant.get('pret'))) or bande(nouveau) != bande(avant) \
            or (nouveau.get('guetteur') or {}).get('forme') != (avant.get('guetteur') or {}).get('forme'):
        await _broadcast({'type': 'bsi:session:contexte',
                          'payload': {'sess_id': sess, **nouveau}})
    return {'sess_id': sess, **nouveau}


@app.post('/bsi/signals/annonce')
async def bsi_signal_annonce(
    body:          dict       = Body(...),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Annonce sur `/ws` un signal DÉJÀ écrit — `bsi:signal:new`.

    `bsi-signal.sh send` écrit en base puis appelle cette route : sans elle, un
    signal émis ne prévenait personne, et un client ne le voyait qu'en relisant.
    Le corps ne porte que `sig_id` : le contenu annoncé est RELU en base, donc on
    ne peut pas faire annoncer un signal qui n'existe pas. Rien n'est écrit.
    """
    # Une porte d'écriture : elle diffuse sur /ws. Fermée en `template` et en `demo`,
    # comme les autres (le doctor, « routes sous garde »).
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')
    sig_id = (body or {}).get('sig_id')
    if not sig_id:
        raise HTTPException(status_code=400, detail='sig_id requis')
    # Un signal de brouillon ne s'annonce pas : le moteur réveille son seul destinataire au geste.
    g = None if _signal_de_brouillon(sig_id) else _bsi_du_reseau().signal(sig_id)
    if g is None:
        raise HTTPException(status_code=404, detail=f'signal inconnu : {sig_id}')
    await _broadcast({'type': 'bsi:signal:new', 'payload': _signal_en_json(g)})
    return {'ok': True, 'sig_id': sig_id}


# ── La file de tâches et les épingles ───────────────────────────────
#
# Une file par machine, pour tous les chantiers ; une entrée peut n'avoir aucune machine (la
# charge choisit). Les règles ET les droits vivent dans `core.file` (`File.autoriser`) ; la porte
# dit QUI agit (`_acteur`), et applique le refus (403) :
#
#   l'owner          tout : ajouter, prendre, finir, réordonner, basculer, retirer,
#                    accepter ou refuser une proposition, épingler
#   une session      ajoute, prend (le suivant ou une entrée), finit, PROPOSE (réordonner,
#   pilote           basculer, retirer, garer, reprendre) — l'owner décide
#   toute autre      (work, brain, explore, learning, chill) inscrit et prend son travail
#   session          dans son chantier, ne touche que ses entrées (les finir, en dire l'étape,
#                    proposer de les retirer), ne réordonne pas la file d'une machine
#   sans claim       lit (403 à l'écriture)
#
# L'owner PROPOSE une entrée à venir à une session (`POST /file/{id}/proposer`) : elle en
# reçoit un signal, la prend ou la décline avec un mot (`POST /file/{id}/decliner`, signal à
# l'owner) ; `suivant` et `prendre` d'une autre session la refusent.
#
# ⚠️ PROVISOIRE, en attendant l'identité « owner via l'interface » : une écriture de la
# boucle locale SANS `agent_session` compte comme celle de l'owner (l'interface) — la même
# confiance qu'aujourd'hui pour les routes locales. Avec `agent_session`, elle est signée par
# le claim de cette session (`BSI.claim_de_la_session`) ; un claim de type `pilote` a les
# droits du pilote, tout autre type ceux d'une session. Lecture : boucle locale ou jeton
# `work` ; écriture : boucle locale seule.

# « Au plus 2 tâches lourdes en tout » (les kills d'oomd du 26/10) : la règle de `charge.py`.
LOURDES_MAX = 2
OWNER = 'owner'


def _file_du_moteur():
    from core.file import File
    return File(brain_db.depot())


def _lire_la_file(request, authorization) -> None:
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')


def _acteur(request, body: dict | None):
    """Qui écrit dans la file — l'owner, ou le claim d'une session (`core.file.Acteur`) — ou le
    refus : hors de la boucle locale, ou une session sans claim ouvert. Ce qu'il a le DROIT de
    faire, c'est `File.autoriser` qui le dit (`_autoriser`).

    Sans `agent_session` : l'owner (PROVISOIRE, voir plus haut). Avec : le plus ancien claim
    ouvert de la session (le sien, pas celui d'un worker qu'il a ouvert), et tous les claims de
    la même session Claude Code — une session reprise tient encore ce que l'ancien a pris."""
    from core.file import Acteur
    _readonly_guard()
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail='écrire dans la file : boucle locale seulement')
    agent = (body or {}).get('agent_session')
    if not agent:
        _owner_par_absence(request)
        return Acteur.l_owner()
    return _acteur_de_la_session(agent)


def _acteur_de_la_session(agent: str):
    """L'acteur d'une session, lu au registre par son identité — jamais déclaré par la requête."""
    from core.file import Acteur, EtatDuClaim
    bsi = _bsi_du_reseau()
    sess = bsi.claim_de_la_session(agent)
    claim = bsi.ouverts_par_id(sess) if sess else None
    if claim is None:
        raise HTTPException(status_code=403,
                            detail="aucun claim ouvert ne porte cette session : elle lit la file, elle n'y "
                                   "écrit pas — ouvre ton claim (bsi-claim.sh open … --project <projet>), puis "
                                   "brain file --ajouter \"<titre>\" --chantier <projet> --prendre")
    etat = EtatDuClaim(claim.sess_id, 'open', claim.type, None, claim.agent_session, claim.projet)
    return Acteur.du_claim(etat, claims=_claims_de_la_meme_session(claim.sess_id))


def _autoriser(f, geste: str, acteur, **quoi) -> None:
    """Le droit du CORE (`File.autoriser`), appliqué : `Interdit` → 403, avec son message."""
    _geste_de_file(lambda: f.autoriser(geste, acteur, **quoi))


def _l_owner_de_la_file(request, body: dict | None) -> str:
    """Les épingles sont à l'owner : une session, pilote ou non, ne les touche pas."""
    acteur = _acteur(request, body)
    if acteur.role != OWNER:
        raise HTTPException(status_code=403, detail="réservé à l'owner — les épingles sont les siennes")
    return acteur.par


def _qui_ecrit(request, body: dict | None, geste: str, f=None, **quoi) -> str:
    """Qui écrit (`_acteur`), s'il en a le droit pour ce geste (`_autoriser`) : son nom (`par`)."""
    acteur = _acteur(request, body)
    _autoriser(f or _file_du_moteur(), geste, acteur, **quoi)
    return acteur.par


def _qui_ecrit_ce_qu_il_tient(request, body: dict | None, geste: str, f, entree_id) -> tuple:
    """Comme `_qui_ecrit`, pour un geste sur une entrée (`finir`, `activite`) : son nom, et
    `tenue_par` — les claims que le CORE revérifie DANS l'écriture même.

    Le droit (`autoriser`) est jugé un instant avant l'écriture : un exécutant autorisé, puis
    retiré entre les deux, écrirait encore. `tenue_par` ferme cet instant, et ne retire rien à
    personne : il n'est donné que là où `autoriser` exige DÉJÀ de tenir l'entrée — toute
    session pour `activite` et `finir` ; un pilote pour `activite` seulement, puisqu'il finit
    l'entrée d'un autre (son droit d'origine, inchangé). L'owner : `None`, rien n'est vérifié."""
    acteur = _acteur(request, body)
    _autoriser(f, geste, acteur, entree_id=entree_id)
    exige_de_tenir = acteur.role == 'session' or (acteur.role == 'pilote' and geste == 'activite')
    return acteur.par, (tuple(sorted(acteur.siens)) if exige_de_tenir else None)


def _machine_connue(machine):
    """Le nom d'une machine de la file, ou le refus : cette machine ou un peer déclaré.

    `None` passe (aucune machine : la charge choisit). Un nom inventé (« fixe » pour
    `desktop`, 29/10) ferait une file que personne ne prend — le refus dit les noms
    valables."""
    if machine is None:
        return None
    connues = [_nom_de_la_machine(), *_noms_des_peers()]
    if machine not in connues:
        raise HTTPException(status_code=400,
                            detail=f"machine inconnue : {machine!r} — les machines : {', '.join(connues)}")
    return machine


def _geste_de_file(fn):
    """Un geste du CORE, ses refus dits en clair : inconnue 404 ; déjà prise, état qui ne
    permet pas le geste, base sans les tables 409 ; le reste 400."""
    from core.file import (DejaPrise, EtatInterdit, Inconnue, Interdit, PasTenue, ProposeeAUneAutre,
                           SansEntree, SansTrace, TablesAbsentes)
    import core.file as _cf
    # `PasInvitee` : un CORE d'avant les invitations ne la connaît pas — rien à attraper alors.
    pas_invitee = tuple(c for c in (getattr(_cf, 'PasInvitee', None),) if c)
    try:
        return fn()
    except pas_invitee as exc:                      # ni invitée, ni encore valable
        raise HTTPException(status_code=409, detail=str(exc))
    except Interdit as exc:                         # le rôle ne permet pas le geste
        raise HTTPException(status_code=403, detail=str(exc))
    except Inconnue as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SansEntree as exc:                       # un worker sans son entrée
        raise HTTPException(status_code=422, detail=str(exc))
    except (DejaPrise, EtatInterdit, TablesAbsentes, PasTenue, ProposeeAUneAutre, SansTrace) as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _colonnes_des_claims() -> str:
    """Ce que la file lit d'un claim ; `agent_session` si la base la porte."""
    colonnes = 'sess_id, status, type, parent_sess, project, opened_at, closed_at, expires_at, ttl_hours'
    return colonnes + (', agent_session' if _bsi_du_reseau().porte_identite else '')


def _lignes_des_claims(ids: list[str]) -> dict[str, dict]:
    """Les claims nommés, du réseau (la base et les branches des satellites), puis de
    l'archive pour ceux qui n'y sont plus : `{sess_id: ligne}`. Un claim introuvable n'y est
    pas. Lecture seule."""
    if not ids:
        return {}
    colonnes = _colonnes_des_claims()
    marques = ', '.join(['%s'] * len(ids))
    trouves = {r['sess_id']: r for r in brain_db.claims_du_reseau(
        f'sess_id IN ({marques})', tuple(ids), colonnes=colonnes)}
    manquants = [i for i in ids if i not in trouves]
    if manquants and brain_db.table_exists('claims_archive'):
        marques = ', '.join(['%s'] * len(manquants))
        for r in brain_db.query(f'SELECT {colonnes} FROM claims_archive WHERE sess_id IN ({marques})',
                                tuple(manquants)):
            trouves.setdefault(r['sess_id'], r)
    return trouves


def _en_date(valeur):
    if isinstance(valeur, datetime) or not valeur:
        return valeur or None
    try:
        return datetime.fromisoformat(str(valeur).replace('Z', '').replace('T', ' ')[:19])
    except ValueError:
        return None


def _signe_de_vie(c: dict):
    """Le dernier signe de vie d'un claim, DÉRIVÉ — aucune colonne ne le garde. Ouvert :
    `expires_at - ttl_hours`, que `touch` repousse à chaque commit (l'ouverture, s'il n'a jamais
    été touché) ; fermé : sa fermeture."""
    if c.get('status') != 'open':
        return _en_date(c.get('closed_at')) or _en_date(c.get('opened_at'))
    expire = _en_date(c.get('expires_at'))
    ouvert = _en_date(c.get('opened_at'))
    if expire is None:
        return ouvert
    vu = expire - timedelta(hours=int(c.get('ttl_hours') or 4))
    # Jamais dans le futur. Depuis qu'une session peut choisir une échéance plus longue que son
    # TTL, « échéance − TTL » peut dépasser maintenant. LIMITE CONNUE, non levée ici : pendant
    # cette fenêtre le signe de vie est dit « maintenant », et l'inactivité de cette session ne se
    # voit pas. La lever demande une colonne à part pour le dernier signe de vie (Antigravity).
    vu = min(vu, datetime.now(timezone.utc).replace(tzinfo=None))
    return max(vu, ouvert) if ouvert else vu


def _etat_du_claim(r: dict):
    """Une ligne de `claims` comme les gardes et les écarts du CORE la lisent."""
    from core.file import EtatDuClaim
    return EtatDuClaim(r['sess_id'], r.get('status'), r.get('type'), r.get('parent_sess') or None,
                       r.get('agent_session') or None, r.get('project'), _en_date(r.get('opened_at')),
                       _en_date(r.get('closed_at')), _en_date(r.get('expires_at')))


def _claims_de_la_session(agent_session: str) -> list[dict]:
    """Les claims d'une session Claude Code, ouverts ou non, de tout le réseau. Vide sur une
    base sans `agent_session`."""
    if not agent_session or not _bsi_du_reseau().porte_identite:
        return []
    return brain_db.claims_du_reseau('agent_session = %s', (agent_session,), colonnes=_colonnes_des_claims())


def _claims_de_la_meme_session(sess_id: str) -> list[str]:
    """Les claims portés par la même session Claude Code que `sess_id` (lui compris) : un pilote
    repris après un plantage tient encore ce que son ancien claim a pris."""
    ligne = _lignes_des_claims([sess_id]).get(sess_id)
    agent = (ligne or {}).get('agent_session')
    return sorted({r['sess_id'] for r in _claims_de_la_session(agent)} | {sess_id}) if agent else [sess_id]


def _ecarts_de_la_file(f) -> list[dict] | None:
    """Les écarts de la file, à cet instant (`core.file.File.ecarts`) : une session vivante qui
    produit (pilote, worker, work, brain — pas explore, learning, chill) et ne tient rien,
    une entrée prise sans étape depuis plus d'1 h, une entrée tenue par un claim fermé, planté ou
    introuvable. `None` : les claims n'ont pas pu se lire (le journal le dit) — rien n'est
    affirmé. Lecture seule.

    Chaque écart : `genre`, `cible` (le claim ou `#<id>`), `depuis`, `texte`, `entree` (l'id, ou
    `null` pour une session hors file), `claim` (la session, ou celle qui tient l'entrée) et
    `chantier` (celui de l'entrée, ou le projet du claim ; `null` s'il n'en a pas)."""
    if not f.a_la_file:
        return []
    try:
        prises = f.prises()
        lignes = {r['sess_id']: r for r in brain_db.claims_du_reseau(
            "status = 'open'", (), colonnes=_colonnes_des_claims())}
        tenants = {e.prise_par for e in prises if e.prise_par} | {x.claim for e in prises for x in e.executants}
        lignes.update(_lignes_des_claims(sorted(t for t in tenants if t not in lignes)))
        etats = {k: _etat_du_claim(r) for k, r in lignes.items()}
        ecarts = f.ecarts(etats)
    except Exception as exc:                                # noqa: BLE001
        log.warning('écarts de la file illisibles (%s : %s)', type(exc).__name__, exc)
        return None
    return [{'genre': x.genre, 'cible': x.cible, 'depuis': _iso(x.depuis), 'texte': x.texte,
             'entree': x.entree, 'claim': x.claim, 'chantier': x.chantier} for x in ecarts]


def _etats_des_executants(entrees) -> dict[str, dict]:
    """L'état des claims à qui ces entrées sont confiées, une lecture pour toutes. Une base
    illisible ne casse pas la file : l'état est alors `None`, et le journal le dit."""
    ids = sorted({x.claim for e in entrees if e is not None for x in e.executants})
    if not ids:
        return {}
    try:
        return _lignes_des_claims(ids)
    except Exception as exc:                                # noqa: BLE001
        log.warning('état des exécutants illisible (%s : %s)', type(exc).__name__, exc)
        return {i: None for i in ids}


def _executant_en_json(x, etats: dict) -> dict:
    """Un exécutant : le claim, depuis quand l'entrée lui est confiée, son statut (`open`,
    `closed`… ; `introuvable` : ni en base ni dans l'archive ; `None` : la base n'a pas répondu)
    et son dernier signe de vie."""
    if x.claim in etats:
        c = etats[x.claim]
        statut = c.get('status') if c else None
    else:
        c, statut = None, 'introuvable'
    return {'claim': x.claim, 'depuis': _iso(x.depuis), 'statut': statut,
            'signe_de_vie': _iso(_signe_de_vie(c)) if c else None,
            'ferme_le': _iso(_en_date(c.get('closed_at'))) if c else None}


def _entree_en_json(e, etats: dict | None = None) -> dict | None:
    """Une entrée, avec ses exécutants et l'état de leurs claims (`etats` : lu une fois pour
    toute la file ; sans lui, lu pour cette entrée)."""
    if e is None:
        return None
    if etats is None:
        etats = _etats_des_executants([e])
    return {'id': e.id, 'titre': e.titre, 'chantier': e.chantier, 'fiche': e.fiche, 'lien': e.lien,
            'machine': e.machine, 'rang': e.rang, 'lourde': e.lourde, 'etat': e.etat,
            'prise_par': e.prise_par, 'creee_par': e.creee_par, 'creee_le': _iso(e.creee_le),
            'prise_le': _iso(e.prise_le), 'close_le': _iso(e.close_le),
            'activite': e.activite, 'activite_par': e.activite_par, 'activite_le': _iso(e.activite_le),
            # À qui l'owner l'a proposée, et depuis quand : elle la prend ou la décline.
            'proposee_a': e.proposee_a, 'proposee_le': _iso(e.proposee_le),
            'executants': [_executant_en_json(x, etats) for x in e.executants]}


def _proposition_en_json(p, entrees: dict | None = None) -> dict:
    """Une proposition ; `entrees` (lues par `File.entrees_des`) : ce qu'elle nomme, dans son état
    d'aujourd'hui — de quoi montrer ce qui a été pris ou clos depuis."""
    noms = [i for i in (*p.ordre, *p.ordre_applique, *([p.entree_id] if p.entree_id else []))]
    vues = {}
    for i in noms:
        e = (entrees or {}).get(i)
        if e is not None and str(i) not in vues:
            vues[str(i)] = {'id': e.id, 'titre': e.titre, 'chantier': e.chantier, 'fiche': e.fiche,
                            'machine': e.machine, 'etat': e.etat}
    return {'id': p.id, 'genre': p.genre, 'entree_id': p.entree_id, 'machine': p.machine,
            'ordre': list(p.ordre), 'par': p.par, 'etat': p.etat, 'decidee_par': p.decidee_par,
            'creee_le': _iso(p.creee_le), 'decidee_le': _iso(p.decidee_le),
            'ordre_applique': list(p.ordre_applique), 'modifiee': p.modifiee, 'entrees': vues,
            'chantier': p.chantier}


def _propositions_en_json(f, propositions) -> list:
    entrees = f.entrees_des(propositions) if propositions else {}
    return [_proposition_en_json(p, entrees) for p in propositions]


def _file_en_json(etat, ecarts: list | None = None, f=None) -> dict:
    garees = getattr(etat, 'garees', None) or {}
    toutes = ([e for l in etat.machines.values() for e in l] + etat.sans_machine + etat.closes
              + [e for l in garees.values() for e in l])
    etats = _etats_des_executants(toutes)
    entrees = f.entrees_des(etat.propositions) if (f is not None and etat.propositions) else {}
    return {'presente': etat.presente, 'ecarts': ecarts,
            'machines': {m: [_entree_en_json(e, etats) for e in l] for m, l in etat.machines.items()},
            'sans_machine': [_entree_en_json(e, etats) for e in etat.sans_machine],
            'propositions': [_proposition_en_json(p, entrees) for p in etat.propositions],
            'closes': [_entree_en_json(e, etats) for e in etat.closes],
            # Les chantiers en pause : leurs entrées à venir, hors des colonnes actives.
            'garees': {c: [_entree_en_json(e, etats) for e in l] for c, l in garees.items()},
            '_source': _nom_de_la_machine()}


def _epingles_en_json(f) -> dict:
    return {'presente': f.a_les_epingles,
            'epingles': [{'id': e.id, 'fiche': e.fiche, 'cible': e.cible, 'rang': e.rang,
                          'par': e.par, 'quand': _iso(e.quand)} for e in f.epingles()],
            '_source': _nom_de_la_machine()}


async def _annoncer_la_file(f) -> dict:
    etat = _file_en_json(f.lister(), _ecarts_de_la_file(f), f)
    await _broadcast({'type': 'file:change', 'payload': etat})
    return etat


def _place_pour_du_lourd(f) -> dict:
    """Reste-t-il de la place pour une tâche lourde ? Au plus `LOURDES_MAX` en tout.

    Deux mesures, la plus haute compte : les entrées lourdes PRISES dans la file (toutes
    machines), et les constructions EN COURS mesurées par `charge.py` ici et chez chaque
    peer joignable (un `cargo build` = une). Le maximum, pas la somme : une lourde prise
    qui compile serait comptée deux fois. Un peer muet ne compte pas, et se dit."""
    import charge
    prises = f.lourdes_prises()
    try:
        constructions = int(charge.instantane(avec_oomd=False).get('constructions') or 0)
    except Exception:                                       # noqa: BLE001 — pas de /proc : on ne sait pas
        constructions = 0
    muets = []
    for peer in _load_peers():
        recu = _fetch_peer_charge(peer['url'])
        if isinstance(recu, dict):
            constructions += int(recu.get('constructions') or 0)
        else:
            muets.append(peer['name'])
    en_cours = max(prises, constructions)
    return {'place': en_cours < LOURDES_MAX, 'lourdes_prises': prises,
            'constructions': constructions, 'max': LOURDES_MAX, 'peers_muets': muets}


@app.get('/file')
def file_lire(
    machine:       str | None = Query(None),
    closes:        int        = Query(0, ge=0, le=200),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """La file : par machine, les sans-machine à part, les propositions ouvertes.

    `closes` : les N dernières faites ou retirées. `presente: false` — la base n'a pas les tables.
    Chaque entrée porte ses `executants` : les claims à qui elle est confiée
    (`bsi-claim.sh open … --entree <id>`), leur statut et leur dernier signe de vie.

    `garees` : par chantier, les entrées d'un chantier en pause — absentes des colonnes
    `machines` et `sans_machine`, qui ne montrent que la file active."""
    _lire_la_file(request, authorization)
    f = _file_du_moteur()

    def _lire_vue_file():
        vue = _file_en_json(f.lister(machine, closes=closes), _ecarts_de_la_file(f), f)
        # le sélecteur global ne dépend pas du nombre de clôtures affichées.
        if not machine:
            vue['chantiers'] = f.chantiers()
        return vue

    return _geste_de_file(_lire_vue_file)


@app.get('/file/tient')
def file_tient(
    agent_session: str        = Query(..., min_length=1, max_length=128),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """La garde d'une PR : la session `agent_session` tient-elle une entrée prise ?

    `brain-forge.py create` l'interroge avant d'ouvrir la PR. Lecture seule.

    Ses claims (ouverts ou non) ; tenir = une entrée prise par l'un d'eux, ou confiée à l'un
    d'eux. Concernée dès qu'elle a un claim ouvert, quel que soit son type : toute session
    inscrit son travail dans la file. `refus` : le message à dire, avec les commandes ; `null`
    quand la session tient, ou n'est pas concernée (`raison` dit pourquoi)."""
    _lire_la_file(request, authorization)
    f = _file_du_moteur()
    claims = [_etat_du_claim(r) for r in _claims_de_la_session(agent_session)]
    g = _geste_de_file(lambda: f.garde_de_la_pr(claims, machine=_nom_de_la_machine()))
    return {'agent_session': agent_session, 'concernee': g.concernee, 'tient': g.tient,
            'claims': sorted(c.sess_id for c in claims if c.statut == 'open'),
            'entrees': [{'id': e.id, 'titre': e.titre, 'prise_par': e.prise_par} for e in g.entrees],
            'refus': g.refus, 'raison': g.raison}


@app.post('/file')
async def file_ajouter(
    body:    dict    = Body(...),
    request: Request = None,
):
    """Ajoute une entrée en bas de sa machine. L'owner, un pilote, ou une session dans son chantier.

    `titre`, `chantier`, `fiche`, `lien`, `machine` (ou rien : là où il y a de la place),
    `lourde`. `prendre: true` : ajoutée PRISE par qui l'ajoute, d'un seul geste — sans `machine`,
    sur celle de ce moteur (`brain file --ajouter … --prendre`). Une session (ni owner
    ni pilote) l'ajoute dans son chantier — le projet de son claim — sinon 403 qui le nomme.
    `file:change` sur /ws, comme chaque écriture de la file."""
    _readonly_guard()
    f = _file_du_moteur()
    par = _qui_ecrit(request, body, 'ajouter', f, chantier=body.get('chantier'))
    prendre = bool(body.get('prendre'))
    machine = _machine_connue(body.get('machine')) or (_nom_de_la_machine() if prendre else None)
    e = _geste_de_file(lambda: f.ajouter(
        titre=body.get('titre'), chantier=body.get('chantier'), par=par, machine=machine,
        fiche=body.get('fiche'), lien=body.get('lien'), lourde=bool(body.get('lourde')), prendre=prendre))
    await _annoncer_la_file(f)
    return _entree_en_json(e)


@app.post('/file/suivant')
async def file_suivant(
    body:    dict    = Body(...),
    request: Request = None,
):
    """Prend la suivante pour `machine`, selon la place pour du lourd.

    La première à venir de la machine, sinon la première sans machine ; une lourde est sautée
    s'il n'y a pas de place (`_place_pour_du_lourd`). `{entree, charge}` — `entree: null` :
    rien à prendre. Une session (ni owner ni pilote) ne reçoit que le travail de son chantier, et
    ce qu'on lui propose."""
    _readonly_guard()
    f = _file_du_moteur()
    acteur = _acteur(request, body)
    _autoriser(f, 'suivant', acteur)
    par = acteur.par
    machine = _machine_connue(body.get('machine'))
    place = _geste_de_file(lambda: _place_pour_du_lourd(f))
    siens = list(acteur.claims) if par != OWNER else []
    chantier_de = acteur if acteur.role == 'session' else None
    from core.file import DejaPrise

    def prendre_la_suivante():
        for _ in range(3):              # une autre session la prend entre-temps : la suivante
            e = f.suivant(machine, place_pour_du_lourd=place['place'], par=par, claims=siens,
                          chantier_de=chantier_de)
            if e is None:
                return None
            try:
                return f.prendre(e.id, par=par, machine=machine, claims=siens, outrepasse=par == OWNER)
            except DejaPrise:
                continue
        return None
    prise = _geste_de_file(prendre_la_suivante)
    if prise is not None:
        await _annoncer_la_file(f)
    return {'entree': _entree_en_json(prise), 'charge': place}


@app.post('/file/ordre')
async def file_ordre(
    body:    dict    = Body(...),
    request: Request = None,
):
    """Réordonne les entrées à venir d'une machine. L'owner seul — le pilote le propose.

    `machine` (ou rien : les sans-machine), `ids` : la liste complète de ses entrées à venir. Une
    session : 403, qui dit qu'elle inscrit et prend son travail à la place."""
    _readonly_guard()
    f = _file_du_moteur()
    _qui_ecrit(request, body, 'ordre', f)
    machine = _machine_connue(body.get('machine'))
    _geste_de_file(lambda: f.reordonner(machine, body.get('ids') or []))
    return await _annoncer_la_file(f)


@app.post('/file/propositions')
async def file_proposer(
    body:    dict    = Body(...),
    request: Request = None,
):
    """Propose à l'owner un ordre, une bascule, un retrait, ou de garer / reprendre un chantier.

    `ordre` (`machine`, `ids`), `bascule` (`entree_id`, `machine`), `retrait` (`entree_id`),
    `garer` / `reprendre` (`chantier` : toutes ses entrées à venir quittent la file active, ou y
    reviennent à leur place —) — refusée tout de suite si elle ne pourrait pas s'appliquer. Une
    session (ni owner ni pilote) propose seulement de retirer l'une de SES entrées ; le reste : 403."""
    _readonly_guard()
    f = _file_du_moteur()
    par = _qui_ecrit(request, body, 'proposer', f, genre=body.get('genre'),
                     entree_id=body.get('entree_id') if body.get('genre') == 'retrait' else None)
    p = _geste_de_file(lambda: f.proposer(body.get('genre') or '', par=par,
                                          entree_id=body.get('entree_id'),
                                          machine=_machine_connue(body.get('machine')),
                                          ordre=body.get('ids'),
                                          chantier=body.get('chantier')))
    await _annoncer_la_file(f)
    return _geste_de_file(lambda: _propositions_en_json(f, [p])[0])


@app.get('/file/propositions/passees')
def file_propositions_passees(
    limite:        int        = Query(50, ge=1, le=500),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Les propositions décidées, les plus récentes d'abord.

    Acceptées (modifiées ou non) et refusées. Chacune porte `entrees` : les entrées qu'elle nomme, dans leur état d'aujourd'hui (ce qui a été
    pris ou clos depuis se voit) ; `ordre_applique` et `modifiee` : ce que l'owner a vraiment
    appliqué. `presente: false` — la base n'a pas les tables."""
    _lire_la_file(request, authorization)
    f = _file_du_moteur()
    if not f.a_la_file:
        return {'presente': False, 'propositions': [], '_source': _nom_de_la_machine()}
    passees = _geste_de_file(lambda: f.propositions_passees(limite))
    return {'presente': True, 'propositions': _geste_de_file(lambda: _propositions_en_json(f, passees)),
            '_source': _nom_de_la_machine()}


@app.post('/file/propositions/{prop_id}/accepter')
async def file_accepter(
    prop_id: int,
    body:    dict | None = Body(None),
    request: Request     = None,
):
    """L'owner accepte : la proposition s'applique.

    La file a bougé depuis : 409, et la proposition reste ouverte. `ids` (un ordre) : l'ordre de
    l'owner, réarrangé — le sien s'applique, la proposition se ferme « acceptée, modifiée »
    (`modifiee`, `ordre_applique`)."""
    _readonly_guard()
    f = _file_du_moteur()
    par = _qui_ecrit(request, body, 'accepter', f)
    ids = (body or {}).get('ids')
    p = _geste_de_file(lambda: f.accepter(prop_id, par=par, ordre=ids))
    await _annoncer_la_file(f)
    return _geste_de_file(lambda: _propositions_en_json(f, [p])[0])


@app.post('/file/propositions/{prop_id}/rejouer')
async def file_rejouer(
    prop_id: int,
    body:    dict | None = Body(None),
    request: Request     = None,
):
    """L'owner rejoue une proposition passée : un geste neuf, maintenant. L'owner seul.

    La proposition d'origine ne change pas. Un ordre : les entrées prises ou closes depuis
    tombent, celles arrivées depuis suivent ; `ids` : l'ordre de l'owner, réarrangé (la liste
    complète des entrées à venir). Une ouverte : 409 (elle s'accepte). Rend la file, comme
    `POST /file/ordre`."""
    _readonly_guard()
    f = _file_du_moteur()
    _qui_ecrit(request, body, 'rejouer', f)
    ids = (body or {}).get('ids')
    _geste_de_file(lambda: f.rejouer(prop_id, ordre=ids))
    return await _annoncer_la_file(f)


@app.post('/file/propositions/{prop_id}/refuser')
async def file_refuser(
    prop_id: int,
    body:    dict | None = Body(None),
    request: Request     = None,
):
    """L'owner refuse : rien ne bouge, la proposition se ferme."""
    _readonly_guard()
    f = _file_du_moteur()
    par = _qui_ecrit(request, body, 'refuser', f)
    p = _geste_de_file(lambda: f.refuser(prop_id, par=par))
    await _annoncer_la_file(f)
    return _geste_de_file(lambda: _propositions_en_json(f, [p])[0])


@app.post('/file/{entree_id}/prendre')
async def file_prendre(
    entree_id: int,
    body:      dict | None = Body(None),
    request:   Request     = None,
):
    """Prend une entrée à venir. L'owner, un pilote, ou une session.

    `machine` : celle qui la reçoit, si elle n'en a pas. Déjà prise : 409. Proposée à une autre
    session : 409, qui dit à qui. Une session (ni owner ni pilote) prend une entrée de son
    chantier, ou qu'elle a ajoutée, ou qu'on lui propose ; une autre : 403."""
    _readonly_guard()
    body = body or {}
    f = _file_du_moteur()
    acteur = _acteur(request, body)
    _autoriser(f, 'prendre', acteur, entree_id=entree_id)
    par = acteur.par
    machine = _machine_connue(body.get('machine'))
    siens = list(acteur.claims) if par != OWNER else []
    # Une entrée proposée à une session ne se prend que par elle ; l'owner, qui l'a proposée, la reprend.
    e = _geste_de_file(lambda: f.prendre(entree_id, par=par, machine=machine, claims=siens,
                                         outrepasse=par == OWNER))
    await _annoncer_la_file(f)
    return _entree_en_json(e)


@app.post('/file/{entree_id}/reprendre-entree')
async def file_reprendre_entree(
    entree_id: int,
    body:      dict | None = Body(None),
    request:   Request     = None,
):
    """Transfère une prise orpheline sans la remettre en file.

    Même expiré, un claim ouvert bloque. Le CORE distingue le repreneur des autres
    claims de la même conversation. Une lecture incomplète ne vaut pas fermeture."""
    _readonly_guard()
    f = _file_du_moteur()
    acteur = _acteur(request, body or {})
    _autoriser(f, 'reprendre_entree', acteur, entree_id=entree_id)
    entree = _geste_de_file(lambda: f.entree(entree_id))
    if entree is None:
        raise HTTPException(status_code=404, detail=f"entrée inconnue : {entree_id}")
    ids = {x.claim for x in entree.executants}
    if entree.prise_par:
        ids.add(entree.prise_par)
    if acteur.par != OWNER:
        ids.add(acteur.par)
    try:
        lignes = _lignes_des_claims(sorted(ids))
        agents = {r['agent_session'] for r in lignes.values() if r.get('agent_session')}
        for agent in agents:
            lignes.update({r['sess_id']: r for r in _claims_de_la_session(agent)})
        claims = {k: _etat_du_claim(r) for k, r in lignes.items()}
    except Exception as exc:
        log.warning('reprise de la file : claims illisibles (%s)', type(exc).__name__)
        raise HTTPException(status_code=503, detail="claims illisibles : reprise impossible") from exc
    if acteur.par != OWNER and (acteur.par not in claims or claims[acteur.par].statut != 'open'):
        raise HTTPException(status_code=409, detail="claim du repreneur absent ou fermé")
    e = _geste_de_file(lambda: f.reprendre_entree(entree_id, par=acteur.par, claims=claims))
    await _annoncer_la_file(f)
    return _entree_en_json(e)


@app.post('/file/{entree_id}/proposer')
async def file_proposer_a(
    entree_id: int,
    body:      dict    = Body(...),
    request:   Request = None,
):
    """L'owner propose une entrée à venir à une session vivante. L'owner seul.

    `session` : le claim visé — un claim OUVERT (un pilote, ou toute session : elle écrit la
    file), sinon 409 qui nomme les sessions ouvertes ; `null` retire la proposition. La session visée reçoit un signal `INFO` de
    `owner@<machine>` (celle qui perdait la proposition aussi, quand elle est retirée ou
    remplacée) : elle prend l'entrée (`brain file --prendre`) ou la décline avec un mot
    (`POST /file/{id}/decliner`). `signal` : l'identifiant du signal, `null` s'il n'a pas pu partir.
    Une entrée prise ou close, une base sans les colonnes `proposee_a` : 409."""
    _readonly_guard()
    f = _file_du_moteur()
    _qui_ecrit(request, body, 'proposer_a', f)
    claim = body.get('session') or None
    if claim:
        bsi = _bsi_du_reseau()
        cible = bsi.ouverts_par_id(claim) if isinstance(claim, str) else None
        if cible is None:
            ouvertes = sorted(c.sess_id for c in bsi.ouverts())
            raise HTTPException(status_code=409,
                                detail=f"{claim!r} n'est pas une session ouverte — "
                                       f"les sessions ouvertes : {', '.join(ouvertes) or 'aucune'}")
    avant = _geste_de_file(lambda: f.entree(entree_id))
    e = _geste_de_file(lambda: f.proposer_a(entree_id, claim))
    if avant is not None and avant.proposee_a and avant.proposee_a != claim:
        await _signal_de_l_owner(avant.proposee_a, f"l'entrée #{e.id} « {e.titre} » ne t'est plus proposée"
                                 + (f" (proposée à {claim})" if claim else " (proposition retirée)"),
                                 projet=e.chantier)
    sig = None
    if claim:
        g = await _signal_de_l_owner(
            claim, f"l'owner te propose l'entrée #{e.id} « {e.titre} » [{e.chantier}] : "
                   f"brain file --prendre {e.id}, ou brain file --decliner {e.id} --mot \"…\"",
            projet=e.chantier)
        sig = g['sig_id'] if g else None
    await _annoncer_la_file(f)
    return {**_entree_en_json(e), 'signal': sig}


@app.post('/file/{entree_id}/decliner')
async def file_decliner(
    entree_id: int,
    body:      dict    = Body(...),
    request:   Request = None,
):
    """La session à qui l'entrée est proposée la décline, avec un mot. Une session.

    `mot` exigé. L'entrée redevient à tous (à venir, non proposée) ; l'owner reçoit un signal
    `INFO` signé par la session, avec le mot. Une autre session que la visée (ou une du même
    Claude Code) : 409, qui dit à qui. Non proposée : 409."""
    _readonly_guard()
    f = _file_du_moteur()
    acteur = _acteur(request, body)
    if acteur.role == OWNER:
        raise HTTPException(status_code=403, detail="décliner, c'est la session à qui l'entrée est proposée — "
                                                    "l'owner retire sa proposition : POST /file/{id}/proposer "
                                                    "avec session null")
    _autoriser(f, 'decliner', acteur, entree_id=entree_id)
    par, siens = acteur.par, list(acteur.claims)
    e = _geste_de_file(lambda: f.decliner(entree_id, par=par, mot=body.get('mot'), claims=siens))
    mot = ' '.join(str(body.get('mot')).split())
    try:
        g = _bsi_du_reseau().emettre(de=par, pour=_owner_ici(), type_='INFO', projet=e.chantier,
                                     payload=f"{par} décline l'entrée #{e.id} « {e.titre} » : {mot}")
        await _broadcast({'type': 'bsi:signal:new', 'payload': _signal_en_json(g)})
    except ValueError as exc:
        log.warning("signal du refus de l'entrée %s à l'owner refusé : %s", e.id, exc)
    await _annoncer_la_file(f)
    return _entree_en_json(e)


# ── L'invitation — la porte du moteur, sans rien exiger encore ───────────────────────
#
# Qui tient une entrée INVITE une session (par son claim : la porte lit au registre l'identité
# derrière) ; l'invitée ACCEPTE ou décline elle-même — deux gestes (tranché de l'owner). Les
# droits sont au CORE (`File.autoriser`) ; la porte n'apporte que ce que le CORE ne peut pas
# lire : le registre des claims, et la marque de l'owner.
#
# Ces routes naissent sans appelant ancien à ménager : le rôle d'owner n'y est PAS donné « par
# absence » d'identité de session. Sans identité, il faut la marque de l'owner — sinon 403.
#
# L'ancienne porte (`POST /bsi/claims` avec `entree`) marche encore : les deux chemins
# coexistent, et chaque inscription par l'ancien est comptée (`GET /file/ancien-chemin`).
#
# LA PORTE PARLE EN CLAIMS (tranché de l'owner) : elle ne rend jamais
# l'identité de session de l'invitée — ni dans une réponse, ni dans une lecture, ni dans un
# signal. Une invitation se désigne par le claim invité, ou par son numéro. La rendre à qui
# invite, c'était lui tendre de quoi accepter à la place de l'invitée.
#
# LA LIMITE, écrite : l'identité de session est DÉCLARÉE par l'outil qui appelle, pas vérifiée
# par le moteur, et d'autres routes la rendent encore. Une acceptation est donc ENREGISTRÉE
# sous une identité déclarée ; son attribution n'est pas prouvée. Deux gestes, pas la preuve de
# deux auteurs : la porte ferme l'erreur, pas la fraude délibérée.

def _acteur_des_invitations(request, body: dict | None):
    """Comme `_acteur`, sans l'owner par absence : sans identité de session, la marque de
    l'owner est exigée."""
    if not (body or {}).get('agent_session'):
        _readonly_guard()
        if not _is_localhost(request):
            raise HTTPException(status_code=403, detail='écrire dans la file : boucle locale seulement')
        if not _l_owner_se_declare(request):
            raise HTTPException(
                status_code=403,
                detail="ni identité de session, ni marque de l'owner : les invitations ne donnent pas le rôle "
                       "d'owner par absence. Une session : son outil porte son identité (son claim ouvert) ; "
                       "l'owner : brain owner file …")
        from core.file import Acteur
        return Acteur.l_owner()
    return _acteur(request, body)


def _file_des_invitations():
    f = _file_du_moteur()
    if not hasattr(f, 'inviter'):
        raise HTTPException(status_code=409, detail="ce moteur tourne sur un CORE d'avant les invitations — "
                                                    "le mettre à jour")
    return f


def _session_invitable(claim) -> tuple:
    """Le claim OUVERT visé, et l'identité de session derrière — ou le refus, qui dit quoi faire."""
    bsi = _bsi_du_reseau()
    cible = bsi.ouverts_par_id(claim) if isinstance(claim, str) and claim else None
    if cible is None:
        raise HTTPException(
            status_code=409,
            detail=f"{claim!r} n'est pas un claim ouvert — la session à inviter ouvre d'abord le sien (sans "
                   "parent ni entrée : il ne donne aucun droit sur cette entrée) et te donne son identifiant")
    session = (cible.agent_session or '').strip()
    if not session:
        raise HTTPException(
            status_code=409,
            detail=f"{cible.sess_id} ne porte pas d'identité de session : rien ne dirait que c'est elle qui "
                   "accepte. Elle rouvre son claim depuis son outil (l'identité s'y enregistre), puis réinvite")
    return cible, session


def _claim_de_l_invitee(i) -> str | None:
    """Un claim derrière l'identité invitée, pour la NOMMER sans la dire : son claim ouvert le
    plus ancien, à défaut le dernier connu, à défaut rien (elle se désigne alors par son numéro)."""
    try:
        ouvert = _bsi_du_reseau().claim_de_la_session(i.session)
        if ouvert:
            return ouvert
        # « Le dernier connu » : le plus RÉCENT par la clé du CORE (l'instant, puis l'identifiant
        # à date égale). Cette clé range une date absente ou illisible APRÈS les autres — juste
        # pour désigner le plus ancien, faux ici : prise telle quelle, un claim sans date
        # devenait « le dernier connu » (relevé par Antigravity). Les claims datés d'abord ; un
        # claim sans date lisible ne nomme l'invitée que s'il n'y en a aucun autre.
        from core.bsi import cle_d_anciennete
        connus = sorted(_claims_de_la_session(i.session), key=cle_d_anciennete)
        dates = [c for c in connus if not cle_d_anciennete(c)[0]]
        return (dates or connus)[-1]['sess_id'] if connus else None
    except Exception as exc:                              # noqa: BLE001 — un nom en moins, pas un refus
        log.warning("claim de l'invitée illisible (%s)", type(exc).__name__)
        return None


def _invitation_en_json(i, e=None, claim: str | None = None) -> dict:
    """Une invitation, SANS l'identité de session de l'invitée : son numéro (`id`) et un claim
    qui la nomme (`claim` ; `null` : aucun n'est lisible, le numéro la désigne)."""
    d = {'id': getattr(i, 'id', None), 'entree_id': i.entree_id, 'claim': claim or _claim_de_l_invitee(i),
         'tenant': i.tenant, 'par': i.par, 'mot': i.mot, 'quand': _iso(i.quand), 'valable': i.valable}
    if e is not None:
        d['entree'] = {'id': e.id, 'titre': e.titre, 'chantier': e.chantier, 'fiche': e.fiche, 'lien': e.lien,
                       'etat': e.etat, 'prise_par': e.prise_par}
    return d


async def _signal_d_invitation(de: str, pour: str, payload: str, projet: str | None):
    """Un signal `INFO` de `de` à `pour` ; l'identifiant, ou `None` s'il n'a pas pu partir — le
    geste est fait quand même, et la réponse le dit (`signal: null`)."""
    try:
        g = _bsi_du_reseau().emettre(de=de, pour=pour, type_='INFO', payload=payload, projet=projet)
        return (await _signal_cree(g))['sig_id']
    except Exception as exc:                              # noqa: BLE001 — le geste a eu lieu
        log.warning("signal d'invitation de %s à %s non remis : %s", de, pour, type(exc).__name__)
        return None


def _geste_sans_l_identite(fn, session: str, nom: str):
    """`_geste_de_file`, pour un geste de qui invite : les refus du CORE nomment la session par son
    identité (« agent-x y est déjà invitée ») — la porte la remplace par le nom qu'elle a le droit
    de dire (le claim, ou le numéro de l'invitation)."""
    try:
        return _geste_de_file(fn)
    except HTTPException as exc:
        if session and isinstance(exc.detail, str) and session in exc.detail:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail.replace(session, nom)) from None
        raise


def _le_mot(body: dict | None):
    """`mot` : un texte, ou rien — un objet ou une liste n'est pas un mot."""
    mot = (body or {}).get('mot')
    if mot is not None and not isinstance(mot, str):
        raise HTTPException(status_code=400, detail="`mot` : une ligne de texte")
    return mot


def _signe(acteur) -> str:
    """Le nom qui signe un signal : le claim de la session, ou `owner@<machine>`."""
    return _owner_ici() if acteur.role == OWNER else acteur.par


@app.get('/file/invitations')
def file_invitations_lire(
    agent_session: str | None = Query(None),
    entree:        int | None = Query(None),
    request:       Request    = None,
):
    """Les invitations EN ATTENTE. Boucle locale.

    Une session (`agent_session`) : celles qui LA visent — l'entrée, la fiche, le mot, qui
    invite ; `valable: false` dit une invitation caduque (l'entrée a changé de mains). Avec
    `entree` : celles de cette entrée, pour qui la tient (ou l'owner) — de quoi savoir ce qu'on
    peut révoquer. L'owner, par sa marque : toutes. Sans identité ni marque : 403.
    Chacune porte son numéro (`id`) et un claim qui nomme l'invitée (`claim`, `null` si aucun
    n'est lisible) — jamais son identité de session.
    `presente: false` — la base n'a pas encore la table."""
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail='boucle locale seulement')
    f = _file_des_invitations()
    if agent_session:
        acteur = _acteur_de_la_session(agent_session)
    elif _l_owner_se_declare(request):
        from core.file import Acteur
        acteur = Acteur.l_owner()
    else:
        raise HTTPException(status_code=403, detail="ni identité de session, ni marque de l'owner")
    if entree is not None:
        _autoriser(f, 'inviter', acteur, entree_id=entree)
        lues = _geste_de_file(lambda: f.invitations(entree_id=entree, caduques=True))
    elif acteur.role == OWNER:
        lues = f.invitations(caduques=True)
    elif not acteur.session:
        lues = []
    else:
        lues = f.invitations(session=acteur.session, caduques=True)
    entrees = {}
    for i in lues:
        if i.entree_id not in entrees:
            entrees[i.entree_id] = f.entree(i.entree_id)
    la_sienne = acteur.par if (acteur.role != OWNER and entree is None) else None
    return {'presente': bool(f.a_les_invitations),
            'invitations': [_invitation_en_json(i, entrees.get(i.entree_id), la_sienne) for i in lues],
            '_source': _nom_de_la_machine()}


@app.post('/file/{entree_id}/invitations')
async def file_inviter(
    entree_id: int,
    body:      dict    = Body(...),
    request:   Request = None,
):
    """Qui TIENT l'entrée invite une session à en devenir exécutant.

    `claim` : le claim OUVERT de la session visée — la porte lit au registre l'identité derrière,
    c'est elle qui est invitée (un autre claim de la même session pourra accepter). `mot` : la
    mission et ses limites, une ligne — exigé si l'entrée n'a ni fiche ni lien. Rien n'est confié :
    l'invitée accepte (`POST /file/{id}/invitations/accepter`) ou décline.

    Le droit : un pilote, ou une session `work`/`brain`, sur l'entrée qu'il TIENT ; ou l'owner,
    par sa marque (403 sinon). Refusés (409), avec ce qu'il faut faire : un claim fermé ou sans
    identité de session ; la session qui tient l'entrée (on ne s'invite pas soi-même — un
    sous-agent qui partage l'identité du pilote travaille sous sa responsabilité) ; une session
    déjà exécutante de l'entrée. L'invitée reçoit un signal ; `signal: null` — il n'a pas pu
    partir, l'invitation existe quand même et se lit par `GET /file/invitations`."""
    _readonly_guard()
    f = _file_des_invitations()
    acteur = _acteur_des_invitations(request, body)
    _autoriser(f, 'inviter', acteur, entree_id=entree_id)
    cible, session = _session_invitable(body.get('claim'))
    e = _geste_de_file(lambda: f.entree(entree_id))
    if e is not None and e.prise_par and cible.sess_id in _claims_de_la_meme_session(e.prise_par):
        raise HTTPException(
            status_code=409,
            detail=f"{cible.sess_id} est la session qui tient l'entrée : on ne s'invite pas soi-même. Un "
                   "sous-agent de ton outil partage ton identité : il travaille sous ta responsabilité, sans "
                   "invitation. Une autre session (une autre fenêtre, un autre outil) a son propre claim")
    deja = sorted({x.claim for x in (e.executants if e is not None else [])}
                  & set(_claims_de_la_meme_session(cible.sess_id)))
    if deja:
        raise HTTPException(status_code=409,
                            detail=f"cette session est déjà exécutante de l'entrée ({', '.join(deja)}) — "
                                   "rien à inviter")
    mot = _le_mot(body)
    i = _geste_sans_l_identite(lambda: f.inviter(entree_id, session, par=acteur.par, mot=mot),
                               session, cible.sess_id)
    quoi = ' · '.join(x for x in (f"fiche {e.fiche}" if e.fiche else None, e.lien) if x)
    sig = await _signal_d_invitation(
        _signe(acteur), cible.sess_id,
        f"{_signe(acteur)} t'invite à devenir exécutant de l'entrée #{e.id} « {e.titre} » [{e.chantier}]"
        + (f" — {quoi}" if quoi else "") + (f". La mission et ses limites : {i.mot}" if i.mot else "")
        + f". Rien ne t'est confié tant que tu n'as pas accepté : brain file --accepter-invitation {e.id}, "
          f"ou brain file --decliner-invitation {e.id} --mot \"…\"",
        e.chantier)
    return {**_invitation_en_json(i, e, cible.sess_id), 'signal': sig}


@app.post('/file/{entree_id}/invitations/accepter')
async def file_accepter_invitation(
    entree_id: int,
    body:      dict    = Body(...),
    request:   Request = None,
):
    """La session invitée accepte : son claim devient exécutant de l'entrée. Elle seule.

    L'acteur est lu au registre par l'identité de la requête, jamais déclaré : l'owner
    n'accepte pas pour un autre (403), une session non invitée non plus (403). Une invitation
    caduque — l'entrée a changé de mains — : 409. Qui avait invité reçoit un signal."""
    _readonly_guard()
    f = _file_des_invitations()
    acteur = _acteur_des_invitations(request, body)
    _autoriser(f, 'accepter_invitation', acteur, entree_id=entree_id)
    en_attente = f.invitations(entree_id=entree_id, session=acteur.session, caduques=True)
    _geste_de_file(lambda: f.accepter_invitation(entree_id, acteur))
    e = f.entree(entree_id)
    sig = None
    if en_attente:
        qui = _owner_ici() if en_attente[0].par == OWNER else en_attente[0].par
        sig = await _signal_d_invitation(
            acteur.par, qui, f"{acteur.par} a accepté ton invitation : il est exécutant de l'entrée "
                             f"#{e.id} « {e.titre} »", e.chantier)
    await _annoncer_la_file(f)
    return {**_entree_en_json(e), 'signal': sig}


@app.post('/file/{entree_id}/invitations/decliner')
async def file_decliner_invitation(
    entree_id: int,
    body:      dict    = Body(...),
    request:   Request = None,
):
    """La session invitée décline, avec un mot (exigé). Elle seule.

    L'invitation tombe ; le refus se dit dans l'activité de l'entrée, et qui avait invité
    reçoit un signal avec le mot."""
    _readonly_guard()
    f = _file_des_invitations()
    acteur = _acteur_des_invitations(request, body)
    _autoriser(f, 'decliner_invitation', acteur, entree_id=entree_id)
    mot = ' '.join((_le_mot(body) or '').split())
    if not mot:
        raise HTTPException(status_code=400, detail="décliner une invitation demande un mot : pourquoi")
    i = _geste_de_file(lambda: f.decliner_invitation(entree_id, acteur, mot=mot))
    e = f.entree(entree_id)
    qui = _owner_ici() if i.par == OWNER else i.par
    sig = await _signal_d_invitation(
        acteur.par, qui, f"{acteur.par} décline ton invitation sur l'entrée #{e.id} « {e.titre} » : {mot}",
        e.chantier)
    await _annoncer_la_file(f)
    return {**_invitation_en_json(i, e, acteur.par), 'signal': sig}


@app.post('/file/{entree_id}/invitations/revoquer')
async def file_revoquer_invitation(
    entree_id: int,
    body:      dict    = Body(...),
    request:   Request = None,
):
    """Retire une invitation EN ATTENTE.

    `claim` : le claim invité (la porte lit son identité au registre, ouvert ou non) ; ou
    `invitation` : son numéro, tel que `GET /file/invitations?entree=` le rend — pour une
    invitée dont aucun claim n'est lisible. Jamais l'identité de session : la porte ne la rend
    pas et ne l'accepte pas ici (400). Le droit est jugé par le geste du CORE, sur l'invitation
    qu'il efface : chacun n'annule que SA propre invitation, celle de l'owner lui est réservée
    (403). Une invitation acceptée ne se révoque pas : c'est un exécutant."""
    _readonly_guard()
    f = _file_des_invitations()
    acteur = _acteur_des_invitations(request, body)
    if 'session' in body:
        raise HTTPException(status_code=400, detail="révoquer une invitation : par `claim` (le claim invité) ou "
                                                    "par `invitation` (son numéro) — la porte parle en claims, "
                                                    "pas en identités de session")
    claim, numero = body.get('claim') or None, body.get('invitation')
    if bool(claim) == (numero is not None):
        raise HTTPException(status_code=400, detail="révoquer une invitation : `claim` (le claim invité) OU "
                                                    "`invitation` (son numéro) — l'un des deux")
    if claim:
        ligne = _lignes_des_claims([claim]).get(claim) if isinstance(claim, str) else None
        session = ((ligne or {}).get('agent_session') or '').strip() or None
        if not session:
            raise HTTPException(
                status_code=409,
                detail=f"{claim!r} : claim inconnu, ou sans identité de session — lis les invitations de "
                       f"l'entrée (brain file --invitations --entree {entree_id}) et révoque par son numéro "
                       "(--invitation <n>)")
    else:
        if type(numero) is not int:
            raise HTTPException(status_code=400, detail="`invitation` : le numéro de l'invitation, un entier")
        # Lue sur CETTE entrée seulement : un numéro d'une autre entrée ne désigne rien ici. Le
        # droit de la lire n'est pas jugé ici — c'est le geste du CORE qui juge, juste après.
        en_attente = _geste_de_file(lambda: f.invitations(entree_id=entree_id, caduques=True))
        session = next((i.session for i in en_attente if getattr(i, 'id', None) == numero), None)
        if session is None:
            _autoriser(f, 'inviter', acteur, entree_id=entree_id)     # qui ne la tient pas n'apprend rien
            raise HTTPException(status_code=409, detail=f"aucune invitation en attente n° {numero} sur "
                                                        f"l'entrée {entree_id}")
    i = _geste_sans_l_identite(lambda: f.revoquer_invitation(entree_id, session, acteur),
                               session, claim or f"l'invitation n° {numero}")
    e = f.entree(entree_id)
    pour = claim if (claim and _bsi_du_reseau().ouverts_par_id(claim)) else _bsi_du_reseau().claim_de_la_session(i.session)
    sig = None
    if pour:
        sig = await _signal_d_invitation(
            _signe(acteur), pour, f"{_signe(acteur)} retire son invitation sur l'entrée #{e.id} « {e.titre} » : "
                                  "il n'y a plus rien à accepter", e.chantier)
    return {**_invitation_en_json(i, e, claim), 'signal': sig}


# ── L'ancien chemin, compté ──────────────────────────────────────────────────────────
#
# Tant que `POST /bsi/claims` inscrit encore un exécutant par `entree`, chaque inscription est
# journalisée et comptée — en trois cas, par l'identité de session du claim ouvert comparée à
# celle du claim qui tient l'entrée :
#   meme_identite        un pilote qui inscrit son propre sous-agent (il partage son identité)
#   identite_distincte   une AUTRE session inscrite sans invitation : ce que la fermeture refusera
#   indeterminee         l'une des deux identités manque : on ne sait pas — ce n'est pas un zéro
# La fermeture de l'ancienne porte attend que `identite_distincte` reste à zéro ; `indeterminee`
# se lit avec elle. Le relevé ne fait jamais échouer une ouverture de claim.
RELEVE_ANCIEN_CHEMIN: Path | None = None    # None : `$XDG_STATE_HOME/brain/file-ancien-chemin.json`
CAS_DE_L_ANCIEN_CHEMIN = ('meme_identite', 'identite_distincte', 'indeterminee')
DERNIERS_DE_L_ANCIEN_CHEMIN = 20
_VERROU_ANCIEN_CHEMIN = threading.Lock()
_ANCIEN_CHEMIN_NON_COMPTEES = 0             # inscriptions que CE moteur n'a pas pu noter, depuis son lancement


def _releve_ancien_chemin() -> Path:
    if RELEVE_ANCIEN_CHEMIN is not None:
        return RELEVE_ANCIEN_CHEMIN
    etat = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local' / 'state')
    return Path(etat) / 'brain' / 'file-ancien-chemin.json'


def _lire_l_ancien_chemin() -> dict | None:
    """Le relevé, ou `None` s'il n'a jamais été écrit. Lève `_ReleveIllisible` s'il est là sans
    se lire : un faux zéro ferait croire la porte prête à fermer."""
    try:
        texte = _releve_ancien_chemin().read_text(encoding='utf-8')
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise _ReleveIllisible(type(exc).__name__) from exc
    try:
        d = json.loads(texte)
    except ValueError as exc:
        raise _ReleveIllisible('JSON') from exc
    if (not isinstance(d, dict) or not isinstance(d.get('depuis'), str) or not isinstance(d.get('derniers'), list)
            or any(type(d.get(c)) is not int or d[c] < 0 for c in CAS_DE_L_ANCIEN_CHEMIN)
            or not isinstance(d.get('repris_apres_illisible'), (str, type(None)))):
        raise _ReleveIllisible('forme')
    return d


def _cas_de_l_ancien_chemin(du_claim: str | None, du_tenant: str | None) -> str:
    du_claim, du_tenant = (du_claim or '').strip(), (du_tenant or '').strip()
    if not du_claim or not du_tenant:
        return 'indeterminee'
    return 'meme_identite' if du_claim == du_tenant else 'identite_distincte'


def _noter_l_ancien_chemin(f, entree_id, sess_id: str, agent_session: str | None) -> None:
    """Une inscription par l'ancien chemin vient d'avoir lieu : la journaliser, la compter."""
    try:
        e = f.entree(entree_id)
        tenant = e.prise_par if e is not None else None
        du_tenant = (_lignes_des_claims([tenant]).get(tenant) or {}).get('agent_session') if tenant else None
        cas = _cas_de_l_ancien_chemin(agent_session, du_tenant)
        log.info("file : %s inscrit exécutant de l'entrée %s par l'ANCIEN chemin (%s, tenue par %s)",
                 sess_id, entree_id, cas, tenant)
        chemin = _releve_ancien_chemin()
        with _VERROU_ANCIEN_CHEMIN:
            chemin.parent.mkdir(parents=True, exist_ok=True)
            with open(chemin.with_suffix('.json.verrou'), 'w') as verrou:
                _verrouiller_le_releve(verrou)
                maintenant = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
                repris = None
                try:
                    releve = _lire_l_ancien_chemin()
                except _ReleveIllisible:
                    # Mis de côté, et la période repart — en le DISANT : des comptes repartis de
                    # zéro sans un mot feraient croire que rien n'a été inscrit avant.
                    chemin.replace(chemin.with_suffix('.json.illisible'))
                    releve, repris = None, maintenant
                if releve is None:
                    releve = {'depuis': maintenant, **{c: 0 for c in CAS_DE_L_ANCIEN_CHEMIN}, 'derniers': [],
                              'repris_apres_illisible': repris}
                releve[cas] += 1
                releve['derniers'] = ([{'quand': maintenant, 'cas': cas, 'claim': sess_id, 'entree': entree_id,
                                        'tenant': tenant}] + releve['derniers'])[:DERNIERS_DE_L_ANCIEN_CHEMIN]
                tmp = chemin.with_suffix(f'.json.{os.getpid()}.tmp')
                tmp.write_text(json.dumps(releve, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
                tmp.replace(chemin)
    except Exception as exc:                              # noqa: BLE001 — jamais au prix de l'ouverture
        global _ANCIEN_CHEMIN_NON_COMPTEES
        _ANCIEN_CHEMIN_NON_COMPTEES += 1
        log.warning("file : inscription par l'ancien chemin NON comptée (%s) — %s sur l'entrée %s",
                    type(exc).__name__, sess_id, entree_id)


@app.get('/file/ancien-chemin')
def file_ancien_chemin(request: Request = None):
    """Les inscriptions d'exécutants par l'ancien chemin, comptées en trois cas. Boucle locale.

    L'ancien chemin : `entree` à l'ouverture d'un claim. À relever avant de fermer cette porte.
    `depuis` nul : rien n'a encore été observé par ce relevé. `lisible` faux : le relevé ne se
    lit pas, les comptes sont nuls — pas zéro. `non_comptees` : les inscriptions que ce moteur
    n'a pas pu noter depuis son lancement (elles sont dans son journal, « NON comptée ») ;
    `complet` est faux dès qu'il y en a une, ou que le relevé a été repris après avoir été
    illisible (`repris_apres_illisible` : quand) — les comptes ne disent alors pas toute la
    période. Un moteur relancé oublie ses `non_comptees` : son journal, lui, les garde."""
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail='boucle locale seulement')
    perdues = _ANCIEN_CHEMIN_NON_COMPTEES
    try:
        d = _lire_l_ancien_chemin()
    except _ReleveIllisible:
        return {'lisible': False, 'depuis': None, **{c: None for c in CAS_DE_L_ANCIEN_CHEMIN}, 'derniers': None,
                'non_comptees': perdues, 'repris_apres_illisible': None, 'complet': False}
    if d is None:
        return {'lisible': True, 'depuis': None, **{c: 0 for c in CAS_DE_L_ANCIEN_CHEMIN}, 'derniers': [],
                'non_comptees': perdues, 'repris_apres_illisible': None, 'complet': not perdues}
    repris = d.get('repris_apres_illisible')
    return {'lisible': True, 'depuis': d['depuis'], **{c: d[c] for c in CAS_DE_L_ANCIEN_CHEMIN},
            'derniers': d['derniers'], 'non_comptees': perdues, 'repris_apres_illisible': repris,
            'complet': not perdues and not repris}


# ── L'auteur d'un geste sur un signal, quand rien ne le nomme : le repli, compté ──
#
# L'owner a tranché : sans session reconnue, lui seul marque ou accuse, avec sa
# marque. D'ici la fermeture, un geste que rien ne signe est encore signé de l'instance — et
# chaque repli est compté, en trois cas qui ne se confondent pas :
#   sans_identite        ni `agent_session`, ni `par`, ni marque : un outil qui ne se nomme pas
#   session_sans_claim   une `agent_session` FOURNIE qu'aucun claim ouvert ne porte (fermé, expiré, inconnu)
#   par_non_resolu       un `par` qui ne nomme aucune session ouverte du réseau
# Le compte se fait à la RÉSOLUTION de l'auteur, avant le geste : un appel qui échoue ensuite
# (signal inconnu, état refusé) y est aussi. Ce sont des résolutions tentées, pas des gestes aboutis.
# `sans_suivi` compte à part ceux arrivés sur une base sans `signal_etats` : l'accusé y passe
# sans garder d'auteur. La fermeture attend que ces comptes restent à zéro ; un zéro ici ne dit
# rien du chemin de secours de `bsi-signal.sh`, qui écrit la base sans passer par le moteur.
RELEVE_DU_REPLI: Path | None = None         # None : `$XDG_STATE_HOME/brain/signaux-auteur-par-repli.json`
CAS_DU_REPLI = ('sans_identite', 'session_sans_claim', 'par_non_resolu')
ROUTES_DU_REPLI = ('accuser', 'suivi')
ROUTE_DU_REPLI_INCONNUE = '(route inconnue)'
DERNIERS_DU_REPLI = 20
_VERROU_DU_REPLI = threading.Lock()
_REPLIS_NON_COMPTES = 0                     # replis que CE moteur n'a pas pu noter, depuis son lancement


def _releve_du_repli() -> Path:
    if RELEVE_DU_REPLI is not None:
        return RELEVE_DU_REPLI
    etat = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local' / 'state')
    return Path(etat) / 'brain' / 'signaux-auteur-par-repli.json'


def _lire_le_repli() -> dict | None:
    """Le relevé, ou `None` s'il n'a jamais été écrit. Lève `_ReleveIllisible` s'il est là sans
    se lire : un faux zéro ferait croire le repli prêt à fermer."""
    try:
        texte = _releve_du_repli().read_text(encoding='utf-8')
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise _ReleveIllisible(type(exc).__name__) from exc
    try:
        d = json.loads(texte)
    except ValueError as exc:
        raise _ReleveIllisible('JSON') from exc
    if (not isinstance(d, dict) or not isinstance(d.get('depuis'), str) or not isinstance(d.get('derniers'), list)
            or any(type(d.get(c)) is not int or d[c] < 0 for c in (*CAS_DU_REPLI, 'sans_suivi'))
            or not isinstance(d.get('repris_apres_illisible'), (str, type(None)))):
        raise _ReleveIllisible('forme')
    return d


def _noter_le_repli(cas: str, route: str, *, sans_suivi: bool) -> None:
    """Un geste vient d'être signé de l'instance par repli : le journaliser, le compter. Le
    relevé ne fait jamais échouer le geste."""
    route = route if route in ROUTES_DU_REPLI else ROUTE_DU_REPLI_INCONNUE
    try:
        log.info("signaux : auteur par REPLI sur l'instance (%s, %s%s)", cas, route,
                 ', base sans suivi' if sans_suivi else '')
        chemin = _releve_du_repli()
        with _VERROU_DU_REPLI:
            chemin.parent.mkdir(parents=True, exist_ok=True)
            with open(chemin.with_suffix('.json.verrou'), 'w') as verrou:
                _verrouiller_le_releve(verrou)
                maintenant = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
                repris = None
                try:
                    releve = _lire_le_repli()
                except _ReleveIllisible:
                    chemin.replace(chemin.with_suffix('.json.illisible'))
                    releve, repris = None, maintenant
                if releve is None:
                    releve = {'depuis': maintenant, **{c: 0 for c in CAS_DU_REPLI}, 'sans_suivi': 0,
                              'derniers': [], 'repris_apres_illisible': repris}
                releve[cas] += 1
                releve['sans_suivi'] += 1 if sans_suivi else 0
                releve['derniers'] = ([{'quand': maintenant, 'cas': cas, 'route': route, 'sans_suivi': sans_suivi}]
                                      + releve['derniers'])[:DERNIERS_DU_REPLI]
                tmp = chemin.with_suffix(f'.json.{os.getpid()}.tmp')
                tmp.write_text(json.dumps(releve, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
                tmp.replace(chemin)
    except Exception as exc:                              # noqa: BLE001 — jamais au prix du geste
        global _REPLIS_NON_COMPTES
        _REPLIS_NON_COMPTES += 1
        log.warning('signaux : auteur par repli NON compté (%s) — %s, %s', type(exc).__name__, cas, route)


@app.get('/bsi/auteurs-par-repli')
def bsi_auteurs_par_repli(request: Request = None):
    """Les gestes sur un signal signés de l'instance faute d'auteur, comptés.

    Trois cas, et `sans_suivi` à part (la base n'a pas `signal_etats`). Boucle locale.

    À relever avant de fermer le repli. Chaque compte est une résolution TENTÉE : l'appel a pu
    échouer ensuite (signal inconnu), il est compté quand même. `depuis` nul : rien n'a encore été observé. `lisible`
    faux : le relevé ne se lit pas, les comptes sont nuls — pas zéro. `complet` faux dès que ce
    moteur a perdu une note (`non_comptes`, oubliés à sa relance : son journal les garde) ou
    que le relevé a été repris après avoir été illisible. 🔴 Un zéro ne couvre pas le chemin de
    secours de `bsi-signal.sh` (moteur injoignable), qui écrit la base sans auteur."""
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail='boucle locale seulement')
    perdus, cas = _REPLIS_NON_COMPTES, (*CAS_DU_REPLI, 'sans_suivi')
    try:
        d = _lire_le_repli()
    except _ReleveIllisible:
        return {'lisible': False, 'depuis': None, **{c: None for c in cas}, 'derniers': None,
                'non_comptes': perdus, 'repris_apres_illisible': None, 'complet': False}
    if d is None:
        return {'lisible': True, 'depuis': None, **{c: 0 for c in cas}, 'derniers': [],
                'non_comptes': perdus, 'repris_apres_illisible': None, 'complet': not perdus}
    repris = d.get('repris_apres_illisible')
    return {'lisible': True, 'depuis': d['depuis'], **{c: d[c] for c in cas}, 'derniers': d['derniers'],
            'non_comptes': perdus, 'repris_apres_illisible': repris, 'complet': not perdus and not repris}


@app.post('/file/{entree_id}/finir')
async def file_finir(
    entree_id: int,
    body:      dict | None = Body(None),
    request:   Request     = None,
):
    """La dit faite. L'owner, un pilote, ou la session à qui elle est.

    Avec sa trace : le lien de l'entrée, ou `lien` (une PR `dépôt#12`, une fiche `MON-12`) —
    sans l'un ni l'autre, 409, l'owner compris. Une session (ni owner ni pilote) ne finit
    que SES entrées (prises par l'un de ses claims ; à venir, ajoutées par l'un d'eux) ; une autre :
    403.

    Et elle ne la finit que si elle la tient ENCORE à l'instant de l'écriture : autorisée, puis
    retirée de l'entrée entre-temps, 409 — rien n'est écrit."""
    _readonly_guard()
    f = _file_du_moteur()
    par, tenue_par = _qui_ecrit_ce_qu_il_tient(request, body, 'finir', f, entree_id)
    lien = (body or {}).get('lien')
    e = _geste_de_file(lambda: f.finir(entree_id, par=par, lien=lien, tenue_par=tenue_par))
    await _annoncer_la_file(f)
    return _entree_en_json(e)


@app.post('/file/{entree_id}/retirer')
async def file_retirer(
    entree_id: int,
    body:      dict | None = Body(None),
    request:   Request     = None,
):
    """La retire de la file. L'owner seul — le pilote le propose (une session aussi, pour l'une de
    ses entrées)."""
    _readonly_guard()
    f = _file_du_moteur()
    _qui_ecrit(request, body, 'retirer', f)
    e = _geste_de_file(lambda: f.retirer(entree_id))
    await _annoncer_la_file(f)
    return _entree_en_json(e)


@app.post('/file/{entree_id}/basculer')
async def file_basculer(
    entree_id: int,
    body:      dict    = Body(...),
    request:   Request = None,
):
    """Passe une entrée à venir sur une autre machine. L'owner seul — le pilote le propose.

    `machine` (ou `null` : aucune). Une prise ne bouge pas : 409."""
    _readonly_guard()
    f = _file_du_moteur()
    _qui_ecrit(request, body, 'basculer', f)
    machine = _machine_connue(body.get('machine'))
    e = _geste_de_file(lambda: f.basculer(entree_id, machine))
    await _annoncer_la_file(f)
    return _entree_en_json(e)


@app.post('/file/{entree_id}/activite')
async def file_activite(
    entree_id: int,
    body:      dict    = Body(...),
    request:   Request = None,
):
    """Dit l'étape en cours d'une entrée prise (« export du décor »).

    L'owner, ou la session qui la TIENT (prise par l'un de ses claims, ou confiée à l'un d'eux) —
    une autre : 403 (`File.autoriser`). `texte` : une ligne. Chaque étape reste
    (`GET /file/{id}/activites`), la dernière est l'activité.

    Tenue ENCORE à l'instant de l'écriture : autorisée puis retirée entre-temps, 409."""
    _readonly_guard()
    f = _file_du_moteur()
    par, tenue_par = _qui_ecrit_ce_qu_il_tient(request, body, 'activite', f, entree_id)
    e = _geste_de_file(lambda: f.dire_activite(entree_id, body.get('texte'), par=par, tenue_par=tenue_par))
    await _annoncer_la_file(f)
    return _entree_en_json(e)


@app.get('/file/{entree_id}/activites')
def file_activites(
    entree_id:     int,
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Les étapes dites d'une entrée, la plus ancienne d'abord."""
    _lire_la_file(request, authorization)
    f = _file_du_moteur()
    activites = _geste_de_file(lambda: f.activites(entree_id))
    return {'entree_id': entree_id, 'presente': f.a_les_activites,
            'activites': [{'texte': a.texte, 'par': a.par, 'quand': _iso(a.quand)} for a in activites],
            '_source': _nom_de_la_machine()}


# ── Les demandes à l'owner et ses signaux ───────────────────────────
#
# Une session demande à l'owner de lancer une commande (une fusion, un commit de la zone
# noyau) : elle la POSE ici, l'owner la relit en entier dans son interface et la lance d'un
# clic — **sur son poste, par l'interface : ce moteur ne lance jamais rien**, il garde la
# demande et dit le résultat à la session, par un signal.
#
# L'owner signe `owner@<machine>` : ni une session, ni l'instance. Comme pour la file, une
# écriture de la boucle locale SANS `agent_session` est la sienne (la même confiance que les
# routes locales d'aujourd'hui).

# Ce qu'un signal du résultat porte de la sortie : sa fin.
SORTIE_DANS_LE_SIGNAL = 3000


def _owner_ici() -> str:
    return f"owner@{_nom_de_la_machine()}"


# ── La marque de l'owner — temps 1 : le moteur la lit, et note quand elle manque ──
#
# Jusqu'ici, une requête SANS identité de session valait l'owner : un outil que le brain ne
# reconnaît pas, ou qui perd sa variable d'identité, héritait de ses droits. L'owner a tranché
# (20/12) : il se déclare par une marque — un en-tête, posé par son interface à chaque geste et
# par sa commande pour UNE commande — et la bascule se fait en deux temps. Ce temps-ci ne
# refuse RIEN : chaque geste d'owner arrivé sans la marque est noté, pour savoir qui l'oublie
# avant qu'il casse. Le refus viendra quand ce relevé sera resté vide.
#
# La marque déclare, elle n'authentifie pas : sur la boucle locale, un programme qui la pose
# exprès passe. Elle ferme l'accident, pas la malveillance.
MARQUE_DE_L_OWNER = 'x-brain-owner'
VALEUR_DE_LA_MARQUE = 'oui'
RELEVE_SANS_MARQUE: Path | None = None      # None : `$XDG_STATE_HOME/brain/owner-sans-marque.json`
CLIENTS_NOTES_PAR_GESTE = 5
ROUTE_INCONNUE = '(route inconnue)'
CLIENTS_CONNUS = frozenset({'curl', 'wget', 'python-requests', 'python-urllib', 'python-httpx', 'httpx',
                            'aiohttp', 'node', 'undici', 'axios', 'reqwest', 'ureq', 'tauri', 'brain',
                            'mozilla', 'go-http-client', 'testclient'})
_VERROU_DU_RELEVE = threading.Lock()
_VERROU_DES_PERTES = threading.Lock()
_NOTES_PERDUES = 0                          # pertes que ce moteur n'a pas même pu journaliser
ATTENTE_DU_VERROU = 1.0                     # secondes, au plus, derrière un autre moteur


def _releve_sans_marque() -> Path:
    if RELEVE_SANS_MARQUE is not None:
        return RELEVE_SANS_MARQUE
    etat = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local' / 'state')
    return Path(etat) / 'brain' / 'owner-sans-marque.json'


def _l_owner_se_declare(request) -> bool:
    return (request.headers.get(MARQUE_DE_L_OWNER) or '').strip().lower() == VALEUR_DE_LA_MARQUE


class _ReleveIllisible(Exception):
    """Le relevé existe mais ne se lit pas : ce n'est PAS « aucun geste observé »."""


def _famille_du_client(nom) -> str:
    """Le client réduit à une famille connue. Jamais le `User-Agent` brut : c'est un texte
    libre, écrit par celui qui appelle, et il finirait dans un fichier et dans le journal."""
    if not nom:
        return 'sans nom'
    tete = re.split(r'[/\s(;]', str(nom).strip(), maxsplit=1)[0].lower()
    return tete if tete in CLIENTS_CONNUS else 'autre'


def _lire_le_releve() -> dict | None:
    """Le relevé : `{'depuis', 'gestes'}`, ou None s'il n'a jamais été écrit. Lève
    `_ReleveIllisible` s'il est là sans se lire — un faux zéro ferait croire la voie libre."""
    f = _releve_sans_marque()
    try:
        texte = f.read_text(encoding='utf-8')
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise _ReleveIllisible(type(exc).__name__) from exc
    try:
        d = json.loads(texte)
    except ValueError as exc:
        raise _ReleveIllisible('JSON') from exc
    gestes = d.get('gestes') if isinstance(d, dict) else None
    if not isinstance(d.get('depuis') if isinstance(d, dict) else None, str) or not isinstance(gestes, dict):
        raise _ReleveIllisible('forme')
    for ligne in gestes.values():
        if (not isinstance(ligne, dict) or type(ligne.get('n')) is not int or ligne['n'] < 1
                or not isinstance(ligne.get('premier'), str) or not isinstance(ligne.get('dernier'), str)
                or not isinstance(ligne.get('clients'), list)
                or not all(isinstance(c, str) for c in ligne['clients'])):
            raise _ReleveIllisible('forme')
    return d


def _verrouiller_le_releve(verrou) -> None:
    """Le verrou du fichier, sans attente sans borne : un autre moteur suspendu en le tenant ne
    doit pas geler celui-ci. Passé le délai, la note est perdue — et comptée comme telle."""
    limite = time.monotonic() + ATTENTE_DU_VERROU
    while True:
        try:
            fcntl.flock(verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= limite:
                raise TimeoutError('verrou du relevé tenu ailleurs') from None
            time.sleep(0.01)


def _tenir_le_releve(noter=None) -> None:
    """Ouvre le relevé s'il n'existe pas (le `depuis` date la période observée), et y ajoute
    `noter` = (geste, client). Sous deux verrous : celui du processus, et celui du fichier —
    deux moteurs sur le même relevé ne se perdent pas de comptes. Un relevé illisible est mis
    de côté (`.illisible`) et la période repart de maintenant : elle ne ment pas sur sa durée."""
    f = _releve_sans_marque()
    with _VERROU_DU_RELEVE:
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f.with_suffix('.json.verrou'), 'w') as verrou:
            _verrouiller_le_releve(verrou)
            # L'heure se prend SOUS le verrou : prise avant, deux moteurs passés dans l'ordre
            # inverse feraient reculer `dernier`.
            maintenant = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
            try:
                releve = _lire_le_releve()
            except _ReleveIllisible:
                f.replace(f.with_suffix('.json.illisible'))
                releve = None
            if releve is not None and noter is None:
                return
            if releve is None:
                releve = {'depuis': maintenant, 'gestes': {}}
            if noter is not None:
                geste, client = noter
                ligne = releve['gestes'].get(geste) or {'n': 0, 'premier': maintenant, 'clients': []}
                ligne['n'] += 1
                ligne['dernier'] = max(maintenant, ligne.get('dernier') or '')
                clients = list(ligne['clients'])
                if client not in clients and len(clients) < CLIENTS_NOTES_PAR_GESTE:
                    clients.append(client)
                ligne['clients'] = clients
                releve['gestes'][geste] = ligne
            tmp = f.with_suffix(f'.json.{os.getpid()}.tmp')
            tmp.write_text(json.dumps(releve, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
            tmp.replace(f)
    _rattraper_les_pertes()


def _journal_des_pertes() -> Path:
    return _releve_sans_marque().with_suffix('.json.pertes')


def _ecrire_des_pertes(combien: int) -> None:
    """Une ligne par note perdue, ajoutée d'un seul appel au système — sans le verrou du relevé,
    qui est peut-être ce qui a fait perdre la note."""
    quand = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    fd = os.open(_journal_des_pertes(), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        lignes = (quand + '\n').encode() * combien
        if os.write(fd, lignes) != len(lignes):
            # Une écriture courte ne lève pas : sans ce contrôle, une ligne tronquée compterait
            # zéro. Le morceau resté sans saut de ligne se fond dans la ligne suivante.
            raise OSError('journal des pertes : écriture courte')
    finally:
        os.close(fd)


def _compter_une_perte() -> None:
    """Une note n'a pas pu s'écrire. Elle va au journal des pertes, sur le disque : elle survit
    à une relance et tout moteur la voit. Si même le journal ne s'écrit pas, elle reste en
    mémoire — visible de CE moteur seulement, et perdue s'il s'arrête avant de la rattraper."""
    global _NOTES_PERDUES
    with _VERROU_DES_PERTES:
        try:
            _ecrire_des_pertes(1)
        except Exception:                 # noqa: BLE001
            _NOTES_PERDUES += 1


def _rattraper_les_pertes() -> None:
    """Le relevé vient de s'écrire : les pertes restées en mémoire rejoignent le journal. Sous
    le même verrou que leur lecture — elles ne sont jamais vues deux fois, ni zéro."""
    global _NOTES_PERDUES
    with _VERROU_DES_PERTES:
        if _NOTES_PERDUES:
            try:
                _ecrire_des_pertes(_NOTES_PERDUES)
                _NOTES_PERDUES = 0
            except Exception:             # noqa: BLE001
                pass


def _lire_les_pertes() -> tuple[int | None, int]:
    """(écrites au journal — None s'il ne se lit pas, restées en mémoire dans ce moteur)."""
    with _VERROU_DES_PERTES:
        try:
            ecrites = _journal_des_pertes().read_bytes().count(b'\n')
        except FileNotFoundError:
            ecrites = 0
        except OSError:
            ecrites = None
        return ecrites, _NOTES_PERDUES


def _noter_sans_marque(request) -> None:
    """Un geste d'owner arrivé sans la marque : compté par route, avec la famille de qui l'a
    envoyé. Ne lève jamais — un relevé qui ne s'écrit pas ne doit pas arrêter le geste : la
    note perdue est comptée, et le relevé se dit incomplet."""
    try:
        route = getattr(request.scope.get('route'), 'path', None) or ROUTE_INCONNUE
        geste = f'{request.method} {route}'
        client = _famille_du_client(request.headers.get('user-agent'))
        _tenir_le_releve((geste, client))
        log.info("geste d'owner sans la marque : %s (%s)", geste, client)
    except Exception as exc:              # noqa: BLE001
        _compter_une_perte()
        log.warning("relevé des gestes d'owner sans marque : non écrit (%s)", type(exc).__name__)


# Un mandat : une suite AUTOMATIQUE d'un geste de l'owner, qui n'est pas elle-même un geste
# humain. L'interface de l'owner lance la commande d'une demande à son clic (marque), puis en
# rend la fin toute seule, parfois longtemps après : cette fin ne porte pas la marque — une
# interface qui la poserait sur tout confondrait l'humain et l'automate — mais ce mandat, qui
# ne vaut que sur SA route. Ailleurs il n'est rien : le geste est noté sans marque. Comme la
# marque, il déclare et n'authentifie pas.
MANDAT = 'x-brain-mandat'
MANDAT_FIN_DE_DEMANDE = 'fin-de-demande'
MANDAT_SUIVI_DE_DEMANDE = 'suivi-de-demande'
# La tâche quotidienne qui ferme les claims oubliés : ni l'owner ni une session, une identité de
# service. Son mandat ne vaut que sur la fermeture en lot, et seulement à ce seuil ou au-delà —
# plus strict, c'est un geste conscient, qui revient à l'owner.
MANDAT_FERMER_LES_OUBLIES = 'fermer-les-claims-oublies'
HEURES_DU_MANDAT_DE_FERMETURE = 12


def _porte_le_mandat(request, mandat: str | None) -> bool:
    return bool(mandat) and (request.headers.get(MANDAT) or '').strip().lower() == mandat


def _owner_par_absence(request, mandat: str | None = None) -> str:
    """Le rôle owner donné parce qu'aucune identité de session n'accompagne la requête.
    Temps 1 : accordé comme avant, et noté quand la marque manque. Un geste marqué n'écrit
    rien, sauf le tout premier : il ouvre le relevé, pour dater la période observée."""
    if _porte_le_mandat(request, mandat):
        return _owner_ici()
    if not _l_owner_se_declare(request):
        _noter_sans_marque(request)
    else:
        try:
            if not _releve_sans_marque().exists():
                _tenir_le_releve()
        except Exception as exc:          # noqa: BLE001
            log.warning("relevé des gestes d'owner sans marque : non ouvert (%s)", type(exc).__name__)
    return _owner_ici()


@app.get('/owner/sans-marque')
def owner_sans_marque(request: Request = None):
    """Les gestes d'owner arrivés sans la marque, par route — à relever avant de rendre la marque
    obligatoire. Boucle locale seulement : c'est une lecture de l'état de cette machine.

    `lisible` faux : le relevé ne se lit pas, `gestes` et `total` sont nuls — pas zéro. `depuis`
    nul : rien n'a encore été observé. `perdus` : des gestes sans marque n'ont pas pu être notés
    (disque plein, verrou tenu) — `complet` est alors faux, et la période ne prouve rien.
    `perdus_non_ecrits` : celles que ce moteur n'a même pas pu journaliser ; elles ne se voient
    que d'ici et disparaissent s'il s'arrête avant de les rattraper — un disque resté plein
    jusqu'à l'arrêt du moteur est donc la seule perte que ce relevé ne peut pas montrer.
    Rouvrir une période : retirer le relevé et son journal `.pertes`. Les comptes se cumulent
    depuis `depuis` ; pour décider du refus, regarder `dernier` (le dernier geste sans marque)
    sur une période où le relevé tourne."""
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail='boucle locale seulement')
    ecrites, en_memoire = _lire_les_pertes()
    perdus = None if ecrites is None else ecrites + en_memoire
    fixe = {'marque': MARQUE_DE_L_OWNER, 'valeur': VALEUR_DE_LA_MARQUE, 'obligatoire': False,
            'perdus': perdus, 'perdus_non_ecrits': en_memoire}
    try:
        releve = _lire_le_releve()
    except _ReleveIllisible:
        return {**fixe, 'lisible': False, 'complet': False, 'depuis': None, 'dernier': None, 'gestes': None, 'total': None}
    if releve is None:
        return {**fixe, 'lisible': True, 'complet': perdus == 0,
                'depuis': None, 'dernier': None, 'gestes': [], 'total': 0}
    gestes = [{'geste': g, **l} for g, l in sorted(releve['gestes'].items())]
    derniers = [g['dernier'] for g in gestes]
    return {**fixe, 'lisible': True, 'complet': perdus == 0, 'depuis': releve['depuis'], 'dernier': max(derniers, default=None),
            'gestes': gestes, 'total': sum(g['n'] for g in gestes)}


def _l_owner_seul(request, body: dict | None, mandat: str | None = None) -> str:
    """L'owner, ou le refus : boucle locale, sans session derrière. `mandat` : la suite
    automatique que cette route accepte à la place de la marque."""
    _readonly_guard()
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail="un geste de l'owner : boucle locale seulement")
    if (body or {}).get('agent_session'):
        raise HTTPException(status_code=403, detail="réservé à l'owner — une session ne le fait pas")
    return _owner_par_absence(request, mandat)


def _session_qui_ecrit(request, body: dict | None) -> str:
    """Le claim ouvert de la session qui écrit (`agent_session`), ou le refus."""
    _readonly_guard()
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail="boucle locale seulement")
    agent = (body or {}).get('agent_session')
    sess = _bsi_du_reseau().claim_de_la_session(agent) if agent else None
    if not sess:
        raise HTTPException(status_code=403, detail="une demande vient d'une session qui a un claim ouvert")
    return sess


def _demandes_du_moteur():
    from core.demandes import Demandes
    return Demandes(brain_db.depot())


def _geste_de_demande(fn):
    from core.demandes import EtatInterdit, Inconnue, TablesAbsentes
    try:
        return fn()
    except Inconnue as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (EtatInterdit, TablesAbsentes) as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _demande_en_json(d) -> dict:
    return {'id': d.id, 'commande': d.commande, 'dossier': d.dossier, 'pourquoi': d.pourquoi, 'par': d.par,
            'etat': d.etat, 'surveiller': d.surveiller, 'code': d.code, 'sortie': d.sortie,
            'lancee_par': d.lancee_par, 'decidee_par': d.decidee_par, 'mot': d.mot,
            'creee_le': _iso(d.creee_le), 'lancee_le': _iso(d.lancee_le), 'finie_le': _iso(d.finie_le),
            'pr': d.pr, 'fiche': d.fiche, 'detail': d.detail}


def _demandes_en_json(dm, closes: int = 0) -> dict:
    return {'presente': dm.presente, 'demandes': [_demande_en_json(d) for d in dm.lister(closes=closes)],
            '_source': _nom_de_la_machine()}


async def _annoncer_les_demandes(dm) -> None:
    await _broadcast({'type': 'demande:change', 'payload': _demandes_en_json(dm, closes=10)})


async def _signal_de_l_owner(pour: str, payload: str, type_: str = 'INFO', projet: str | None = None):
    """Un signal signé `owner@<machine>`, annoncé sur /ws ; `None` s'il n'a pas pu partir
    (le geste est fait quand même : le refus est journalisé, la demande garde son état)."""
    try:
        g = _bsi_du_reseau().emettre(de=_owner_ici(), pour=pour, type_=type_, payload=payload, projet=projet)
    except ValueError as exc:
        log.warning("signal de l'owner à %s refusé : %s", pour, exc)
        return None
    return await _signal_cree(g)


@app.get('/demandes')
def demandes_lire(
    closes:        int        = Query(0, ge=0, le=200),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Les demandes à l'owner : les ouvertes et les lancées, puis les `closes` dernières.

    `presente: false` — la base n'a pas encore la table."""
    _lire_la_file(request, authorization)
    dm = _demandes_du_moteur()
    return _demandes_en_json(dm, closes=closes)


@app.get('/demandes/{demande_id}/pr')
def demandes_pr(
    demande_id:    int,
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Ce que la forge dit de la PR d'une demande, lu par le moteur, jamais par l'interface.

    Titre, corps, état, fusionnable ou conflit, diff --stat, vérifications.

    Une forge muette, un jeton absent, un dépôt inconnu : `200` et `lisible: false` avec la
    `raison` — jamais une erreur du moteur. Une demande sans PR : `pr: null`."""
    _lire_la_file(request, authorization)
    d = _geste_de_demande(lambda: _demandes_du_moteur().demande(demande_id))
    if not d.pr:
        return {'pr': None, 'lisible': False, 'raison': "cette demande ne porte pas de PR"}
    import forge_relais
    try:
        return forge_relais.pull(BRAIN_ROOT, d.pr)
    except Exception as exc:                                # noqa: BLE001
        log.warning('PR %s non lue (%s)', d.pr, type(exc).__name__)
        return {'pr': d.pr, 'lisible': False, 'raison': f"la forge n'a pas pu être lue ({type(exc).__name__})"}


@app.post('/demandes')
async def demandes_poser(
    body:    dict    = Body(...),
    request: Request = None,
):
    """Une session pose une demande : `commande`, `dossier`, `pourquoi`, `surveiller`.

    Facultatifs : `pr` (dépôt#n), `fiche` (PREFIXE-n), `detail` (markdown).

    Signée par le claim de la session (`agent_session`) ; sans claim ouvert : 403."""
    _readonly_guard()
    par = _session_qui_ecrit(request, body)
    dm = _demandes_du_moteur()
    d = _geste_de_demande(lambda: dm.poser(commande=body.get('commande'), dossier=body.get('dossier'),
                                            pourquoi=body.get('pourquoi'), par=par,
                                            surveiller=bool(body.get('surveiller')), pr=body.get('pr'),
                                            fiche=body.get('fiche'), detail=body.get('detail')))
    await _annoncer_les_demandes(dm)
    return _demande_en_json(d)


@app.post('/demandes/{demande_id}/lancer')
async def demandes_lancer(
    demande_id: int,
    body:       dict | None = Body(None),
    request:    Request     = None,
):
    """L'interface de l'owner vient de la lancer — sur son poste ; ici rien ne se lance."""
    _readonly_guard()
    par = _l_owner_seul(request, body)
    dm = _demandes_du_moteur()
    d = _geste_de_demande(lambda: dm.lancer(demande_id, par=par))
    await _annoncer_les_demandes(dm)
    return _demande_en_json(d)


# Deux jalons au plus par lancement dans le cache du moteur.
# Une reprise de l'application ne constitue jamais une preuve d'activité.
_etats_de_lancement: dict[tuple[int, str], int] = {}


@app.post('/demandes/{demande_id}/suivi')
async def demandes_suivi(demande_id: int, request: Request, body: dict = Body(...)):
    """Le lanceur confirme une exécution réelle. Aucun texte libre ni destinataire fourni."""
    _readonly_guard()
    mandat = MANDAT_SUIVI_DE_DEMANDE
    if not _porte_le_mandat(request, mandat):
        raise HTTPException(status_code=403, detail="mandat de suivi requis")
    _l_owner_seul(request, body, mandat=mandat)
    if body not in ({'etat': 'demarree'}, {'etat': 'en_cours'}):
        raise HTTPException(status_code=422, detail="état de lancement attendu")
    dm = _demandes_du_moteur()
    d = _geste_de_demande(lambda: dm.demande(demande_id))
    if d.etat != 'lancee' or not d.surveiller:
        raise HTTPException(status_code=409, detail="demande non lancée ou non surveillée")
    cle = (d.id, str(d.lancee_le))
    rang = 1 if body['etat'] == 'demarree' else 2
    if _etats_de_lancement.get(cle, 0) >= rang:
        return {'annonce': False}
    texte = 'a démarré' if rang == 1 else 'est toujours en cours'
    try:
        instance = _mon_instance()
    except (SystemExit, Exception) as exc:
        raise HTTPException(status_code=503, detail="identité de l’instance indisponible") from exc
    g = _bsi_du_reseau().emettre(de=instance, pour=d.par, type_='INFO',
                                 payload=f"L'interface · la demande #{d.id} {texte}.")
    _etats_de_lancement[cle] = rang
    if len(_etats_de_lancement) > 512:
        del _etats_de_lancement[next(iter(_etats_de_lancement))]
    await _signal_cree(g)
    return {'annonce': True}


@app.post('/demandes/{demande_id}/fin')
async def demandes_fin(
    demande_id: int,
    body:       dict    = Body(...),
    request:    Request = None,
):
    """La fin d'une demande lancée : `code`, `sortie`, `renvoyer`. La session l'apprend.

    La sortie se garde (et part dans le signal, sa fin) si l'owner la renvoie, ou si la session
    surveille ; sinon seul le résultat revient.

    L'interface la rend d'elle-même quand la commande s'achève : elle porte alors le mandat
    `x-brain-mandat: fin-de-demande` au lieu de la marque. Il ne vaut que pour une demande
    lancée — une autre est refusée, comme avant."""
    _readonly_guard()
    _l_owner_seul(request, body, mandat=MANDAT_FIN_DE_DEMANDE)
    dm = _demandes_du_moteur()
    avant = _geste_de_demande(lambda: dm.demande(demande_id))
    garder = bool(body.get('renvoyer')) or avant.surveiller
    d = _geste_de_demande(lambda: dm.finir(demande_id, code=body.get('code'),
                                            sortie=body.get('sortie') if garder else None))
    texte = (f"demande #{d.id} {'réussie' if d.etat == 'reussie' else 'échouée'} (code {d.code}), "
             f"lancée par l'owner : {d.pourquoi}\n$ {d.commande.splitlines()[0]}")
    if d.sortie:
        fin = d.sortie[-SORTIE_DANS_LE_SIGNAL:]
        texte += "\n\n" + ("…" if len(d.sortie) > len(fin) else "") + fin
    await _signal_de_l_owner(d.par, texte)
    await _annoncer_les_demandes(dm)
    return _demande_en_json(d)


@app.post('/demandes/{demande_id}/refuser')
async def demandes_refuser(
    demande_id: int,
    body:       dict | None = Body(None),
    request:    Request     = None,
):
    """L'owner refuse une demande ouverte, avec un `mot` ; la session l'apprend."""
    _readonly_guard()
    par = _l_owner_seul(request, body)
    dm = _demandes_du_moteur()
    d = _geste_de_demande(lambda: dm.refuser(demande_id, par=par, mot=(body or {}).get('mot')))
    await _signal_de_l_owner(d.par, f"demande #{d.id} refusée par l'owner : {d.pourquoi}"
                                    + (f" — {d.mot}" if d.mot else ""))
    await _annoncer_les_demandes(dm)
    return _demande_en_json(d)


@app.post('/demandes/{demande_id}/retirer')
async def demandes_retirer(
    demande_id: int,
    body:       dict    = Body(...),
    request:    Request = None,
):
    """La session qui l'a posée retire une demande encore ouverte."""
    _readonly_guard()
    par = _session_qui_ecrit(request, body)
    dm = _demandes_du_moteur()
    d = _geste_de_demande(lambda: dm.demande(demande_id))
    if d.par != par:
        raise HTTPException(status_code=403, detail=f"la demande {d.id} est celle de {d.par}")
    d = _geste_de_demande(lambda: dm.retirer(demande_id, par=par))
    await _annoncer_les_demandes(dm)
    return _demande_en_json(d)


@app.post('/bsi/signals/{sig_id}/rappel')
async def bsi_signal_rappel(
    sig_id:  str,
    body:    dict | None = Body(None),
    request: Request     = None,
):
    """L'owner rappelle un signal : un NOUVEAU signal au même destinataire, qui cite
    l'original — jamais une réouverture (son histoire reste). `mot` le complète.

    `cle`, facultative : la clé de l'appelant, comme pour une émission (`bsi.signal.rappel-une-fois`).
    Avec elle le même rappel rejoué ne publie rien de plus (`issue: deja_publie`, le signal
    d'origine du rappel) ; la même clé sous une autre intention — une autre origine, un autre mot,
    un autre rappelant, ou une émission ordinaire — est un `conflit` (409). L'intention gardée et le
    texte du rappel sont ceux du CORE, communs aux deux moteurs (`contrat/formes.yml`,
    `rappel_d_un_signal`). Sans clé : `garantie: aucune`, chaque rappel publie.

    Un `mot` refusé (pas un texte, plusieurs lignes, plus de 500 caractères une fois rogné) : 400
    avec `rien_ecrit: true` — CE geste n'a rien écrit ; il ne dit rien d'un rappel antérieur dont
    le reçu se serait perdu. Un mot absent ou `null` vaut le mot vide. Les autres refus (droits,
    original inconnu, destinataire parti) ne portent pas le champ : ils n'en disent rien."""
    _readonly_guard()
    _l_owner_seul(request, body)
    body = body or {}
    # Un rappel RECOPIE le message sous un identifiant ordinaire, diffusé à tous : jamais celui
    # d'un brouillon — rien n'est créé, et la réponse est celle d'un identifiant inventé.
    bsi = _bsi_du_reseau()
    original = None if _signal_de_brouillon(sig_id) else bsi.signal(sig_id)
    if original is None:
        raise HTTPException(status_code=404, detail=f"signal inconnu ici : {sig_id}")
    from core.bsi import MotDeRappelRefuse, mot_d_un_rappel, texte_d_un_rappel
    try:
        mot = mot_d_un_rappel(body.get('mot'))
    except MotDeRappelRefuse as exc:
        # Refusé AVANT tout appel à publier : rien de ce geste n'est écrit, et le moteur le dit.
        return JSONResponse(status_code=400, content={'detail': str(exc), 'rien_ecrit': True})
    return await _publier_et_rendre(
        'bsi_signal_rappel', bsi, de=_owner_ici(), pour=original.pour, type_=original.type,
        payload=texte_d_un_rappel(sig_id, mot, original.message), projet=original.projet,
        cle=body.get('cle'), rappel=(sig_id, mot))



# ── Les questions à l'owner : « À trancher » ────────────────────────
#
# Une session POSE un formulaire de questions (1 à 6) et continue son travail ; l'owner y
# répond quand il veut, dans son interface — en partie s'il veut. La réponse revient à la
# session par un signal signé `owner@<machine>`, CITÉE TELLE QUELLE (les libellés choisis, le
# texte libre ligne à ligne). Seule l'owner répond (`_l_owner_seul`) : une session ne répond
# pas, ni à la sienne. La brique `core.questions` tient la forme et les états ; la porte, les
# droits et le signal.
#
# Le retour, à qui : à la session qui a posé, le signal portant le PROJET de son claim ; si
# cette session est fermée au moment de la réponse, une copie part aussi à l'INSTANCE
# (`<nom>@<machine>`, avec le projet) — la boîte que toute session suivante relève. Pas de
# signal « au projet » seul : aucune boîte ne le relève aujourd'hui, il resterait en attente.
#
# L'image jointe est COPIÉE à la pose dans un dossier d'état hors du brain
# (`$XDG_STATE_HOME/brain/questions/<formulaire>/<question>.<ext>`), servie par
# `GET /questions/{formulaire}/image/{question}` (boucle locale) ; la base n'en garde que le nom.


def _dossier_des_images_de_questions() -> Path:
    etat = os.environ.get('XDG_STATE_HOME') or str(Path.home() / '.local' / 'state')
    return Path(etat) / 'brain' / 'questions'


def _questions_du_moteur():
    from core.questions import Questions
    return Questions(brain_db.depot(), images=_dossier_des_images_de_questions())


def _geste_de_question(fn):
    from core.questions import EtatInterdit, Inconnue, TablesAbsentes
    try:
        return fn()
    except Inconnue as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (EtatInterdit, TablesAbsentes) as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _question_en_json(fid: int, q) -> dict:
    return {'id': q.id, 'rang': q.rang, 'fiche': q.fiche, 'point': q.point, 'entete': q.entete,
            'question': q.question, 'multiple': q.multiple,
            'options': [{'libelle': o.libelle, 'description': o.description} for o in q.options],
            'contexte': q.contexte, 'premisse_verifiee': q.premisse_verifiee,
            'image': f'/questions/{fid}/image/{q.id}' if q.image else None,
            'etat': q.etat, 'a_reporter': q.a_reporter, 'choix': q.choix, 'libre': q.libre,
            'repondue_par': q.repondue_par, 'repondue_le': _iso(q.repondue_le),
            'reportee_le': _iso(q.reportee_le), 'retiree_le': _iso(q.retiree_le)}


def _formulaire_en_json(f) -> dict:
    return {'id': f.id, 'par': f.par, 'projet': f.projet, 'etat': f.etat, 'creee_le': _iso(f.creee_le),
            'questions': [_question_en_json(f.id, q) for q in f.questions]}


def _questions_en_json(qs, recents: int = 0, projet: str | None = None) -> dict:
    return {'presente': qs.presente,
            'formulaires': [_formulaire_en_json(f) for f in qs.lister(recents=recents, projet=projet)],
            '_source': _nom_de_la_machine()}


async def _annoncer_les_questions(qs) -> None:
    await _broadcast({'type': 'question:change', 'payload': _questions_en_json(qs, recents=10)})


def _la_reponse_citee(f, repondues) -> str:
    from core.questions import citation
    tete = (f"réponse de l'owner ({_owner_ici()}) — formulaire #{f.id}"
            + (f", projet {f.projet}" if f.projet else "")
            + " ; à écrire dans la fiche (#### Tranché), ses mots cités, puis "
            + f"`brain question --reportee {f.id}`")
    ouvertes = [q for q in f.questions if q.etat == 'ouverte']
    suite = (f"\n\n(encore ouvertes : {', '.join(f'Q{q.id}' for q in ouvertes)})" if ouvertes else "")
    return tete + "\n\n" + "\n\n".join(citation(q) for q in repondues) + suite


@app.get('/questions')
def questions_lire(
    recents:       int        = Query(0, ge=0, le=200),
    projet:        str | None = Query(None),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Les questions à l'owner : les formulaires ouverts, puis ceux à reporter, puis les `recents`
    derniers clos ; `projet` : ceux d'un projet.

    `presente: false` — la base n'a pas encore les tables."""
    _lire_la_file(request, authorization)
    return _questions_en_json(_questions_du_moteur(), recents=recents, projet=projet)


@app.post('/questions')
async def questions_poser(
    body:    dict    = Body(...),
    request: Request = None,
):
    """Une session pose un formulaire : `questions`, une liste de 1 à 6.

    Signé par le claim de la session (`agent_session`) ; sans claim ouvert : 403. Le projet
    est celui du claim. Une `image` (chemin absolu) est copiée ici, jamais gardée par son chemin."""
    _readonly_guard()
    par = _session_qui_ecrit(request, body)
    claim = _bsi_du_reseau().ouverts_par_id(par)
    qs = _questions_du_moteur()
    # `pese` va au CORE tel que reçu : lui seul refuse ce qui pèse sans relecture, et
    # consigne la déclaration — omise, rien n'est déclaré.
    f = _geste_de_question(lambda: qs.poser(body.get('questions'), par=par,
                                            projet=claim.projet if claim else None,
                                            pese=body.get('pese')))
    await _annoncer_les_questions(qs)
    return _formulaire_en_json(f)


@app.post('/questions/{formulaire_id}/repondre')
async def questions_repondre(
    formulaire_id: int,
    body:          dict    = Body(...),
    request:       Request = None,
):
    """L'owner répond — à une partie du formulaire s'il veut : `reponses`, une liste de
    `{question, choix, libre}` (`choix` : les indices des options). La session l'apprend par
    un signal qui cite la réponse telle quelle. Une session ne répond pas, ni à la sienne."""
    _readonly_guard()
    par = _l_owner_seul(request, body)
    qs = _questions_du_moteur()
    repondues = _geste_de_question(lambda: qs.repondre(formulaire_id, body.get('reponses'), par=par))
    f = qs.formulaire(formulaire_id)
    texte = _la_reponse_citee(f, repondues)
    envoyes = []
    g = await _signal_de_l_owner(f.par, texte, projet=f.projet)
    if g is not None:
        envoyes.append(g['sig_id'])
    if _bsi_du_reseau().ouverts_par_id(f.par) is None:
        # La session est fermée : la boîte de l'instance, que la session suivante relève.
        try:
            instance = _mon_instance()
        except Exception as exc:                               # noqa: BLE001
            log.warning("questions : pas d'instance pour la copie du formulaire %s : %s", f.id, exc)
            instance = None
        if instance:
            g = await _signal_de_l_owner(instance, f"(la session {f.par} est fermée)\n" + texte,
                                         projet=f.projet)
            if g is not None:
                envoyes.append(g['sig_id'])
    await _annoncer_les_questions(qs)
    return {**_formulaire_en_json(f), 'signaux': envoyes}


def _session_du_formulaire(request, body: dict | None, f) -> str:
    """La session qui a posé le formulaire, ou le refus."""
    par = _session_qui_ecrit(request, body)
    if par != f.par:
        raise HTTPException(status_code=403, detail=f"le formulaire {f.id} est celui de {f.par}")
    return par


@app.post('/questions/{formulaire_id}/retirer')
async def questions_retirer(
    formulaire_id: int,
    body:          dict    = Body(...),
    request:       Request = None,
):
    """La session qui l'a posé retire ses questions encore ouvertes (`questions` : lesquelles,
    sinon toutes) ; une répondue reste répondue."""
    _readonly_guard()
    qs = _questions_du_moteur()
    f = _geste_de_question(lambda: qs.formulaire(formulaire_id))
    _session_du_formulaire(request, body, f)
    f = _geste_de_question(lambda: qs.retirer(formulaire_id, questions=body.get('questions')))
    await _annoncer_les_questions(qs)
    return _formulaire_en_json(f)


@app.post('/questions/{formulaire_id}/reportee')
async def questions_reportee(
    formulaire_id: int,
    body:          dict | None = Body(None),
    request:       Request     = None,
):
    """« Reportée » : le tranché est écrit dans la fiche (`questions` : lesquelles, sinon toutes
    les répondues). Par la session qui a posé, une session du même projet (la suivante), ou
    l'owner. Une question ouverte ne se tient jamais pour tranchée."""
    _readonly_guard()
    qs = _questions_du_moteur()
    f = _geste_de_question(lambda: qs.formulaire(formulaire_id))
    if (body or {}).get('agent_session'):
        par = _session_qui_ecrit(request, body)
        claim = _bsi_du_reseau().ouverts_par_id(par)
        if par != f.par and not (f.projet and claim and claim.projet == f.projet):
            raise HTTPException(status_code=403,
                                detail=f"le formulaire {f.id} est celui de {f.par}"
                                       + (f" (projet {f.projet})" if f.projet else ""))
    else:
        _l_owner_seul(request, body)
    f = _geste_de_question(lambda: qs.reporter(formulaire_id, questions=(body or {}).get('questions')))
    await _annoncer_les_questions(qs)
    return _formulaire_en_json(f)


@app.get('/questions/{formulaire_id}/image/{question_id}')
def questions_image(
    formulaire_id: int,
    question_id:   int,
    request:       Request = None,
):
    """L'image jointe à une question — la copie gardée par le moteur ; boucle locale."""
    from fastapi.responses import FileResponse
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail="l'image d'une question : boucle locale seulement")
    qs = _questions_du_moteur()
    fichier, type_ = _geste_de_question(lambda: qs.image(formulaire_id, question_id))
    return FileResponse(fichier, media_type=type_, headers={'Cache-Control': 'no-store'})


# ── Les brouillons : la co-écriture des formulaires ─────────────────
#
# Un auteur dépose un brouillon, invite une session, reçoit sa note, pose. Les règles vivent
# dans `core.questions.Brouillons` ; la porte fait trois choses que la brique ne peut pas :
#
# 1. dire QUI agit — UN claim, déterminé ici depuis `agent_session`, jamais un `par` reçu, jamais
#    l'owner par absence. La brique le revérifie ouvert et de cette identité dans chaque
#    transaction : s'il se ferme entre la porte et le geste, le geste est refusé, il ne bascule
#    pas sur un autre claim de la session ;
# 2. lui passer le registre et les signaux LUS SUR LA SESSION DU GESTE (le contrat reçu) ;
# 3. réveiller, APRÈS le geste, le seul destinataire de chaque signal. Rien d'un brouillon ne
#    part sur `/ws` (`_broadcast` écarte aussi les signaux de brouillon).
#
# Limite de cette version : elle ne sert que les claims de CETTE machine. La copie locale d'un
# claim qui vit ailleurs (satellite, ou `main` vue d'une replica) peut être périmée : elle
# n'est pas une preuve, le geste est refusé avant tout effet.
#
# Chaque route joue son geste HORS de la boucle du moteur (`asyncio.to_thread`) : il peut
# attendre un verrou. 🔴 Une requête abandonnée n'arrête pas ce fil : raccrocher n'annule rien,
# le geste a pu aboutir — relire avant de rejouer, comme après une issue inconnue. Et les suites
# du geste (le réveil, l'annonce d'une pose) se jouent dans la route, APRÈS le fil : une requête
# annulée pendant le geste laisse un geste fait, son signal en attente, et personne de réveillé.
# Rien n'est perdu — le destinataire le trouvera à sa prochaine relève — mais rien ne l'y pousse :
# après une interruption, relever son courrier.

# Secondes d'attente du verrou d'un brouillon (Dolt) : un geste dure des millisecondes, et
# chaque attente tient un fil du moteur. SQLite attend son propre délai (5 s).
DELAI_DU_VERROU_DES_BROUILLONS = 3
_A_REESSAYER = {'Retry-After': '1'}
BROUILLON_OCCUPE = "un autre geste tient ce brouillon : rien n'est écrit — réessaie"
BROUILLON_INVERIFIABLE = ("impossible d'établir qui est qui au registre (registre muet, indépendance "
                          "d'une relecture non établie, claim d'une autre machine) : rien n'est écrit — "
                          "réessaie, ou dis-le à l'owner si cela dure")
BROUILLON_REFUSE = "la base a refusé la validation (conflit) : rien n'est écrit — réessaie"
BROUILLON_ISSUE_INCONNUE = ("la base n'a pas confirmé la validation : écrit ou non — relis avant de "
                            "rejouer (un rejeu à l'aveugle peut créer un second brouillon, que la "
                            "lecture ne distinguera pas)")
BROUILLON_IMPREVU = "erreur interne : écrit ou non — relis avant de rejouer"
BROUILLON_D_AILLEURS = ("ce claim vit sur une autre machine : sa copie ici n'est pas une preuve. Cette "
                        "version ne sert que les claims de cette machine — rien n'est écrit")


def _instance_des_signaux(nom: str) -> str:
    """`<nom>@<machine>` → `<nom>-<machine>` : la brique refuse le `@` dans l'identifiant d'un signal."""
    return nom.replace('@', '-')


def _brouillons_du_moteur():
    import core.questions as q
    if not hasattr(q, 'ClaimAgissantRefuse'):
        raise HTTPException(status_code=409, detail="ce moteur tourne sur un CORE d'avant la porte des "
                                                    "brouillons — le mettre à jour")
    try:
        instance = _instance_des_signaux(_mon_instance())
    except (SystemExit, Exception) as exc:                    # noqa: BLE001 — instance.py se plaint par SystemExit
        log.warning("brouillons : identité de l'instance illisible (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="l'identité de cette instance est illisible : rien n'est fait")
    import brouillons_contrat
    contrat = brouillons_contrat.contrat(_claim_d_ici, instance)
    try:
        return q.Brouillons(brain_db.depot(), contrat, delai=DELAI_DU_VERROU_DES_BROUILLONS)
    except ValueError as exc:                                 # l'instance refusée par la brique : avant tout geste
        log.warning("brouillons : identité de l'instance refusée (%s)", exc)
        raise HTTPException(status_code=500, detail="l'identité de cette instance est illisible : rien n'est fait")


class _PerimeHTTP(HTTPException):
    """Le refus d'une lecture PÉRIMÉE (`GestePerime` de la brique) : rien n'est écrit, l'appelant
    relit. Un 409 comme un autre pour qui ne le connaît pas."""


def _geste_de_brouillon(fn):
    """Les refus de la brique, en HTTP. Jamais le texte d'une erreur de la base ni du registre."""
    import core.questions as q
    from core.persistance import BlocCondamne, IssueInconnue, ValidationRefusee

    def refus_http(code: int, detail: str, headers=None):
        return HTTPException(status_code=code, detail=detail, headers=headers)
    try:
        return fn()
    except HTTPException:
        raise
    except q.Inconnue as exc:
        raise refus_http(404, str(exc)) from None
    except q.ClaimAgissantRefuse as exc:
        raise refus_http(409, str(exc)) from None
    except q.Interdit as exc:
        raise refus_http(403, str(exc)) from None
    except q.GestePerime as exc:
        # À part des refus d'état : c'est le seul 409 qui veut dire « relis, puis redemande ».
        # Les routes qui nomment une issue le rendent dans un champ (`_PerimeHTTP`) ; pour les
        # autres il reste le 409 et la phrase d'avant.
        raise _PerimeHTTP(status_code=409, detail=str(exc)) from None
    except (q.EtatInterdit, q.TablesAbsentes) as exc:                     # `SansRelecture` comprise
        raise refus_http(409, str(exc)) from None
    except q.BrouillonOccupe:
        raise refus_http(503, BROUILLON_OCCUPE, _A_REESSAYER) from None
    except (q.VerificationImpossible, BlocCondamne) as exc:
        log.warning('brouillons : vérification impossible (%s)', type(exc).__name__)
        raise refus_http(503, BROUILLON_INVERIFIABLE, _A_REESSAYER) from None
    except ValidationRefusee as exc:
        log.warning('brouillons : validation refusée (%s)', exc)
        raise refus_http(503, BROUILLON_REFUSE, _A_REESSAYER) from None
    except IssueInconnue as exc:
        log.error('brouillons : issue inconnue (%s)', exc)
        raise refus_http(500, BROUILLON_ISSUE_INCONNUE) from None
    except q.GesteImbrique as exc:
        log.error('brouillons : %s', exc)
        raise refus_http(500, BROUILLON_IMPREVU) from None
    except q.RefusDeQuestion as exc:
        raise refus_http(400, str(exc)) from None
    except Exception as exc:                                  # noqa: BLE001
        # SQLite n'a pas de verrou nommé : son attente épuisée est « database is locked ».
        if type(exc).__name__ == 'OperationalError' and 'database is locked' in str(exc):
            raise refus_http(503, BROUILLON_OCCUPE, _A_REESSAYER) from None
        log.error('brouillons : erreur imprévue (%s: %s)', type(exc).__name__, exc)
        raise refus_http(500, BROUILLON_IMPREVU) from None


def _claim_agissant_des_brouillons(agent: str) -> str:
    """LE claim qui agit pour cette session : son plus ancien claim ouvert de cette machine —
    la règle de tout le moteur, sans son hasard : deux claims ouverts à la même date la plus
    ancienne (ou une date illisible parmi plusieurs) rendent le choix ambigu, et le geste est
    refusé. Rien ne départage à la place de la session."""
    try:
        claims = [c for c in _bsi_du_reseau().de_la_session(agent) if _claim_d_ici(c.sess_id)]
    except Exception as exc:                                  # noqa: BLE001
        log.warning('brouillons : claim agissant indéterminable (%s)', type(exc).__name__)
        raise HTTPException(status_code=503, detail=BROUILLON_INVERIFIABLE, headers=_A_REESSAYER)
    if not claims:
        raise HTTPException(status_code=403, detail="aucun claim ouvert de cette machine ne porte cette "
                                                    "session : ouvre le tien (bsi-claim.sh open …)")
    if len(claims) == 1:
        return claims[0].sess_id
    dates = [_en_date(c.ouvert_le) for c in claims]
    if None not in dates:
        premiers = [c.sess_id for c, d in zip(claims, dates) if d == min(dates)]
        if len(premiers) == 1:
            return premiers[0]
    noms = ', '.join(sorted(c.sess_id for c in claims))
    raise HTTPException(status_code=409, detail=f"claim agissant ambigu ({noms} : aucun n'est établi comme "
                                                "le plus ancien) — ferme celui qui est en trop, puis recommence")


def _porte_des_brouillons(request, agent_session, *, ecriture: bool) -> dict:
    """`{par, identite}` de la session, ou `{}` pour une lecture de l'owner (marque EXIGÉE)."""
    if ecriture:
        _readonly_guard()
    if not _is_localhost(request):
        raise HTTPException(status_code=403, detail='les brouillons : boucle locale seulement')
    if agent_session is not None and not isinstance(agent_session, str):
        raise HTTPException(status_code=400, detail='`agent_session` : un texte')
    if not agent_session:
        if ecriture:
            raise HTTPException(status_code=403, detail="un geste sur un brouillon vient d'une session "
                                                        "(son claim ouvert) ; l'owner lit, il n'en fait aucun")
        if not _l_owner_se_declare(request):
            raise HTTPException(status_code=403, detail="ni identité de session, ni marque de l'owner : "
                                                        "les brouillons ne se lisent pas par absence")
        return {}
    return {'par': _claim_agissant_des_brouillons(agent_session), 'identite': agent_session}


def _brouillon_en_json(b) -> dict:
    """Un brouillon pour qui a le droit de le voir. Il ne parle qu'en claims."""
    def remplacement_en_json(r):
        return None if r is None else {'id': r.id, 'version': r.version, 'rang': r.rang,
                                       'question': r.question, 'sort': r.sort, 'motif': r.motif}
    return {'id': b.id, 'par': b.par, 'projet': b.projet, 'version': b.version, 'etat': b.etat,
            'questions': b.questions, 'pese': b.pese, 'empreinte': b.empreinte,
            'invitations': [{'id': i.id, 'claim': i.claim, 'par': i.par, 'quand': _iso(i.quand),
                             'retiree_le': _iso(i.retiree_le), 'active': i.active} for i in b.invitations],
            'notes': [{'id': n.id, 'version': n.version, 'claim': n.claim, 'invitation': n.invitation,
                       'genre': n.genre, 'texte': n.texte, 'quand': _iso(n.quand),
                       'remplacement': remplacement_en_json(n.remplacement)} for n in b.notes],
            'formulaire': b.formulaire, 'relectures': b.relectures,
            # Une pièce : son texte, le verdict de chaque invitée non retirée tel que le CORE le
            # calcule (courant, dépassé, absent), et sa clôture avec les actions reportées.
            'sorte': b.sorte, 'texte': b.texte, 'verdicts': b.verdicts,
            # Pour l'invitée qui lit, et elle seule : ce qu'elle redira en jugeant.
            'mon_invitation': b.mon_invitation, 'mon_verdict': b.mon_verdict,
            'cloture': None if b.cloture is None else {**b.cloture, 'quand': _iso(b.cloture['quand'])}}


def _brouillon_en_liste(b) -> dict:
    """Une ligne de la LISTE : de quoi choisir lequel lire, rien de ce que porte une note. Ni
    texte, ni genre, ni verdict, ni relecture — la lecture d'un brouillon reste le seul endroit
    où se décide ce qu'un lecteur voit d'un avis. `notes` : un nombre, celui des notes que CE
    lecteur lirait."""
    return {'id': b.id, 'par': b.par, 'projet': b.projet, 'version': b.version, 'etat': b.etat,
            'sorte': b.sorte, 'questions': len(b.questions), 'notes': len(b.notes),
            'remplacements_ouverts': sum(1 for n in b.notes if n.remplacement is not None
                                         and n.remplacement.sort == 'ouverte'),
            'formulaire': b.formulaire}


async def _reveiller_les_brouillons(reveils) -> list[dict]:
    """APRÈS le geste : chaque signal relu, son SEUL destinataire réveillé, rien de diffusé. Un
    échec n'arrête pas les autres et ne fait pas d'un geste réussi une erreur : il se dit."""
    rendus = []
    for r in reveils:
        try:
            g = await asyncio.to_thread(lambda: _bsi_du_reseau().signal(r.sig_id))
            etat = (await _reveiller_destinataire(g) if g is not None
                    else {'etat': 'echoue', 'raison': 'signal introuvable'})
        except Exception as exc:                              # noqa: BLE001 — le geste a eu lieu
            log.warning('brouillons : réveil de %s impossible (%s)', r.sig_id, type(exc).__name__)
            etat = {'etat': 'echoue', 'raison': 'réveil indisponible'}
        rendus.append({'pour': r.pour, 'sig_id': r.sig_id, 'type': r.type_, 'reveil': etat})
    return rendus


def _exige_le_claim_attendu(body: dict, qui: dict) -> None:
    """`claim_attendu` : le claim sous lequel l'appelant a LU (`lu_par`). Le moteur résout le
    claim agissant à chaque appel ; entre une lecture et un geste il a pu changer (un claim
    fermé, un autre ouvert). Différent : refus AVANT toute écriture. C'est une comparaison, jamais
    un choix — l'appelant ne désigne pas sous quel claim il agit. Absent : rien n'est comparé
    (un appelant d'avant)."""
    attendu = body.get('claim_attendu')
    if attendu is None:
        return
    if not isinstance(attendu, str) or not attendu:
        raise HTTPException(status_code=400, detail='`claim_attendu` : un identifiant de claim')
    if attendu != qui['par']:
        raise HTTPException(status_code=409, detail=(
            "le claim qui agit pour cette session n'est plus celui sous lequel tu as lu — relis le "
            "brouillon, rien n'est écrit"))


async def _jouer_un_geste_de_brouillon(request, body: dict, action, issues: tuple[str, str] | None = None):
    """Le geste hors de la boucle, puis les réveils. Refus ou issue inconnue : aucun réveil.
    La réponse dit `par` : le claim sous lequel le geste a été fait.

    `issues` : (fait, déjà fait) — les deux noms que `contrat/formes.yml` donne à l'issue de CE
    geste. La réponse porte alors `issue` à la racine, le même champ pour un succès et pour une
    lecture périmée (409, `issue: perime`, la phrase sous `detail`, aucun numéro) : un client
    commun aux deux moteurs lit ce champ, jamais le code ni la phrase. `deja` reste, cohérent,
    pour les clients d'avant. Un refus de droits, d'identité, de sorte ou d'état n'en porte pas.
    Sans `issues` (les autres gestes), rien ne change."""
    signe = {}

    def jouer_le_geste():
        qui = _porte_des_brouillons(request, body.get('agent_session'), ecriture=True)
        _exige_le_claim_attendu(body, qui)
        signe['par'] = qui['par']
        return _geste_de_brouillon(lambda: action(_brouillons_du_moteur(), qui))
    try:
        g = await asyncio.to_thread(jouer_le_geste)
    except _PerimeHTTP as perime:
        if issues is None:
            raise
        return JSONResponse(status_code=409, content={'detail': perime.detail, 'issue': 'perime'})
    rendu = {'brouillon': g.brouillon, 'version': g.version, 'numero': g.numero, 'deja': g.deja,
             'par': signe['par'], 'reveils': await _reveiller_les_brouillons(g.reveils)}
    if issues is not None:
        rendu['issue'] = issues[1] if g.deja else issues[0]
    return rendu


def _lecteur_en_json(qui: dict) -> dict:
    """Qui lit, dit en clair avec chaque lecture : `lecteur` vaut `owner` ou `session`, et pour
    une session `lu_par` est le claim agissant résolu pour CET appel — le sien, aucun autre. Une
    provenance, pas un droit : ce qu'un lecteur reçoit se décide par l'auteur et les invitations.
    L'owner se reconnaît à `lecteur`, jamais à l'absence de `lu_par`."""
    return {'lecteur': 'session', 'lu_par': qui['par']} if qui else {'lecteur': 'owner'}


async def _lire_les_brouillons(request, agent_session, lecture):
    def jouer_la_lecture():
        qui = _porte_des_brouillons(request, agent_session, ecriture=False)
        return _geste_de_brouillon(lambda: lecture(_brouillons_du_moteur(), qui))
    return await asyncio.to_thread(jouer_la_lecture)


@app.get('/questions/brouillons')
async def questions_brouillons_lister(
    agent_session: str | None = Query(None),
    request:       Request    = None,
):
    """Les brouillons dont la session est l'auteur ou une invitée ; l'owner (marque) les voit
    tous. Une ligne par brouillon, sans aucune note (`_brouillon_en_liste`) : pour lire, la route
    d'un brouillon. `presente: false` — la base n'a pas les tables."""
    def lire_la_liste(b, qui):
        return {'presente': b.presente, 'brouillons': [_brouillon_en_liste(x) for x in b.lister(**qui)],
                '_source': _nom_de_la_machine(), **_lecteur_en_json(qui)}
    return await _lire_les_brouillons(request, agent_session, lire_la_liste)


@app.post('/questions/brouillons')
async def questions_brouillons_creer(
    body:    dict    = Body(...),
    request: Request = None,
):
    """Dépose un brouillon : `questions`, `pese` (`[]` : ordinaire, à dire) — ou une PIÈCE :
    `texte`, un texte libre à relire entre sessions, sans `pese` (rien n'en sera posé). L'un ou
    l'autre. Le projet est celui du claim. Après une issue inconnue, relire : un rejeu en crée un
    second."""
    _readonly_guard()
    def creer_le_brouillon(b, qui):
        claim = _bsi_du_reseau().ouverts_par_id(qui['par'])
        projet = claim.projet if claim else None
        if 'texte' in body:
            if 'questions' in body or 'pese' in body:
                raise HTTPException(status_code=400, detail="une pièce porte `texte` seul : ni "
                                                            "`questions`, ni `pese`")
            return b.creer_piece(body.get('texte'), projet=projet, **qui)
        return b.creer(body.get('questions'), pese=body.get('pese'), projet=projet, **qui)
    return await _jouer_un_geste_de_brouillon(request, body, creer_le_brouillon)


@app.get('/questions/brouillons/{brouillon_id}')
async def questions_brouillons_lire(
    brouillon_id:  int,
    agent_session: str | None = Query(None),
    request:       Request    = None,
):
    """Un brouillon entier. Pour qui n'est ni auteur ni invitée : 404, comme s'il n'existait pas.
    `lecteur` et, pour une session, `lu_par` : qui lit (`_lecteur_en_json`)."""
    return await _lire_les_brouillons(
        request, agent_session,
        lambda b, qui: {**_brouillon_en_json(b.brouillon(brouillon_id, **qui)), **_lecteur_en_json(qui)})


@app.get('/questions/brouillons/{brouillon_id}/versions/{version}')
async def questions_brouillons_lire_une_version(
    brouillon_id:  int,
    version:       int,
    agent_session: str | None = Query(None),
    request:       Request    = None,
):
    """Le TEXTE d'une version d'une pièce, la courante ou une passée, et son empreinte — rien
    d'autre (ni notes, ni verdicts). Les droits sont relus à CET appel : auteur, ou invitée non
    retirée à l'instant ; pour toute autre, 404. Un formulaire : 409. Sert à lire ce qui a changé
    d'une version à l'autre."""
    return await _lire_les_brouillons(
        request, agent_session,
        lambda b, qui: {**b.version_de_piece(brouillon_id, version, **qui), **_lecteur_en_json(qui)})


@app.post('/questions/brouillons/{brouillon_id}/versions')
async def questions_brouillons_versions(
    brouillon_id: int,
    body:         dict    = Body(...),
    request:      Request = None,
):
    """L'auteur dépose une version corrigée (`questions` ; `pese` omis : inchangé) — pour une
    pièce : `texte` seul. La sorte ne change pas d'une version à l'autre."""
    _readonly_guard()
    def corriger_le_brouillon(b, qui):
        if 'texte' in body:
            if 'questions' in body or 'pese' in body:
                raise HTTPException(status_code=400, detail="une pièce porte `texte` seul : ni "
                                                            "`questions`, ni `pese`")
            return b.corriger_piece(brouillon_id, body.get('texte'), **qui)
        return b.nouvelle_version(brouillon_id, body.get('questions'), pese=body.get('pese'), **qui)
    return await _jouer_un_geste_de_brouillon(request, body, corriger_le_brouillon)


@app.post('/questions/brouillons/{brouillon_id}/invitations')
async def questions_brouillons_inviter(
    brouillon_id: int,
    body:         dict    = Body(...),
    request:      Request = None,
):
    """L'auteur invite la session qui porte `claim` (un claim ouvert de cette machine)."""
    _readonly_guard()
    def inviter_au_brouillon(b, qui):
        claim = body.get('claim')
        try:
            d_ailleurs = isinstance(claim, str) and bool(claim) and not _claim_d_ici(claim.strip())
        except _PostureIllisible as exc:                      # avant le geste : rien n'est écrit
            log.warning('brouillons : posture de cette machine illisible (%s)', exc)
            raise HTTPException(status_code=503, detail=BROUILLON_INVERIFIABLE, headers=_A_REESSAYER)
        if d_ailleurs:
            raise HTTPException(status_code=409, detail=BROUILLON_D_AILLEURS)
        return b.inviter(brouillon_id, claim, **qui)
    return await _jouer_un_geste_de_brouillon(request, body, inviter_au_brouillon)


@app.post('/questions/brouillons/{brouillon_id}/invitations/{invitation_id}/retirer')
async def questions_brouillons_retirer_invitation(
    brouillon_id:  int,
    invitation_id: int,
    body:          dict    = Body(...),
    request:       Request = None,
):
    """L'auteur retire une invitation : la session invitée sort."""
    _readonly_guard()
    return await _jouer_un_geste_de_brouillon(
        request, body, lambda b, qui: b.retirer_invitation(brouillon_id, invitation_id, **qui))


@app.post('/questions/brouillons/{brouillon_id}/notes')
async def questions_brouillons_noter(
    brouillon_id: int,
    body:         dict    = Body(...),
    request:      Request = None,
):
    """La note d'une invitée sur la version qu'elle a LUE (`version`) : `genre` (`avis`, `rien`),
    `texte`, `remplacement` (`{rang, question}`)."""
    _readonly_guard()
    return await _jouer_un_geste_de_brouillon(
        request, body,
        lambda b, qui: b.noter(brouillon_id, version=body.get('version'), genre=body.get('genre'),
                               texte=body.get('texte'), remplacement=body.get('remplacement'), **qui))


@app.post('/questions/brouillons/{brouillon_id}/verdicts')
async def questions_brouillons_juger(
    brouillon_id: int,
    body:         dict    = Body(...),
    request:      Request = None,
):
    """Le verdict d'une invitée sur la version qu'elle a LUE (`version`) d'une pièce : `verdict`
    (`valide`, `reserve`, `attente`), `texte` (obligatoire pour les deux derniers). `invitation` :
    le `mon_invitation` de sa lecture — retirée puis réinvitée, elle relit d'abord. `remplace` :
    le numéro de SON dernier verdict sur cette version, celui qu'elle a lu — absent ou `null` si
    elle n'en a pas. Même verdict et même texte que son dernier : `deja`, rien n'est écrit,
    personne n'est réveillé (un reçu perdu se rejoue sans rien doubler). Un verdict qui ne dit pas
    remplacer le sien : 409, relire. `claim_attendu` : le `lu_par` de sa lecture."""
    _readonly_guard()
    return await _jouer_un_geste_de_brouillon(
        request, body,
        lambda b, qui: b.juger(brouillon_id, version=body.get('version'),
                               invitation=body.get('invitation'), verdict=body.get('verdict'),
                               texte=body.get('texte'), remplace=body.get('remplace'), **qui),
        issues=('ecrit', 'deja'))


@app.post('/questions/brouillons/{brouillon_id}/clore')
async def questions_brouillons_clore(
    brouillon_id: int,
    body:         dict    = Body(...),
    request:      Request = None,
):
    """L'auteur clôt sa pièce (`numero` : la note de clôture). Un fait, pas un consensus : une
    réserve ouverte ou une invitée qui n'a rien dit n'empêchent pas de clore. `actions` : ce qui
    est remis à plus tard. `version`, `notes`, `claim_attendu` : comme pour poser. Déjà close : le
    même numéro, `deja`, rien n'est refait. Rien n'est posé chez l'owner : pas d'annonce."""
    _readonly_guard()
    return await _jouer_un_geste_de_brouillon(
        request, body, lambda b, qui: b.clore(brouillon_id, version=body.get('version'),
                                              notes=body.get('notes'), actions=body.get('actions'), **qui),
        issues=('clos', 'deja_clos'))


@app.post('/questions/brouillons/{brouillon_id}/remplacements/{remplacement_id}/prendre')
async def questions_brouillons_prendre(
    brouillon_id:    int,
    remplacement_id: int,
    body:            dict    = Body(...),
    request:         Request = None,
):
    """L'auteur prend la question proposée : la version suivante. `version`, `notes` : ce qu'il
    a LU (la version, les numéros de toutes les notes) — comparé sous le verrou du geste, 409 si
    une version ou une note est arrivée depuis. `claim_attendu` : le `lu_par` de sa lecture."""
    _readonly_guard()
    return await _jouer_un_geste_de_brouillon(
        request, body, lambda b, qui: b.prendre(brouillon_id, remplacement_id, version=body.get('version'),
                                                notes=body.get('notes'), **qui))


@app.post('/questions/brouillons/{brouillon_id}/remplacements/{remplacement_id}/refuser')
async def questions_brouillons_refuser(
    brouillon_id:    int,
    remplacement_id: int,
    body:            dict    = Body(...),
    request:         Request = None,
):
    """L'auteur refuse la question proposée, avec son `motif`. `version`, `notes`,
    `claim_attendu` : comme pour prendre."""
    _readonly_guard()
    return await _jouer_un_geste_de_brouillon(
        request, body,
        lambda b, qui: b.refuser(brouillon_id, remplacement_id, motif=body.get('motif'),
                                 version=body.get('version'), notes=body.get('notes'), **qui))


@app.post('/questions/brouillons/{brouillon_id}/poser')
async def questions_brouillons_poser(
    brouillon_id: int,
    body:         dict    = Body(...),
    request:      Request = None,
):
    """L'auteur pose le formulaire depuis le brouillon (`numero` : le formulaire). Un brouillon
    qui pèse attend la note d'une autre session. Posé, le formulaire s'annonce sur `/ws`.
    `version`, `notes`, `claim_attendu` : comme pour prendre — un brouillon déjà posé rend le même
    numéro avant toute comparaison (un reçu perdu se retrouve)."""
    _readonly_guard()
    rendu = await _jouer_un_geste_de_brouillon(
        request, body, lambda b, qui: b.poser(brouillon_id, version=body.get('version'),
                                              notes=body.get('notes'), **qui))
    try:
        await _annoncer_les_questions(_questions_du_moteur())
    except Exception as exc:                                  # noqa: BLE001 — la pose a eu lieu
        log.warning('brouillons : annonce du formulaire %s impossible (%s)', rendu['numero'],
                    type(exc).__name__)
        rendu['annonce'] = 'echouee'
    return rendu


@app.get('/questions/{formulaire_id}/relecture')
async def questions_relecture(
    formulaire_id: int,
    agent_session: str | None = Query(None),
    request:       Request    = None,
):
    """Ce que l'owner voit d'un formulaire posé depuis un brouillon : qui l'a relu, sur quelle
    version, chaque note, et l'état des relectures tel qu'il valait à la pose. Ouverte à l'owner
    (marque), à l'auteur et aux invitées."""
    def lire_la_relecture(b, qui):
        from core.questions import Inconnue, TablesAbsentes
        absente = HTTPException(status_code=404,
                                detail=f'pas de relecture à montrer pour le formulaire {formulaire_id}')
        if not b.presente:
            raise TablesAbsentes("cette base n'a pas encore les tables des brouillons — la mettre à jour")
        pose = brain_db.depot().query_one('SELECT brouillon FROM questions_poses WHERE formulaire = %s',
                                          (formulaire_id,))
        if not pose or pose.get('brouillon') is None:
            raise absente
        try:
            return _brouillon_en_json(b.brouillon(pose['brouillon'], **qui))
        except Inconnue:
            raise absente from None
    return await _lire_les_brouillons(request, agent_session, lire_la_relecture)


async def _annoncer_les_epingles(f) -> dict:
    etat = _epingles_en_json(f)
    await _broadcast({'type': 'epingles:change', 'payload': etat})
    return etat


@app.get('/epingles')
def epingles_lire(
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Les fiches épinglées, par cible puis dans leur ordre.

    Une cible : `bord` (le tableau de bord) ou le nom d'un chantier. `presente: false` — la
    base n'a pas la table."""
    _lire_la_file(request, authorization)
    return _epingles_en_json(_file_du_moteur())


@app.post('/epingles')
async def epingles_ajouter(
    body:    dict    = Body(...),
    request: Request = None,
):
    """Épingle `fiche` sur `cible` (`bord` ou un chantier), en dernier. L'owner seul."""
    _readonly_guard()
    par = _l_owner_de_la_file(request, body)
    f = _file_du_moteur()
    _geste_de_file(lambda: f.epingler(body.get('fiche') or '', body.get('cible') or '', par=par))
    return await _annoncer_les_epingles(f)


@app.post('/epingles/ordre')
async def epingles_ordre(
    body:    dict    = Body(...),
    request: Request = None,
):
    """Les épingles d'une `cible` dans l'ordre de `ids` — toutes. L'owner seul."""
    _readonly_guard()
    _l_owner_de_la_file(request, body)
    f = _file_du_moteur()
    _geste_de_file(lambda: f.ordonner_epingles(body.get('cible') or '', body.get('ids') or []))
    return await _annoncer_les_epingles(f)


@app.delete('/epingles/{epingle_id}')
async def epingles_retirer(
    epingle_id:    int,
    agent_session: str | None = Query(None),
    request:       Request    = None,
):
    """Désépingle. L'owner seul."""
    _readonly_guard()
    _l_owner_de_la_file(request, {'agent_session': agent_session})
    f = _file_du_moteur()
    _geste_de_file(lambda: f.desepingler(epingle_id))
    return await _annoncer_les_epingles(f)


@app.get('/bsi/locks')
def bsi_locks_list(
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Liste les locks actifs depuis la base."""
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'work' not in scopes:
            raise HTTPException(status_code=403, detail='Zone work requise')

    locaux = brain_db.query(f"""
        SELECT filepath, holder, claimed_at, expires_at,
               CASE WHEN {VERROU_ACTIF}
                    THEN 'active' ELSE 'expired' END AS lock_status
        FROM locks ORDER BY claimed_at DESC
    """)
    # Les verrous actifs des AUTRES machines, avec leur source. C'est
    # `verrous_du_reseau` qui tranche, et c'est lui que la prise de verrou
    # consulte.
    propre = brain_db.branche_propre()
    ailleurs = []
    for r in brain_db.verrous_du_reseau():
        if r['_branche'] != propre:
            r = dict(r, lock_status='active', branche=r['_branche'] or 'main')
            r.pop('_branche', None)
            ailleurs.append(r)
    return locaux + ailleurs


@app.post('/bsi/locks')
async def bsi_locks_acquire(
    body:          dict       = Body(...),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Acquiert un lock fichier. Échoue si déjà tenu par un autre holder."""
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'kernel' not in scopes:
            raise HTTPException(status_code=403, detail='Zone kernel requise (owner only)')

    filepath = body.get('filepath')
    holder   = body.get('holder')
    ttl_min  = body.get('ttl_min', 60)

    if not filepath or not holder:
        raise HTTPException(status_code=422, detail='filepath et holder requis')

    now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

    # ── Les verrous de tout le réseau, lus dans la base commune — ──
    #
    # Jusqu'au 2/10, la route consultait chaque pair en HTTP (`_load_peers`).
    # Sans jeton et à travers un pare-feu, la consultation n'a jamais abouti
    # (000 dans un sens, 401 dans l'autre) : chaque machine accordait chez elle,
    # et un pair injoignable était avalé — `file-lock.sh` affichait « peers
    # consultés » sur un verrou que personne d'autre n'avait vu (15/09). Le
    # réseau se lit maintenant là où il est écrit, `main` et chaque branche
    # satellite, comme les claims.
    try:
        tenus = brain_db.verrous_du_reseau("filepath = %s", (filepath,))
        sources = brain_db.sources_des_verrous()
    except Exception as exc:                                # noqa: BLE001
        log.error('locks du réseau illisibles: %s', exc)
        raise HTTPException(status_code=503, detail='verrous du réseau illisibles — verrou refusé')
    autre = next((r for r in tenus if r['holder'] != holder), None)
    if autre:
        ou = f" sur {autre['_branche']}" if autre.get('_branche') else ''
        raise HTTPException(
            status_code=409,
            detail=f"Lock détenu par {autre['holder']}{ou} jusqu'à {autre['expires_at']}"
        )

    # Upsert — remplace si même holder ou expiré
    brain_db.execute("DELETE FROM locks WHERE filepath = %s", (filepath,))
    brain_db.execute("""
        INSERT INTO locks (filepath, holder, claimed_at, expires_at, ttl_min)
        VALUES (%s, %s, %s, DATE_ADD(%s, INTERVAL %s MINUTE), %s)
    """, (filepath, holder, now, now, ttl_min, ttl_min),
        commit_msg=f'lock pris : {filepath} par {holder}')
    log.info('bsi_lock_acquire filepath=%s holder=%s ttl=%dm', filepath, holder, ttl_min)

    await _broadcast({
        'type': 'bsi:lock:acquire',
        'payload': {'filepath': filepath, 'holder': holder},
    })

    # `peers_injoignables` est toujours présent, même vide. Un champ qui
    # n'apparaît que dans le mauvais cas oblige chaque appelant à distinguer
    # « absent parce que tout va bien » de « absent parce que l'appelant parle
    # à une vieille version » — et c'est précisément l'ambiguïté qui a permis
    # à `file-lock.sh` d'affirmer « peers consultés » pendant des mois.
    # `peers_injoignables` reste, toujours vide : `file-lock.sh` le lit. `reseau`
    # dit ce qui a été consulté — l'affirmation vient d'ici, avec sa preuve.
    return {'ok': True, 'filepath': filepath, 'holder': holder,
            'peers_injoignables': [], 'reseau': sources}


@app.delete('/bsi/locks/{filepath:path}')
async def bsi_locks_release(
    filepath:      str,
    holder:        str        = Query(...),
    request:       Request    = None,
    authorization: str | None = Header(None),
):
    """Libère un lock fichier. Seul le holder peut libérer."""
    _readonly_guard()
    if not _is_localhost(request):
        scopes = check_auth(authorization)
        if 'kernel' not in scopes:
            raise HTTPException(status_code=403, detail='Zone kernel requise (owner only)')

    # Check lock exists before delete (dolt doesn't return rowcount)
    existing = brain_db.query_one(
        "SELECT filepath FROM locks WHERE filepath = %s AND holder = %s", (filepath, holder)
    )
    if not existing:
        raise HTTPException(status_code=404, detail=f'Lock {filepath} non trouvé pour {holder}')

    brain_db.execute(
        "DELETE FROM locks WHERE filepath = %s AND holder = %s", (filepath, holder),
        commit_msg=f'lock rendu : {filepath} par {holder}',
    )

    log.info('bsi_lock_release filepath=%s holder=%s', filepath, holder)

    await _broadcast({
        'type': 'bsi:lock:release',
        'payload': {'filepath': filepath, 'holder': holder},
    })

    return {'ok': True, 'filepath': filepath}


# ── Helpers ────────────────────────────────────────────────────────────────────

def _format_results(results: list[dict], full: bool, mode: str) -> dict:
    """
    Sérialise les chunks en JSON.
    mode=develop  → filepath visible
    mode=service  → filepath masqué (prévu BE-3c — structure prête)
    """
    expose_filepath = (mode != 'service')   # garde le if pour BE-3c

    items = []
    for r in results:
        item = {
            'score':      round(r['score'], 4),
            'title':      r.get('title') or '',
            'query':      r.get('_query', ''),
        }
        if expose_filepath:
            item['filepath'] = r['filepath']
        if full:
            item['chunk_text'] = r['chunk_text']
        else:
            item['excerpt'] = r['chunk_text'].replace('\n', ' ')[:120].strip() + '…'
        items.append(item)

    return {'count': len(items), 'results': items}


_FRONTMATTER_DEGRADE: set[str] = set()


def _parse_frontmatter(path: Path) -> dict:
    """
    Parse le frontmatter YAML d'un fichier Markdown (bloc entre les premiers `---`).
    Retourne {} si absent ou en cas d'erreur.
    """
    try:
        text = path.read_text(encoding='utf-8')
    except Exception:
        return {}

    m = re.match(r'^---\s*\n(.*?)\n---', text, re.DOTALL)
    if not m:
        return {}

    raw = m.group(1)
    if _YAML_AVAILABLE:
        try:
            return yaml.safe_load(raw) or {}
        except Exception as exc:
            # Le repli regex fait le travail, mais en silence : 9 fichiers de
            # `projets/` prenaient ce chemin degrade sans que rien le dise, parce
            # que leur champ `status:` contient de la prose avec des « : ».
            # Une fois par chemin — se plaindre, pas inonder.
            if str(path) not in _FRONTMATTER_DEGRADE:
                _FRONTMATTER_DEGRADE.add(str(path))
                log.warning('frontmatter YAML invalide (%s) — repli sur le parseur '
                            'simple : %s', path, str(exc).splitlines()[0][:120])

    # Fallback : parser simple key: value (une profondeur)
    result: dict = {}
    for line in raw.splitlines():
        kv = re.match(r'^(\w[\w-]*):\s*(.*)$', line)
        if kv:
            k, v = kv.group(1), kv.group(2).strip()
            # liste inline [a, b, c]
            if v.startswith('[') and v.endswith(']'):
                items = [x.strip().strip('"\'') for x in v[1:-1].split(',') if x.strip()]
                result[k] = items
            else:
                result[k] = v.strip('"\'') or None
    return result


def _load_yaml_file(path: Path) -> dict:
    """Charge un fichier YAML. Retourne {} si absent ou invalide."""
    try:
        text = path.read_text(encoding='utf-8')
    except Exception:
        return {}

    if _YAML_AVAILABLE:
        try:
            return yaml.safe_load(text) or {}
        except Exception:
            return {}

    # Fallback : même parser simple que _parse_frontmatter
    result: dict = {}
    for line in text.splitlines():
        kv = re.match(r'^(\w[\w-]*):\s*(.*)$', line)
        if kv:
            k, v = kv.group(1), kv.group(2).strip()
            if v.startswith('[') and v.endswith(']'):
                items = [x.strip().strip('"\'') for x in v[1:-1].split(',') if x.strip()]
                result[k] = items
            else:
                result[k] = v.strip('"\'') or None
    return result


def _parse_agents_tier_map(agents_md: Path) -> dict:
    """
    Parse AGENTS.md pour extraire tier et date de création par agent.
    Retourne {agent_id: {'tier': 'hot'|'stable'|'kernel', 'created': 'YYYY-MM-DD'}}.
    """
    tier_map: dict = {}
    try:
        text = agents_md.read_text(encoding='utf-8')
    except Exception:
        return tier_map

    # Détection de section : 🔴 → hot, 🔵 → stable, ⚙️ → kernel
    current_tier = 'stable'
    for line in text.splitlines():
        if '🔴' in line:
            current_tier = 'hot'
        elif '🔵' in line:
            current_tier = 'stable'
        elif '⚙️' in line or '⚙' in line:
            current_tier = 'kernel'
        # Ligne de tableau : | `agent-name` | ... | ✅ 2026-03-12 |
        row = re.match(r'\|\s*`([^`]+)`\s*\|.*\|\s*(.*?)\s*\|?\s*$', line)
        if row:
            agent_id = row.group(1)
            status_col = row.group(2)
            date_m = re.search(r'(\d{4}-\d{2}-\d{2})', status_col)
            created = date_m.group(1) if date_m else ''
            tier_map[agent_id] = {'tier': current_tier, 'created': created}

    return tier_map


# ── Entrypoint ─────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    import uvicorn
    roles = ', '.join(sorted(set(_TOKEN_MAP.values()))) if _TOKEN_MAP else 'auth désactivée (dev)'
    log.info('Brain-as-a-Service BE-4 — port %d — rôles: %s', BRAIN_PORT, roles)
    # En-têtes de proxy crus d'un proxy LOCAL seulement (relecture du 28/09).
    uvicorn.run(app, host=adresse_ecoute(), port=BRAIN_PORT,
                forwarded_allow_ips='127.0.0.1', proxy_headers=True)
