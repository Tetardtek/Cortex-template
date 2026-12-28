#!/usr/bin/env python3
"""Ce que la persistance du CORE garantit.

    python3 core/test_persistance.py                      # tout sauf Dolt
    python3 core/test_persistance.py --dolt ~/Dev/Brain   # + lecture réelle

La transaction dédiée s'éprouve sur une base SQLite jetable et contre
un serveur Dolt jetable que l'essai lance sur un port libre et arrête lui-même ;
sans `dolt` sur la machine, il se dit SAUTÉ (sortie 3).

**La traduction SQL se teste sans base.** C'est le point de la refonte : ce sont
des fonctions pures, de texte vers texte, là où l'ancien module lisait un
`BACKEND` global figé à l'import. Onze garanties ci-dessous ne touchent aucun
disque.

⚠️ **Le test Dolt est en LECTURE SEULE et le reste.** Il interroge la base
vivante du brain pour prouver que ce CORE la lit — c'est la seule preuve qui
vaille — mais il n'écrit rien, ne commite rien, et ne crée aucune table. Le
brain est de la data : le programme qu'on construit n'a pas à la modifier pour
démontrer qu'il fonctionne.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.tests import pourquoi_abstenue                    # noqa: E402
from core.persistance import (                             # noqa: E402
    DOLT, SQLITE, Config, Depot, IssueInconnue, ValidationRefusee,
    _pilote, _refus_explicite, traduire,
)
from core.bsi import BSI                                   # noqa: E402

_ok = _ko = 0

# Levé quand un service DEMANDÉ (`--dolt`, `--brain`) n'a pas répondu : la
# suite sort alors en 3 — « rien mesuré », distinct de 0 et de 1. Le lanceur
# (`core/tests.py`) la compte à part au lieu de l'additionner en silence.
_abstenu = False


def verifie(nom: str, obtenu, attendu) -> None:
    global _ok, _ko
    if obtenu == attendu:
        _ok += 1
        print(f"  ✅ {nom}")
    else:
        _ko += 1
        print(f"  ❌ {nom}\n       obtenu  : {obtenu!r}\n       attendu : {attendu!r}")


def refuse(nom: str, fn, exception=ValueError) -> None:
    global _ok, _ko
    try:
        fn()
    except exception:
        _ok += 1
        print(f"  ✅ {nom}")
    else:
        _ko += 1
        print(f"  ❌ {nom} — rien n'a été refusé")


# ── La traduction, sans toucher un disque ───────────────────────────────────

def traduction() -> None:
    print("\nTRADUCTION DU SQL PORTABLE — fonctions pures\n")

    verifie("sqlite : les placeholders deviennent ?",
            traduire("SELECT * FROM t WHERE a = %s", SQLITE),
            "SELECT * FROM t WHERE a = ?")
    verifie("dolt : les placeholders passent tels quels",
            traduire("SELECT * FROM t WHERE a = %s", DOLT),
            "SELECT * FROM t WHERE a = %s")
    verifie("sqlite : NOW() devient datetime('now')",
            traduire("SELECT NOW()", SQLITE), "SELECT datetime('now')")
    verifie("sqlite : REPLACE INTO devient INSERT OR REPLACE",
            traduire("REPLACE INTO t (a) VALUES (%s)", SQLITE),
            "INSERT OR REPLACE INTO t (a) VALUES (?)")
    verifie("sqlite : DATE_ADD devient datetime(+n)",
            traduire("SELECT DATE_ADD(x, INTERVAL 4 HOUR)", SQLITE),
            "SELECT datetime(x, '+' || 4 || ' hours')")
    verifie("dolt : DATE_ADD reste intact",
            traduire("SELECT DATE_ADD(x, INTERVAL 4 HOUR)", DOLT),
            "SELECT DATE_ADD(x, INTERVAL 4 HOUR)")

    # Le cas qui a demandé un découpage manuel : une parenthèse dans un argument.
    verifie("sqlite : TIMESTAMPDIFF avec NOW() en argument",
            traduire("SELECT TIMESTAMPDIFF(HOUR, a, NOW()) FROM t", SQLITE),
            "SELECT ((julianday(datetime('now')) - julianday(a)) * 24) FROM t")
    verifie("sqlite : deux TIMESTAMPDIFF dans la même requête",
            traduire("SELECT TIMESTAMPDIFF(DAY,a,b), TIMESTAMPDIFF(DAY,c,d)", SQLITE),
            "SELECT (julianday(b) - julianday(a)), (julianday(d) - julianday(c))")

    # 🔴 Les unités que personne n'avait converties.
    #
    # Jusqu'au 11/09, HOUR et MINUTE avaient un facteur et TOUT le reste
    # tombait dans un `else` qui rendait des JOURS. `TIMESTAMPDIFF(SECOND, …)`
    # rendait donc un nombre 86 400 fois trop petit — sans erreur ni log.
    # Mesuré : le brain n'emploie que MINUTE et HOUR, rien de vivant ne
    # changeait ; mais le CORE sert d'autres instances que celle-ci.
    verifie("sqlite : SECOND est converti, pas rendu en jours",
            traduire("SELECT TIMESTAMPDIFF(SECOND, a, b)", SQLITE),
            "SELECT ((julianday(b) - julianday(a)) * 86400)")
    verifie("sqlite : WEEK est converti",
            traduire("SELECT TIMESTAMPDIFF(WEEK, a, b)", SQLITE),
            "SELECT ((julianday(b) - julianday(a)) / 7)")
    verifie("sqlite : une unité inconnue n'est PAS traduite en silence",
            traduire("SELECT TIMESTAMPDIFF(QUARTER, a, b)", SQLITE),
            "SELECT TIMESTAMPDIFF(QUARTER, a, b)")
    verifie("dolt : ON CONFLICT devient ON DUPLICATE KEY",
            traduire("INSERT INTO t (a) VALUES (1) ON CONFLICT(a) DO UPDATE SET a = excluded.a",
                     DOLT),
            "INSERT INTO t (a) VALUES (1) ON DUPLICATE KEY UPDATE a = VALUES(a)")
    verifie("sqlite : ON CONFLICT reste, c'est sa syntaxe",
            "ON CONFLICT" in traduire(
                "INSERT INTO t (a) VALUES (1) ON CONFLICT(a) DO UPDATE SET a = excluded.a",
                SQLITE), True)


# ── La configuration refuse de deviner ──────────────────────────────────────

def configuration() -> None:
    print("\nLA CONFIGURATION EST REÇUE, JAMAIS DEVINÉE\n")

    refuse("sqlite sans chemin est refusé, pas complété en douce",
           lambda: Config(backend=SQLITE))
    refuse("un backend inconnu est refusé",
           lambda: Config(backend="postgres", chemin=Path("/tmp/x")))
    verifie("dolt n'a pas besoin de chemin",
            Config(backend=DOLT).backend, DOLT)

    # Deux dépôts dans le même processus — impossible avec l'ancien module,
    # dont le backend était figé à l'import.
    a = Depot(Config(backend=SQLITE, chemin=Path("/tmp/a.db")))
    b = Depot(Config(backend=DOLT, port=9999))
    verifie("deux dépôts coexistent, de backends différents",
            (a.config.backend, b.config.backend), (SQLITE, DOLT))


# ── Un dépôt SQLite réel, sur une base jetable ──────────────────────────────

def sqlite_reel() -> None:
    print("\nUN DÉPÔT SQLITE, SUR UNE BASE JETABLE\n")

    with tempfile.TemporaryDirectory(prefix="core-persistance-") as tmp:
        chemin = Path(tmp) / "essai.db"
        depot = Depot(Config(backend=SQLITE, chemin=chemin))

        depot.execute("CREATE TABLE claims (sess_id TEXT PRIMARY KEY, statut TEXT)")
        verifie("la table est vue", depot.table_existe("claims"), True)
        verifie("une table absente est vue absente",
                depot.table_existe("nexiste_pas"), False)

        depot.execute("INSERT INTO claims (sess_id, statut) VALUES (%s, %s)",
                      ("s1", "open"))
        depot.execute("INSERT INTO claims (sess_id, statut) VALUES (%s, %s)",
                      ("s2", "closed"))
        verifie("le SQL portable écrit vraiment", depot.count("claims"), 2)
        # `insere` rend l'identifiant de SA ligne — jamais celui d'une ligne voisine.
        depot.execute("CREATE TABLE depots (id INTEGER PRIMARY KEY AUTOINCREMENT, par TEXT, texte TEXT)")
        un = depot.insere("INSERT INTO depots (par, texte) VALUES (%s, %s)", ("a", "même"))
        deux = depot.insere("INSERT INTO depots (par, texte) VALUES (%s, %s)", ("a", "même"))
        verifie("insere rend l'identifiant de sa ligne", (un, deux), (1, 2))
        verifie("… celui que la base a donné",
                [r["id"] for r in depot.query("SELECT id FROM depots ORDER BY id")], [un, deux])
        with depot.session_dediee() as session:
            with session.transaction():
                trois = session.insere("INSERT INTO depots (par, texte) VALUES (%s, %s)", ("a", "même"))
            refuse("session dédiée : insere hors d'un bloc est refusé",
                   lambda: session.insere("INSERT INTO depots (par, texte) VALUES (%s, %s)", ("a", "x")),
                   RuntimeError)
        verifie("dans un bloc d'une session dédiée aussi", trois, 3)
        verifie("le WHERE de count est appliqué",
                depot.count("claims", "statut = 'open'"), 1)
        verifie("query_one rend un dict",
                depot.query_one("SELECT statut FROM claims WHERE sess_id = %s",
                                ("s1",)), {"statut": "open"})
        verifie("query_one sur rien rend None",
                depot.query_one("SELECT * FROM claims WHERE sess_id = %s",
                                ("absent",)), None)
        verifie("query rend une liste de dicts",
                len(depot.query("SELECT * FROM claims")), 2)
        verifie("query_one rend bien la premiere ligne de query",
                depot.query_one("SELECT * FROM claims ORDER BY sess_id"),
                depot.query("SELECT * FROM claims ORDER BY sess_id")[0])

        # 🔴 Les cles etrangeres, et le temoin qui prouve qu'on les tient.
        #
        # `foreign_keys` est OFF par defaut dans SQLite, et le reglage est par
        # CONNEXION. Sans le pragma, une ligne orpheline entre sans un bruit —
        # ce n'est pas une panne, c'est une base qui se corrompt lentement.
        # Le temoin ouvre la MEME base sans le pragma : si l'insertion passe
        # la-bas et echoue ici, c'est le pragma qui fait la difference, et non
        # l'absence de cle etrangere dans le schema.
        depot.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, "
                      "sess_id TEXT REFERENCES claims(sess_id))")
        orpheline = ("INSERT INTO notes (id, sess_id) VALUES (%s, %s)",
                     (1, "jamais-ouverte"))
        refusee = False
        try:
            depot.execute(*orpheline)
        except sqlite3.IntegrityError:
            refusee = True
        verifie("une ligne orpheline est refusee", refusee, True)

        sans_pragma = sqlite3.connect(str(chemin))
        try:
            sans_pragma.execute(
                "INSERT INTO notes (id, sess_id) VALUES (?, ?)",
                (2, "jamais-ouverte-non-plus"))
            sans_pragma.commit()
            passe_sans = True
        except sqlite3.IntegrityError:
            passe_sans = False
        finally:
            sans_pragma.close()
        verifie("temoin : sans le pragma, elle passerait", passe_sans, True)


# ── La transaction dédiée ──────────────────────────────────────────

# Levé quand un essai n'a pas pu se jouer (pas de Dolt sur la machine) : la
# suite sort en 3, comme pour un service injoignable — jamais un vert par absence.
def saute(motif: str) -> None:
    global _abstenu
    _abstenu = True
    print(f"  ⏭  ABSTENTION — SAUTÉ, {motif} — rien mesuré.")


def leve(fn) -> str | None:
    """Le nom de l'exception que `fn` lève, `None` si rien."""
    try:
        fn()
    except Exception as exc:                               # noqa: BLE001
        return type(exc).__name__
    return None


def essai(fn, *args) -> None:
    """Un essai qui lève là où il ne devait pas est un échec, pas un arrêt."""
    global _ko
    try:
        fn(*args)
    except Exception as exc:                               # noqa: BLE001
        _ko += 1
        print(f"  ❌ {fn.__name__} — exception inattendue : "
              f"{type(exc).__name__} : {str(exc)[:200]}")


def _ecrit(session, *instructions, puis=None):
    """Une transaction : ces instructions, puis `puis()` dans le bloc."""
    with session.transaction():
        for instruction in instructions:
            session.execute(instruction)
        if puis:
            puis()


def _panne():
    raise KeyError("panne au milieu")


_SIGNAUX = (
    "CREATE TABLE claims (sess_id VARCHAR(128) PRIMARY KEY, scope TEXT, type TEXT, "
    "zone TEXT, status VARCHAR(16), opened_at DATETIME, expires_at DATETIME, "
    "project TEXT)",
    "CREATE TABLE signals (sig_id VARCHAR(128) PRIMARY KEY, from_sess TEXT, "
    "to_sess VARCHAR(128), type TEXT, projet TEXT, payload TEXT, state VARCHAR(16), "
    "created_at DATETIME, delivered_at DATETIME)",
)


def _emet(session, sig_id):
    BSI(session).emettre(de="prod@desktop", pour="prod@laptop", type_="INFO",
                         payload="bonjour", sig_id=sig_id)


def _signal_et_annulation(depot) -> None:
    """Une vraie écriture du BSI, injectée sans que `core/bsi.py` change."""
    for instruction in _SIGNAUX:
        depot.execute(instruction)
    with depot.session_dediee() as session:
        def puis():
            _emet(session, "sig-annule")
            _panne()
        leve(lambda: _ecrit(session, "INSERT INTO t (id, n) VALUES (90, 0)", puis=puis))
        verifie("BSI.emettre puis une exception : ni signal, ni geste",
                (depot.count("signals"), depot.count("t", "id = 90")), (0, 0))
        _ecrit(session, "INSERT INTO t (id, n) VALUES (91, 0)",
               puis=lambda: _emet(session, "sig-valide"))
        verifie("temoin : sans exception, le signal et le geste sont là",
                (depot.count("signals"), depot.count("t", "id = 91")), (1, 1))


def dediee_sqlite() -> None:
    print("\nLA TRANSACTION DÉDIÉE — SQLITE, BASE JETABLE\n")
    with tempfile.TemporaryDirectory(prefix="core-transaction-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "essai.db"))
        depot.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, n INTEGER)")
        for fn in (_sqlite_tout_ou_rien, _sqlite_concurrence, _sqlite_integrite,
                   _signal_et_annulation):
            essai(fn, depot)


def _sqlite_tout_ou_rien(depot) -> None:
    with depot.session_dediee() as session:
        vus = []
        _ecrit(session, "INSERT INTO t (id, n) VALUES (1, 0)",
               "INSERT INTO t (id, n) VALUES (2, 0)",
               puis=lambda: vus.append(depot.count("t")))
        verifie("sqlite : rien n'est visible d'ailleurs avant la validation", vus, [0])
        verifie("sqlite : validation → tout est là",
                (depot.count("t"), session.validee), (2, True))
        verifie("sqlite : une exception au milieu remonte telle quelle",
                leve(lambda: _ecrit(session, "INSERT INTO t (id, n) VALUES (3, 0)",
                                    puis=_panne)), "KeyError")
        verifie("sqlite : et rien ne reste", (depot.count("t"), session.validee),
                (2, False))
        def imbrique():
            with session.transaction(), session.transaction():
                pass
        verifie("sqlite : un bloc dans un bloc est refusé",
                (leve(imbrique), depot.count("t")), ("RuntimeError", 2))
        verifie("sqlite : hors d'un bloc, `execute` refuse",
                leve(lambda: session.execute("DELETE FROM t")), "RuntimeError")

        def avale():
            leve(lambda: session.execute("INSERT INTO t (id, n) VALUES (1, 0)"))
        verifie("sqlite : une instruction échouée, même avalée, condamne le bloc",
                (leve(lambda: _ecrit(session, "INSERT INTO t (id, n) VALUES (4, 0)",
                                     puis=avale)), depot.count("t")),
                ("ValidationRefusee", 2))

        # Contre-essai de Codex (22/12) : `INSERT OR ROLLBACK` sur un doublon,
        # avalé — SQLite annule le bloc, et l'instruction SUIVANTE s'écrivait
        # en validation automatique pendant que la sortie disait « rien ».
        suite = []

        def annule_puis_ecrit():
            leve(lambda: session.execute(
                "INSERT OR ROLLBACK INTO t (id, n) VALUES (20, 0)"))
            suite.append(leve(lambda: session.execute(
                "INSERT INTO t (id, n) VALUES (21, 0)")))
        verifie("sqlite : après un bloc annulé par SQLite, plus rien ne s'écrit",
                (leve(lambda: _ecrit(session, "INSERT INTO t (id, n) VALUES (20, 0)",
                                     puis=annule_puis_ecrit)), suite,
                 depot.count("t", "id IN (20, 21)")),
                ("ValidationRefusee", ["BlocCondamne"], 0))
        suite.clear()

        def doublon_puis_ecrit():
            leve(lambda: session.execute("INSERT INTO t (id, n) VALUES (1, 0)"))
            suite.append(leve(lambda: session.query("SELECT 1")))
        verifie("sqlite : bloc condamné, même une lecture est refusée",
                (leve(lambda: _ecrit(session, puis=doublon_puis_ecrit)), suite),
                ("ValidationRefusee", ["BlocCondamne"]))

        def clos_dans_le_bloc():
            session.query("  commit ")
        verifie("sqlite : un COMMIT glissé dans le bloc est refusé avant la base, rien ne reste",
                (leve(lambda: _ecrit(session, "INSERT INTO t (id, n) VALUES (22, 0)",
                                     puis=clos_dans_le_bloc)),
                 depot.count("t", "id = 22"), session.validee),
                ("InstructionInterdite", 0, False))
        verifie("sqlite : hors bloc aussi, piloter la transaction est refusé",
                [leve(lambda s=s: session.query(s)) for s in (
                    "BEGIN", "ROLLBACK", "/* x */ START  TRANSACTION", "DROP TABLE t")],
                ["InstructionInterdite"] * 4)
        verifie("sqlite : un mot qui commence pareil n'est pas confondu",
                leve(lambda: session.query("SELECT 1 AS commits")), None)
        verifie("sqlite : hors bloc, une écriture glissée dans `query` est refusée",
                (leve(lambda: session.query("INSERT INTO t (id, n) VALUES (23, 0)")),
                 leve(lambda: session.query_one("INSERT INTO t (id, n) VALUES (24, 0)")),
                 depot.count("t", "id IN (23, 24)")),
                ("OperationalError", "OperationalError", 0))
        _ecrit(session, "INSERT INTO t (id, n) VALUES (25, 0)")
        verifie("sqlite : et le bloc suivant écrit encore",
                depot.count("t", "id = 25"), 1)
    with depot.session_dediee() as neuve:
        verifie("sqlite : dès l'ouverture, avant tout bloc, `query` n'écrit pas",
                (leve(lambda: neuve.query("INSERT INTO t (id, n) VALUES (26, 0)")),
                 depot.count("t", "id = 26")), ("OperationalError", 0))
    verifie("sqlite : la session fermée ne se rouvre pas",
            (leve(lambda: session.query("SELECT 1")), session.nettoie("SELECT 1")),
            ("RuntimeError", None))
    depot.execute("DELETE FROM t")


def _sqlite_concurrence(depot) -> None:
    depot.execute("INSERT INTO t (id, n) VALUES (10, 0)")
    a_lu, erreurs = threading.Event(), []

    def incremente(premier: bool) -> None:
        try:
            if not premier:
                a_lu.wait(5)
            with depot.session_dediee() as session, session.transaction():
                n = session.query_one("SELECT n FROM t WHERE id = 10")["n"]
                if premier:
                    a_lu.set()
                    time.sleep(0.3)
                session.execute("UPDATE t SET n = %s WHERE id = 10", (n + 1,))
        except Exception as exc:                           # noqa: BLE001
            erreurs.append(type(exc).__name__)

    fils = [threading.Thread(target=incremente, args=(p,)) for p in (True, False)]
    for f in fils:
        f.start()
    for f in fils:
        f.join()
    verifie("sqlite : deux transactions concurrentes, aucune mise à jour perdue",
            (depot.query_one("SELECT n FROM t WHERE id = 10")["n"], erreurs), (2, []))

    # Le verrou est pris À L'ENTRÉE, avant toute lecture métier.
    autre = sqlite3.connect(str(depot.config.chemin), timeout=0, isolation_level=None)
    try:
        with depot.session_dediee() as session, session.transaction():
            verifie("sqlite : l'écriture est verrouillée dès l'entrée du bloc",
                    leve(lambda: autre.execute("BEGIN IMMEDIATE")), "OperationalError")
    finally:
        autre.close()
    depot.execute("DELETE FROM t")


def _sqlite_integrite(depot) -> None:
    depot.execute("CREATE TABLE f (id INTEGER PRIMARY KEY, t INTEGER "
                  "REFERENCES t(id) DEFERRABLE INITIALLY DEFERRED)")
    depot.execute("CREATE TABLE g (id INTEGER PRIMARY KEY, t INTEGER REFERENCES t(id))")
    with depot.session_dediee() as session:
        verifie("sqlite : clé étrangère tenue sur la connexion dédiée",
                leve(lambda: _ecrit(session, "INSERT INTO g VALUES (1, 999)")),
                "IntegrityError")
        verifie("sqlite : un refus à la validation est un échec, rien n'est écrit",
                (leve(lambda: _ecrit(session, "INSERT INTO f VALUES (1, 999)")),
                 depot.count("f"), session.validee),
                ("ValidationRefusee", 0, False))
        verifie("sqlite : après ce refus, la session resert",
                (leve(lambda: _ecrit(session, "INSERT INTO t (id, n) VALUES (20, 0)")),
                 depot.count("t", "id = 20")), (None, 1))
    depot.execute("DELETE FROM t")


def filtre() -> None:
    print("\nLA TRANSACTION DÉDIÉE — CE QUI LA PILOTERAIT EST REFUSÉ\n")
    refusees = (
        "COMMIT", " rollback ;", "BEGIN", "START  TRANSACTION", "SAVEPOINT a",
        "CALL DOLT_COMMIT('-Am', 'x')", "call dolt_commit('-m','x')", "CALL DOLT_ADD('-A')",
        "CALL  DOLT_CHECKOUT('main')", "SELECT DOLT_COMMIT('-Am', 'x')",
        "SELECT 1, dolt_merge('b')", "-- note\nCOMMIT", "# note\nCOMMIT",
        "/* a */ -- b\n  COMMIT", "SET autocommit = 1", "SET @@autocommit=1",
        "SET @@session.autocommit=1", "SET SESSION autocommit = 1",
        "SET GLOBAL autocommit=1", "DROP TABLE t", "ALTER TABLE t ADD c INT")
    verifie("chaque commande qui pilote une transaction est reconnue",
            [s for s in refusees if _pilote(s) is None], [])
    passent = (
        "SELECT 1 AS commits", "SELECT * FROM dolt_branches", "SELECT GET_LOCK('a', 1)",
        "INSERT INTO t (id, n) VALUES (1, 0)", "UPDATE t SET n = 1 -- COMMIT",
        "SELECT 'CALL DOLT_COMMIT' AS texte", "DELETE FROM t WHERE id = 1",
        "SELECT @@autocommit AS ac", "SELECT begin_at FROM t")
    verifie("une lecture ou une écriture ordinaire n'est pas confondue",
            [s for s in passent if _pilote(s) is not None], [])

    # Verdict du juge : le filtre doublait son temps à chaque espace de tête.
    # Joué dans un AUTRE processus, avec un délai : un filtre qui s'emballe ne
    # rend pas la main (il tient le verrou de l'interpréteur), et l'essai se
    # figerait au lieu de rougir.
    programme = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from core.persistance import _pilote
longues = {
    "4 000 espaces": "\n" + " " * 4000 + "SELECT COUNT(*) AS n FROM t",
    "400 lignes de commentaire": "-- c\n" * 400 + "SELECT 1",
    "400 commentaires en bloc": "/* c */ " * 400 + "SELECT 1",
    "un commentaire jamais fermé": "/* " + "a* " * 4000,
    "un long nom DOLT_ sans parenthèse": "SELECT DOLT_" + "a" * 4000 + " FROM t",
    "(reconnue) COMMIT derrière 4 000 espaces": "\n" + " " * 4000 + "COMMIT",
    "(reconnue) ROLLBACK derrière 400 commentaires": "/* c */ " * 400 + "rollback",
}
print(json.dumps({n: _pilote(s) for n, s in longues.items()}))
"""
    import json
    racine = str(Path(__file__).resolve().parent.parent)
    try:
        sortie = subprocess.run([sys.executable, "-c", programme, racine],
                                capture_output=True, text=True, timeout=5).stdout
        rendus = json.loads(sortie) if sortie.strip() else "aucune sortie"
    except subprocess.TimeoutExpired:
        rendus = "délai de 5 s dépassé : le filtre s'emballe"
    verifie("une longue tête ne fait pas réfléchir le filtre, et la commande reste reconnue",
            rendus,
            {"4 000 espaces": None, "400 lignes de commentaire": None,
             "400 commentaires en bloc": None, "un commentaire jamais fermé": None,
             "un long nom DOLT_ sans parenthèse": None,
             "(reconnue) COMMIT derrière 4 000 espaces": "COMMIT",
             "(reconnue) ROLLBACK derrière 400 commentaires": "ROLLBACK"})



def dediee_sans_serveur() -> None:
    print("\nLA TRANSACTION DÉDIÉE — LE MODE RELU, L'ISSUE CLASSÉE\n")
    try:
        import pymysql
    except ImportError as exc:
        saute(pourquoi_abstenue(exc))
        return
    e = pymysql.err.OperationalError
    verifie("seul un refus PROUVÉ en est un : 1213 oui, le 1105 fourre-tout non",
            (_refus_explicite(e(1213, "serialization failure")),
             _refus_explicite(e(1105, "constraint violations")),
             _refus_explicite(e(1062, "duplicate"))), (True, False, False))
    verifie("une connexion perdue ou interrompue n'en est pas un",
            [_refus_explicite(x) for x in (
                e(2013, "Lost connection"), e(2006, "gone away"), e(1317, "interrupted"),
                e(1105, "context canceled"), e("Packet sequence number wrong"))],
            [False] * 5)

    class Sourd:
        """Un serveur qui garde `@@autocommit = 1` quoi qu'on lui envoie."""
        ferme = False

        def cursor(self):
            return self

        def execute(self, sql, params=()):
            return 0

        def fetchone(self):
            return {"ac": 1}

        def close(self):
            Sourd.ferme = True

    vrai = pymysql.connect
    pymysql.connect = lambda **kw: Sourd()
    try:
        def ouvre():
            with Depot(Config(backend=DOLT)).session_dediee():
                pass
        verifie("un mode non pris est refusé, la connexion fermée",
                (leve(ouvre), Sourd.ferme), ("RuntimeError", True))
    finally:
        pymysql.connect = vrai


# ── Contre un serveur Dolt JETABLE, lancé ici ───────────────────────────────

def _port_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Relais:
    """Un relais TCP qui perd la connexion AU MOMENT de la validation."""

    def __init__(self, port: int, transmettre: bool) -> None:
        self.cible, self.transmettre = port, transmettre
        self.ecoute = socket.socket()
        self.ecoute.bind(("127.0.0.1", 0))
        self.ecoute.listen()
        self.port = self.ecoute.getsockname()[1]
        threading.Thread(target=self._sert, daemon=True).start()

    def _sert(self) -> None:
        client, _ = self.ecoute.accept()
        self.ecoute.close()                      # une seule : la suivante est refusée, pas pendue
        serveur = socket.create_connection(("127.0.0.1", self.cible))
        coupe = threading.Event()

        def retour() -> None:
            try:
                while data := serveur.recv(65536):
                    if coupe.is_set():
                        break                    # la réponse au COMMIT est perdue
                    client.sendall(data)
            except OSError:
                pass
            for s in (client, serveur):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        threading.Thread(target=retour, daemon=True).start()
        try:
            while data := client.recv(65536):
                if data[4:] == b"\x03COMMIT":
                    coupe.set()
                    if not self.transmettre:
                        client.shutdown(socket.SHUT_RDWR)
                        break
                serveur.sendall(data)
        except OSError:
            pass

    def ferme(self) -> None:
        self.ecoute.close()                      # si personne n'est venu


def dediee_dolt() -> None:
    print("\nLA TRANSACTION DÉDIÉE — SERVEUR DOLT JETABLE\n")
    if not shutil.which("dolt"):
        saute("« dolt » introuvable dans le PATH")
        return
    try:
        import pymysql
    except ImportError as exc:
        saute(pourquoi_abstenue(exc))
        return

    with tempfile.TemporaryDirectory(prefix="core-dolt-") as tmp:
        racine = Path(tmp)
        base = racine / "essai"
        base.mkdir()
        env = dict(os.environ, DOLT_ROOT_PATH=str(racine / "racine"))
        (racine / "racine").mkdir()
        for args in (["config", "--global", "--add", "user.name", "essai"],
                     ["config", "--global", "--add", "user.email", "essai@example.invalid"],
                     ["config", "--global", "--add", "versioncheck.disabled", "true"],
                     ["init"]):
            subprocess.run(["dolt", *args], cwd=base, env=env, check=True,
                           capture_output=True, timeout=60)
        port = _port_libre()
        journal = open(racine / "serveur.log", "w")
        serveur = subprocess.Popen(
            ["dolt", "sql-server", "-H", "127.0.0.1", "-P", str(port),
             "--socket", str(racine / "s.sock")],
            cwd=base, env=env, stdout=journal, stderr=subprocess.STDOUT)
        try:
            depot = Depot(Config(backend=DOLT, port=port, base="essai"))
            for _ in range(150):
                if serveur.poll() is not None or leve(lambda: depot.query("SELECT 1")) is None:
                    break
                time.sleep(0.2)
            demarre = serveur.poll() is None and leve(lambda: depot.query("SELECT 1")) is None
            verifie("le serveur jetable répond", demarre, True)
            if not demarre:
                return
            depot.execute("CREATE TABLE t (id INT PRIMARY KEY, n INT)")
            for fn in (_dolt_tout_ou_rien, _dolt_meme_session, _dolt_instantane,
                       _dolt_tuee, _dolt_pendant, _dolt_refus, _dolt_menage,
                       _dolt_partage, _dolt_insere, _signal_et_annulation):
                essai(fn, depot)
                leve(lambda: depot.execute("DELETE FROM t"))
            depot.ferme()
        finally:
            serveur.terminate()                  # par SON pid
            try:
                serveur.wait(20)
            except subprocess.TimeoutExpired:
                serveur.kill()
                serveur.wait()
            journal.close()


def _cid(d) -> int:
    return d.query_one("SELECT CONNECTION_ID() AS c")["c"]


def _ac(d) -> int:
    return int(d.query_one("SELECT @@autocommit AS a")["a"])


def _insere(*ids):
    return tuple(f"INSERT INTO t (id, n) VALUES ({i}, 0)" for i in ids)


def _dolt_tout_ou_rien(depot) -> None:
    with depot.session_dediee() as session:
        verifie("dolt : la session dédiée est en @@autocommit = 0", _ac(session), 0)
        vus = []
        _ecrit(session, *_insere(1, 2), puis=lambda: vus.append(depot.count("t")))
        verifie("dolt : une autre connexion ne voit rien avant la validation", vus, [0])
        verifie("dolt : plusieurs écritures puis validation → tout",
                (depot.count("t"), session.validee), (2, True))
        verifie("dolt : exception au milieu → remonte, et rien ne reste",
                (leve(lambda: _ecrit(session, *_insere(3, 4), puis=_panne)),
                 depot.count("t"), session.validee), ("KeyError", 2, False))
        verifie("dolt : hors d'un bloc, `execute` refuse",
                leve(lambda: session.execute("DELETE FROM t")), "RuntimeError")
        suite = []

        def doublon_puis_ecrit():
            leve(lambda: session.execute(_insere(1)[0]))
            suite.append(leve(lambda: session.execute(_insere(5)[0])))
        verifie("dolt : un doublon avalé condamne le bloc, plus rien n'y passe",
                (leve(lambda: _ecrit(session, *_insere(6), puis=doublon_puis_ecrit)),
                 suite, depot.count("t", "id IN (5, 6)")),
                ("ValidationRefusee", ["BlocCondamne"], 0))
    with depot.session_dediee() as session:
        def clos_dans_le_bloc():
            session.query("COMMIT")
        verifie("dolt : un COMMIT glissé dans le bloc est refusé avant la base, rien ne reste",
                (leve(lambda: _ecrit(session, *_insere(9), puis=clos_dans_le_bloc)),
                 depot.count("t", "id = 9"), session.validee),
                ("InstructionInterdite", 0, False))
        verifie("dolt : CALL DOLT_COMMIT dans le bloc est refusé avant la base, rien ne reste",
                (leve(lambda: _ecrit(session, *_insere(11),
                                     puis=lambda: session.execute(
                                         "CALL DOLT_COMMIT('-Am', 'essai')"))),
                 depot.count("t", "id = 11"), session.validee),
                ("InstructionInterdite", 0, False))
        verifie("dolt : un ordre de schéma, qui validerait de lui-même, est refusé",
                (leve(lambda: _ecrit(session, *_insere(10),
                                     puis=lambda: session.query("CREATE TABLE z (id INT)"))),
                 depot.count("t", "id = 10")), ("InstructionInterdite", 0))
    with depot.session_dediee() as session:
        session.query(_insere(7)[0])
        session.query_one(_insere(8)[0])
    verifie("dolt : hors bloc, une écriture glissée dans `query` ne reste pas",
            depot.count("t", "id IN (7, 8)"), 0)
    with depot.session_dediee() as session:
        verifie("dolt : `nettoie` rend la valeur — un verrou qu'on ne tient pas : NULL",
                list((session.nettoie("SELECT RELEASE_LOCK('absent') AS r") or {"r": "?"}).values()),
                [None])


def _dolt_meme_session(depot) -> None:
    for nom, puis, attendu in (("succès", None, None), ("exception", _panne, "KeyError")):
        with depot.session_dediee() as session:
            conn = session._conn
            avant = _cid(session)
            session.query("SELECT GET_LOCK('essai', 1) AS v")
            pendant = []

            def dedans():
                pendant.append(_cid(session))
                if puis:
                    puis()
            issue = leve(lambda: _ecrit(session, *_insere(5 if puis is None else 6),
                                        puis=dedans))
            verifie(f"dolt ({nom}) : même CONNECTION_ID avant, pendant, après",
                    (pendant, _cid(session), issue), ([avant], avant, attendu))
            verifie(f"dolt ({nom}) : un verrou de session pris avant est encore tenu",
                    depot.query_one("SELECT IS_USED_LOCK('essai') AS v")["v"], avant)
        verifie(f"dolt ({nom}) : la connexion est fermée physiquement", conn.open, False)


def _dolt_instantane(depot) -> None:
    depot.execute(*_insere(7))
    lire = "SELECT n FROM t WHERE id = 7"
    with depot.session_dediee() as session:
        premiere = session.query_one(lire)["n"]
        depot.execute("UPDATE t SET n = 1 WHERE id = 7")
        verifie("dolt : hors bloc, deux lectures successives voient le neuf",
                (premiere, session.query_one(lire)["n"]), (0, 1))
        depot.execute("UPDATE t SET n = 2 WHERE id = 7")
        with session.transaction():
            verifie("dolt : le bloc ne lit pas l'instantané d'avant lui",
                    session.query_one(lire)["n"], 2)


def _dolt_tuee(depot) -> None:
    with depot.session_dediee() as session:
        def tuer_puis_ecrire():
            depot.execute(f"KILL {_cid(session)}")
            session.execute(*_insere(9))
        verifie("dolt : tuée avant la validation → erreur, pas de reconnexion",
                leve(lambda: _ecrit(session, *_insere(8), puis=tuer_puis_ecrire))
                in ("OperationalError", "InterfaceError"), True)
        verifie("dolt : et rien n'est écrit", depot.count("t"), 0)
        verifie("dolt : la session tuée ne lit plus",
                leve(lambda: session.query("SELECT 1")) is not None, True)

    with depot.session_dediee() as session:
        def tuer_et_avaler():
            depot.execute(f"KILL {_cid(session)}")
            leve(lambda: session.execute(*_insere(9)))
        verifie("dolt : tuée et l'erreur avalée → validation refusée, rien",
                (leve(lambda: _ecrit(session, *_insere(8), puis=tuer_et_avaler)),
                 depot.count("t")), ("ValidationRefusee", 0))

    with depot.session_dediee() as session:
        issue = leve(lambda: _ecrit(
            session, *_insere(8),
            puis=lambda: depot.execute(f"KILL {session._conn.thread_id()}")))
        verifie("dolt : tuée sans que le client le sache → une erreur, rien d'écrit",
                (issue in ("IssueInconnue", "ValidationRefusee"),
                 depot.count("t"), session.validee), (True, 0, False))


def _dolt_pendant(depot) -> None:
    for transmettre, lignes, cas in ((True, 1, "réponse perdue"),
                                     (False, 0, "COMMIT jamais arrivé")):
        relais = _Relais(depot.config.port, transmettre)
        try:
            via = Depot(Config(backend=DOLT, port=relais.port, base="essai"))
            with via.session_dediee() as session:
                conn = session._conn
                verifie(f"dolt : perte pendant la validation ({cas}) → issue inconnue",
                        (leve(lambda: _ecrit(session, *_insere(30 + lignes))),
                         session.validee, conn.open),
                        ("IssueInconnue", False, False))
            for _ in range(20):
                if depot.count("t", f"id = {30 + lignes}") == lignes:
                    break
                time.sleep(0.1)
            verifie(f"dolt : ({cas}) la base porte {lignes} ligne — d'où « inconnue »",
                    depot.count("t", f"id = {30 + lignes}"), lignes)
        finally:
            relais.ferme()


def _dolt_refus(depot) -> None:
    depot.execute(*_insere(40))
    with depot.session_dediee() as session:
        identite = _cid(session)
        issue = []

        def doubler():
            with depot.session_dediee() as autre:
                _ecrit(autre, "UPDATE t SET n = 2 WHERE id = 40")
        try:
            _ecrit(session, "UPDATE t SET n = 1 WHERE id = 40", puis=doubler)
        except ValidationRefusee as exc:
            issue = [exc.__cause__.args[0]]
        except IssueInconnue:
            issue = ["inconnue"]
        verifie("dolt : un refus du serveur est un échec, pas une issue inconnue",
                (issue, session.validee,
                 depot.query_one("SELECT n FROM t WHERE id = 40")["n"]),
                ([1213], False, 2))
        verifie("dolt : après le refus, la même session resert", _cid(session), identite)


def _dolt_menage(depot) -> None:
    def joue():
        with depot.session_dediee() as session:
            _ecrit(session, *_insere(50))
            depot.execute(f"KILL {session._conn.thread_id()}")
            rendus.extend([session.nettoie("SELECT RELEASE_LOCK('essai')"),
                           session.validee])
    rendus: list = []
    verifie("dolt : ménage raté après une validation → pas un échec, rien à rejouer",
            (leve(joue), rendus, depot.count("t", "id = 50")), (None, [None, True], 1))


def _dolt_partage(depot) -> None:
    avant = (_cid(depot), _ac(depot), depot._conn)
    with depot.session_dediee() as session:
        verifie("dolt : la session dédiée a sa connexion à elle",
                _cid(session) != avant[0], True)

        def pendant():
            depot.execute(*_insere(61))
        _ecrit(session, *_insere(60))
        leve(lambda: _ecrit(session, *_insere(62), puis=_panne))
        leve(lambda: _ecrit(session, *_insere(63), puis=lambda: (pendant(), _panne())))
    verifie("dolt : le dépôt partagé a gardé sa connexion et son mode",
            (_cid(depot), _ac(depot), depot._conn), avant)
    verifie("dolt : et son écriture, pendant un bloc raté, est restée",
            sorted(r["id"] for r in depot.query("SELECT id FROM t")), [60, 61])


def _dolt_insere(depot) -> None:
    """`insere` sur un vrai Dolt : l'identifiant de SA ligne, au dépôt partagé comme en session
    dédiée — et un second dépôt de même texte qui se glisse ne le change pas."""
    depot.execute("CREATE TABLE IF NOT EXISTS depots (id BIGINT PRIMARY KEY AUTO_INCREMENT, "
                  "par VARCHAR(16), texte VARCHAR(16))")
    un = depot.insere("INSERT INTO depots (par, texte) VALUES (%s, %s)", ("a", "même"))
    with depot.session_dediee() as session:
        with session.transaction():
            deux = session.insere("INSERT INTO depots (par, texte) VALUES (%s, %s)", ("a", "même"))
            glisse = depot.insere("INSERT INTO depots (par, texte) VALUES (%s, %s)", ("a", "même"))
    lus = sorted(r["id"] for r in depot.query("SELECT id FROM depots"))
    verifie("dolt : insere rend trois identifiants distincts, ceux de la base",
            (sorted({un, deux, glisse}), len(lus)), (lus, 3))
    verifie("dolt : le premier n'est pas « le plus grand de cet auteur »", un < max(lus), True)
    depot.execute("DROP TABLE depots")


# ── La base vivante, en lecture seule ───────────────────────────────────────

def dolt_lecture(brain: Path) -> None:
    print("\nLA BASE VIVANTE DU BRAIN — LECTURE SEULE\n")

    depot = Depot(Config(backend=DOLT))
    try:
        tables = depot.query("SHOW TABLES")
    except Exception as exc:                               # noqa: BLE001
        print(f"  ⏭  ABSTENTION — {pourquoi_abstenue(exc)} — rien mesuré.")
        print("     C'est une abstention, pas un vert : `systemctl --user status`.\n")
        global _abstenu
        _abstenu = True
        return

    verifie("le CORE lit la base vivante", len(tables) > 0, True)
    verifie("claims est là", depot.table_existe("claims"), True)

    n = depot.count("claims")
    # Le nombre de lignes se compte, il ne se recopie pas : il disait 291 alors
    # que le module en faisait 357 — un chiffre juste le jour ou on l'ecrit.
    lignes = len((Path(__file__).parent / "persistance.py").read_text().splitlines())
    print(f"  ℹ️  {len(tables)} tables · {n} claims — lus par un CORE de {lignes} lignes")

    # La traduction sur une vraie requête, avec un argument entre parenthèses.
    ligne = depot.query_one(
        "SELECT COUNT(*) AS n FROM claims WHERE opened_at < NOW()")
    verifie("NOW() et le comptage passent sur Dolt", ligne is not None, True)

    # 🔴 Le mode d'écriture est-il celui qu'on croit ?
    #
    # Mesuré le 11/09 sur un serveur jetable : Dolt 1.84.0 ne pose pas le
    # drapeau `SERVER_STATUS_AUTOCOMMIT` dans son paquet d'authentification, et
    # pymysql en conclut qu'il n'a rien à envoyer. Le paramètre `autocommit` de
    # la bibliothèque était donc INOPÉRANT — le dépôt se croyait transactionnel
    # pendant que le serveur commitait tout seul.
    #
    # Ce qu'on éprouve ici n'est pas « autocommit vaut 1 » — ça, c'était déjà
    # vrai par accident. C'est que le dépôt **relit** le mode auprès du serveur
    # au lieu de le supposer. La lecture ci-dessous emprunte la connexion qu'il
    # a lui-même ouverte et vérifiée : si la vérification disparaissait du
    # `_connexion_dolt`, un serveur qui refuse le mode passerait sans bruit.
    mode = depot.query_one("SELECT @@autocommit AS ac")
    verifie("le dépôt écrit dans le mode qu'il a vérifié",
            int(mode["ac"]), 1 if depot.config.autocommit else 0)
    depot.ferme()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dolt", type=Path, metavar="BRAIN",
                   help="ajoute une lecture réelle de la base vivante")
    args = p.parse_args()

    traduction()
    configuration()
    sqlite_reel()
    dediee_sqlite()
    filtre()
    dediee_sans_serveur()
    dediee_dolt()
    if args.dolt:
        dolt_lecture(args.dolt.expanduser().resolve())

    print(f"\n  {_ok} garantie(s) tenue(s), {_ko} manquée(s)\n")
    return 1 if _ko else (3 if _abstenu else 0)


if __name__ == "__main__":
    sys.exit(main())
