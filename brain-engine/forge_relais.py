"""La forge par le moteur — les PR et issues des projets, en lecture.

L'interface montre les PR (prêtes, fusionnées, en correction) sans parler à la forge
elle-même : le moteur sait quel dépôt appartient à quel projet (`repo:` des fiches
projet), et le jeton reste dans les secrets de la machine. Le jour où le moteur
vivra dans l'app, ce relais y sera déjà.

── Le jeton ─────────────────────────────────────────────────────────────────

Aucun par défaut. `BRAIN_FORGE_JETON` NOMME la variable d'environnement qui porte
un jeton de LECTURE (jamais le jeton lui-même) ; sans elle, la route le dit au
lieu de prendre le premier jeton venu. Le jeton ne sort jamais : ni réponse, ni
journal, ni message d'erreur (les erreurs sont réécrites sans l'URL ni l'en-tête).

── Ce qu'il ne fait pas ─────────────────────────────────────────────────────

Il n'écrit rien sur la forge. Il ne lit que les dépôts de la forge de cette
instance (`GITEA_URL`) ; un `repo:` sur une autre forge (GitHub) est ignoré, et dit.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CACHE_SECONDES = 60
_cache: dict[str, tuple[float, object]] = {}
REPO = re.compile(r"^repo:\s*(\S+)", re.M)


class SansJeton(Exception):
    """Aucun jeton de lecture déclaré : la route le dit, elle n'en choisit pas un."""


class ForgeInjoignable(Exception):
    """La forge n'a pas répondu, ou mal — le message ne porte jamais le jeton."""


def configuration() -> tuple[str, str]:
    """(URL de la forge, jeton de lecture). Lève `SansJeton` si rien n'est déclaré."""
    nom = os.environ.get('BRAIN_FORGE_JETON')
    url = (os.environ.get('GITEA_URL') or '').rstrip('/')
    if not nom or not os.environ.get(nom) or not url:
        raise SansJeton("aucun jeton de lecture de la forge déclaré "
                        "(BRAIN_FORGE_JETON doit nommer la variable qui le porte, et GITEA_URL la forge)")
    return url, os.environ[nom]


def depots(racine: Path, hote: str, projet: str | None = None) -> dict[str, str]:
    """{projet: "propriétaire/dépôt"} pour les fiches projet dont le `repo:` est sur `hote`."""
    trouves = {}
    for fiche in sorted((racine / 'projets').glob('*.md')):
        if projet and fiche.stem != projet:
            continue
        m = REPO.search(fiche.read_text(encoding='utf-8', errors='replace')[:2000])
        if not m:
            continue
        repo = m.group(1).removeprefix('https://').removeprefix('http://').rstrip('/')
        if repo.startswith(hote + '/'):
            chemin = repo[len(hote) + 1:].removesuffix('.git')
            if chemin.count('/') == 1:
                trouves[fiche.stem] = chemin
    return trouves


def _utc(texte: str | None) -> str | None:
    """Une date de Gitea (`2026-10-28T18:53:54Z`, ou avec décalage) en UTC sans fuseau."""
    if not texte:
        return None
    try:
        quand = datetime.fromisoformat(texte.replace('Z', '+00:00'))
    except ValueError:
        return None
    if quand.tzinfo:
        quand = quand.astimezone(timezone.utc)
    return quand.strftime('%Y-%m-%dT%H:%M:%S')


def _lire(url: str, jeton: str, chemin: str) -> object:
    cle = url + chemin
    deja = _cache.get(cle)
    if deja and time.monotonic() - deja[0] < CACHE_SECONDES:
        return deja[1]
    req = urllib.request.Request(url + '/api/v1' + chemin,
                                 headers={'Authorization': f'token {jeton}', 'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            donnees = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        raise ForgeInjoignable(f"la forge a répondu {exc.code}") from None
    except Exception as exc:                                # noqa: BLE001
        raise ForgeInjoignable(f"la forge n'a pas répondu ({type(exc).__name__})") from None
    _cache[cle] = (time.monotonic(), donnees)
    return donnees


def _dernier_commentaire(url: str, jeton: str, chemin: str, p: dict) -> dict | None:
    """L'auteur et la date du dernier commentaire d'une PR OUVERTE — ce qui dit si elle attend
    son juge ou sa correction. `None` sans commentaire ; une lecture qui échoue ne fait pas
    tomber la liste : elle se dit (`{"illisible": true}`)."""
    if not p.get('comments'):
        return None
    try:
        recus = _lire(url, jeton, f"/repos/{chemin}/issues/{p.get('number')}/comments?limit=50")
    except ForgeInjoignable:
        return {'illisible': True}
    if not isinstance(recus, list) or not recus:
        return None
    dernier = max(recus, key=lambda c: c.get('created_at') or '')
    return {'auteur': (dernier.get('user') or {}).get('login'), 'quand': _utc(dernier.get('created_at'))}


def _page_pr(page: object) -> list:
    """Une réponse illisible ne prouve jamais que le dépôt est vide."""
    if not isinstance(page, list) or any(
        not isinstance(pr, dict) or type(pr.get('number')) is not int
        or any(pr.get(cle) is not None and not isinstance(pr[cle], dict) for cle in ('user', 'head'))
        for pr in page
    ):
        raise ForgeInjoignable("page de PR illisible")
    return page


def _completer_ouvertes(url: str, jeton: str, chemin: str, etat: str, recues: list) -> None:
    """Une vieille PR peut être derrière cinquante PR déjà fermées.
    Compléter uniquement les ouvertes, sans reparcourir tout l’historique."""
    if etat == 'closed' or len(recues) < 50:
        return
    page = 2 if etat == 'open' else 1
    numeros = {p.get('number') for p in recues}
    deja_lues = set()
    while True:
        suite = _page_pr(_lire(url, jeton, f"/repos/{chemin}/pulls?state=open&limit=50&page={page}"))
        nouvelles = {p.get('number') for p in suite}
        if suite and nouvelles <= deja_lues:
            raise ForgeInjoignable("la forge répète la même page de PR ouvertes")
        deja_lues.update(nouvelles)
        for p in suite:
            if p.get('number') not in numeros:
                recues.append(p)
                numeros.add(p.get('number'))
        if len(suite) < 50:
            return
        page += 1


def pulls(racine: Path, projet: str | None = None, etat: str = 'open') -> dict:
    """Les PR des projets : `{pulls, forges_injoignables, ignores}`."""
    if etat not in ('open', 'closed', 'all'):
        raise ValueError(f"état inconnu : {etat!r} — attendu open, closed ou all")
    url, jeton = configuration()
    hote = urllib.parse.urlparse(url).netloc
    sortie, injoignables = [], []
    # Résoudre les homonymes avant tout filtre, y compris si un dépôt ne répond pas.
    connus = depots(racine, hote)
    satellites = _satellites_pr(racine, connus)
    alias = {}
    for slug, chemin in connus.items():
        nom = chemin.split('/')[1].lower()
        alias.setdefault(nom, set()).add(slug)
        alias.setdefault(slug.lower(), set()).add(slug)
    for slug, chemin in connus.items():
        if projet and slug != projet:
            continue
        nom = chemin.split('/')[1]
        ambigu = len(alias[nom.lower()]) > 1 or _resoudre(nom, connus, satellites) is None
        try:
            recues = _page_pr(_lire(url, jeton, f"/repos/{chemin}/pulls?state={etat}&limit=50"))
        except ForgeInjoignable as exc:
            injoignables.append({'projet': slug, 'raison': str(exc)})
            continue
        # Le cache de _lire est partagé. Ne jamais prolonger sa liste en place.
        recues = list(recues)
        try:
            _completer_ouvertes(url, jeton, chemin, etat, recues)
        except ForgeInjoignable as exc:
            injoignables.append({'projet': slug, 'raison': f"liste partielle des PR : {exc}"})
        for p in recues:
            sortie.append({
                'projet': slug, 'depot': None if ambigu else nom,
                'numero': p.get('number'), 'titre': p.get('title'),
                'fusionnable': p.get('mergeable') if isinstance(p.get('mergeable'), bool) else None,
                'auteur': (p.get('user') or {}).get('login'),
                'branche': (p.get('head') or {}).get('ref'),
                'etat': 'fusionnée' if p.get('merged') else ('ouverte' if p.get('state') == 'open' else 'fermée'),
                'cree_le': _utc(p.get('created_at')), 'maj_le': _utc(p.get('updated_at')),
                'fusionnee_le': _utc(p.get('merged_at')),
                'commentaires': p.get('comments'),
                'dernier_commentaire': _dernier_commentaire(url, jeton, chemin, p) if p.get('state') == 'open' else None,
            })
    sortie.sort(key=lambda p: p['maj_le'] or '', reverse=True)
    return {'pulls': sortie, 'forges_injoignables': injoignables}


def issues(racine: Path, projet: str | None = None) -> dict:
    """Les issues ouvertes des projets (sans les PR) : `{issues, forges_injoignables}`."""
    url, jeton = configuration()
    hote = urllib.parse.urlparse(url).netloc
    sortie, injoignables = [], []
    for slug, chemin in depots(racine, hote, projet).items():
        try:
            recues = _lire(url, jeton, f"/repos/{chemin}/issues?state=open&type=issues&limit=50")
        except ForgeInjoignable as exc:
            injoignables.append({'projet': slug, 'raison': str(exc)})
            continue
        for i in recues if isinstance(recues, list) else []:
            titre = i.get('title') or ''
            m = re.match(r"^\[([A-Z]{2,6}-\d+)\]", titre)
            sortie.append({'projet': slug, 'numero': i.get('number'), 'titre': titre,
                           'fiche': m.group(1) if m else None, 'maj_le': _utc(i.get('updated_at'))})
    return {'issues': sortie, 'forges_injoignables': injoignables}


# ── Une PR, lue pour la fenêtre d'une demande.

CORPS_MAX = 20000
FICHIERS_MAX = 60
PR_REFERENCE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]{0,99})#([1-9][0-9]{0,6})$")


# Ces deux dépôts seulement, en plus des projets de cette forge.
_SATELLITES_PR = frozenset({'workspace', 'projets'})


def _satellites_pr(racine: Path, connus: dict[str, str]) -> dict[str, str]:
    if 'brain' not in connus:
        return {}
    import yaml
    try:
        contenu = yaml.safe_load((racine / 'satellites.yml').read_text(encoding='utf-8'))
    except (OSError, UnicodeError, yaml.YAMLError):
        return {}
    satellites = contenu.get('satellites') if isinstance(contenu, dict) else None
    chemins = {}
    if isinstance(satellites, dict):
        for fiche in satellites.values():
            depot = fiche.get('depot') if isinstance(fiche, dict) else None
            if isinstance(depot, str) and depot.lower() in _SATELLITES_PR:
                chemins[depot.lower()] = connus['brain'].split('/')[0] + '/' + depot
    return chemins


def _resoudre(nom: str, connus: dict[str, str], satellites: dict[str, str]) -> str | None:
    """Aucune déduction depuis un propriétaire unique pour les dépôts non déclarés."""
    cle = nom.lower()
    chemins = {c.lower(): c for c in connus.values() if c.split('/')[1].lower() == cle}
    if cle in satellites:
        cible = satellites[cle]
        chemins.setdefault(cible.lower(), cible)
        for slug, chemin in connus.items():
            if slug.lower() == cle:
                chemins[chemin.lower()] = chemin
    elif nom in connus:
        return connus[nom]
    return next(iter(chemins.values())) if len(chemins) == 1 else None


def _chemin_du_depot(racine: Path, hote: str, nom: str) -> str | None:
    connus = depots(racine, hote)
    satellites = _satellites_pr(racine, connus) if nom.lower() in _SATELLITES_PR else {}
    return _resoudre(nom, connus, satellites)


def pull(racine: Path, reference: str) -> dict:
    """Ce que la forge dit d'une PR (`dépôt#n`) : titre, corps, état, fusionnable, diff --stat,
    vérifications. Ne lève JAMAIS pour une forge muette ou un jeton absent : `lisible: false`
    et la `raison`, que l'écran dit tel quel. Une lecture secondaire qui échoue (le diff, les
    vérifications) laisse sa part à `null` sans faire tomber le reste."""
    sortie = {'pr': reference, 'lisible': False, 'raison': None}
    m = PR_REFERENCE.match(reference or '')
    if not m:
        sortie['raison'] = f"référence illisible : {str(reference)[:60]!r}"
        return sortie
    try:
        url, jeton = configuration()
    except SansJeton as exc:
        sortie['raison'] = str(exc)
        return sortie
    chemin = _chemin_du_depot(racine, urllib.parse.urlparse(url).netloc, m.group(1))
    if not chemin:
        sortie['raison'] = f"dépôt inconnu de cette forge : {m.group(1)}"
        return sortie
    numero = m.group(2)
    try:
        p = _lire(url, jeton, f"/repos/{chemin}/pulls/{numero}")
    except ForgeInjoignable as exc:
        sortie['raison'] = str(exc)
        return sortie
    if not isinstance(p, dict):
        sortie['raison'] = "réponse inutilisable de la forge"
        return sortie
    etat = 'fusionnée' if p.get('merged') else ('ouverte' if p.get('state') == 'open' else 'fermée')
    corps = p.get('body') or ''
    mergeable = p.get('mergeable')
    sortie.update({
        'lisible': True, 'depot': chemin, 'numero': int(numero), 'titre': p.get('title'),
        'corps': corps[:CORPS_MAX], 'corps_tronque': len(corps) > CORPS_MAX, 'etat': etat,
        'auteur': (p.get('user') or {}).get('login'),
        'branche': (p.get('head') or {}).get('ref'), 'base': (p.get('base') or {}).get('ref'),
        'fusionnable': mergeable if isinstance(mergeable, bool) else None,
        'conflit': (mergeable is False) if etat == 'ouverte' else False,
        'lien': p.get('html_url'),
        'cree_le': _utc(p.get('created_at')), 'maj_le': _utc(p.get('updated_at')),
        'diff': None, 'verifications': None,
    })
    try:
        fichiers = _lire(url, jeton, f"/repos/{chemin}/pulls/{numero}/files?limit=100")
        if isinstance(fichiers, list):
            liste = [{'nom': f.get('filename'), 'ajouts': f.get('additions') or 0,
                      'retraits': f.get('deletions') or 0} for f in fichiers]
            sortie['diff'] = {'fichiers': len(liste), 'ajouts': sum(f['ajouts'] for f in liste),
                              'retraits': sum(f['retraits'] for f in liste),
                              'liste': liste[:FICHIERS_MAX], 'tronque': len(liste) > FICHIERS_MAX}
    except ForgeInjoignable:
        pass
    sha = (p.get('head') or {}).get('sha')
    if sha and etat == 'ouverte':
        try:
            statut = _lire(url, jeton, f"/repos/{chemin}/commits/{sha}/status")
            if isinstance(statut, dict) and statut.get('statuses'):
                sortie['verifications'] = statut.get('state')
        except ForgeInjoignable:
            pass
    return sortie
