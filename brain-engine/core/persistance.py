"""Persistance — la première des six capacités du CORE.

Rapatriée de `brain-engine/db.py` le 06/09, **relue et redécidée** plutôt que
copiée. Ce qui est éprouvé est repris tel quel — la traduction SQL portable a
survécu à six mois d'usage et à la bascule SQLite → Dolt. Ce qui tenait à
l'installation est refait.

── Les quatre choses qui changent, et pourquoi ─────────────────────────────

**1. La configuration est reçue, jamais devinée.** L'ancien module faisait
`BRAIN_ROOT = Path(__file__).parent.parent` : il déduisait où vivent les données
de sa propre position sur le disque. Un programme qui fait ça n'est plus un
programme — il devient une partie de l'installation qu'il sert, et il ne peut
pas vivre ailleurs. C'est précisément ce que Myéline sépare.

**2. Rien ne se décide à l'import.** L'ancien lisait `.env.local` et figeait
`BACKEND` au chargement du module. Conséquences : impossible d'ouvrir deux dépôts
dans le même processus, impossible de tester sans toucher la vraie base, et un
`import db` suffisait à écrire dans `os.environ`. Ici, un `Depot` se construit.

**3. `get_raw_connection()` n'est pas rapatrié.** Sa propre docstring disait « À
éliminer progressivement » et il lève déjà en mode Dolt. Un accès brut qui ne
fonctionne que sur un backend n'est pas une capacité du CORE, c'est une dette.

**4. La discipline d'écriture Dolt viendra à part.** `freeze`, `purge`,
`dirty_tables` et le commit confiné par tables sont une capacité distincte —
c'est *l'écriture gouvernée* et les *traces*, deux autres briques de. Les
mêler à la persistance, c'est ce qui rend l'ancien module impossible à tester.

── Ce qui ne change pas ────────────────────────────────────────────────────

Le SQL reste écrit en dialecte portable — `%s`, `NOW()`, `DATE_ADD`,
`TIMESTAMPDIFF` — et c'est le dépôt qui traduit. Six mois de requêtes sont
écrites ainsi, et la traduction est la partie la plus éprouvée de l'ancien
moteur.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

log = logging.getLogger("myeline.persistance")

# Les tables que cette brique possède — aucune.
#
# La persistance est un **pont** : elle porte n'importe quelle requête vers
# n'importe quelle table, et n'en possède aucune. Déclarer un ensemble vide
# n'est pas un oubli, c'est le sens de la brique.
TABLES: frozenset[str] = frozenset()

SQLITE = "sqlite"
DOLT = "dolt"


# ── Traduction du SQL portable ──────────────────────────────────────────────
#
# Reprise telle quelle de `db.py`, à ceci près que le backend est un ARGUMENT
# et non une variable de module. C'est ce qui rend ces fonctions testables sans
# base : ce sont des fonctions pures, de texte vers texte.

def _upsert(sql: str, backend: str) -> str:
    """`ON CONFLICT … DO UPDATE SET` (SQLite) → `ON DUPLICATE KEY UPDATE` (MySQL)."""
    if backend != DOLT:
        return sql
    m = re.search(r"ON\s+CONFLICT\s*\([^)]*\)\s*DO\s+UPDATE\s+SET\s+(.+)",
                  sql, re.IGNORECASE | re.DOTALL)
    if not m:
        return sql
    clause = re.sub(r"excluded\.(`?\w+`?)", r"VALUES(\1)", m.group(1).strip())
    clause = re.sub(r"COALESCE\(VALUES\((`?\w+`?)\),\s*\w+\.(`?\w+`?)\)",
                    r"COALESCE(VALUES(\1), \2)", clause)
    return sql[:m.start()] + "ON DUPLICATE KEY UPDATE " + clause


def _date_add(sql: str, backend: str) -> str:
    """`DATE_ADD(x, INTERVAL n UNIT)` → `datetime(x, '+n unit')` pour SQLite."""
    if backend != SQLITE:
        return sql
    unites = {"HOUR": "hours", "MINUTE": "minutes", "DAY": "days"}

    def remplace(m: re.Match) -> str:
        expr, n, unite = (g.strip() for g in m.groups())
        return f"datetime({expr}, '+' || {n} || ' {unites.get(unite.upper(), 'hours')}')"

    return re.sub(r"DATE_ADD\((.+?),\s*INTERVAL\s+(.+?)\s+(HOUR|MINUTE|DAY)\)",
                  remplace, sql, flags=re.IGNORECASE)


def _decouper_arguments(inner: str) -> list[str]:
    """Découpe sur les virgules de premier niveau — `NOW()` en contient."""
    parts, courant, profondeur = [], "", 0
    for ch in inner:
        if ch == "(":
            profondeur += 1
        elif ch == ")":
            profondeur -= 1
        elif ch == "," and profondeur == 0:
            parts.append(courant.strip())
            courant = ""
            continue
        courant += ch
    parts.append(courant.strip())
    return parts


# Un jour julien vaut 1 ; tout le reste en découle. `DAY` n'a pas de facteur,
# et c'est pour ça qu'il marchait par coïncidence quand les unités inconnues
# tombaient toutes dans ce cas.
_FACTEURS_JULIANDAY = {
    "SECOND": " * 86400",
    "MINUTE": " * 1440",
    "HOUR": " * 24",
    "DAY": "",
    "WEEK": " / 7",
}


def _timestampdiff(sql: str, backend: str) -> str:
    """`TIMESTAMPDIFF(unit, a, b)` → arithmétique `julianday` pour SQLite.

    Le découpage est manuel parce qu'une expression régulière ne compte pas les
    parenthèses : `TIMESTAMPDIFF(HOUR, NOW(), x)` la ferait s'arrêter au
    premier `)`. Défaut connu et corrigé dans l'ancien moteur — on le reprend.

    ⚠️ La conversion rend un FLOTTANT là où MySQL rend un entier tronqué.
    C'est le comportement de l'ancien moteur, six mois de requêtes sont écrites
    dessus, et le changer ici serait changer des résultats sans qu'on l'ait
    demandé. Noté, pas corrigé.
    """
    if backend != SQLITE:
        return sql

    def une_fois(s: str) -> str:
        m = re.search(r"TIMESTAMPDIFF\s*\(", s, re.IGNORECASE)
        if not m:
            return s
        ouvrante = m.end() - 1
        profondeur, pos = 1, ouvrante + 1
        while pos < len(s) and profondeur:
            profondeur += (s[pos] == "(") - (s[pos] == ")")
            pos += 1
        if profondeur:
            return s
        args = _decouper_arguments(s[ouvrante + 1:pos - 1])
        if len(args) != 3:
            return s
        unite, a, b = args
        facteur = _FACTEURS_JULIANDAY.get(unite.upper())
        if facteur is None:
            # 🔴 Ne PAS traduire une unité qu'on ne sait pas convertir.
            #
            # L'ancien moteur — et cette fonction avant le 11/09 — se rabattait
            # silencieusement sur un différentiel en JOURS pour toute unité
            # inconnue : `TIMESTAMPDIFF(SECOND, a, b)` rendait des jours. Pas
            # d'erreur, pas de log, un nombre plausible et faux de 86 400 fois.
            #
            # Laisser le SQL intact fait échouer SQLite franchement — « no such
            # function: TIMESTAMPDIFF » — et cet échec EST l'information
            # cherchée. Mesuré : le brain n'emploie que MINUTE et HOUR, donc
            # rien de vivant ne change ; mais le CORE sert d'autres instances.
            log.warning("TIMESTAMPDIFF(%s, …) : unité non convertible en SQLite, "
                        "laissée telle quelle plutôt que rendue en jours", unite)
            return s
        jours = f"(julianday({b}) - julianday({a}))"
        # Les parenthèses externes n'ont de sens qu'autour d'un produit : sans
        # facteur, `jours` est déjà parenthésé et en ajouter creerait un ecart
        # de texte avec le moteur en place, sans rien apporter.
        expr = f"({jours}{facteur})" if facteur else jours
        return s[:m.start()] + expr + s[pos:]

    precedent = None
    while precedent != sql:
        precedent, sql = sql, une_fois(sql)
    return sql


def _dialecte(sql: str, backend: str) -> str:
    """Les derniers écarts : placeholders, `NOW()`, `REPLACE INTO`."""
    if backend != SQLITE:
        return sql                      # Dolt parle MySQL, tout passe
    # ⚠️ `UTC_TIMESTAMP()` n'existe pas en SQLite, et l'ancien `db.py` ne le
    # traduisait PAS — trouvé le 06/09 en écrivant les verrous. Treize usages
    # dans `bsi-claim.sh` et `file-lock.sh` : sur un backend SQLite, fermer un
    # claim périmé ou poser un verrou levait « no such function ». Personne ne
    # l'avait vu parce que cette instance tourne sur Dolt — mais un fork en
    # SQLite, lui, tombait dessus.
    #
    # `datetime('now')` de SQLite rend déjà de l'UTC : la traduction est directe,
    # et c'est ce qui la rend sûre.
    sql = sql.replace("%s", "?")
    for horloge in ("UTC_TIMESTAMP()", "NOW()"):
        sql = sql.replace(horloge, "datetime('now')")
    if sql.strip().upper().startswith("REPLACE INTO"):
        sql = "INSERT OR " + sql.strip()
    return sql


def traduire(sql: str, backend: str) -> str:
    """Le SQL portable vers le dialecte du backend. Fonction pure."""
    for etape in (_upsert, _date_add, _timestampdiff, _dialecte):
        sql = etape(sql, backend)
    return sql


# ── La configuration, explicite ─────────────────────────────────────────────

@dataclass(frozen=True)
class Config:
    """Où vivent les données, et comment on les atteint.

    Immuable et sans valeur devinée. `chemin` n'a de sens que pour SQLite ;
    l'hôte et le port n'en ont que pour Dolt. Ce n'est pas élégant, mais c'est
    honnête : les deux backends ne se joignent pas de la même façon, et le
    prétendre produirait une abstraction qui ment.
    """
    backend: str = SQLITE
    chemin: Path | None = None                 # SQLite
    hote: str = "127.0.0.1"                    # Dolt
    port: int = 3307
    utilisateur: str = "root"
    base: str = "brain-dolt"

    # Dolt — chaque statement est-il commité de lui-même ?
    #
    # `True` par défaut, et ce n'est pas une commodité : la connexion Dolt est
    # **persistante et partagée**, et une connexion transactionnelle qui ne
    # commit jamais après une lecture fige son instantané.
    #
    # ⚠️ `autocommit=False` ici n'est PAS une transaction : `execute` y valide
    # après chaque instruction, et une connexion perdue se rouvre en silence.
    # Pour des écritures validées ensemble : `Depot.session_dediee()`.
    autocommit: bool = True

    def __post_init__(self) -> None:
        if self.backend not in (SQLITE, DOLT):
            raise ValueError(
                f"backend inconnu : {self.backend!r} — attendu {SQLITE} ou {DOLT}")
        if self.backend == SQLITE and self.chemin is None:
            raise ValueError("backend sqlite : `chemin` est obligatoire. "
                             "Le CORE ne devine pas où vivent les données.")


# ── Le dépôt ────────────────────────────────────────────────────────────────

class Depot:
    """Le point d'entrée unique vers les données.

    Un dépôt par base. Deux dépôts peuvent coexister dans le même processus —
    ce que l'ancien module interdisait, son backend étant figé à l'import.
    """

    def __init__(self, config: Config) -> None:
        self.config = config
        self._conn = None
        # pymysql n'est pas conçu pour l'accès concurrent sur une connexion
        # partagée, et les routes du serveur tournent dans un threadpool. Le
        # verrou est repris de l'ancien moteur, où il répare un défaut réel.
        self._verrou = threading.Lock()

    # ── lecture ─────────────────────────────────────────────────────────────

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        """SELECT → une liste de dictionnaires."""
        sql = traduire(sql, self.config.backend)
        if self.config.backend == DOLT:
            with self._verrou:
                curseur = self._connexion_dolt().cursor()
                curseur.execute(sql, params)
                return list(curseur.fetchall())
        conn = self._connexion_sqlite()
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def query_one(self, sql: str, params: tuple = ()) -> dict | None:
        """SELECT → la première ligne, ou `None`.

        Elle ne passe pas par `query()` : celui-ci rapatrie TOUT le résultat
        avant d'en jeter la fin. Sur un `SELECT` sans `LIMIT` — et le brain en
        écrit — c'est la table entière en mémoire pour une ligne. L'ancien
        moteur faisait un `fetchone`, et il avait raison.
        """
        sql = traduire(sql, self.config.backend)
        if self.config.backend == DOLT:
            with self._verrou:
                curseur = self._connexion_dolt().cursor()
                curseur.execute(sql, params)
                return curseur.fetchone()
        conn = self._connexion_sqlite()
        try:
            ligne = conn.execute(sql, params).fetchone()
            return dict(ligne) if ligne else None
        finally:
            conn.close()

    def count(self, table: str, where: str = "1=1") -> int:
        ligne = self.query_one(f"SELECT COUNT(*) AS n FROM {table} WHERE {where}")
        return int(ligne["n"]) if ligne else 0

    def table_existe(self, table: str) -> bool:
        if self.config.backend == DOLT:
            ligne = self.query_one(
                "SELECT COUNT(*) AS n FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_name = %s", (table,))
        else:
            ligne = self.query_one(
                "SELECT COUNT(*) AS n FROM sqlite_master "
                "WHERE type='table' AND name = %s", (table,))
        return bool(ligne and int(ligne["n"]) > 0)

    def colonne_existe(self, table: str, colonne: str) -> bool:
        """La colonne est-elle dans la table ? —

        Une colonne s'ajoute à la base d'une instance APRÈS que le CORE sait
        s'en servir : le laptop en repli SQLite, un fork, la prod avant son
        `ALTER`. Le CORE demande plutôt que de supposer — une requête qui nomme
        une colonne absente casse tout le module, pas seulement la nouveauté.

        Côté Dolt, `table_schema = DATABASE()` : le serveur peut porter
        plusieurs bases, et une table homonyme ailleurs répondrait à tort.
        """
        if self.config.backend == DOLT:
            ligne = self.query_one(
                "SELECT COUNT(*) AS n FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = %s "
                "AND column_name = %s", (table, colonne))
        else:
            ligne = self.query_one(
                "SELECT COUNT(*) AS n FROM pragma_table_info(%s) WHERE name = %s",
                (table, colonne))
        return bool(ligne and int(ligne["n"]) > 0)

    # ── écriture ────────────────────────────────────────────────────────────

    def execute(self, sql: str, params: tuple = ()) -> int:
        """INSERT/UPDATE/DELETE → nombre de lignes touchées.

        ⚠️ **Sans commit Dolt.** L'écriture reste dans le working set. Le commit
        confiné par tables, le gel avant suppression et la purge encadrée sont
        *l'écriture gouvernée* et les *traces* — deux autres briques de,
        qui viendront dans leur propre module. Les mêler ici est ce qui rend
        l'ancien `db.py` impossible à tester.
        """
        sql = traduire(sql, self.config.backend)
        if self.config.backend == DOLT:
            with self._verrou:
                conn = self._connexion_dolt()
                curseur = conn.cursor()
                n = curseur.execute(sql, params)
                # Pas de `commit()` quand le serveur est en autocommit : chaque
                # statement l'est deja, et l'appel ne serait qu'un aller-retour
                # de plus par ecriture. En mode transactionnel il est requis.
                if not self.config.autocommit:
                    conn.commit()
                return n
        conn = self._connexion_sqlite()
        try:
            curseur = conn.execute(sql, params)
            conn.commit()
            return curseur.rowcount
        finally:
            conn.close()

    def insere(self, sql: str, params: tuple = ()) -> int:
        """Un INSERT → l'identifiant de LA ligne qu'il vient d'écrire.

        Lu sur le curseur de l'instruction, sous le même verrou : jamais par une seconde
        requête (`SELECT MAX(id) WHERE auteur…`), qui rend l'identifiant d'un AUTRE dépôt
        dès que deux écritures de même auteur et de même texte se croisent."""
        sql = traduire(sql, self.config.backend)
        if self.config.backend == DOLT:
            with self._verrou:
                conn = self._connexion_dolt()
                curseur = conn.cursor()
                curseur.execute(sql, params)
                dernier = curseur.lastrowid
                if not self.config.autocommit:
                    conn.commit()
                return int(dernier)
        conn = self._connexion_sqlite()
        try:
            curseur = conn.execute(sql, params)
            conn.commit()
            return int(curseur.lastrowid)
        finally:
            conn.close()

    # ── connexions ──────────────────────────────────────────────────────────

    def _connexion_sqlite(self) -> sqlite3.Connection:
        """Une connexion SQLite — et les deux pragmas que l'ancien moteur posait.

        🔴 `foreign_keys` est **OFF par défaut dans SQLite**, et ce réglage est
        par CONNEXION : une base dont le schéma déclare des clés étrangères ne
        les fait respecter que si chaque connexion le demande. Ne pas le poser
        ne casse rien visiblement — ça laisse simplement entrer des lignes
        orphelines, silencieusement. C'est une garantie d'intégrité, pas une
        préférence d'installation : elle appartient au CORE.

        `journal_mode=WAL` est repris du moteur en place, où il permet à un
        lecteur et un écrivain de cohabiter. Contrairement au précédent, il
        s'inscrit dans le fichier et vaut pour toutes les connexions suivantes.
        """
        conn = sqlite3.connect(str(self.config.chemin))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _connexion_dolt(self):
        """La connexion Dolt, persistante — et son mode d'écriture VÉRIFIÉ.

        🔴 **Le paramètre `autocommit` de pymysql ne suffit pas contre Dolt.**
        Mesuré le 11/09 sur un serveur jetable (Dolt 1.84.0) : le paquet
        d'authentification de Dolt **ne pose pas** le drapeau
        `SERVER_STATUS_AUTOCOMMIT`. pymysql en conclut que la connexion est déjà
        en autocommit *off*, compare `False != False`, et **n'envoie donc
        rien**. Le serveur reste à `@@autocommit = 1`.

            handshake seul : flag = False   mais @@autocommit = 1

        Ce qui rendait l'ancien `autocommit=False` inopérant — et le dépôt se
        croyait transactionnel, `commit()` à l'appui, pendant que le serveur
        commitait tout seul. Deux erreurs qui se compensent. Le jour où Dolt
        corrige son drapeau, les lectures d'une connexion partagée se figent sur
        un instantané : `SET AUTOCOMMIT = 0` envoyé à la main sur ce même serveur
        fige aussitôt les lectures répétées. Rien ne lève, tout répond, et les
        réponses datent.

        On ne fait donc pas confiance au paramètre : on **pose** le mode par un
        statement, puis on **relit** `@@autocommit` pour vérifier qu'il a pris.
        Un dépôt qui ne sait pas dans quel mode il écrit ne doit pas écrire.
        """
        if self._conn is not None:
            try:
                self._conn.ping(reconnect=True)
                return self._conn
            except Exception:                              # noqa: BLE001
                self._conn = None
        import pymysql                                     # tardif : optionnel
        conn = pymysql.connect(
            host=self.config.hote, port=self.config.port,
            user=self.config.utilisateur, database=self.config.base,
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=self.config.autocommit)
        vise = 1 if self.config.autocommit else 0
        curseur = conn.cursor()
        curseur.execute(f"SET AUTOCOMMIT = {vise}")
        curseur.execute("SELECT @@autocommit AS ac")
        obtenu = int(curseur.fetchone()["ac"])
        if obtenu != vise:
            conn.close()
            raise RuntimeError(
                f"le serveur refuse le mode d'écriture demandé : "
                f"@@autocommit = {obtenu}, attendu {vise}. Écrire sans savoir "
                f"si les statements sont commités n'est pas une option.")
        self._conn = conn
        return self._conn

    # ── la transaction dédiée ───────────────────────────────────────────────

    #: Ce dépôt est-il au milieu d'une transaction que l'appelant validera ? Jamais pour le
    #: dépôt partagé (il valide chaque écriture) ; une `SessionDediee` répond pour son bloc.
    en_transaction = False

    @contextmanager
    def session_dediee(self):
        """Une connexion À PART, pour des écritures validées ensemble —.

            with depot.session_dediee() as session:
                session.query(...)              # avant l'instantané
                with session.transaction():
                    session.execute(...)        # tout, ou rien
                session.nettoie(...)            # après, même connexion

        Deux niveaux, parce que ce qui encadre une validation (un verrou de
        session, par exemple) doit vivre plus longtemps qu'elle. La connexion
        est fermée en sortie, succès ou échec ; le dépôt partagé n'est pas touché.
        """
        session = SessionDediee(self.config)
        try:
            yield session
        finally:
            session.ferme()

    def ferme(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def etat(self) -> dict:
        cible = (str(self.config.chemin) if self.config.backend == SQLITE
                 else f"{self.config.hote}:{self.config.port}/{self.config.base}")
        return {"backend": self.config.backend, "cible": cible}


# ── La session dédiée ───────────────────────────────────────────────────────
#
# Une classe qui EST un `Depot` : une brique qui en reçoit un à sa construction
# (`BSI(session)`) écrit dans la transaction sans changer d'une ligne.

class ValidationRefusee(RuntimeError):
    """La transaction n'est PAS validée, c'est certain : rien n'est écrit."""


class IssueInconnue(RuntimeError):
    """La validation est partie et aucune réponse lisible n'est revenue.

    Écrite ou non, le client ne peut pas le savoir : relire avant tout rejeu.
    """


class BlocCondamne(RuntimeError):
    """Une instruction du bloc a échoué : plus rien ne s'y joue, rien ne sera validé."""


class InstructionInterdite(RuntimeError):
    """Une commande qui ouvre, valide ou annule une transaction : la session
    dédiée seule les pilote. Refusée AVANT d'atteindre la base."""


# Ce qui change l'état d'une transaction sans passer par le gestionnaire : les
# commandes explicites, et sur Dolt les ordres de schéma, qui valident d'eux-mêmes.
# Contre-essai de Codex (22/12) : un `COMMIT` glissé dans un bloc laissait une
# ligne écrite avec `validee = False`.
#
# ⚠️ Une PRÉCONDITION, pas une preuve : ce filtre lit le premier mot. Il ne voit
# ni une procédure qui valide, ni plusieurs instructions en une chaîne. Le SQL
# donné à une session dédiée ne pilote jamais la transaction ; et `validee =
# False` seul ne prouve pas qu'aucune écriture n'a eu lieu.
#
# `core/traces.py` envoie `CALL DOLT_ADD` et `CALL DOLT_COMMIT` par
# `depot.execute` : sur le dépôt partagé, pas sur une session dédiée — une trace
# ne se commite donc pas depuis un bloc.
# Les commentaires de tête (`/* */`, `-- `, `#`) sont passés avant de lire le mot.
#
# ⚠️ Chaque branche commence par un caractère différent et ne se répète pas
# elle-même : UN blanc, pas « un ou plusieurs » ; un commentaire qui s'arrête à
# son premier `*/`. Verdict du juge (22/12) : avec `\s+` répété, le temps du
# filtre doublait à chaque espace en tête d'une instruction ORDINAIRE — 24
# espaces, 4,8 s, verrou tenu. Un essai borné en temps le garde.
_TETE = r"^(?:\s|/\*(?:[^*]|\*(?!/))*\*/|--[^\n]*(?:\n|$)|#[^\n]*(?:\n|$))*"
_PILOTE_LA_TRANSACTION = re.compile(
    _TETE +
    r"(COMMIT|ROLLBACK|BEGIN|END|START\s+TRANSACTION|SAVEPOINT|RELEASE\s+SAVEPOINT|"
    r"SET\s+(?:@@)?(?:(?:SESSION|GLOBAL|LOCAL)\s*\.?\s*)?AUTOCOMMIT|"
    r"CREATE|ALTER|DROP|TRUNCATE|RENAME|LOCK\s+TABLES|UNLOCK\s+TABLES|"
    r"CALL\s+DOLT_\w*)(?!\w)",
    re.IGNORECASE | re.DOTALL)
# Les procédures de Dolt qui valident (`DOLT_COMMIT`, `DOLT_ADD`…), appelées
# comme fonctions n'importe où dans l'instruction. **Il refuse plus qu'il ne
# faut**, exprès : toute fonction `DOLT_…(`, une lecture comprise
# (`SELECT * FROM DOLT_DIFF(…)`), et même écrite dans une chaîne en dur. Les
# valeurs passées en paramètres ne sont pas lues. Qui s'y heurte lit par le
# dépôt partagé. À l'inverse il laisse passer `SET x = 1, autocommit = 1` et
# `XA COMMIT` : un filtre, pas une preuve. Verdict du juge (22/12) : le
# premier filtre finissait par `DOLT_\b` — or `_` puis une lettre ne font pas
# une limite de mot, et `CALL DOLT_COMMIT` passait.
_APPELLE_DOLT = re.compile(r"(?<!\w)(DOLT_\w+)\s*\(", re.IGNORECASE)


def _pilote(sql: str) -> str | None:
    """Ce par quoi l'instruction piloterait la transaction, ou `None`. Pur."""
    trouve = _PILOTE_LA_TRANSACTION.match(sql) or _APPELLE_DOLT.search(sql)
    return " ".join(trouve.group(1).upper().split()) if trouve else None


# Les refus de valider PROUVÉS contre un vrai serveur Dolt : une liste positive.
# 1213 — conflit de sérialisation, joué en essai. Tout autre code, le 1105
# fourre-tout compris, est une issue inconnue : on relit avant de rejouer.
_REFUS_PROUVES = frozenset({1213})


def _refus_explicite(exc: BaseException) -> bool:
    """Le serveur a-t-il RÉPONDU, de façon prouvée, qu'il ne validait pas ? Pur.

    Dans le doute, non : annoncer un échec pour une écriture passée la ferait
    rejouer, annoncer « inconnue » ne coûte qu'une relecture.
    """
    code = exc.args[0] if exc.args else None
    return code in _REFUS_PROUVES and "context canceled" not in str(exc)


class SessionDediee(Depot):
    """Une connexion à soi, qui ne valide qu'en fin de bloc et ne se rouvre jamais.

    S'obtient par `Depot.session_dediee()`. Hors d'un bloc `transaction()`, on
    ne fait que LIRE (verrou de session compris) : `execute` refuse, et une
    écriture glissée dans `query` ne reste pas — SQLite la refuse
    (`PRAGMA query_only`), Dolt l'annule. Une instruction qui échoue dans un
    bloc le condamne, même si l'appelant avale l'erreur : plus AUCUNE
    instruction n'y passe (`BlocCondamne`) — tout, ou rien.

    Les commandes qui pilotent une transaction (`COMMIT`, `ROLLBACK`, `BEGIN`…)
    et les ordres de schéma, qui valident d'eux-mêmes sur Dolt, sont refusés
    avant d'atteindre la base (`InstructionInterdite`). C'est un filtre sur le
    premier mot, pas une preuve : voir `_PILOTE_LA_TRANSACTION`.
    """

    def __init__(self, config: Config) -> None:
        if config.backend == DOLT:
            config = replace(config, autocommit=False)
        super().__init__(config)
        self.validee = False               # la dernière transaction l'est-elle ?
        self._en_bloc = False
        self._echec: BaseException | None = None
        self._conn = self._ouvre()

    # ── la connexion ────────────────────────────────────────────────────────

    def _ouvre(self):
        if self.config.backend == SQLITE:
            # `isolation_level=None` : le module n'ouvre aucune transaction de
            # lui-même, `BEGIN IMMEDIATE` est posé ici et nulle part ailleurs.
            conn = sqlite3.connect(str(self.config.chemin), isolation_level=None)
            try:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA foreign_keys=ON")
                # Hors bloc, rien ne s'écrit : sans transaction ouverte, SQLite
                # validerait seul la moindre écriture glissée dans `query`.
                conn.execute("PRAGMA query_only=ON")
            except BaseException:
                conn.close()
                raise
            return conn
        import pymysql                                     # tardif : optionnel
        conn = pymysql.connect(
            host=self.config.hote, port=self.config.port,
            user=self.config.utilisateur, database=self.config.base,
            cursorclass=pymysql.cursors.DictCursor, autocommit=False)
        try:
            # Posé PUIS relu : le pourquoi est dans `Depot._connexion_dolt`.
            curseur = conn.cursor()
            curseur.execute("SET AUTOCOMMIT = 0")
            curseur.execute("SELECT @@autocommit AS ac")
            obtenu = int(curseur.fetchone()["ac"])
            if obtenu != 0:
                raise RuntimeError(
                    f"le serveur refuse le mode transactionnel : "
                    f"@@autocommit = {obtenu}, attendu 0.")
        except BaseException:
            conn.close()
            raise
        return conn

    @property
    def en_transaction(self) -> bool:
        """Un bloc `transaction()` est-il ouvert ? Qui écrit ici n'en ouvre pas un second."""
        return self._en_bloc

    def condamne(self, raison: BaseException) -> None:
        """Condamne le bloc ouvert pour une raison que la base n'a pas levée (une écriture
        qui n'a touché aucune ligne, par exemple) : il ne sera pas validé, même si l'appelant
        avale l'erreur. Sans bloc ouvert, ne fait rien."""
        if self._en_bloc and self._echec is None:
            self._echec = raison

    def _vive(self):
        """La connexion telle qu'elle est : ni `ping`, ni reconnexion."""
        if self._conn is None:
            raise RuntimeError("session dédiée fermée : elle ne se rouvre pas")
        return self._conn

    def _connexion_dolt(self):
        """Remplace celle du `Depot`, qui rouvre en silence une connexion perdue."""
        return self._vive()

    def ferme(self) -> None:
        """Ferme physiquement. Ne lève jamais : une validation déjà confirmée ne
        devient pas un échec parce que le ménage en est un."""
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            conn.close()
        except Exception as exc:                           # noqa: BLE001
            log.warning("fermeture d'une session dédiée : %s", exc)

    # ── lire et écrire ──────────────────────────────────────────────────────

    def _lance(self, sql: str, params: tuple, rend):
        sql = traduire(sql, self.config.backend)
        with self._verrou:
            if self._en_bloc and self._echec is not None:
                # AVANT tout SQL : sur SQLite, une instruction qui a annulé le
                # bloc (`INSERT OR ROLLBACK`) laisse la connexion en validation
                # automatique — la suivante serait écrite pour de bon.
                raise BlocCondamne(
                    f"une instruction du bloc a échoué, plus rien ne s'y joue : "
                    f"{self._echec}")
            try:
                interdite = _pilote(sql)
                if interdite:
                    raise InstructionInterdite(
                        f"« {interdite} » : la session dédiée seule ouvre, valide "
                        f"et annule — rien n'est envoyé")
                conn = self._connexion_dolt() if self.config.backend == DOLT else self._vive()
                if self.config.backend == DOLT:
                    if not self._en_bloc:
                        conn.rollback()             # hors bloc : jamais un vieil instantané
                    curseur = conn.cursor()
                    curseur.execute(sql, params)
                else:
                    self._exige_ouverte(conn)
                    curseur = conn.execute(sql, params)
                try:
                    rendu = rend(curseur)
                finally:
                    curseur.close()
                if self.config.backend == SQLITE:
                    self._exige_ouverte(conn)       # un `COMMIT` glissé dans le bloc
                return rendu
            except BaseException as exc:
                if self._en_bloc and self._echec is None:
                    self._echec = exc
                raise

    def _exige_ouverte(self, conn) -> None:
        """SQLite, dans un bloc : la transaction est-elle encore ouverte ?"""
        if self._en_bloc and not conn.in_transaction:
            raise BlocCondamne("la transaction du bloc n'est plus ouverte : "
                               "une instruction l'a close")

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        return self._lance(sql, params, lambda c: [dict(r) for r in c.fetchall()])

    def query_one(self, sql: str, params: tuple = ()) -> dict | None:
        def une(curseur):
            ligne = curseur.fetchone()
            return dict(ligne) if ligne else None
        return self._lance(sql, params, une)

    def execute(self, sql: str, params: tuple = ()) -> int:
        """INSERT/UPDATE/DELETE, **sans validation** : c'est le bloc qui valide."""
        if not self._en_bloc:
            raise RuntimeError("session dédiée : on n'écrit que dans un bloc "
                               "`transaction()`")
        return self._lance(sql, params, lambda c: c.rowcount)

    def insere(self, sql: str, params: tuple = ()) -> int:
        """Un INSERT dans le bloc → l'identifiant de sa ligne, **sans validation**."""
        if not self._en_bloc:
            raise RuntimeError("session dédiée : on n'écrit que dans un bloc "
                               "`transaction()`")
        return self._lance(sql, params, lambda c: int(c.lastrowid))

    def nettoie(self, sql: str, params: tuple = ()) -> dict | None:
        """Un geste de ménage après la transaction (rendre un verrou), qui ne
        lève pas. Rend la LIGNE obtenue, `None` s'il n'a pas pu se faire : à
        l'appelant de lire la valeur — `RELEASE_LOCK` d'un verrou qu'on ne
        tient pas répond sans erreur, par `NULL`. La fermeture de la connexion
        rend de toute façon ce qu'elle tenait."""
        if self._en_bloc:
            raise RuntimeError("`nettoie` se joue après la transaction, pas dedans")
        try:
            return self.query_one(sql, params)
        except Exception as exc:                           # noqa: BLE001
            log.warning("ménage d'une session dédiée : %s", exc)
            return None

    # ── la transaction ──────────────────────────────────────────────────────

    @contextmanager
    def transaction(self):
        """Tout est validé à la sortie du bloc, ou rien.

        Une exception dans le bloc annule et remonte telle quelle. À la
        validation : `ValidationRefusee` (rien n'est écrit) ou `IssueInconnue`.
        SQLite prend le verrou d'écriture dès l'entrée (`BEGIN IMMEDIATE`) :
        un second bloc ouvert pendant le premier attend (5 s par défaut), puis
        lève « database is locked ». Dolt prend son instantané à la première
        instruction du bloc. Une session sert UN fil d'exécution.
        """
        if self._en_bloc:
            raise RuntimeError("une transaction est déjà ouverte sur cette session")
        conn = self._vive()
        self.validee, self._echec = False, None
        if self.config.backend == DOLT:
            conn.rollback()                  # un instantané neuf, les verrous restent
        else:
            conn.execute("PRAGMA query_only=OFF")
            try:
                conn.execute("BEGIN IMMEDIATE")
            except BaseException:
                conn.execute("PRAGMA query_only=ON")
                raise
        self._en_bloc = True
        try:
            try:
                yield self
            except BaseException:
                self._annule()
                raise
            self._valide()
        finally:
            self._en_bloc = False
            if self.config.backend == SQLITE and self._conn is not None:
                try:
                    self._conn.execute("PRAGMA query_only=ON")
                except Exception as exc:                   # noqa: BLE001
                    log.warning("session dédiée : lecture seule non reposée, fermée : %s", exc)
                    self.ferme()

    def _annule(self) -> None:
        if self._conn is None:
            return
        try:
            self._conn.rollback()
        except Exception as exc:                           # noqa: BLE001
            # L'erreur d'origine reste celle qui remonte. Une connexion dont
            # on n'a pas pu annuler ne ressert pas.
            log.warning("annulation impossible, session fermée : %s", exc)
            self.ferme()

    def _valide(self) -> None:
        if self._echec is not None:
            self._annule()
            raise ValidationRefusee(
                f"une instruction du bloc a échoué, rien n'est validé : "
                f"{self._echec}") from self._echec
        conn = self._vive()
        ouverte = conn.open if self.config.backend == DOLT else conn.in_transaction
        if not ouverte:
            self.ferme()
            raise ValidationRefusee("la transaction n'est plus ouverte : "
                                    "la validation n'a pas été envoyée")
        try:
            conn.commit()
        except Exception as exc:
            refus = (_refus_explicite(exc) and conn.open
                     if self.config.backend == DOLT else conn.in_transaction)
            if refus:
                self._annule()
                raise ValidationRefusee(f"validation refusée : {exc}") from exc
            self.ferme()
            raise IssueInconnue(
                f"validation sans réponse, écrite ou non : {exc}") from exc
        except BaseException:
            self.ferme()
            raise
        self.validee = True
