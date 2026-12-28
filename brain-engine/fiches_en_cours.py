#!/usr/bin/env python3
"""
brain-engine/fiches_en_cours.py — ce qui est en cours, calculé, jamais déclaré.

Le focus disait « en cours » par la table `intentions` : un front rotatif que
seules des consignes d'agents tenaient à jour. Mesuré le 4/10 : figé depuis le
26/09, `total_sessions` à 0 pour 7 des 8 actives — pendant que le travail se
suivait dans les fiches. Tranché par l'owner : un seul système, les fiches, et
« en cours » se CALCULE.

Une fiche est en cours quand elle est ouverte (son index ne la dit ni livrée ni
en pause) et qu'une PR fusionnée depuis moins de `JOURS` jours porte son
étiquette dans le nom de sa branche (`ABC-12-…`, `scribe/ABC-12-…`) :

    - dans un dépôt de code (tout dépôt sauf celui des fiches), une suffit ;
    - dans le dépôt des fiches (`workspace`), il en faut deux — une PR seule y
      ouvre souvent la fiche, ce n'est pas encore du travail.

Les dépôts lus : le brain, et les satellites de `satellites.yml` posés sur cette
machine. Lecture seule, `git log` local : aucune forge, aucun jeton.

    python3 brain-engine/fiches_en_cours.py      → la liste, pour lire à la main
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from pathlib import Path

JOURS = 7
DEPOT_DES_FICHES = 'workspace'

# Gitea : « Merge pull request '<titre>' (#n) from <branche> into <base> ».
# Le titre peut contenir « from » : la branche se lit après le numéro.
FUSION = re.compile(r"\(#\d+\) from (\S+) into ")
# L'étiquette ouvre un segment de la branche : `ABC-12-x`, `scribe/ABC-12-x`.
ETIQUETTE = re.compile(r"(?:^|/)([A-Z]{2,6}-\d+)(?=$|[-_/.])")
# Une ligne d'index : | [ABC-12](ABC-12.md) | · | titre | origine |
LIGNE = re.compile(r"^\|\s*\[([A-Z]{2,6}-\d+)\]\([^)]*\)\s*\|\s*([^|]*?)\s*\|\s*([^|]*?)\s*\|")
# Un mandat (« ◆ », la fiche numéro 0 d'un projet) n'est pas du travail : il n'est jamais
# « ouvert », donc jamais « en cours ». Sa marque est celle de `_fiches.MANDAT`, dans Myéline.
MANDAT = '◆'
FERMEES = ('✅', '⏸', MANDAT)

# ── Où se lisent les fiches ─────────────────────────────────────────
#
# Le 29/10, la copie `workspace/` du brain était restée sur la branche d'une session
# en retard sur `main` : `/fiches` rendait des fiches de
# plusieurs jours, sans les dernières. Les fiches se lisent donc sur la branche
# de la forge (`origin/main`) quand le dépôt en a une — jamais sur ce qu'une session
# a laissé dans la copie. Sans remote (un fork qui tient ses fiches à la main) : la
# copie, comme avant. La branche est relevée au plus une fois par `RELEVE` secondes.

RELEVE = 60
_derniere_releve: dict[str, float] = {}


def _git(depot: Path, *args: str, timeout: float = 10) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(['git', '-C', str(depot), *args], capture_output=True,
                              text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _ref(depot: Path) -> str | None:
    """`origin/main` (ou la branche par défaut de la forge) si le dépôt en a une ; sinon None."""
    for ref in ('origin/main', 'origin/HEAD'):
        r = _git(depot, 'rev-parse', '--verify', '-q', ref)
        if r is not None and r.returncode == 0:
            return ref
    return None


def _relever(depot: Path) -> None:
    """`git fetch`, au plus une fois par `RELEVE` secondes ; un échec garde la dernière lecture."""
    cle = str(depot)
    if time.time() - _derniere_releve.get(cle, 0) < RELEVE:
        return
    _derniere_releve[cle] = time.time()
    _git(depot, 'fetch', '-q', 'origin', timeout=15)


class _Backlog:
    """Les index et les fiches de `workspace/backlog/`, lus sur la branche de la forge ou,
    sans elle, dans la copie."""

    def __init__(self, racine: Path, relever: bool = True):
        self.depot = racine / 'workspace'
        self.ref = _ref(self.depot) if (self.depot / '.git').exists() else None
        if self.ref and relever:
            _relever(self.depot)

    def index(self) -> list[tuple[str, str]]:
        """[(projet, texte de backlog.md)], dans l'ordre des projets."""
        if self.ref is None:
            return [(i.parent.name, i.read_text(encoding='utf-8'))
                    for i in sorted((self.depot / 'backlog').glob('*/backlog.md'))]
        r = _git(self.depot, 'ls-tree', '--name-only', f'{self.ref}:backlog')
        if r is None or r.returncode != 0:
            return []
        rendus = []
        for projet in sorted(r.stdout.split()):
            t = self.texte(f'backlog/{projet}/backlog.md')
            if t is not None:
                rendus.append((projet, t))
        return rendus

    def texte(self, chemin: str) -> str | None:
        if self.ref is None:
            f = self.depot / chemin
            return f.read_text(encoding='utf-8') if f.is_file() else None
        r = _git(self.depot, 'show', f'{self.ref}:{chemin}')
        return r.stdout if r is not None and r.returncode == 0 else None

    def textes(self, chemins: list[str]) -> dict[str, str]:
        """Plusieurs fiches d'un coup : `git cat-file --batch`, pas un processus par fiche."""
        if self.ref is None or not chemins:
            return {c: t for c in chemins if (t := self.texte(c)) is not None}
        entree = ''.join(f'{self.ref}:{c}\n' for c in chemins)
        try:
            r = subprocess.run(['git', '-C', str(self.depot), 'cat-file', '--batch'],
                               input=entree.encode(), capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return {}
        rendus, sortie, i = {}, r.stdout, 0
        for c in chemins:
            fin = sortie.index(b'\n', i)
            entete = sortie[i:fin].split()
            i = fin + 1
            if len(entete) == 2 and entete[1] == b'missing':
                continue
            taille = int(entete[2])
            rendus[c] = sortie[i:i + taille].decode('utf-8', errors='replace')
            i += taille + 1
        return rendus


def fiches_ouvertes(racine: Path) -> dict[str, dict]:
    """Les fiches ouvertes, depuis les index générés `workspace/backlog/<projet>/backlog.md`."""
    ouvertes = {}
    # Sans relève : le briefing l'appelle au démarrage d'une session, et n'attend pas la forge.
    for projet, texte in _Backlog(racine, relever=False).index():
        for ligne in texte.splitlines():
            m = LIGNE.match(ligne)
            if m and not m.group(2).startswith(FERMEES):
                ouvertes[m.group(1)] = {'fiche': m.group(1), 'projet': projet,
                                        'titre': m.group(3), 'etat': m.group(2)}
    return ouvertes


ID_FICHE = re.compile(r"^[A-Z]{2,6}-\d+$")


# ── Les sections d'une fiche ────────────────────────────────────────
#
# Ce que la page de bord d'un chantier tirait à la main, lu dans des titres fixes
# (convenus avec un pilote, 29/10), par PRÉFIXE — un tranché porte souvent un
# complément (« Tranché (l'owner, 29/10, formulaire du pilote) »). « À valider par »
# est suivi du nom de l'owner, quel qu'il soit. Le reste de la fiche est libre.

SECTIONS = (('a_valider', '#### À valider par '),
            ('a_essayer', '#### À essayer'),
            ('tranche', '#### Tranché'),
            ('reste', '#### Reste'),
            ('divergence', '#### Divergence'),
            ('ou_on_en_est', '#### Où on en est'))
TITRE = re.compile(r'^#{1,4} ')
AUTEUR = re.compile(r'^\(([^)]{1,80})\)\s*')
TAILLE = re.compile(r'^taille:\s*"?([^"\n]*)"?', re.M)
# L'axe d'une fiche (lanceur, bêta, combat…), libre par chantier : le tableau d'un chantier
# range par lui. Lu dans le FRONTMATTER seulement — une phrase du corps qui commence
# par « axe: » n'en est pas un.
AXE = re.compile(r'^axe:\s*"?([^"\n]*)"?', re.M)
FRONTMATTER = re.compile(r'\A---\n(.*?)\n---', re.S)


def _puces(lignes: list[str]) -> list[str]:
    """Les puces de premier niveau, leurs lignes de suite jointes ; un texte sans puce : un seul élément."""
    puces: list[str] = []
    for ligne in lignes:
        if ligne.startswith('- '):
            puces.append(ligne[2:].strip())
        elif ligne.strip() and puces:
            puces[-1] += ' ' + ligne.strip()
        elif ligne.strip():
            puces.append(ligne.strip())
    return puces


def sections(texte: str) -> dict:
    """Les sections convenues d'une fiche : `a_valider` ([{auteur, texte}]), `a_essayer`,
    `reste`, `divergence` (des textes), `tranches` ([{titre, texte}], tous), `ou_on_en_est`
    (la première ligne), `close`, `taille`, `axe` (`None` : la fiche n'en dit pas)."""
    rendu: dict = {'a_valider': [], 'a_essayer': [], 'tranches': [], 'reste': [],
                   'divergence': [], 'ou_on_en_est': None,
                   'close': '> **Clôture**' in texte, 'taille': None, 'axe': None}
    entete = FRONTMATTER.match(texte)
    a = AXE.search(entete.group(1)) if entete else None
    if a:
        rendu['axe'] = a.group(1).strip() or None
    m = TAILLE.search(texte)
    if m:
        rendu['taille'] = m.group(1).split('(')[0].strip() or None
    lignes = texte.splitlines()
    i = 0
    while i < len(lignes):
        genre = next((g for g, prefixe in SECTIONS if lignes[i].startswith(prefixe)), None)
        if genre is None:
            i += 1
            continue
        titre = lignes[i][5:].strip()
        j = i + 1
        while j < len(lignes) and not TITRE.match(lignes[j]):
            j += 1
        corps = _puces(lignes[i + 1:j])
        if genre == 'a_valider':
            for p in corps:
                a = AUTEUR.match(p)
                rendu['a_valider'].append({'auteur': a.group(1) if a else None,
                                           'texte': p[a.end():] if a else p})
        elif genre == 'tranche':
            rendu['tranches'].append({'titre': titre, 'texte': ' '.join(corps)})
        elif genre == 'ou_on_en_est':
            # La première ligne seulement : la remarque courte du tableau (le pilote, 29/10).
            premiere = next((l.strip().removeprefix('- ') for l in lignes[i + 1:j] if l.strip()), None)
            rendu['ou_on_en_est'] = rendu['ou_on_en_est'] or premiere
        else:
            rendu[genre].extend(corps)
        i = j
    return rendu


def toutes(racine: Path, projet: str | None = None, avec_sections: bool = False,
           chantier: str | None = None, par_la_file: dict[str, int] | None = None) -> list[dict]:
    """Toutes les fiches, ouvertes et closes, depuis les mêmes index que `fiches_ouvertes`.

    Une seule lecture du format : l'index que tient `index_backlog.py`, jamais les
    fiches elles-mêmes (leur format a son propre lecteur, `_fiches.py`). `etat` est
    la cellule de l'index (`·` ouverte, `✅` livrée, `⏸` en pause, `◆` un mandat) ; `livree` le
    dit en booléen, `mandat` aussi.

    `chantier` : les fiches d'un chantier — celles de son projet ou d'un sous-projet, et celles
    qu'une entrée de la file marquée de ce chantier porte (`par_la_file`, `{fiche: id d'entrée}`,
    que lit `File.fiches_du_chantier`). Chacune dit d'où vient son appartenance : `par`
    (`projet` ou `file`) et, par la file, `entree`.
    """
    from core.file import appartenance
    trouvees = []
    for nom, texte in _Backlog(racine).index():
        if projet and nom != projet:
            continue
        for ligne in texte.splitlines():
            m = LIGNE.match(ligne)
            if m:
                origine = ligne.rstrip().rstrip('|').rsplit('|', 1)[-1].strip()
                fiche = {'fiche': m.group(1), 'projet': nom,
                         'titre': m.group(3), 'etat': m.group(2) or '·',
                         'livree': m.group(2).startswith('✅'),
                         'en_pause': m.group(2).startswith('⏸'),
                         'mandat': m.group(2).startswith(MANDAT),
                         'origine': origine}
                if chantier:
                    d_ou = appartenance(nom, m.group(1), chantier, par_la_file or {})
                    if d_ou is None:
                        continue
                    fiche.update(d_ou)
                trouvees.append(fiche)
    if avec_sections:
        # Les fiches éclatées seulement (`<projet>/<ID>.md`) ; une fiche d'un monolithe : `null`.
        lu = _Backlog(racine, relever=False).textes(
            [f"backlog/{f['projet']}/{f['fiche']}.md" for f in trouvees])
        for f in trouvees:
            t = lu.get(f"backlog/{f['projet']}/{f['fiche']}.md")
            f['sections'] = sections(t) if t is not None else None
    return trouvees


def corps(racine: Path, fiche: str) -> dict | None:
    """Le texte d'une fiche éclatée (`<projet>/<ID>.md`), trouvée par son index.

    `None` si l'identifiant n'a pas la forme d'une fiche, ou si aucun index ne la
    porte : on ne compose jamais un chemin depuis ce que l'appelant envoie. """
    if not ID_FICHE.match(fiche):
        return None
    for f in toutes(racine):
        if f['fiche'] == fiche:
            return {**f, 'texte': _Backlog(racine, relever=False).texte(
                f"backlog/{f['projet']}/{fiche}.md")}
    return None


# ── Le mandat d'un projet : l'en-tête de sa fiche numéro 0 ───────────
#
# Un chantier, c'est la File plus un mandat. Le mandat tient dans l'en-tête de la fiche « ◆ » :
# le livrable, ce qui bloque, et des places (qui tient quoi, qui exclut quoi, qui relit, quel
# claim l'occupe). Rien ici ne donne un droit : c'est une lecture.

ROLES = ('pilote', 'executant', 'juge')
# Le harnais qu'une place SOUHAITE (l'outil de la session attendue) — vide : libre. Les mêmes noms
# que `scripts/lib/session_agent.py` (`CLIENTS`) ; un essai les compare. Un souhait : il ne change
# aucun claim et n'empêche aucune session de s'ouvrir.
HARNAIS = ('claude-code', 'codex', 'antigravity')
ETATS_D_UNE_PLACE = ('vacante', 'tenue', 'a_confirmer', 'inconnue', 'quittee')
CHAMPS_D_UNE_PLACE = ('nom', 'role', 'harnais', 'tient', 'exclut', 'relu_par', 'tenue_par')
CLES_DU_MANDAT = ('livrable', 'bloque', 'sert', 'places')
# `sert` : le projet dont ce chantier est une partie — un nom de projet, ou rien. Un seul niveau :
# on lit qui sert un chantier, on ne remonte pas plus haut. Un lien dit, jamais un droit.
_NOM_DE_PROJET = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}')
_CLE_D_ENTETE = re.compile(r'^([A-Za-z_][\w-]*):')


class MandatRefuse(ValueError):
    """Un mandat mal formé : le message dit quoi, pour celui qui l'écrit."""


def version(texte: str) -> str:
    """L'empreinte du TEXTE d'une fiche, et de rien d'autre : un état calculé (une place qui se
    vide parce qu'un claim se ferme) ne la change pas."""
    import hashlib
    return hashlib.sha256(texte.encode('utf-8')).hexdigest()


def _decouper(texte: str) -> tuple[list[str], str] | None:
    """(les lignes de l'en-tête, le corps avec sa ligne de séparation) — `None` sans en-tête."""
    lignes = texte.split('\n')
    if not lignes or lignes[0].strip() != '---':
        return None
    for i in range(1, len(lignes)):
        if lignes[i].strip() == '---':
            return lignes[1:i], '\n'.join(lignes[i + 1:])
    return None


def _texte(valeur, quoi: str) -> str:
    """Un texte d'une ligne : toute espace ou fin de ligne (U+2028, U+0085 compris) devient une
    espace, et un caractère de contrôle est un refus — il casserait la relecture de l'en-tête."""
    import unicodedata
    if valeur is None:
        return ''
    if not isinstance(valeur, str):
        raise MandatRefuse(f'{quoi} : un texte')
    net = ' '.join(valeur.split())
    if any(unicodedata.category(c) in ('Cc', 'Cs', 'Zl', 'Zp') or c in '\ufffe\uffff' for c in net):
        raise MandatRefuse(f'{quoi} : un caractère de contrôle ou invisible')
    return net


def _liste(valeur, quoi: str) -> list[str]:
    if valeur in (None, ''):
        return []
    if not isinstance(valeur, list) or not all(isinstance(v, str) for v in valeur):
        raise MandatRefuse(f'{quoi} : une liste de textes')
    return [v for v in (_texte(v, quoi) for v in valeur) if v]


def normaliser_mandat(brut) -> dict:
    """La forme convenue, ou `MandatRefuse`. Rien n'est deviné : un rôle inconnu, deux places du
    même nom, un `relu_par` qui ne nomme aucune place sont des refus."""
    if not isinstance(brut, dict):
        raise MandatRefuse('mandat : un objet (livrable, bloque, places)')
    places_brutes = brut.get('places') or []
    if not isinstance(places_brutes, list):
        raise MandatRefuse('places : une liste')
    places, noms = [], set()
    for rang, p in enumerate(places_brutes, 1):
        if not isinstance(p, dict):
            raise MandatRefuse(f'place {rang} : un objet')
        nom = _texte(p.get('nom'), f'place {rang}, nom')
        if not nom:
            raise MandatRefuse(f'place {rang} : un nom')
        if nom in noms:
            raise MandatRefuse(f'deux places portent le nom « {nom} »')
        noms.add(nom)
        role = _texte(p.get('role'), f'place « {nom} », role')
        if role not in ROLES:
            raise MandatRefuse(f"place « {nom} » : role parmi {', '.join(ROLES)}")
        harnais = _texte(p.get('harnais'), f'place « {nom} », harnais')
        if harnais and harnais not in HARNAIS:
            raise MandatRefuse(f"place « {nom} » : harnais parmi {', '.join(HARNAIS)}, ou rien")
        tenue_par = _texte(p.get('tenue_par'), f'place « {nom} », tenue_par')
        if tenue_par and not re.fullmatch(r'sess-[A-Za-z0-9_.-]+', tenue_par):
            raise MandatRefuse(f'place « {nom} » : tenue_par nomme un claim (sess-…), ou rien')
        places.append({'nom': nom, 'role': role, 'harnais': harnais,
                       'tient': _liste(p.get('tient'), f'place « {nom} », tient'),
                       'exclut': _liste(p.get('exclut'), f'place « {nom} », exclut'),
                       'relu_par': _texte(p.get('relu_par'), f'place « {nom} », relu_par'),
                       'tenue_par': tenue_par})
    for p in places:
        if p['relu_par'] and p['relu_par'] not in noms:
            raise MandatRefuse(f"place « {p['nom']} » : relu_par nomme une place de ce mandat")
        if p['relu_par'] == p['nom']:
            raise MandatRefuse(f"place « {p['nom']} » : une place ne se relit pas elle-même")
    sert = _texte(brut.get('sert'), 'sert')
    if sert and not _NOM_DE_PROJET.fullmatch(sert):
        raise MandatRefuse('sert : le nom d\'un projet (minuscules, chiffres, tirets, soulignés), ou rien')
    return {'livrable': _texte(brut.get('livrable'), 'livrable'),
            'bloque': _texte(brut.get('bloque'), 'bloque'), 'sert': sert, 'places': places}


def lire_mandat(texte: str) -> dict:
    """Le mandat écrit dans l'en-tête d'une fiche — `MandatRefuse` si l'en-tête ne se lit pas."""
    import yaml
    decoupe = _decouper(texte)
    if decoupe is None:
        raise MandatRefuse('la fiche n\'a pas d\'en-tête')
    try:
        entete = yaml.safe_load('\n'.join(decoupe[0])) or {}
    except yaml.YAMLError as exc:
        raise MandatRefuse(f'en-tête illisible ({type(exc).__name__})') from None
    if not isinstance(entete, dict):
        raise MandatRefuse('en-tête : des clés et leurs valeurs')
    return normaliser_mandat({c: entete.get(c) for c in CLES_DU_MANDAT})


def _sert_ecrit(texte: str) -> str:
    """Le `sert` que la fiche porte déjà, lu SEUL : un mandat par ailleurs mal formé (un rôle
    inconnu) se répare quand même par une composition. Illisible ou mal formé : rien."""
    import yaml
    decoupe = _decouper(texte)
    if decoupe is None:
        return ''
    try:
        entete = yaml.safe_load('\n'.join(decoupe[0]))
        sert = _texte(entete.get('sert'), 'sert') if isinstance(entete, dict) else ''
    except Exception:                                          # noqa: BLE001 — on ne garde que ce qu'on sait lire
        return ''
    return sert if _NOM_DE_PROJET.fullmatch(sert) else ''


def composer_mandat(texte: str, mandat: dict, projet: str | None = None) -> str:
    """Le texte ENTIER de la fiche avec ce mandat dans son en-tête — sans rien écrire.

    Mécanique : les autres clés de l'en-tête gardent leurs lignes telles quelles et leur ordre, le
    corps n'est pas touché, et les clés du mandat sont réécrites à la fin de l'en-tête dans un
    ordre fixe. La même entrée rend le même texte, à l'octet.

    `sert` ABSENT de ce qu'on propose (ou `null`) : la fiche garde le sien — un écran qui ne
    connaît pas ce champ ne l'efface pas sans le savoir. Vide : le lien est retiré. `projet` :
    celui de la fiche — un chantier ne se sert pas lui-même, jugé sur la valeur FINALE (une fois
    les espaces ôtées, et le lien gardé compris)."""
    import json
    import yaml
    if isinstance(mandat, dict) and mandat.get('sert') is None:
        mandat = {**mandat, 'sert': _sert_ecrit(texte)}
    net = normaliser_mandat(mandat)
    if projet and net['sert'] == projet:
        raise MandatRefuse('sert : un chantier ne se sert pas lui-même')
    if '\r' in texte:
        raise MandatRefuse('la fiche a des fins de ligne Windows (CRLF) : à convertir avant')
    decoupe = _decouper(texte)
    if decoupe is None:
        raise MandatRefuse('la fiche n\'a pas d\'en-tête')
    entete, corps = decoupe
    gardees, garder = [], True
    for rang, ligne in enumerate(entete, 2):
        m = _CLE_D_ENTETE.match(ligne)
        if m:
            garder = m.group(1) not in CLES_DU_MANDAT
        elif ligne.strip() and not ligne.startswith((' ', '\t')):
            # Un commentaire, une clé entre guillemets, la suite d'un texte en colonne 0 : le
            # découpage par lignes le perdrait ou le doublerait. On refuse, on ne devine pas.
            raise MandatRefuse(f'ligne {rang} de l\'en-tête : une forme que je ne sais pas '
                               'recomposer sans perte (une clé simple par ligne attendue)')
        if garder:
            gardees.append(ligne)
    while gardees and not gardees[-1].strip():
        gardees.pop()
    dire = lambda v: json.dumps(v, ensure_ascii=False)          # noqa: E731 — du JSON est du YAML
    lignes = [f"livrable: {dire(net['livrable'])}", f"bloque: {dire(net['bloque'])}",
              f"sert: {dire(net['sert'])}", 'places:']
    if not net['places']:
        lignes[-1] = 'places: []'
    for p in net['places']:
        lignes += [f"  - nom: {dire(p['nom'])}", f"    role: {p['role']}", f"    harnais: {dire(p['harnais'])}",
                   f"    tient: {dire(p['tient'])}", f"    exclut: {dire(p['exclut'])}",
                   f"    relu_par: {dire(p['relu_par'])}", f"    tenue_par: {dire(p['tenue_par'])}"]
    compose = '\n'.join(['---', *gardees, *lignes, '---']) + '\n' + corps
    # La preuve par relecture : ce qu'on rend dit exactement ce mandat, et rien d'autre n'a bougé
    # dans l'en-tête. Sinon on refuse — jamais un texte dont on n'est pas sûr.
    try:
        avant = yaml.safe_load('\n'.join(entete)) or {}
        apres = yaml.safe_load('\n'.join([*gardees, *lignes])) or {}
    except yaml.YAMLError as exc:
        raise MandatRefuse(f'en-tête illisible ({type(exc).__name__})') from None
    autres = lambda d: {c: v for c, v in d.items() if c not in CLES_DU_MANDAT}   # noqa: E731
    if (not isinstance(avant, dict) or not isinstance(apres, dict) or autres(avant) != autres(apres)
            or lire_mandat(compose) != net):
        raise MandatRefuse('la composition ne se relit pas à l\'identique : rien n\'est proposé')
    return compose


def tous_les_mandats(racine: Path) -> list[tuple[str, str, str]]:
    """[(le projet, la fiche, son texte)] de chaque mandat posé — UNE lecture des index, puis les
    textes en un seul lot, sans relever la forge. Qui en a besoin deux fois la passe en `mandats`.
    Un mandat dont le texte manque ou ne se lit pas (un octet hors UTF-8, un fichier fermé) n'est
    pas rendu, et n'emporte pas les autres avec lui."""
    backlog = _Backlog(racine, relever=False)
    poses = []
    for nom, texte in backlog.index():
        for ligne in texte.splitlines():
            m = LIGNE.match(ligne)
            if m and m.group(2).startswith(MANDAT):
                poses.append((nom, m.group(1)))
                break
    chemins = [f'backlog/{nom}/{fiche}.md' for nom, fiche in poses]
    if backlog.ref is not None:
        lus = backlog.textes(chemins)
    else:
        lus = {}
        for c in chemins:
            try:
                t = backlog.texte(c)
            except (OSError, ValueError):
                continue
            if t is not None:
                lus[c] = t
    return [(nom, fiche, lus[c]) for nom, fiche in poses if (c := f'backlog/{nom}/{fiche}.md') in lus]


def mandat_du_projet(racine: Path, projet: str, mandats: list | None = None) -> tuple[str, str] | None:
    """(la fiche, son texte) du mandat de `projet`, lus dans l'index et sur le disque — sans relever
    la forge : le briefing d'une session l'appelle au démarrage et n'attend personne. `None` : ce
    projet n'a pas de mandat."""
    for nom, fiche, texte in (tous_les_mandats(racine) if mandats is None else mandats):
        if nom == projet:
            return fiche, texte
    return None


def servi_par(racine: Path, projet: str, mandats: list | None = None) -> list[dict]:
    """Les chantiers dont le mandat dit `sert: <projet>` — chacun avec sa fiche, son livrable, ce
    qui le bloque, et combien de ses places sont nommées. Un seul niveau : on ne descend pas dans
    ce qui les sert, eux. Un mandat qui ne se lit pas — quelle qu'en soit la raison — ne dit pas
    qui il sert : il n'est pas rendu, et ne fait jamais tomber la lecture d'un autre. Un chantier
    ne se sert pas lui-même. Une lecture : aucun droit n'en sort."""
    trouves = []
    for nom, fiche, texte in (tous_les_mandats(racine) if mandats is None else mandats):
        if nom == projet:
            continue
        try:
            m = lire_mandat(texte)
        except Exception:                                      # noqa: BLE001 — le mandat d'un voisin, pas le nôtre
            continue
        if m['sert'] == projet:
            trouves.append({'projet': nom, 'fiche': fiche, 'livrable': m['livrable'],
                            'bloque': m['bloque'], 'places': len(m['places']),
                            'places_nommees': sum(1 for p in m['places'] if p['tenue_par'])})
    return sorted(trouves, key=lambda c: c['projet'])


def etat_des_places(mandat: dict, projet: str, ouverts: dict, hors_d_ici=lambda sess: False,
                    reprises: dict | None = None) -> dict:
    """Le mandat, chaque place augmentée de `etat_de_la_place` — CALCULÉ, jamais écrit.

    `ouverts` : `{sess_id: {'projet': …, 'client': …}}` pour les claims ouverts qu'on sait lire — `None`
    quand la lecture des claims a échoué : toute place nommée est alors `inconnue`, jamais `quittee`.
    `hors_d_ici(sess_id)` : ce claim vit-il sur une autre machine, qu'on n'a pas pu consulter ?

        vacante       personne n'est nommé
        tenue         le claim nommé est ouvert, sur ce projet
        a_confirmer   le claim nommé est ouvert, mais sur un autre projet (ou sans projet), ou sous
                      un autre harnais que celui que la place souhaite
        inconnue      on ne sait pas : le claim vit ailleurs et cet ailleurs ne répond pas, ou les
                      claims d'ici ne se lisent pas
        quittee       le claim nommé n'est plus ouvert — la place garde son nom

    `reprises` : `{claim fermé: claim ouvert}` quand la MÊME conversation a rouvert un claim —
    attesté par le moteur, jamais par un nom. La place suit alors sa conversation : son état se
    juge sur le claim ouvert, et `reprise_par` le nomme. Le texte du mandat, lui, ne change pas :
    il nomme toujours le claim qu'on y a écrit.

    Tenue ne veut pas dire disponible, et aucune de ces valeurs ne donne un droit."""
    places = []
    for p in mandat['places']:
        qui = p['tenue_par']
        repris = (reprises or {}).get(qui) if ouverts is not None and qui not in (ouverts or {}) else None
        if repris in (ouverts or {}):
            qui = repris
        else:
            repris = None
        if not qui:
            etat = 'vacante'
        elif ouverts is None:                    # les claims ne se lisent pas : on ne sait pas
            etat = 'inconnue'
        elif qui in ouverts:
            claim = ouverts[qui]
            attendu = claim.get('projet') == projet and (not p.get('harnais') or claim.get('client') == p['harnais'])
            etat = 'tenue' if attendu else 'a_confirmer'
        elif hors_d_ici(qui):
            etat = 'inconnue'
        else:
            etat = 'quittee'
        places.append({**p, 'etat_de_la_place': etat, 'reprise_par': repris})
    return {**mandat, 'places': places}


def depots(racine: Path) -> list[tuple[str, Path]]:
    """Le brain, puis chaque satellite déclaré et posé sur cette machine."""
    trouves = [('brain', racine)]
    liste = racine / 'satellites.yml'
    if liste.is_file():
        import yaml
        declares = (yaml.safe_load(liste.read_text(encoding='utf-8')) or {}).get('satellites') or {}
        for nom, conf in declares.items():
            chemin = Path(str((conf or {}).get('chemin') or racine / nom)).expanduser()
            if (chemin / '.git').exists():
                trouves.append((nom, chemin))
    elif (racine / DEPOT_DES_FICHES / '.git').exists():
        trouves.append((DEPOT_DES_FICHES, racine / DEPOT_DES_FICHES))
    return trouves


def fusions(depot: Path, jours: int = JOURS) -> list[tuple[int, str]]:
    """(horodatage, étiquette) de chaque PR fusionnée dans la fenêtre."""
    # Pas de `--since` : git arrête son parcours au premier commit plus ancien que
    # la date, et une fusion récente rangée derrière une plus ancienne (un rebase,
    # une horloge décalée) disparaissait. Les dates se filtrent ici.
    seuil = time.time() - jours * 86400
    r = subprocess.run(['git', '-C', str(depot), 'log', '--merges', '-n', '2000',
                        '--format=%ct%x09%s'], capture_output=True, text=True, timeout=30)
    vues = []
    for ligne in r.stdout.splitlines() if r.returncode == 0 else []:
        quand, _, sujet = ligne.partition('\t')
        if int(quand) < seuil:
            continue
        branche = FUSION.search(sujet)
        etiquette = ETIQUETTE.search(branche.group(1)) if branche else None
        if etiquette:
            vues.append((int(quand), etiquette.group(1)))
    return vues


def en_cours(racine: Path, jours: int = JOURS, limite: int | None = None) -> list[dict]:
    """Les fiches en cours, la plus récemment touchée d'abord."""
    ouvertes = fiches_ouvertes(racine)
    vu: dict[str, dict] = {}
    for nom, depot in depots(racine):
        for quand, fiche in fusions(depot, jours):
            if fiche not in ouvertes:
                continue
            v = vu.setdefault(fiche, {'prs': 0, 'code': 0, 'derniere': 0, 'depots': set()})
            v['prs'] += 1
            v['code'] += nom != DEPOT_DES_FICHES
            v['derniere'] = max(v['derniere'], quand)
            v['depots'].add(nom)
    retenues = [
        {**ouvertes[f], 'prs': v['prs'], 'depots': sorted(v['depots']),
         'derniere': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(v['derniere']))}
        for f, v in vu.items() if v['code'] >= 1 or v['prs'] >= 2
    ]
    retenues.sort(key=lambda x: x['derniere'], reverse=True)
    return retenues[:limite] if limite else retenues


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from racines import DONNEES
    for f in en_cours(DONNEES):
        print(f"{f['fiche']:9} {f['derniere'][:10]}  {f['prs']:2} PR  {', '.join(f['depots']):30}  {f['titre'][:60]}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
