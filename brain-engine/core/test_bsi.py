#!/usr/bin/env python3
"""Ce que le BSI garantit. [BRAIN-042]

    python3 core/test_bsi.py

**Tout est éprouvé sur une base jetable**, écriture comprise — le BSI ne dépend
d'aucun service. C'est le premier module du CORE dont les garanties couvrent le
cycle complet : ouvrir, se disputer une zone, fermer, mesurer, expirer.

L'ancien `bsi-claim.sh` ne pouvait pas être testé ainsi : il ouvrait sa base à
l'import et écrivait dans celle du brain.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
import sys
from contextlib import contextmanager
from types import SimpleNamespace
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.bsi import (                                      # noqa: E402
    ABSENT, DEJA_FERME, ENCORE_ACTIF, ETAT_INCOMPATIBLE, FERME, EntreeRefusee, IncidentDeFermeture,
    VERROU_DE_L_ACCUSE, AccuseOccupe,
    BSI, ClaimDUneAutreSession, cle_d_anciennete, _est_un_refus_de_valeur, _instant, _meme_echeance, _refus_dit, ConflitDeScope, ConflitDeVerrou, IdentifiantDejaUtilise,
    IdentifiantInvalide,
    autre_session, projet_depuis_scope, valide,
    CONFLIT, DEJA_PUBLIE, PUBLIE, CapaciteAbsente, CleInvalide, IncidentDePublication, Publication,
    empreinte_de_cle, empreinte_du_contenu,
    BORDS_D_UN_RAPPEL, MotDeRappelRefuse, empreinte_du_rappel, mot_d_un_rappel, texte_d_un_rappel,
    VERROU_ACTIF, VERROU_EXPIRE,
)
from core.persistance import (                              # noqa: E402
    DOLT, SQLITE, Config, Depot, IssueInconnue, SessionDediee, ValidationRefusee)

_ok = _ko = 0
SCHEMA_LOCKS = """
CREATE TABLE locks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, filepath TEXT, holder TEXT,
    claimed_at TEXT, expires_at TEXT, ttl_min INTEGER)
"""
SCHEMA_SIGNALS = """
CREATE TABLE signals (
    sig_id TEXT PRIMARY KEY, from_sess TEXT, to_sess TEXT NOT NULL, type TEXT NOT NULL,
    projet TEXT, payload TEXT, state TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL, delivered_at TEXT)
"""
SCHEMA = """
CREATE TABLE claims (
    sess_id TEXT PRIMARY KEY, type TEXT, scope TEXT, status TEXT,
    opened_at TEXT, closed_at TEXT, zone TEXT, mode TEXT,
    ttl_hours INTEGER, expires_at TEXT, project TEXT,
    result TEXT, duration_min INTEGER)
"""


def verifie(nom: str, obtenu, attendu) -> None:
    global _ok, _ko
    if obtenu == attendu:
        _ok += 1
        print(f"  ✅ {nom}")
    else:
        _ko += 1
        print(f"  ❌ {nom}\n       obtenu  : {obtenu!r}\n       attendu : {attendu!r}")


def refuse(nom: str, fn, exception) -> None:
    global _ok, _ko
    try:
        fn()
    except exception:
        _ok += 1
        print(f"  ✅ {nom}")
    else:
        _ko += 1
        print(f"  ❌ {nom} — rien n'a été refusé")


def identifiants() -> None:
    print("\nUN IDENTIFIANT SE VALIDE —\n")
    verifie("une forme correcte passe",
            valide("sess-20260906-1400-pilote-myeline"), "sess-20260906-1400-pilote-myeline")
    refuse("le nom d'une option est refusé",
           lambda: valide("--type"), IdentifiantInvalide)
    refuse("un mot nu est refusé", lambda: valide("pilote"), IdentifiantInvalide)
    refuse("le préfixe seul ne suffit pas", lambda: valide("sess-"), IdentifiantInvalide)


def projets() -> None:
    print("\nLE PROJET SE DÉDUIT, OU RESTE VIDE\n")
    verifie("<type>/<projet>", projet_depuis_scope("pilote/myeline"), "myeline")
    verifie("<projet>/<detail>", projet_depuis_scope("mon-projet/frontend"), "mon-projet")
    verifie("déclaré, il l'emporte",
            projet_depuis_scope("pilote/myeline", "autre"), "autre")
    verifie("sans séparateur, rien", projet_depuis_scope("brain"), None)
    verifie("du texte libre ne nomme pas un projet",
            projet_depuis_scope("une phrase avec des espaces/x"), None)


def cycle() -> None:
    print("\nLE CYCLE COMPLET, SUR UNE BASE JETABLE\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        bsi = BSI(depot)

        c = bsi.ouvre("sess-20260906-1400-pilote-myeline",
                      scope="pilote/myeline", type="pilote", zone="kernel")
        verifie("le claim est ouvert", bsi.est_ouvert(c.sess_id), True)
        verifie("le projet est déduit", c.projet, "myeline")
        verifie("un seul claim ouvert", len(bsi.ouverts()), 1)

        # Zone kernel : un scope qui recouvre doit être refusé.
        refuse("un scope recouvrant en zone kernel est bloqué",
               lambda: bsi.ouvre("sess-20260906-1401-autre",
                                 scope="pilote/myeline/detail", zone="kernel"),
               ConflitDeScope)

        # Zone project sur un scope disjoint : autorisé.
        bsi.ouvre("sess-20260906-1402-mon-projet", scope="work/mon-projet", zone="project")
        verifie("un scope disjoint passe", len(bsi.ouverts()), 2)

        # ── Ce qui se chevauche sans bloquer — ──────────────────────
        #
        # `conflit()` répond « qui BLOQUE » ; hors zone kernel, il rend None et
        # la question « qui se chevauche ? » restait sans réponse. Le shell
        # l'affichait (« SCOPE OVERLAP détecté »), la route HTTP se taisait :
        # basculer l'un sur l'autre aurait perdu l'avertissement, sans qu'une
        # comparaison d'écritures ne le montre — les deux écrivent pareil.
        verifie("un scope qui recouvre est VU, même hors kernel",
                [c.sess_id for c in bsi.recouvrements("pilote/myeline/detail")],
                ["sess-20260906-1400-pilote-myeline"])
        verifie("mais il ne bloque pas hors kernel",
                bsi.conflit("work/mon-projet/front", zone="project"), None)
        verifie("et il bloque en kernel",
                bsi.conflit("pilote/myeline/detail", zone="kernel").sess_id,
                "sess-20260906-1400-pilote-myeline")
        verifie("un scope disjoint ne recouvre personne",
                bsi.recouvrements("explore/rien-a-voir"), [])

        verifie("un identifiant inconnu n'est pas ouvert",
                bsi.est_ouvert("sess-20260906-9999-fantome"), False)

        duree = bsi.ferme(c.sess_id)
        verifie("la fermeture rend une durée", isinstance(duree, int), True)
        verifie("la durée est d'au moins une minute", duree >= 1, True)
        verifie("le claim n'est plus ouvert", bsi.est_ouvert(c.sess_id), False)
        verifie("fermer deux fois ne ment pas", bsi.ferme(c.sess_id), None)


def expiration() -> None:
    print("\nL'EXPIRATION SE MESURE DEPUIS L'EXPIRATION —\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-exp-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        bsi = BSI(depot)

        fmt = "%Y-%m-%d %H:%M:%S"
        maintenant = datetime.now(timezone.utc)

        # Une session LONGUE mais vivante : ouverte il y a 30 h, expiration
        # repoussée. L'ancien calcul la déclarait périmée sur son âge.
        depot.execute(
            "INSERT INTO claims (sess_id, type, scope, status, opened_at, "
            "expires_at, zone) VALUES (%s,'pilote','x','open',%s,%s,'project')",
            ("sess-20260905-0000-longue",
             (maintenant - timedelta(hours=30)).strftime(fmt),
             (maintenant + timedelta(hours=2)).strftime(fmt)))

        # Un vrai oubli : expiré depuis 6 h.
        depot.execute(
            "INSERT INTO claims (sess_id, type, scope, status, opened_at, "
            "expires_at, zone) VALUES (%s,'work','y','open',%s,%s,'project')",
            ("sess-20260905-0100-oublie",
             (maintenant - timedelta(hours=10)).strftime(fmt),
             (maintenant - timedelta(hours=6)).strftime(fmt)))

        perimes = [c.sess_id for c in bsi.perimes()]
        verifie("une session longue mais vivante n'est PAS périmée",
                "sess-20260905-0000-longue" in perimes, False)
        verifie("un claim expiré depuis 6 h l'est",
                "sess-20260905-0100-oublie" in perimes, True)
        verifie("un seuil de 8 h épargne celui de 6 h",
                len(bsi.perimes(heures_min=8)), 0)

        verifie("toucher un claim le rend vivant",
                bsi.touche("sess-20260905-0100-oublie"), True)
        verifie("après le touch, il n'est plus périmé",
                len(bsi.perimes()), 0)
        verifie("toucher un claim inexistant rend False",
                bsi.touche("sess-20260906-9999-fantome"), False)


def verrous() -> None:
    print("\nLES VERROUS — un fichier, pas un scope\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-lock-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        depot.execute(SCHEMA_LOCKS)
        bsi = BSI(depot)

        v = bsi.prend("agents/vps.md", "sess-a", ttl_min=30)
        verifie("le verrou est pris", v.detenteur, "sess-a")
        verifie("il n'est pas expiré", v.expire, False)
        verifie("il apparaît dans les actifs", len(bsi.verrous()), 1)

        # Le même détenteur peut reprendre — c'est un renouvellement.
        bsi.prend("agents/vps.md", "sess-a")
        verifie("le même détenteur reprend sans conflit", len(bsi.verrous()), 1)

        refuse("un AUTRE détenteur est refusé",
               lambda: bsi.prend("agents/vps.md", "sess-b"), ConflitDeVerrou)

        verifie("relâcher au nom d'un autre est refusé",
                bsi.relache("agents/vps.md", "sess-b"), False)
        verifie("le verrou tient toujours", len(bsi.verrous()), 1)
        verifie("le détenteur le relâche", bsi.relache("agents/vps.md", "sess-a"), True)
        verifie("il a disparu", len(bsi.verrous()), 0)
        verifie("relâcher ce qui n'existe pas rend False",
                bsi.relache("agents/vps.md", "sess-a"), False)

        # ⚠️ Un verrou EXPIRÉ ne doit pas geler un fichier indéfiniment.
        passe = (datetime.now(timezone.utc) - timedelta(minutes=10)
                 ).strftime("%Y-%m-%d %H:%M:%S")
        depot.execute(
            "INSERT INTO locks (filepath, holder, claimed_at, expires_at, ttl_min) "
            "VALUES (%s,%s,%s,%s,5)", ("mort.md", "sess-morte", passe, passe))
        verifie("un verrou expiré ne compte pas parmi les actifs",
                len(bsi.verrous()), 0)
        verifie("mais il est là si on demande tout",
                len(bsi.verrous(actifs_seulement=False)), 1)
        neuf = bsi.prend("mort.md", "sess-c")
        verifie("un verrou expiré est repris par quelqu'un d'autre",
                neuf.detenteur, "sess-c")
        verifie("et il ne reste qu'une ligne",
                len(bsi.verrous(actifs_seulement=False)), 1)

        # La frontière écrite UNE fois : les deux prédicats partagent la table
        # sans recouvrement ni trou, et disent ce que dit `Verrou.expire`.
        depot.execute(
            "INSERT INTO locks (filepath, holder, claimed_at, expires_at, ttl_min) "
            "VALUES (%s,%s,%s,%s,5)", ("vieux.md", "sess-d", passe, passe))
        tous = {v.chemin: v for v in bsi.verrous(actifs_seulement=False)}
        actifs = {r["filepath"] for r in depot.query(
            f"SELECT filepath FROM locks WHERE {VERROU_ACTIF}")}
        expires = {r["filepath"] for r in depot.query(
            f"SELECT filepath FROM locks WHERE {VERROU_EXPIRE}")}
        verifie("actif et expiré ne se recouvrent pas", actifs & expires, set())
        verifie("et couvrent toute la table", actifs | expires, set(tous))
        verifie("le SQL dit ce que dit `Verrou.expire`",
                expires, {c for c, v in tous.items() if v.expire})


SCHEMA_IDENTITE = SCHEMA.replace("duration_min INTEGER)",
                                 "duration_min INTEGER, agent_session TEXT)")


def identite() -> None:
    print("\nUN CLAIM CONNAÎT SA SESSION —, BRAIN-077\n")
    moi, autre = "claude-session-pilote", "claude-session-learning"

    with tempfile.TemporaryDirectory(prefix="core-bsi-id-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA_IDENTITE)
        bsi = BSI(depot)
        verifie("la base porte l'identité", bsi.porte_identite, True)

        # ── L'incident du 26/09, tel qu'il s'est produit ─────────────────────
        #
        # Deux sessions sur la même machine. La seconde a réécrit le fichier
        # commun `session-role` ; la première a relu ce fichier pour fermer
        # « son » claim, et a fermé celui de l'autre. Succès affiché.
        bsi.ouvre("sess-20260101-2219-pilote-brain", scope="pilote/brain",
                  type="pilote", zone="kernel", agent_session=moi)
        bsi.ouvre("sess-20260101-2233-piste", scope="learning/piste",
                  type="learning", agent_session=autre)
        refuse("fermer le claim d'une AUTRE session est refusé (l'incident du 26/09)",
               lambda: bsi.ferme("sess-20260101-2233-piste", par=moi),
               ClaimDUneAutreSession)
        verifie("et ce claim-là est toujours ouvert",
                bsi.est_ouvert("sess-20260101-2233-piste"), True)

        verifie("chaque session retrouve SON claim",
                [c.sess_id for c in bsi.de_la_session(moi)],
                ["sess-20260101-2219-pilote-brain"])
        verifie("et pas celui de l'autre",
                [c.sess_id for c in bsi.de_la_session(autre)],
                ["sess-20260101-2233-piste"])
        verifie("une session inconnue n'en porte aucun",
                bsi.de_la_session("claude-session-fantome"), [])
        verifie("une identité vide ne désigne rien", bsi.de_la_session(""), [])
        verifie("l'identité remonte dans la lecture",
                {c.sess_id: c.agent_session for c in bsi.ouverts()},
                {"sess-20260101-2219-pilote-brain": moi,
                 "sess-20260101-2233-piste": autre})

        verifie("une session ferme son propre claim",
                isinstance(bsi.ferme("sess-20260101-2219-pilote-brain", par=moi), int),
                True)

        # Les trois chemins qui doivent rester ouverts — sinon le refus
        # bloquerait les gestes légitimes et apprendrait à le contourner.
        verifie("la levée nommée ferme quand même",
                isinstance(bsi.ferme("sess-20260101-2233-piste", par=moi,
                                     meme_si_autre=True), int), True)

        bsi.ouvre("sess-20260101-2300-humain", scope="work/x", type="work",
                  agent_session=autre)
        verifie("sans demandeur (shell humain, cron), la fermeture passe",
                isinstance(bsi.ferme("sess-20260101-2300-humain"), int), True)

        c = bsi.ouvre("sess-20260101-2301-sans-agent", scope="work/y", type="work")
        verifie("un claim ouvert hors agent ne porte pas d'identité",
                c.agent_session, None)
        verifie("et n'importe quelle session peut le fermer",
                isinstance(bsi.ferme("sess-20260101-2301-sans-agent", par=moi), int),
                True)

    # ── Une base qui n'a pas encore la colonne ───────────────────────────────
    #
    # Le laptop en repli SQLite, un fork, la prod avant son ALTER. Le BSI doit
    # s'y comporter comme avant — et le DIRE, pour que l'appelant avertisse.
    with tempfile.TemporaryDirectory(prefix="core-bsi-sans-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        bsi = BSI(depot)
        verifie("sans la colonne, la base le dit", bsi.porte_identite, False)
        c = bsi.ouvre("sess-20260101-2302-ancien", scope="work/z", type="work",
                      agent_session=moi)
        verifie("le claim s'ouvre quand même", bsi.est_ouvert(c.sess_id), True)
        verifie("et il ne prétend pas porter l'identité jetée", c.agent_session, None)
        verifie("la lecture tient", len(bsi.ouverts()), 1)
        verifie("personne n'y est retrouvé par identité", bsi.de_la_session(moi), [])
        verifie("la fermeture passe comme avant",
                isinstance(bsi.ferme(c.sess_id, par=autre), int), True)

        verifie("une colonne inconnue n'existe pas",
                depot.colonne_existe("claims", "n_existe_pas"), False)
        verifie("une table inconnue non plus",
                depot.colonne_existe("table_fantome", "sess_id"), False)
        verifie("une colonne réelle existe", depot.colonne_existe("claims", "scope"), True)


def client_d_une_session() -> None:
    print("\nUN CLAIM DIT D'OÙ SA SESSION EST LANCÉE —\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-client-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA_IDENTITE.replace("agent_session TEXT)", "agent_session TEXT, client TEXT)"))
        bsi = BSI(depot)
        verifie("la base porte le client", bsi.porte_client, True)
        c = bsi.ouvre("sess-20261218-0100-explore", scope="explore", agent_session="cccc3333", client="codex")
        verifie("le claim rendu dit son client", c.client, "codex")
        bsi.ouvre("sess-20261218-0101-work-x", scope="work/x", type="work", agent_session="aaaa1111",
                  client="claude-code")
        d = bsi.ouvre("sess-20261218-0102-work-y", scope="work/y", type="work")
        verifie("ouvert hors agent : pas de client", d.client, None)
        verifie("un client vide n'est pas écrit",
                bsi.ouvre("sess-20261218-0103-work-z", scope="work/z", type="work", client="").client, None)
        verifie("le client remonte dans la lecture",
                {c.sess_id[-9:]: c.client for c in bsi.ouverts()},
                {"0-explore": "codex", "01-work-x": "claude-code", "02-work-y": None, "03-work-z": None})
        verifie("et l'identité avec lui", bsi.de_la_session("cccc3333")[0].client, "codex")
        verifie("la base le garde",
                depot.query_one("SELECT client FROM claims WHERE sess_id = %s",
                                ("sess-20261218-0100-explore",))["client"], "codex")
        verifie("rouvrir un claim ouvert rend le sien, pas celui qu'on redemande",
                bsi.ouvre("sess-20261218-0100-explore", scope="explore", client="autre").client, "codex")

    # Une base qui a l'identité, pas encore le client : la prod avant son ALTER, un fork.
    with tempfile.TemporaryDirectory(prefix="core-bsi-sans-client-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA_IDENTITE)
        bsi = BSI(depot)
        verifie("sans la colonne, la base le dit", bsi.porte_client, False)
        c = bsi.ouvre("sess-20261218-0110-work-a", scope="work/a", type="work", agent_session="moi", client="codex")
        verifie("le claim s'ouvre quand même", bsi.est_ouvert(c.sess_id), True)
        verifie("il ne prétend pas porter le client jeté", c.client, None)
        verifie("son identité, elle, est gardée", c.agent_session, "moi")
        verifie("la lecture tient, sans client", [(x.agent_session, x.client) for x in bsi.ouverts()], [("moi", None)])


def rattachement() -> None:
    print("\nUNE SESSION REPARQUÉE REPREND SON CLAIM —\n")
    ancienne, nouvelle, tierce = "aaaa1111-avant", "bbbb2222-apres", "claude-autre"

    with tempfile.TemporaryDirectory(prefix="core-bsi-rattache-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA_IDENTITE)
        bsi = BSI(depot)

        # ── L'incident du 27/09 ─────────────────────────────────────────────
        # Parquée puis reprise, la session porte une identité neuve ; son claim
        # porte l'ancienne, et la fermeture le refuse comme « d'une autre ».
        bsi.ouvre("sess-20260101-2257-pilote-brain", scope="pilote/brain",
                  type="pilote", zone="kernel", agent_session=ancienne)
        bsi.ouvre("sess-20260927-0900-autre", scope="work/x", type="work",
                  agent_session=tierce)
        refuse("avant : sa propre fermeture est refusée (l'incident du 27/09)",
               lambda: bsi.ferme("sess-20260101-2257-pilote-brain", par=nouvelle),
               ClaimDUneAutreSession)

        verifie("le rattachement rend le claim déplacé",
                bsi.rattache([ancienne], nouvelle), ["sess-20260101-2257-pilote-brain"])
        verifie("la session retrouve son claim",
                [c.sess_id for c in bsi.de_la_session(nouvelle)],
                ["sess-20260101-2257-pilote-brain"])
        verifie("l'ancienne identité n'en porte plus", bsi.de_la_session(ancienne), [])
        verifie("le claim d'une TIERCE session n'a pas bougé",
                [c.sess_id for c in bsi.de_la_session(tierce)], ["sess-20260927-0900-autre"])
        verifie("rejoué, il ne déplace plus rien", bsi.rattache([ancienne], nouvelle), [])
        verifie("après : la session ferme son claim",
                isinstance(bsi.ferme("sess-20260101-2257-pilote-brain", par=nouvelle), int), True)

        # Un claim FERMÉ n'est jamais réécrit : c'est de l'historique.
        bsi.ouvre("sess-20260927-1000-ferme", scope="work/y", type="work",
                  agent_session=ancienne)
        bsi.ferme("sess-20260927-1000-ferme", par=ancienne)
        verifie("un claim fermé ne change pas de porteur", bsi.rattache([ancienne], nouvelle), [])
        ligne = depot.query_one("SELECT agent_session FROM claims WHERE sess_id = %s",
                                ("sess-20260927-1000-ferme",))
        verifie("… et garde son identité d'origine", ligne["agent_session"], ancienne)

        verifie("sans ancienne identité, rien", bsi.rattache([], nouvelle), [])
        verifie("sans nouvelle identité, rien", bsi.rattache([ancienne], ""), [])
        verifie("l'identité courante n'est pas une ancienne d'elle-même",
                bsi.rattache([nouvelle], nouvelle), [])

    with tempfile.TemporaryDirectory(prefix="core-bsi-rattache-sans-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        verifie("une base sans la colonne ne rattache rien",
                BSI(depot).rattache([ancienne], nouvelle), [])


def horloge_utc() -> None:
    print("\nL'HORLOGE DU CORE EST EN UTC — aucune requête n'appelle NOW() —\n")
    # `perimes()` comparait `expires_at` (UTC) à `NOW()` — l'heure LOCALE du
    # serveur sur Dolt : +2 h en été, mesuré le 27/09. Un claim expiré depuis 1 h
    # y passait pour expiré depuis 3 h. Les tests ne pouvaient pas le voir : ils
    # tournent sur SQLite, où `NOW()` se traduit en `datetime('now')`, déjà UTC.
    # D'où ce garde sur le CODE, pas sur un comportement : aucune chaîne du CORE
    # hors docstring ne porte `NOW()`. Par `ast`, pas par regex sur le texte —
    # les docstrings qui racontent l'incident ne comptent pas.
    import ast
    import re
    fautes = []
    for f in sorted((Path(__file__).resolve().parent).glob("*.py")):
        if f.name.startswith("test") or f.name in ("persistance.py", "__init__.py"):
            continue   # persistance.py TRADUIT `NOW()` : c'est son métier de le nommer
        arbre = ast.parse(f.read_text(encoding="utf-8"))
        docstrings = {id(n.body[0].value) for n in ast.walk(arbre)
                      if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef,
                                        ast.AsyncFunctionDef))
                      and n.body and isinstance(n.body[0], ast.Expr)
                      and isinstance(n.body[0].value, ast.Constant)}
        for n in ast.walk(arbre):
            if (isinstance(n, ast.Constant) and isinstance(n.value, str)
                    and id(n) not in docstrings and re.search(r"\bNOW\(\)", n.value)):
                fautes.append(f"{f.name}:{n.lineno}")
    verifie("aucune requête du CORE n'appelle NOW() — l'horloge est UTC_TIMESTAMP()",
            fautes, [])


def regle_partagee() -> None:
    print("\nLA RÈGLE, SANS BASE — celle que la route HTTP appelle aussi\n")
    verifie("deux identités différentes : une autre session",
            autre_session("claude-a", "claude-b"), True)
    verifie("la même identité : pas une autre", autre_session("claude-a", "claude-a"), False)
    verifie("sans demandeur : jamais une autre", autre_session("claude-a", None), False)
    verifie("claim sans identité : jamais une autre", autre_session(None, "claude-b"), False)
    verifie("identité vide : comme absente", autre_session("", "claude-b"), False)
    verifie("demandeur vide : comme absent", autre_session("claude-a", ""), False)


def reseau() -> None:
    """Le verrou regarde le RÉSEAU quand l'instance le lui donne — BRAIN-078.

    Le laptop ouvre ses claims sur sa branche de la base du fixe. Sans la
    source du réseau, chaque machine ne voyait que sa base : les deux pouvaient
    ouvrir le même scope noyau en même temps."""
    print("\nLE VERROU DU RÉSEAU\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-reseau-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        # Le claim noyau que le LAPTOP a ouvert, vu sur sa branche.
        laptop = {"sess_id": "sess-20260929-1500-brain-kernel.laptop", "scope": "brain",
                  "type": "brain", "zone": "kernel", "opened_at": None,
                  "expires_at": None, "project": "brain"}
        seul = BSI(depot)
        verifie("sans la source du réseau, le scope paraît libre",
                seul.conflit("brain/kernel", zone="kernel"), None)
        bsi = BSI(depot, ouverts_du_reseau=lambda: [laptop])
        verifie("avec elle, le claim du laptop BLOQUE le scope noyau",
                getattr(bsi.conflit("brain/kernel", zone="kernel"), "sess_id", None),
                laptop["sess_id"])
        refuse("et `ouvre` refuse — la même garde que sur une seule machine",
               lambda: bsi.ouvre("sess-20260929-1501-brain-kernel", scope="brain/kernel",
                                 type="brain", zone="kernel"),
               ConflitDeScope)
        verifie("hors noyau, le recouvrement se VOIT sans bloquer",
                [c.sess_id for c in bsi.recouvrements("brain")], [laptop["sess_id"]])
        verifie("`ouverts()` reste ce dépôt — la fermeture n'en dépend pas",
                bsi.ouverts(), [])


def signaux() -> None:
    print("\nLES SIGNAUX — lus par le CORE, l'orphelin avec eux (28/10)\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        depot.execute(SCHEMA_SIGNALS)
        bsi = BSI(depot)
        vivante = "sess-20261028-0805-work-atelier"
        bsi.ouvre(vivante, scope="work/atelier", type="work")
        lignes = [
            ("sig-3", "sess-a", vivante, "INFO", None, "à la session vivante", "pending",
             "2026-10-28 09:00:00"),
            ("sig-1", "sess-a", "prod@desktop", "HANDOFF", "atelier", "à l'instance", "pending",
             "2026-10-28 08:00:00"),
            ("sig-2", "sess-a", "sess-20261027-1200-work-fermee", "BLOCKED_ON", None,
             "à une session fermée", "pending", "2026-10-28 08:30:00"),
            ("sig-4", "sess-a", "sess-20261027-1200-work-fermee", "INFO", None,
             "déjà accusé", "delivered", "2026-10-28 07:00:00"),
        ]
        for l in lignes:
            depot.execute("INSERT INTO signals (sig_id, from_sess, to_sess, type, projet, "
                          "payload, state, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)", l)

        verifie("par défaut : les signaux EN ATTENTE, du plus ancien au plus récent",
                [g.sig_id for g in bsi.signaux()], ["sig-1", "sig-2", "sig-3"])
        verifie("`etat=None` : tous les états",
                [g.sig_id for g in bsi.signaux(etat=None)], ["sig-4", "sig-1", "sig-2", "sig-3"])
        verifie("`pour` filtre les destinataires",
                [g.sig_id for g in bsi.signaux(pour=["prod@desktop", vivante])], ["sig-1", "sig-3"])
        verifie("une liste `pour` VIDE rend une liste vide — jamais « tout »",
                bsi.signaux(pour=[]), [])
        refuse("un état inconnu est refusé — une faute de frappe ne passe pas pour une boîte vide",
               lambda: bsi.signaux(etat="pendng"), ValueError)

        par_id = {g.sig_id: g for g in bsi.signaux(etat=None)}
        verifie("adressé à une session fermée, en attente : orphelin", par_id["sig-2"].orphelin, True)
        verifie("adressé à une session ouverte : pas orphelin", par_id["sig-3"].orphelin, False)
        verifie("adressé à une instance : jamais orphelin", par_id["sig-1"].orphelin, False)
        verifie("déjà accusé : plus orphelin, même si la session est fermée",
                par_id["sig-4"].orphelin, False)
        verifie("les champs passent : de, pour, type, projet, message",
                (par_id["sig-1"].de, par_id["sig-1"].pour, par_id["sig-1"].type,
                 par_id["sig-1"].projet, par_id["sig-1"].message),
                ("sess-a", "prod@desktop", "HANDOFF", "atelier", "à l'instance"))

        verifie("`signal()` rend un signal par son identifiant",
                getattr(bsi.signal("sig-2"), "orphelin", None), True)
        verifie("`signal()` rend None pour un identifiant inconnu", bsi.signal("sig-x"), None)

        # Le réseau : la session du laptop est ouverte sur SA branche, pas dans ce dépôt.
        laptop = "sess-20261028-0900-work-x.laptop"
        depot.execute("INSERT INTO signals (sig_id, from_sess, to_sess, type, state, created_at) "
                      "VALUES (%s, %s, %s, %s, %s, %s)",
                      ("sig-5", "sess-a", laptop, "INFO", "pending", "2026-10-28 09:30:00"))
        verifie("sans le réseau, le signal au laptop paraît orphelin",
                bsi.signal("sig-5").orphelin, True)
        reseau = BSI(depot, ouverts_du_reseau=lambda: [
            {"sess_id": laptop, "scope": "work/x", "type": "work", "zone": "project"}])
        verifie("avec le réseau, il ne l'est pas — la session vit sur le laptop",
                reseau.signal("sig-5").orphelin, False)


def ecrire_un_signal() -> None:
    print("\nÉCRIRE UN SIGNAL — émettre et accuser par le CORE (28/10)\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        depot.execute(SCHEMA_SIGNALS)
        bsi = BSI(depot)
        bsi.ouvre("sess-20261028-1645-pilote-x", scope="pilote/x", type="pilote")
        g = bsi.emettre(de="prod@desktop", pour="sess-20261028-1645-pilote-x", type_="INFO",
                        payload="un message", projet="atelier")
        verifie("émis : relu en attente, avec son émetteur, son type et son projet",
                (g.etat, g.de, g.pour, g.type, g.projet), ("pending", "prod@desktop",
                 "sess-20261028-1645-pilote-x", "INFO", "atelier"))
        verifie("à la seconde, comme UTC_TIMESTAMP() du script : pas de microsecondes",
                str(g.cree_le).find("."), -1)
        verifie("il est dans la boîte du destinataire",
                [x.sig_id for x in bsi.signaux(pour=["sess-20261028-1645-pilote-x"])], [g.sig_id])
        refuse("un type hors de l'énumération est refusé en clair",
               lambda: bsi.emettre(de="a@b", pour="a@b", type_="URGENT", payload="x"), ValueError)
        refuse("un destinataire qui n'a pas la forme est refusé",
               lambda: bsi.emettre(de="a@b", pour="a b; rm", type_="INFO", payload="x"), ValueError)
        refuse("un message vide est refusé",
               lambda: bsi.emettre(de="a@b", pour="a@b", type_="INFO", payload="  "), ValueError)
        accuse = bsi.accuser(g.sig_id)
        verifie("accusé : delivered, avec sa date", (accuse.etat, accuse.livre_le is not None),
                ("delivered", True))
        verifie("accuser deux fois ne change rien", bsi.accuser(g.sig_id).livre_le, accuse.livre_le)
        verifie("un signal qui n'est pas ici : None (il vit peut-être chez un peer)",
                bsi.accuser("sig-ailleurs"), None)


SCHEMA_SIGNAL_ETATS = """
CREATE TABLE signal_etats (
    id INTEGER PRIMARY KEY AUTOINCREMENT, sig_id TEXT NOT NULL, etat TEXT NOT NULL,
    par TEXT NOT NULL, lien TEXT, quand TEXT NOT NULL, UNIQUE (sig_id, etat, par))
"""


def suivre_un_signal() -> None:
    print("\nSUIVRE UN SIGNAL — vu, en cours, traité, par qui (29/10)\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        depot.execute(SCHEMA_SIGNALS)
        bsi = BSI(depot)
        bsi.ouvre("sess-20261029-1300-work-a", scope="work/a", type="work")
        g = bsi.emettre(de="sess-20261029-1300-work-a", pour="prod@desktop", type_="INFO", payload="à tous")
        # Une base pas encore à jour : les signaux se lisent, sans suivi ; marquer le dit.
        verifie("sans la table : lu, aucun suivi", bsi.signal(g.sig_id).suivis, ())
        refuse("sans la table : marquer le dit (pas de suivi perdu en silence)",
               lambda: bsi.marquer(g.sig_id, "vu", "sess-20261029-1300-work-a"), ValueError)
        verifie("sans la table : accuser marche toujours",
                bsi.accuser(g.sig_id, par="sess-20261029-1300-work-a").etat, "delivered")

        depot.execute(SCHEMA_SIGNAL_ETATS)
        bsi = BSI(depot)
        h = bsi.emettre(de="sess-20261029-1300-work-a", pour="prod@desktop", type_="INFO", payload="encore")
        bsi.marquer(h.sig_id, "vu", "sess-20261029-1300-work-b")
        bsi.marquer(h.sig_id, "vu", "sess-20261029-1300-work-b")
        vu = bsi.marquer(h.sig_id, "vu", "sess-20261029-1300-work-c")
        verifie("vu par deux sessions, la même deux fois : deux lignes",
                [(x.etat, x.par) for x in vu.suivis],
                [("vu", "sess-20261029-1300-work-b"), ("vu", "sess-20261029-1300-work-c")])
        verifie("vu n'est pas traité : toujours en attente", vu.etat, "pending")
        bsi.marquer(h.sig_id, "en_cours", "sess-20261029-1300-work-b", lien="atelier#9")
        pris = bsi.marquer(h.sig_id, "en_cours", "sess-20261029-1300-work-b", lien="atelier#1")
        verifie("repris en cours : une ligne, le lien suit",
                [(x.etat, x.lien) for x in pris.suivis if x.etat == "en_cours"], [("en_cours", "atelier#1")])
        fini = bsi.accuser(h.sig_id, par="sess-20261029-1300-work-b")
        verifie("accusé par une session : traité, et par qui",
                [(x.etat, x.par) for x in fini.suivis if x.etat == "traite"],
                [("traite", "sess-20261029-1300-work-b")])
        verifie("accuser deux fois : un seul traité",
                len([x for x in bsi.accuser(h.sig_id, par="sess-20261029-1300-work-c").suivis
                     if x.etat == "traite"]), 1)
        # La course : B a lu `pending`, A accuse, B écrit sur sa lecture périmée (23/12).
        k = bsi.emettre(de="sess-20261029-1300-work-a", pour="prod@desktop", type_="INFO", payload="course")
        perime, tard = bsi.signal(k.sig_id), BSI(depot)
        bsi.accuser(k.sig_id, par="sess-20261029-1300-work-b")
        vraie, lectures = tard.signal, [perime]
        tard.signal = lambda sig_id: lectures.pop() if lectures else vraie(sig_id)
        rendu = tard.accuser(k.sig_id, par="sess-20261029-1300-work-c")
        verifie("le témoin : la lecture périmée a bien été servie", lectures, [])
        verifie("accusé sur une lecture périmée : le premier reste le seul auteur",
                [(x.etat, x.par) for x in rendu.suivis if x.etat == "traite"],
                [("traite", "sess-20261029-1300-work-b")])
        # L'issue de CET appel : vraie pour le seul appel qui a fait la transition,
        # lue dans l'écriture — pas dans l'ordre des appels, ni dans le suivi.
        A, B = "sess-20261029-1300-work-b", "sess-20261029-1300-work-c"
        q = bsi.emettre(de="sess-20261029-1300-work-a", pour="prod@desktop", type_="INFO", payload="issue")
        premier, second, repete = (bsi.accuser_et_dire(q.sig_id, par=A),
                                   bsi.accuser_et_dire(q.sig_id, par=B),
                                   bsi.accuser_et_dire(q.sig_id, par=A))
        verifie("le premier accusé dit qu'il a traité", (premier[0].etat, premier[1]), ("delivered", True))
        verifie("le second, d'un autre : déjà traité, il ne se le dit pas", (second[0].etat, second[1]),
                ("delivered", False))
        verifie("le même auteur qui répète : déjà traité aussi", repete[1], False)
        verifie("… et l'auteur d'origine reste le premier, lisible au suivi",
                [x.par for x in repete[0].suivis if x.etat == "traite"], [A])
        verifie("un signal qui n'est pas ici : ni signal, ni traitement",
                bsi.accuser_et_dire("sig-ailleurs", par=A), (None, False))
        r = bsi.emettre(de="sess-20261029-1300-work-a", pour="prod@desktop", type_="INFO", payload="sans auteur")
        verifie("sans auteur nommé, l'issue se dit quand même : traité, puis déjà traité",
                [bsi.accuser_et_dire(r.sig_id)[1], bsi.accuser_et_dire(r.sig_id)[1]], [True, False])
        # Devancé entre la lecture et l'écriture : la lecture dit « en attente », l'écriture
        # ne touche rien. L'issue suit l'écriture.
        t = bsi.emettre(de="sess-20261029-1300-work-a", pour="prod@desktop", type_="INFO", payload="devancé")
        perime, tard = bsi.signal(t.sig_id), BSI(depot)
        bsi.accuser(t.sig_id, par=A)
        vraie, lectures = tard.signal, [perime]
        tard.signal = lambda sig_id: lectures.pop() if lectures else vraie(sig_id)
        devance = tard.accuser_et_dire(t.sig_id, par=B)
        verifie("le témoin : la lecture périmée a bien été servie", lectures, [])
        verifie("devancé sur une lecture périmée : il ne se dit pas l'auteur du traitement",
                (devance[1], [x.par for x in devance[0].suivis if x.etat == "traite"]), (False, [A]))
        u = bsi.emettre(de="sess-20261029-1300-work-a", pour="prod@desktop", type_="INFO", payload="dedans, dit")
        with depot.session_dediee() as session, session.transaction():
            dit_dedans = BSI(session).accuser_et_dire(u.sig_id, par=A)[1]
        verifie("dans une transaction déjà ouverte, l'issue se dit de la même façon",
                (dit_dedans, bsi.accuser_et_dire(u.sig_id, par=B)[1]), (True, False))
        # L'état et son auteur passent ensemble, ou pas du tout (rejeu d'une relecture, 23/12) :
        # l'inscription de l'auteur échoue → le signal ne doit PAS rester accusé sans auteur.
        m = bsi.emettre(de="sess-20261029-1300-work-a", pour="prod@desktop", type_="INFO", payload="refus")
        with sqlite3.connect(Path(tmp) / "b.db") as brut:
            brut.execute("CREATE TRIGGER refus BEFORE INSERT ON signal_etats "
                         "BEGIN SELECT RAISE(ABORT, 'refus simulé'); END")
        refuse("l'auteur ne peut pas s'inscrire : l'accusé échoue, il le dit",
               lambda: bsi.accuser(m.sig_id, par="sess-20261029-1300-work-b"), Exception)
        relu = BSI(Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))).signal(m.sig_id)
        verifie("… et le signal reste en attente, sans auteur : rien n'est passé à moitié",
                (relu.etat, [x.par for x in relu.suivis if x.etat == "traite"]), ("pending", []))
        with sqlite3.connect(Path(tmp) / "b.db") as brut:
            brut.execute("DROP TRIGGER refus")
        repris = bsi.accuser(m.sig_id, par="sess-20261029-1300-work-c")
        verifie("la cause levée, un nouvel accusé le traite, avec son auteur",
                (repris.etat, [x.par for x in repris.suivis if x.etat == "traite"]),
                ("delivered", ["sess-20261029-1300-work-c"]))
        # Depuis une transaction déjà ouverte (un geste de brouillon accuse dans la sienne) :
        # l'accusé s'y inscrit, sans en ouvrir une seconde — et suit le sort du geste entier.
        n = bsi.emettre(de="sess-20261029-1300-work-a", pour="prod@desktop", type_="INFO", payload="dedans")

        class Abandon(Exception):
            pass
        try:
            with depot.session_dediee() as session, session.transaction():
                dedans = BSI(session).accuser(n.sig_id, par="sess-20261029-1300-work-b")
                vu_dedans = (dedans.etat, [x.par for x in dedans.suivis if x.etat == "traite"])
                raise Abandon()
        except Abandon:
            pass
        verifie("accusé dans une transaction ouverte : vu traité, avec son auteur, de l'intérieur",
                vu_dedans, ("delivered", ["sess-20261029-1300-work-b"]))
        apres = bsi.signal(n.sig_id)
        verifie("… la transaction annulée, l'accusé l'est avec elle : ni état, ni auteur",
                (apres.etat, [x.par for x in apres.suivis if x.etat == "traite"]), ("pending", []))
        with depot.session_dediee() as session, session.transaction():
            BSI(session).accuser(n.sig_id, par="sess-20261029-1300-work-b")
        apres = bsi.signal(n.sig_id)
        verifie("… validée, les deux y sont",
                (apres.etat, [x.par for x in apres.suivis if x.etat == "traite"]),
                ("delivered", ["sess-20261029-1300-work-b"]))
        # L'inscription de l'auteur IGNORÉE sans erreur (contre-essai d'une relecture) : la
        # base ne lève rien et n'écrit rien. Le compte de lignes le voit, des deux entrées.
        def relu(sig_id):
            s = BSI(Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))).signal(sig_id)
            return s.etat, [x.par for x in s.suivis if x.etat == "traite"]
        o = bsi.emettre(de="sess-20261029-1300-work-a", pour="prod@desktop", type_="INFO", payload="ignoré")
        with sqlite3.connect(Path(tmp) / "b.db") as brut:
            brut.execute("CREATE TRIGGER ignore BEFORE INSERT ON signal_etats "
                         "BEGIN SELECT RAISE(IGNORE); END")
        refuse("l'inscription ignorée en silence : l'accusé échoue quand même",
               lambda: bsi.accuser(o.sig_id, par="sess-20261029-1300-work-b"), RuntimeError)
        verifie("… et rien n'est passé à moitié", relu(o.sig_id), ("pending", []))

        def avale_dans_sa_transaction():
            with depot.session_dediee() as session, session.transaction():
                try:
                    BSI(session).accuser(o.sig_id, par="sess-20261029-1300-work-b")
                except RuntimeError:
                    pass                                   # l'appelant avale l'erreur
        refuse("dans la transaction d'un appelant qui avale l'erreur : sa validation est refusée",
               avale_dans_sa_transaction, Exception)
        verifie("… et le signal reste en attente, sans auteur", relu(o.sig_id), ("pending", []))
        with sqlite3.connect(Path(tmp) / "b.db") as brut:
            brut.execute("DROP TRIGGER ignore")
        verifie("le suivi se lit aussi dans la boîte",
                len([s for s in bsi.signaux(etat=None) if s.sig_id == h.sig_id][0].suivis), 4)
        refuse("traité ne se marque pas : il s'accuse",
               lambda: bsi.marquer(h.sig_id, "traite", "sess-20261029-1300-work-b"), ValueError)
        refuse("un auteur qui n'a pas la forme est refusé",
               lambda: bsi.marquer(h.sig_id, "vu", "a b; rm"), ValueError)
        refuse("un lien sur deux lignes est refusé",
               lambda: bsi.marquer(h.sig_id, "en_cours", "a@b", lien="x\ny"), ValueError)
        verifie("un signal qui n'est pas ici : None", bsi.marquer("sig-ailleurs", "vu", "a@b"), None)


class _SessionFaconDolt:
    """Une vraie session SQLite qui se dit Dolt, et qui répond aux verrous nommés à la place du
    serveur : ce que l'accusé DEMANDE et dans quel ORDRE se lit dans `trace`. Elle n'éprouve pas
    Dolt — la course réelle se mesure sur un banc Dolt, pas ici."""

    def __init__(self, vraie, monde) -> None:
        self._vraie, self._monde = vraie, monde
        self.config = SimpleNamespace(backend=monde.backend, base="essai")

    def __getattr__(self, nom):
        return getattr(self._vraie, nom)

    def query_one(self, sql, params=()):
        if "GET_LOCK" in sql:
            self._monde.trace.append((sql, params))
            return self._monde.au_verrou()
        return self._vraie.query_one(sql, params)

    def nettoie(self, sql, params=()):
        self._monde.trace.append((sql, params))
        return self._monde.au_rendu()

    def execute(self, sql, params=()):
        self._monde.trace.append(sql.split()[0])
        return self._vraie.execute(sql, params)

    @contextmanager
    def transaction(self):
        with self._vraie.transaction():
            self._monde.trace.append("DEBUT")
            yield self
        self._monde.trace.append("FIN")


class _DepotFaconDolt:
    def __init__(self, depot, *, backend=DOLT) -> None:
        self._depot, self.backend, self.trace = depot, backend, []
        self.au_verrou = lambda: {"pris": 1}
        self.au_rendu = lambda: {"rendu": 1}

    def __getattr__(self, nom):
        return getattr(self._depot, nom)

    @contextmanager
    def session_dediee(self):
        with self._depot.session_dediee() as vraie:
            yield _SessionFaconDolt(vraie, self)


def accuser_sous_verrou_sur_dolt() -> None:
    print("\nACCUSER SUR DOLT — le verrou nommé AVANT la transaction, commun aux deux moteurs (25/12)\n")
    A, B, E = "sess-20261029-1300-work-b", "sess-20261029-1300-work-c", "sess-20261029-1300-work-a"
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        for schema in (SCHEMA, SCHEMA_SIGNALS, SCHEMA_SIGNAL_ETATS):
            depot.execute(schema)
        vrai = BSI(depot)
        vrai.ouvre(E, scope="work/a", type="work")

        def un_signal(texte):
            return vrai.emettre(de=E, pour="prod@desktop", type_="INFO", payload=texte).sig_id

        def auteurs(sig_id):
            return [x.par for x in vrai.signal(sig_id).suivis if x.etat == "traite"]

        verifie("le nom du verrou est celui du moteur Rust, à la lettre", VERROU_DE_L_ACCUSE, "ranvier.ack.")
        monde = _DepotFaconDolt(depot)
        s1 = un_signal("ordre")
        rendu = BSI(monde).accuser_et_dire(s1, par=A)
        prise = ("SELECT GET_LOCK(%s, 0) AS pris", ("ranvier.ack." + s1,))
        verifie("le verrou d'abord et sans attente, puis la transaction, l'écriture, la validation, "
                "et le verrou rendu en dernier",
                monde.trace, [prise, "DEBUT", "UPDATE", "INSERT", "FIN",
                              ("SELECT RELEASE_LOCK(%s) AS rendu", ("ranvier.ack." + s1,))])
        verifie("… et l'accusé est fait, par son auteur", ((rendu[0].etat, rendu[1]), auteurs(s1)),
                (("delivered", True), [A]))

        for nom, reponse, tenu in (("0", {"pris": 0}, True), ("NULL", {"pris": None}, False),
                                   ("aucune ligne", None, False), ("une autre valeur", {"pris": 2}, False),
                                   ("un booléen faux", {"pris": False}, False), ("un texte", {"pris": "0"}, False),
                                   ("un booléen vrai", {"pris": True}, False), ("un flottant 1.0", {"pris": 1.0}, False),
                                   ("un flottant 0.0", {"pris": 0.0}, False), ("un texte 1", {"pris": "1"}, False),
                                   ("une ligne sans la colonne", {}, False)):
            monde, s2 = _DepotFaconDolt(depot), un_signal("tenu " + nom)
            monde.au_verrou = lambda reponse=reponse: reponse
            refuse(f"verrou tenu ailleurs ({nom}) : l'accusé le dit", lambda: BSI(monde).accuser_et_dire(s2, par=B),
                   AccuseOccupe)
            try:
                BSI(monde).accuser_et_dire(s2, par=B)
            except AccuseOccupe as exc:
                dit = (exc.tenu, exc.rien_ecrit)
            else:
                dit = "aucun refus"
            verifie(f"… ({nom}) « tenu par un autre » seulement sur un 0 du serveur ; rien écrit dans tous les cas",
                    dit, (tenu, True))
            verifie(f"… ({nom}) rien n'est écrit, aucune transaction ouverte, aucun verrou rendu",
                    (vrai.signal(s2).etat, auteurs(s2), [t for t in monde.trace if not isinstance(t, tuple)],
                     sum("RELEASE_LOCK" in t[0] for t in monde.trace if isinstance(t, tuple))),
                    ("pending", [], [], 0))
        verifie("l'incident dit que rien n'est écrit", AccuseOccupe("sig-x").rien_ecrit, True)
        verifie("… sans certitude, il n'affirme pas qu'un autre traite le signal : il ne le sait pas",
                ([mot for mot in ("autre", "en cours", "traite") if mot in str(AccuseOccupe("sig-x"))],
                 AccuseOccupe("sig-x").tenu), ([], False))
        verifie("… « tenu » ne se dit que par un vrai strict",
                [AccuseOccupe("sig-x", tenu=v).tenu for v in (True, 1, "oui", None)], [True, False, False, False])

        # Le verrou ne se rend pas (0, NULL, aucune ligne) : après la validation, l'accusé reste fait.
        for nom, reponse in (("0", {"rendu": 0}), ("NULL", {"rendu": None}), ("aucune ligne", None)):
            monde, s7 = _DepotFaconDolt(depot), un_signal("non rendu " + nom)
            monde.au_rendu = lambda reponse=reponse: reponse
            fait = BSI(monde).accuser_et_dire(s7, par=A)
            verifie(f"verrou non rendu ({nom}) : l'accusé validé reste fait, par son auteur, sans erreur",
                    ((fait[0].etat, fait[1]), auteurs(s7)), (("delivered", True), [A]))

        # B a lu « en attente », A valide avant que B n'obtienne le verrou : B ouvre sa transaction
        # APRÈS, ne touche rien, ne se dit pas auteur.
        monde, s3 = _DepotFaconDolt(depot), un_signal("devancé")

        def a_passe_avant():
            vrai.accuser(s3, par=A)
            return {"pris": 1}
        monde.au_verrou = a_passe_avant
        devance = BSI(monde).accuser_et_dire(s3, par=B)
        verifie("devancé avant le verrou : déjà traité, l'auteur reste le premier, le verrou est rendu",
                ((devance[0].etat, devance[1]), auteurs(s3), "RELEASE_LOCK" in monde.trace[-1][0]),
                (("delivered", False), [A], True))

        # L'écriture tombe sous le verrou : il est rendu quand même, et rien ne reste.
        monde, s4 = _DepotFaconDolt(depot), un_signal("échec")
        with sqlite3.connect(Path(tmp) / "b.db") as brut:
            brut.execute("CREATE TRIGGER refus BEFORE INSERT ON signal_etats "
                         "BEGIN SELECT RAISE(ABORT, 'refus simulé'); END")
        refuse("l'écriture échoue sous le verrou : l'erreur remonte",
               lambda: BSI(monde).accuser_et_dire(s4, par=A), Exception)
        verifie("… le verrou est rendu, le signal reste en attente",
                ("RELEASE_LOCK" in monde.trace[-1][0], vrai.signal(s4).etat), (True, "pending"))
        with sqlite3.connect(Path(tmp) / "b.db") as brut:
            brut.execute("DROP TRIGGER refus")

        # Hors de Dolt, et dans une transaction déjà ouverte : aucun verrou nommé.
        monde, s5 = _DepotFaconDolt(depot, backend=SQLITE), un_signal("sqlite")
        BSI(monde).accuser_et_dire(s5, par=A)
        verifie("sur SQLite : aucun verrou nommé demandé", [t for t in monde.trace if isinstance(t, tuple)], [])
        monde, s6 = _DepotFaconDolt(depot), un_signal("dedans")
        with monde.session_dediee() as session, session.transaction():
            dedans = BSI(session).accuser_et_dire(s6, par=A)[1]
        verifie("dans une transaction déjà ouverte : ni verrou repris, ni seconde transaction",
                (dedans, [t for t in monde.trace if isinstance(t, tuple)], monde.trace.count("DEBUT")),
                (True, [], 1))


def signaux_d_un_claim_rouvert() -> None:
    print("\nROUVRIR UN CLAIM EMPORTE SES SIGNAUX — repris par le nouveau (29/10)\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        depot.execute(SCHEMA_SIGNALS)
        depot.execute("ALTER TABLE claims ADD COLUMN agent_session TEXT")
        bsi = BSI(depot)
        bsi.ouvre("sess-20261025-1313-work-site", scope="work/site", type="work", agent_session="agent-s")
        bsi.ouvre("sess-20261029-1300-work-autre", scope="work/autre", type="work", agent_session="agent-a")
        g = bsi.emettre(de="a@b", pour="sess-20261025-1313-work-site", type_="INFO", payload="avant")
        h = bsi.emettre(de="a@b", pour="sess-20261029-1300-work-autre", type_="INFO", payload="autre")
        bsi.ferme("sess-20261025-1313-work-site", resultat="rouvert sous le pilote")
        bsi.ferme("sess-20261029-1300-work-autre", resultat="fini")
        verifie("fermé, sans successeur : orphelin", bsi.signal(g.sig_id).orphelin, True)
        bsi.ouvre("sess-20261029-1442-work-site", scope="work/site", type="work", agent_session="agent-s")
        repris = bsi.signal(g.sig_id)
        verifie("rouvert par la même session : plus orphelin, repris par le nouveau",
                (repris.orphelin, repris.repris_par), (False, "sess-20261029-1442-work-site"))
        verifie("une autre session fermée reste orpheline", bsi.signal(h.sig_id).orphelin, True)
        verifie("les anciens claims de la session", bsi.anciens_de_la_session("agent-s"),
                ["sess-20261025-1313-work-site"])
        verifie("une session inconnue : rien", bsi.anciens_de_la_session("agent-x"), [])


def reouverture() -> None:
    print("\nROUVRIR UN CLAIM FERMÉ EST REFUSÉ — rien ne s'efface (29/10)\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA)
        bsi = BSI(depot)
        sid = "sess-20261029-0100-pilote-atelier"

        bsi.ouvre(sid, scope="pilote/atelier", type="pilote")
        verifie("rouvrir un claim OUVERT rend le même, sans erreur",
                bsi.ouvre(sid, scope="pilote/atelier").sess_id, sid)
        verifie("un claim ouvert n'est pas « déjà utilisé »", bsi.deja_utilise(sid), None)

        bsi.ferme(sid, resultat="fini")
        avant = depot.query_one("SELECT closed_at, result FROM claims WHERE sess_id = %s", (sid,))
        refuse("rouvrir un claim FERMÉ est refusé",
               lambda: bsi.ouvre(sid, scope="pilote/atelier"), IdentifiantDejaUtilise)
        apres = depot.query_one("SELECT closed_at, result, status FROM claims WHERE sess_id = %s",
                                (sid,))
        verifie("et la ligne fermée est intacte : date, résultat, statut",
                (apres["closed_at"], apres["result"], apres["status"]),
                (avant["closed_at"], avant["result"], "closed"))
        refus = bsi.deja_utilise(sid)
        verifie("le refus dit quand il a été fermé", refus.ferme_le, str(avant["closed_at"]))
        verifie("et comment continuer : --parent vers l'ancien", f"--parent {sid}" in str(refus),
                True)

        # Témoin : un identifiant neuf passe — le refus vise l'identifiant, pas le scope.
        verifie("un NOUVEL identifiant sur le même scope s'ouvre",
                bsi.ouvre("sess-20261029-0700-pilote-atelier", scope="pilote/atelier").sess_id,
                "sess-20261029-0700-pilote-atelier")

        # Archivé par la conciergerie : le rouvrir créerait un doublon qu'elle refuse.
        depot.execute("CREATE TABLE claims_archive AS SELECT * FROM claims WHERE 0")
        depot.execute("INSERT INTO claims_archive SELECT * FROM claims WHERE sess_id = %s", (sid,))
        depot.execute("DELETE FROM claims WHERE sess_id = %s", (sid,))
        refuse("rouvrir un identifiant ARCHIVÉ est refusé aussi",
               lambda: bsi.ouvre(sid, scope="pilote/atelier"), IdentifiantDejaUtilise)
        verifie("le refus dit « archivé »", bsi.deja_utilise(sid).archive, True)


def destinataire_connu() -> None:
    print("\nUN SIGNAL VA À UNE SESSION QUI EXISTE — et on sait qui l'écrit (29/10)\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "b.db"))
        depot.execute(SCHEMA.replace("duration_min INTEGER)", "duration_min INTEGER, agent_session TEXT)"))
        depot.execute(SCHEMA_SIGNALS)
        bsi = BSI(depot)
        bsi.ouvre("sess-20261028-1813-pilote-mon-jeu", scope="pilote/mon-jeu", type="pilote",
                  agent_session="agent-pilote")
        bsi.ouvre("sess-20261028-1900-work-site", scope="work/site", agent_session="agent-site")
        bsi.ferme("sess-20261028-1900-work-site")
        refus = bsi.destinataire_inconnu("pilote")
        verifie("« pilote » n'est pas une session : refusé", refus is not None, True)
        verifie("et le refus propose la session qui y ressemble",
                "sess-20261028-1813-pilote-mon-jeu" in (refus or ""), True)
        refuse("emettre() le refuse aussi, rien n'est écrit",
               lambda: bsi.emettre(de="a@b", pour="pilote", type_="INFO", payload="x"), ValueError)
        verifie("rien n'a été écrit", depot.query_one("SELECT COUNT(*) AS n FROM signals")["n"], 0)
        # Le piège du 29/10 : l'archive garde un vieux claim nommé « pilote » (mai 2026).
        depot.execute("CREATE TABLE claims_archive AS SELECT * FROM claims WHERE 0")
        depot.execute("INSERT INTO claims_archive (sess_id, status) VALUES ('pilote', 'closed')")
        verifie("« pilote » reste refusé, même présent dans l'archive : ce n'est pas un identifiant",
                bsi.destinataire_inconnu("pilote") is not None, True)
        verifie("une instance passe", bsi.destinataire_inconnu("prod@desktop"), None)
        verifie("une session ouverte passe", bsi.destinataire_inconnu("sess-20261028-1813-pilote-mon-jeu"), None)
        verifie("une session fermée passe : son signal se lit encore",
                bsi.destinataire_inconnu("sess-20261028-1900-work-site"), None)
        verifie("sans rien qui ressemble : les sessions ouvertes sont listées",
                "sess-20261028-1813-pilote-mon-jeu" in (bsi.destinataire_inconnu("sess-x-inexistante") or ""), True)
        # Le claim de la session : celui qui signe ce qu'elle émet.
        bsi.ouvre("sess-20261028-2000-work-worker", scope="work/worker", agent_session="agent-pilote")
        verifie("deux claims ouverts pour la même session : le plus ancien, le sien",
                bsi.claim_de_la_session("agent-pilote"), "sess-20261028-1813-pilote-mon-jeu")
        verifie("une session sans claim : None (l'appelant signe au nom de l'instance)",
                bsi.claim_de_la_session("agent-inconnu"), None)
        verifie("sans identité : None", bsi.claim_de_la_session(None), None)


SCHEMA_FERMETURES = """
CREATE TABLE claim_fermetures (
    sess_id TEXT NOT NULL, par TEXT, geste TEXT NOT NULL, quand TEXT NOT NULL,
    PRIMARY KEY (sess_id))
"""
SCHEMA_CLAIMS_BORNES = SCHEMA.replace("result TEXT", "result TEXT CHECK (length(result) <= 64)")


def _base_des_fermetures(tmp: str, *, table: bool = True, schema: str = SCHEMA):
    depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / f"f-{uuid.uuid4().hex}.db"))
    depot.execute(schema)
    depot.execute("ALTER TABLE claims ADD COLUMN agent_session TEXT")
    if table:
        depot.execute(SCHEMA_FERMETURES)
    return depot, BSI(depot)


def _etat(depot, sess_id):
    c = depot.query_one("SELECT status, closed_at, result FROM claims WHERE sess_id = %s", (sess_id,))
    return None if c is None else (c["status"], c["closed_at"], c["result"])


def _lignes(depot, sess_id):
    return [(r["par"], r["geste"]) for r in depot.query(
        "SELECT par, geste FROM claim_fermetures WHERE sess_id = %s", (sess_id,))]


class _ValidationTruquee:
    """Remplace la validation d'une session dédiée, le temps d'un essai."""

    def __init__(self, faux) -> None:
        self.faux, self.vrai = faux, SessionDediee._valide

    def __enter__(self):
        vrai = self.vrai
        faux = self.faux
        SessionDediee._valide = lambda session: faux(session, vrai)

    def __exit__(self, *exc) -> None:
        SessionDediee._valide = self.vrai


def le_plus_ancien_a_egalite() -> None:
    print("\nLE PLUS ANCIEN CLAIM D'UNE SESSION — à date égale, l'identifiant départage (24/12)\n")
    A, B = "sess-20261224-1000-work-a", "sess-20261224-1000-work-b"
    rendus = []
    for ordre in ((A, B), (B, A)):
        with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
            depot, bsi = _base_des_fermetures(tmp)
            for sess in ordre:
                depot.execute("INSERT INTO claims (sess_id, type, scope, status, opened_at, zone, agent_session) "
                              "VALUES (%s, 'work', %s, 'open', '2026-12-24 10:00:00', 'project', 'ident')",
                              (sess, f"work/{sess[-1]}"))
            depot.execute("INSERT INTO claims (sess_id, type, scope, status, opened_at, zone, agent_session) "
                          "VALUES ('sess-ancien', 'work', 'work/vieux', 'closed', '2026-12-23 10:00:00', 'project', 'ident')")
            reprise = bsi.repris_par(["sess-ancien"])
            rendus.append((bsi.claim_de_la_session("ident"), reprise.get("sess-ancien"),
                           bsi.fermer(B, demandeur="ident").auteur))
    verifie("inséré AB ou BA, même date : le même claim est « le sien », celui qui a « repris » l'ancien, "
            "et l'auteur inscrit", rendus, [(A, A, A), (A, A, A)])
    verifie("une date en T…Z se range par son instant, pas par son texte",
            # « T » se range APRÈS l'espace en texte brut : trié par le texte, « y » (08:00) passerait
            # devant « x » (07:00 en T…Z). L'essai d'avant rendait le même résultat des deux façons
            # et ne prouvait rien (relevé par Antigravity).
            [c["sess_id"] for c in sorted([{"sess_id": "y", "opened_at": "2026-12-24 08:00:00"},
                                           {"sess_id": "x", "opened_at": "2026-12-24T07:00:00Z"},
                                           {"sess_id": "z", "opened_at": None}], key=cle_d_anciennete)],
            ["x", "y", "z"])
    verifie("une date aux bords du calendrier, qui déborde en UTC, est illisible — pas une panne — et passe après",
            ([_instant("0001-01-01T00:00:00+01:00"), _instant("9999-12-31T23:59:59-01:00")],
             [c["sess_id"] for c in sorted([{"sess_id": "bord", "opened_at": "0001-01-01T00:00:00+01:00"},
                                            {"sess_id": "lisible", "opened_at": "2026-12-24 08:00:00"}],
                                           key=cle_d_anciennete)]),
            ([None, None], ["lisible", "bord"]))


def rattachement_signe_de_vie() -> None:
    print("\nRATTACHER — un signe de vie, qui écrit l'échéance avec l'identité (24/12)\n")
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_fermetures(tmp)
        for sess, quand in (("sess-r-courte", "2026-01-01 00:00:00"), ("sess-r-longue", "2099-01-01 00:00:00"),
                            ("sess-r-nulle", None)):
            bsi.ouvre(sess, scope=f"work/{sess[-6:]}", type="work", agent_session="avant")
            depot.execute("UPDATE claims SET expires_at = %s WHERE sess_id = %s", (quand, sess))
        verifie("les trois passent à la nouvelle identité", sorted(bsi.rattache(["avant"], "apres")),
                ["sess-r-courte", "sess-r-longue", "sess-r-nulle"])
        lu = {r["sess_id"]: r["expires_at"] for r in depot.query("SELECT sess_id, expires_at FROM claims")}
        maintenant = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        verifie("une échéance passée ou absente repart d'un TTL", (lu["sess-r-courte"] > maintenant,
                                                                   lu["sess-r-nulle"] > maintenant), (True, True))
        verifie("une échéance plus longue ne recule pas, et change quand même d'une seconde",
                lu["sess-r-longue"], "2099-01-01 00:00:01")

        # Entre la lecture et l'écriture du rattachement (trois bancs d'une relecture, 24/12).
        vraie_ecriture = depot.execute

        def intercale(avant_ecriture):
            fait = {"n": 0}

            def ecrit(sql, params=()):
                if sql.startswith("UPDATE claims SET agent_session") and not fait["n"]:
                    fait["n"] = 1
                    avant_ecriture()
                return vraie_ecriture(sql, params)
            return ecrit

        def cas(sess, avant_ecriture):
            bsi.ouvre(sess, scope=f"work/{sess[-6:]}", type="work", agent_session="vieille")
            depot.execute = intercale(avant_ecriture)
            try:
                rendu = bsi.rattache(["vieille"], "neuve")
            finally:
                depot.execute = vraie_ecriture
            return rendu, depot.query_one(
                "SELECT status, agent_session, expires_at FROM claims WHERE sess_id = %s", (sess,))

        rendu, c = cas("sess-i-prolonge", lambda: vraie_ecriture(
            "UPDATE claims SET expires_at = '2030-01-01 00:00:00' WHERE sess_id = 'sess-i-prolonge'"))
        verifie("prolongé entre la lecture et l'écriture : rattaché quand même, et l'échéance ne recule pas",
                (rendu, c["agent_session"], c["expires_at"]), (["sess-i-prolonge"], "neuve", "2030-01-01 00:00:01"))
        rendu, c = cas("sess-i-tiers", lambda: vraie_ecriture(
            "UPDATE claims SET agent_session = 'tiers' WHERE sess_id = 'sess-i-tiers'"))
        verifie("pris par un tiers entre-temps : le tiers n'est pas écrasé, et le claim n'est pas rendu",
                (rendu, c["agent_session"]), ([], "tiers"))
        rendu, c = cas("sess-i-ferme", lambda: vraie_ecriture(
            "UPDATE claims SET status = 'closed' WHERE sess_id = 'sess-i-ferme'"))
        verifie("fermé entre-temps : rien n'est touché, et il n'est pas rendu pour déplacé",
                (rendu, c["status"], c["agent_session"]), ([], "closed", "vieille"))


def fermer_un_claim() -> None:
    print("\nFERMER UN CLAIM — un fait écrit une fois, son issue relue, son geste (24/12)\n")
    A1, A2, B1, C1 = ("sess-20261224-0900-work-a", "sess-20261224-0930-work-a2",
                      "sess-20261224-1000-work-b", "sess-20261224-1100-work-c")
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_fermetures(tmp)
        bsi.ouvre(A1, scope="work/a", type="work", agent_session="ident-a")
        bsi.ouvre(A2, scope="work/a2", type="work", agent_session="ident-a")
        bsi.ouvre(B1, scope="work/b", type="work", agent_session="ident-b")
        depot.execute("UPDATE claims SET opened_at = '2026-12-24 09:00:00' WHERE sess_id = %s", (A1,))
        depot.execute("UPDATE claims SET opened_at = '2026-12-24 09:30:00' WHERE sess_id = %s", (A2,))

        refuse("le claim d'une autre session : refusé", lambda: bsi.fermer(A2, demandeur="ident-b"),
               ClaimDUneAutreSession)
        verifie("… et rien n'est écrit : ouvert, aucune ligne", (_etat(depot, A2)[0], _lignes(depot, A2)),
                ("open", []))
        refuse("une date envoyée n'est pas un champ de fin", lambda: bsi.fermer(A2, champs={"closed_at": None}),
               ValueError)
        refuse("ni un état", lambda: bsi.fermer(A2, champs={"status": "closed"}), ValueError)

        f = bsi.fermer(A2, demandeur="ident-a", champs={"result": "success", "mode": "calme"})
        verifie("fermé : l'issue, l'état relu, le résultat persisté", (f.issue, f.etat, f.resultat),
                (FERME, "closed", "success"))
        verifie("l'auteur : le plus ancien claim ouvert de la session qui demande, lu au registre",
                (f.auteur, f.inscrite), (A1, True))
        verifie("la date rendue est la date persistée, et la ligne porte la même",
                (str(f.ferme_le), depot.query_one(
                    "SELECT quand FROM claim_fermetures WHERE sess_id = %s", (A2,))["quand"]),
                (_etat(depot, A2)[1], _etat(depot, A2)[1]))
        verifie("l'échéance est écrite avec la fermeture, à sa date : un signe de vie concurrent écrit la même "
                "colonne, et Dolt ne fusionne pas deux valeurs différentes",
                depot.query_one("SELECT expires_at FROM claims WHERE sess_id = %s", (A2,))["expires_at"],
                _etat(depot, A2)[1])
        bsi.ouvre("sess-meme-seconde", scope="work/ms", type="work")
        depot.execute("UPDATE claims SET expires_at = %s WHERE sess_id = 'sess-meme-seconde'",
                      ((datetime.now(timezone.utc) + timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S"),))
        import time
        time.sleep(1.0 - datetime.now(timezone.utc).microsecond / 1e6 + 0.02)      # le début de la seconde visée
        avant_ms = depot.query_one("SELECT expires_at FROM claims WHERE sess_id = 'sess-meme-seconde'")["expires_at"]
        ms = bsi.fermer("sess-meme-seconde")
        apres_ms = depot.query_one("SELECT expires_at FROM claims WHERE sess_id = 'sess-meme-seconde'")["expires_at"]
        verifie("une échéance qui tombait à la seconde de la fermeture change quand même (sinon Dolt n'y voit "
                "aucune écriture)", (ms.issue, apres_ms != avant_ms or str(ms.ferme_le) != avant_ms), (FERME, True))
        verifie("un geste de 32 caractères, celui de la ligne", (len(f.geste), _lignes(depot, A2)),
                (32, [(A1, f.geste)]))
        verifie("la durée est calculée, au moins une minute", f.duree_min >= 1, True)
        verifie("les autres champs de fin sont écrits avec l'état", depot.query_one(
            "SELECT mode FROM claims WHERE sess_id = %s", (A2,))["mode"], "calme")

        r = bsi.fermer(A2, demandeur="ident-b", meme_si_autre=True, champs={"result": "autre"})
        verifie("rejouée, par une autre : déjà fermé, même date, même résultat, même auteur, même geste",
                (r.issue, str(r.ferme_le), r.resultat, r.auteur, r.geste),
                (DEJA_FERME, str(f.ferme_le), "success", A1, f.geste))
        verifie("… et une seule ligne", len(_lignes(depot, A2)), 1)
        refuse("fermé, et demandé par une autre session sans la levée : le refus d'abord, pas « déjà fermé »",
               lambda: bsi.fermer(A2, demandeur="ident-b"), ClaimDUneAutreSession)

        seul = bsi.fermer(B1, demandeur="ident-b", duree_min=7)
        verifie("une session qui ferme son seul claim en est l'auteur ; la durée mesurée par elle est gardée",
                (seul.issue, seul.auteur, seul.duree_min), (FERME, B1, 7))
        sans = bsi.fermer(A1)
        verifie("sans identité : fermé, inscrit, sans auteur — jamais le titulaire",
                (sans.issue, sans.auteur, sans.inscrite), (FERME, None, True))

        for etat in ("paused", "waiting_human", "stale", "failed"):
            depot.execute("INSERT INTO claims (sess_id, type, scope, status, opened_at) VALUES "
                          "(%s, 'work', 'work/x', %s, '2026-12-24 08:00:00')", (f"sess-x-{etat}", etat))
            i = bsi.fermer(f"sess-x-{etat}")
            verifie(f"un claim « {etat} » : état incompatible, pas « déjà fermé », rien d'écrit",
                    (i.issue, i.etat, _etat(depot, f"sess-x-{etat}")[0], _lignes(depot, f"sess-x-{etat}")),
                    (ETAT_INCOMPATIBLE, etat, etat, []))
        verifie("un claim qui n'existe pas : absent", bsi.fermer("sess-nulle-part").issue, ABSENT)

        depot.execute("INSERT INTO claims (sess_id, type, scope, status, opened_at) VALUES "
                      "('sess-historique', 'work', 'work/h', 'closed', '2026-01-01 08:00:00')")
        h = bsi.fermer("sess-historique", demandeur="ident-a")
        verifie("fermé avant la table, sans date : déjà fermé, date nulle, auteur inconnu, rien d'inventé",
                (h.issue, h.ferme_le, h.auteur, h.inscrite, _lignes(depot, "sess-historique")),
                (DEJA_FERME, None, None, False, []))

        bsi.ouvre(C1, scope="work/c", type="work", agent_session="ident-c")
        depot.execute("INSERT INTO claim_fermetures (sess_id, par, geste, quand) VALUES "
                      "(%s, 'sess-quelqu-un', 'g', '2026-12-24 11:00:00')", (C1,))
        try:
            bsi.fermer(C1, demandeur="ident-c")
            orpheline = None
        except IncidentDeFermeture as exc:
            orpheline = exc.rien_ecrit
        verifie("une ligne de fermeture sur un claim ouvert : incident, jamais complétée",
                (orpheline, _etat(depot, C1)[0], _lignes(depot, C1)), (True, "open", [("sess-quelqu-un", "g")]))

    # ── Devancée entre la lecture et l'écriture : l'issue vient de la RELECTURE ──
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_fermetures(tmp)
        bsi.ouvre(A1, scope="work/a", type="work", agent_session="ident-a")
        bsi.ouvre(B1, scope="work/b", type="work", agent_session="ident-b")
        autre, vraie = BSI(depot), bsi.claim_de_la_session

        def devance(agent):                    # appelé APRÈS la lecture d'avant, AVANT l'écriture
            auteur = vraie(agent)
            autre.fermer(A1, demandeur="ident-b", meme_si_autre=True, champs={"result": "premier"})
            return auteur
        bsi.claim_de_la_session = devance
        d = bsi.fermer(A1, demandeur="ident-a", champs={"result": "second"})
        verifie("lu ouvert, fermé par un autre avant l'écriture : déjà fermé, l'auteur et le résultat du premier",
                (d.issue, d.auteur, d.resultat, len(_lignes(depot, A1))), (DEJA_FERME, B1, "premier", 1))

        # Rattaché à une autre session entre la lecture des droits et l'écriture.
        bsi.claim_de_la_session = vraie
        bsi.ouvre("sess-rattache", scope="work/rt", type="work", agent_session="ident-r")

        def rattache_a_un_autre(agent):
            depot.execute("UPDATE claims SET agent_session = 'ident-nouvelle' WHERE sess_id = 'sess-rattache'")
            return vraie(agent)
        bsi.claim_de_la_session = rattache_a_un_autre
        refuse("rattaché à une autre session avant l'écriture : refusé selon le NOUVEAU titulaire",
               lambda: bsi.fermer("sess-rattache", demandeur="ident-r"), ClaimDUneAutreSession)
        verifie("… et rien n'est écrit", (_etat(depot, "sess-rattache")[0], _lignes(depot, "sess-rattache")),
                ("open", []))

        # Relectures qui tombent : jamais une exception brute.
        bsi.claim_de_la_session = vraie
        bsi.ouvre("sess-relecture-1", scope="work/r1", type="work")
        lectures, vraie_lecture = {"n": 0}, bsi.fermeture_lue

        def tombe_apres(n):
            def lecture(sess_id, depot=None):
                lectures["n"] += 1
                if lectures["n"] > n:
                    raise OSError("base injoignable")
                return vraie_lecture(sess_id, depot)
            lectures["n"] = 0
            return lecture
        bsi.fermeture_lue = tombe_apres(1)
        try:
            bsi.fermer("sess-relecture-1")
            apres = "aucune erreur"
        except IncidentDeFermeture as exc:
            apres = exc.rien_ecrit
        except OSError:
            apres = "exception brute"
        verifie("validée, puis la relecture tombe : incident « écrite ou non », pas une exception brute",
                (apres, _etat(depot, "sess-relecture-1")[0]), (False, "closed"))
        bsi.ouvre("sess-relecture-2", scope="work/r2", type="work")

        def pause_puis_tombe(agent):
            depot.execute("UPDATE claims SET status = 'paused' WHERE sess_id = 'sess-relecture-2'")
            bsi.fermeture_lue = tombe_apres(0)
            return vraie(agent)
        bsi.fermeture_lue, bsi.claim_de_la_session = vraie_lecture, pause_puis_tombe
        try:
            bsi.fermer("sess-relecture-2", demandeur="ident-x")
            devancee = "aucune erreur"
        except IncidentDeFermeture as exc:
            devancee = exc.rien_ecrit
        except OSError:
            devancee = "exception brute"
        verifie("devancée, puis la relecture tombe : incident « rien n'est écrit », pas une exception brute",
                devancee, True)
        bsi.fermeture_lue = vraie_lecture

        # Mis en pause entre-temps : zéro ligne touchée ne veut pas dire fermé.
        bsi.ouvre(C1, scope="work/c", type="work", agent_session="ident-c")

        def met_en_pause(agent):
            depot.execute("UPDATE claims SET status = 'paused' WHERE sess_id = %s", (C1,))
            return vraie(agent)
        bsi.claim_de_la_session = met_en_pause
        p = bsi.fermer(C1, demandeur="ident-c")
        verifie("lu ouvert, mis en pause avant l'écriture : état incompatible, aucune ligne",
                (p.issue, p.etat, _lignes(depot, C1)), (ETAT_INCOMPATIBLE, "paused", []))

        # Une ligne de fermeture apparue entre la lecture et l'écriture : la base refuse la
        # seconde — un incident, pas une faute de l'appelant, et le claim reste ouvert.
        bsi.ouvre(A2, scope="work/a2", type="work", agent_session="ident-a")

        def pose_une_orpheline(agent):
            depot.execute("INSERT INTO claim_fermetures (sess_id, par, geste, quand) VALUES "
                          "(%s, NULL, 'intrus', '2026-12-24 11:00:00')", (A2,))
            return vraie(agent)
        bsi.claim_de_la_session = pose_une_orpheline
        try:
            bsi.fermer(A2, demandeur="ident-a")
            apparue = "aucune erreur"
        except IncidentDeFermeture as exc:
            apparue = exc.rien_ecrit
        except EntreeRefusee:
            apparue = "entrée refusée"
        verifie("une ligne de fermeture apparue avant l'écriture : incident, rien d'écrit, claim ouvert",
                (apparue, _etat(depot, A2)[0], _lignes(depot, A2)), (True, "open", [(None, "intrus")]))

        # Une PANNE juste après chaque écriture de la transaction (elle est partie : seule
        # l'annulation fait que rien ne reste), puis à l'ouverture de la connexion : le chemin
        # générique vers « rien n'est écrit ». Le moteur rend ce booléen au client (`rien_ecrit`,
        # `contrat/formes.yml`) : il se prouve ici, sur la base relue, refus par refus.
        bsi.claim_de_la_session = vraie
        vraie_ecriture, vraie_session = SessionDediee.execute, depot.session_dediee
        panne_apres, atteintes = {"ecriture": ""}, []

        def ecriture_en_panne(self, sql, params=()):
            # L'écriture PART, puis la base tombe : la ligne est dans la transaction, et seule
            # son annulation fait que rien ne reste. Une panne levée avant l'écriture ne
            # prouverait pas l'annulation (relevé par le sous-agent de relecture).
            touchees = vraie_ecriture(self, sql, params)
            if sql.lstrip().startswith(panne_apres["ecriture"]):
                atteintes.append((panne_apres["ecriture"], touchees))
                raise OSError("base injoignable pendant l'écriture")
            return touchees

        @contextmanager
        def connexion_en_panne():
            raise OSError("base injoignable à l'ouverture")
            yield                                          # pragma: no cover

        def panne_juste_apres(ecriture):
            def pose():
                panne_apres["ecriture"] = ecriture
                SessionDediee.execute = ecriture_en_panne
            return pose

        for nom, pose, retire in (
                ("juste après l'UPDATE du claim", panne_juste_apres("UPDATE claims SET"),
                 lambda: setattr(SessionDediee, "execute", vraie_ecriture)),
                ("juste après l'inscription de la fermeture", panne_juste_apres("INSERT INTO claim_fermetures"),
                 lambda: setattr(SessionDediee, "execute", vraie_ecriture)),
                ("à l'ouverture de la connexion", lambda: setattr(depot, "session_dediee", connexion_en_panne),
                 lambda: setattr(depot, "session_dediee", vraie_session))):
            sess = f"sess-panne-{uuid.uuid4().hex[:6]}"
            bsi.ouvre(sess, scope="work/panne", type="work", agent_session="ident-a")
            pose()
            try:
                bsi.fermer(sess, demandeur="ident-a", champs={"result": "jamais écrit"})
                panne = "aucune erreur"
            except IncidentDeFermeture as exc:
                panne = exc.rien_ecrit is True             # le booléen, pas un 1 qui lui ressemble
            except OSError:
                panne = "exception brute"
            finally:
                retire()
            verifie(f"une panne {nom} : incident « rien n'est écrit », et la base le montre — "
                    "claim ouvert, sans date ni résultat, aucune ligne de fermeture",
                    (panne, _etat(depot, sess), _lignes(depot, sess)), (True, ("open", None, None), []))
            f = bsi.fermer(sess, demandeur="ident-a", champs={"result": "au rejeu"})
            verifie(f"… et le rejeu, la panne {nom} passée, ferme une fois",
                    (f.issue, _etat(depot, sess)[2], len(_lignes(depot, sess))), (FERME, "au rejeu", 1))
        verifie("les deux pannes d'écriture ont bien été levées APRÈS leur écriture, une fois chacune, "
                "et chaque écriture avait touché UNE ligne",
                atteintes, [("UPDATE claims SET", 1), ("INSERT INTO claim_fermetures", 1)])

        # L'inscription de la fermeture ignorée EN SILENCE par la base (zéro ligne, aucune
        # erreur) : le claim était déjà écrit dans la transaction — tout est annulé.
        bsi.ouvre("sess-inscription-ignoree", scope="work/ii", type="work", agent_session="ident-a")
        with sqlite3.connect(depot.config.chemin) as brut:
            brut.execute("CREATE TRIGGER fermeture_ignoree BEFORE INSERT ON claim_fermetures "
                         "BEGIN SELECT RAISE(IGNORE); END")
        try:
            bsi.fermer("sess-inscription-ignoree", demandeur="ident-a", champs={"result": "jamais écrit"})
            ignoree = "aucune erreur"
        except IncidentDeFermeture as exc:
            ignoree = exc.rien_ecrit is True
        verifie("l'inscription de la fermeture ignorée en silence : incident « rien n'est écrit », "
                "claim ouvert, sans date ni résultat, aucune ligne",
                (ignoree, _etat(depot, "sess-inscription-ignoree"), _lignes(depot, "sess-inscription-ignoree")),
                (True, ("open", None, None), []))
        with sqlite3.connect(depot.config.chemin) as brut:
            brut.execute("DROP TRIGGER fermeture_ignoree")

        # Devancée sans raison lisible : l'écriture ne trouve pas le claim, qui se relit pourtant
        # ouvert, même titulaire, même échéance (reproduit en relecture — la base
        # ignore en silence le passage à « closed »).
        bsi.ouvre("sess-ecriture-ignoree", scope="work/ei", type="work", agent_session="ident-a")
        ligne = depot.query_one("SELECT * FROM claims WHERE sess_id = 'sess-ecriture-ignoree'")
        with sqlite3.connect(depot.config.chemin) as brut:
            brut.execute("CREATE TRIGGER refus BEFORE UPDATE OF status ON claims "
                         "WHEN NEW.status = 'closed' BEGIN SELECT RAISE(IGNORE); END")
        try:
            bsi.fermer("sess-ecriture-ignoree", demandeur="ident-a", si_expire_le=ligne["expires_at"])
            introuvable = "aucune erreur"
        except IncidentDeFermeture as exc:
            introuvable = (exc.rien_ecrit is True, "l'écriture ne l'a pas trouvé" in str(exc))
        verifie("l'écriture ne trouve pas un claim qui se relit ouvert, même titulaire, même échéance : "
                "incident « rien n'est écrit », la ligne entière identique, aucune fermeture",
                (introuvable, depot.query_one("SELECT * FROM claims WHERE sess_id = 'sess-ecriture-ignoree'"),
                 _lignes(depot, "sess-ecriture-ignoree")), ((True, True), ligne, []))
        with sqlite3.connect(depot.config.chemin) as brut:
            brut.execute("DROP TRIGGER refus")
        f = bsi.fermer("sess-ecriture-ignoree", demandeur="ident-a", si_expire_le=ligne["expires_at"])
        verifie("… et la cause levée, le même appel ferme une fois",
                (f.issue, len(_lignes(depot, "sess-ecriture-ignoree"))), (FERME, 1))

    # ── Fermer un périmé qui a donné signe de vie entre le choix et l'écriture ──
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_fermetures(tmp)
        bsi.ouvre(A1, scope="work/a", type="work")
        bsi.ouvre(B1, scope="work/b", type="work")
        lue = depot.query_one("SELECT expires_at FROM claims WHERE sess_id = %s", (A1,))["expires_at"]
        depot.execute("UPDATE claims SET expires_at = '2099-01-01 00:00:00' WHERE sess_id = %s", (A1,))
        v = bsi.fermer(A1, champs={"result": "stale-auto-closed"}, si_expire_le=lue)
        verifie("périmé choisi, puis un signe de vie : encore actif, rien n'est écrit",
                (v.issue, _etat(depot, A1)[0], _lignes(depot, A1)), (ENCORE_ACTIF, "open", []))
        lue_b = depot.query_one("SELECT expires_at FROM claims WHERE sess_id = %s", (B1,))["expires_at"]
        verifie("périmé choisi, échéance inchangée : fermé",
                bsi.fermer(B1, champs={"result": "stale-auto-closed"}, si_expire_le=lue_b).issue, FERME)
        for n, forme in enumerate((lambda d: d.replace(tzinfo=timezone.utc),             # avec fuseau
                                   lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ"),           # texte en T…Z
                                   lambda d: d.astimezone(timezone(timedelta(hours=2))))):  # un autre fuseau
            sess = f"sess-forme-{n}"
            bsi.ouvre(sess, scope=f"work/forme{n}", type="work")
            ecrite = depot.query_one("SELECT expires_at FROM claims WHERE sess_id = %s", (sess,))["expires_at"]
            naive = datetime.strptime(ecrite[:19], "%Y-%m-%d %H:%M:%S")
            dite = forme(naive.replace(tzinfo=timezone.utc)) if n == 2 else forme(naive)
            verifie(f"l'échéance lue, dite sous une autre forme ({type(dite).__name__}, n° {n}) : fermé, "
                    "pas un faux « encore actif »", bsi.fermer(sess, si_expire_le=dite).issue, FERME)
        # Le texte se lit EN ENTIER : un décalage après un espace n'est pas jeté (vu en relecture,
        # Antigravity — `en_utc` tronquait à dix-neuf caractères avant de lire le fuseau).
        for n, (stockee, dite, attendu) in enumerate((
                ("2026-12-24 08:00:00", "2026-12-24 10:00:00+02:00", FERME),          # le même instant
                ("2026-12-24 08:00:00", "2026-12-24 08:00:00+02:00", ENCORE_ACTIF),    # deux heures d'écart
                ("2026-12-24T08:00:00Z", "2026-12-24 08:00:00", FERME),                # stockée en T…Z
                ("2026-12-24 08:00:00", datetime(2026, 12, 24, 8, 0, 0, 999999, tzinfo=timezone.utc), FERME))):
            sess = f"sess-texte-{n}"
            bsi.ouvre(sess, scope=f"work/texte{n}", type="work")
            depot.execute("UPDATE claims SET expires_at = %s WHERE sess_id = %s", (stockee, sess))
            verifie(f"échéance stockée {stockee!r}, dite {str(dite)!r} : {attendu}",
                    (bsi.fermer(sess, si_expire_le=dite).issue,
                     _etat(depot, sess)[0]), (attendu, "closed" if attendu == FERME else "open"))
        refuse("une échéance suivie d'autre chose : refusée, pas tronquée",
               lambda: bsi.fermer(B1, si_expire_le="2026-12-24 08:00:00 n'importe quoi"), ValueError)
        verifie("lire une date : le fuseau après un espace compte", str(_instant("2026-12-24 12:00:00+02:00")),
                "2026-12-24 10:00:00+00:00")
        verifie("ce que Dolt dit d'une valeur trop longue (1105) est un refus de valeur — par sa phrase",
                (_est_un_refus_de_valeur(RuntimeError(1105, "string 'xx' is too large for column 'result'")),
                 _est_un_refus_de_valeur(RuntimeError(1105, "context canceled"))), (True, False))
        verifie("ce qu'on dit d'un refus : les champs et leurs longueurs, rien du texte",
                _refus_dit({"result": "l'essai d'une valeur", "energy": "haute", "n": 3}),
                "la base refuse une valeur envoyée (energy : 5 caractères, result : 20 caractères) — rien n'est écrit")
        verifie("une échéance gardée mais illisible n'est égale à rien, surtout pas à « nulle »",
                (_meme_echeance("hier", None), _meme_echeance(None, None), _meme_echeance("hier", "hier"),
                 _meme_echeance("2026-12-24 08:00:00", "2026-12-24T08:00:00Z")), (False, True, False, True))
        bsi.ouvre("sess-illisible", scope="work/illisible", type="work")
        depot.execute("UPDATE claims SET expires_at = 'hier' WHERE sess_id = 'sess-illisible'")
        verifie("échéance stockée illisible, dite nulle : encore actif — pas fermé comme un claim sans échéance",
                (bsi.fermer("sess-illisible", si_expire_le=None).issue, _etat(depot, "sess-illisible")[0]),
                (ENCORE_ACTIF, "open"))
        refuse("une échéance illisible : refusée, pas comparée", lambda: bsi.fermer(B1, si_expire_le="hier"),
               ValueError)
        depot.execute("INSERT INTO claims (sess_id, type, scope, status, opened_at) VALUES "
                      "('sess-sans-echeance', 'work', 'work/s', 'open', '2026-12-24 08:00:00')")
        verifie("périmé sans échéance écrite, mais une échéance dite : encore actif, rien d'écrit",
                (bsi.fermer("sess-sans-echeance", si_expire_le="2026-12-24 12:00:00").issue,
                 _etat(depot, "sess-sans-echeance")[0]), (ENCORE_ACTIF, "open"))
        verifie("périmé sans échéance écrite, lue nulle : fermé",
                bsi.fermer("sess-sans-echeance", si_expire_le=None).issue, FERME)

        # Un signe de vie ENTRE la lecture d'avant et l'écriture : la condition est dans l'écriture.
        bsi.ouvre("sess-vie-entre", scope="work/vie", type="work")
        lue_v = depot.query_one("SELECT expires_at FROM claims WHERE sess_id = 'sess-vie-entre'")["expires_at"]
        vraie_resolution = bsi.claim_de_la_session

        def signe_de_vie(agent):
            depot.execute("UPDATE claims SET expires_at = '2099-01-01 00:00:00' WHERE sess_id = 'sess-vie-entre'")
            return vraie_resolution(agent)
        bsi.claim_de_la_session = signe_de_vie
        e = bsi.fermer("sess-vie-entre", demandeur="ident-quelconque", si_expire_le=lue_v)
        bsi.claim_de_la_session = vraie_resolution
        verifie("un signe de vie entre la lecture et l'écriture : encore actif, pas un incident, rien d'écrit",
                (e.issue, _etat(depot, "sess-vie-entre")[0], _lignes(depot, "sess-vie-entre")),
                (ENCORE_ACTIF, "open", []))

        # Le refus de la base recopie la valeur refusée : l'erreur rendue ne la porte pas.
        bsi.ouvre("sess-valeur", scope="work/valeur", type="work")
        secret, vraie_ecriture = "l'essai d'" + "s" * 60, SessionDediee.execute

        class DataError(Exception):
            pass

        def refuse_la_valeur(session, sql, params=()):
            raise DataError(f"string '{secret}' is too large for column 'result'")
        SessionDediee.execute = refuse_la_valeur
        try:
            bsi.fermer("sess-valeur", champs={"result": secret})
            dit = "aucune erreur"
        except EntreeRefusee as exc:
            dit = str(exc)
        finally:
            SessionDediee.execute = vraie_ecriture
        verifie("une valeur refusée par la base : dite sans être recopiée",
                ("essai" in dit or "sss" in dit, "result : 70 caractères" in dit, _etat(depot, "sess-valeur")[0]),
                (False, True, "open"))

    # ── La course vraie : même seconde, même résultat, aucun auteur ─────────────
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_fermetures(tmp)
        bsi.ouvre(A1, scope="work/a", type="work")
        issues, erreurs, depart = [], [], threading.Barrier(6)

        def tente():
            try:
                depart.wait()
                issues.append(BSI(depot).fermer(A1, champs={"result": "success"}))
            except Exception as exc:                           # noqa: BLE001
                erreurs.append(exc)
        fils = [threading.Thread(target=tente) for _ in range(6)]
        [f.start() for f in fils]
        [f.join() for f in fils]
        gagnants = [i for i in issues if i.issue == FERME]
        verifie("six fermetures ensemble, sans auteur : une seule dit « fermé », les autres « déjà fermé »",
                (len(gagnants), sorted(i.issue for i in issues).count(DEJA_FERME), erreurs), (1, 5, []))
        verifie("… une seule ligne, et tous relisent le geste du gagnant",
                (len(_lignes(depot, A1)), {i.geste for i in issues}), (1, {gagnants[0].geste}))

    # ── La base refuse une valeur : tout est annulé ─────────────────────────────
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_fermetures(tmp, schema=SCHEMA_CLAIMS_BORNES)
        bsi.ouvre(A1, scope="work/a", type="work")
        refuse("un résultat que la base refuse : entrée refusée, pas un incident",
               lambda: bsi.fermer(A1, champs={"result": "x" * 65}), EntreeRefusee)
        verifie("… le claim reste ouvert, sans ligne", (_etat(depot, A1)[0], _lignes(depot, A1)), ("open", []))
        verifie("… et il se ferme ensuite", bsi.fermer(A1, champs={"result": "court"}).issue, FERME)

    # ── La validation qui ne prouve rien ────────────────────────────────────────
    def incident(fn):
        try:
            return fn().issue
        except IncidentDeFermeture as exc:
            return ("incident", exc.rien_ecrit)

    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_fermetures(tmp)
        for s in (A1, A2, B1, C1):
            bsi.ouvre(s, scope=f"work/{s[-2:]}", type="work")

        def refusee(session, vrai):
            session._annule()
            raise ValidationRefusee("refus joué")
        with _ValidationTruquee(refusee):
            verifie("validation refusée, claim relu ouvert : incident, rien n'est écrit — pas « déjà fermé »",
                    (incident(lambda: bsi.fermer(A1)), _etat(depot, A1)[0], _lignes(depot, A1)),
                    (("incident", True), "open", []))

        def refusee_et_devancee(session, vrai):
            session._annule()
            SessionDediee._valide = vrai
            BSI(depot).fermer(A2, champs={"result": "autre"})
            raise ValidationRefusee("refus joué")
        with _ValidationTruquee(refusee_et_devancee):
            v = bsi.fermer(A2, champs={"result": "moi"})
        verifie("validation refusée, et un autre a fermé : déjà fermé, son résultat", (v.issue, v.resultat),
                (DEJA_FERME, "autre"))

        def ecrite_sans_reponse(session, vrai):
            vrai(session)
            raise IssueInconnue("réponse perdue")
        with _ValidationTruquee(ecrite_sans_reponse):
            e = bsi.fermer(B1)
        verifie("validation sans réponse, mais mon geste y est : fermé, prouvé par le geste",
                (e.issue, _lignes(depot, B1)), (FERME, [(None, e.geste)]))

        def perdue_sans_reponse(session, vrai):
            session._annule()
            raise IssueInconnue("réponse perdue")
        with _ValidationTruquee(perdue_sans_reponse):
            verifie("validation sans réponse, claim relu ouvert : incident, issue inconnue — rien de deviné",
                    incident(lambda: bsi.fermer(C1)), ("incident", False))

        for sess, apres in (("sess-ii-pause", "UPDATE claims SET status = 'paused' WHERE sess_id = %s"),
                            ("sess-ii-absent", "DELETE FROM claims WHERE sess_id = %s")):
            bsi.ouvre(sess, scope=f"work/{sess[-6:]}", type="work")

            def perdue_puis_change(session, vrai, sess=sess, apres=apres):
                session._annule()
                session.ferme()
                depot.execute(apres, (sess,))
                raise IssueInconnue("réponse perdue")
            with _ValidationTruquee(perdue_puis_change):
                verifie(f"validation sans réponse, puis relu autrement que fermé ({sess[8:]}) : incident sans "
                        "issue — ni « absent » ni « état incompatible »", incident(lambda: bsi.fermer(sess)),
                        ("incident", False))

        bsi.ouvre("sess-ii-hors-protocole", scope="work/iihp", type="work")

        def perdue_et_ferme_sans_ligne(session, vrai):
            session._annule()
            session.ferme()
            depot.execute("UPDATE claims SET status = 'closed' WHERE sess_id = 'sess-ii-hors-protocole'")
            raise IssueInconnue("réponse perdue")
        with _ValidationTruquee(perdue_et_ferme_sans_ligne):
            verifie("validation sans réponse, relu fermé SANS aucun geste : pas une preuve (le mien peut encore "
                    "s'inscrire) — incident", incident(lambda: bsi.fermer("sess-ii-hors-protocole")),
                    ("incident", False))

        lectures = {"n": 0}
        vraie_lecture = bsi.fermeture_lue

        def lecture_qui_tombe(sess_id, depot=None):
            lectures["n"] += 1
            if lectures["n"] > 1:
                raise OSError("base injoignable")
            return vraie_lecture(sess_id, depot)
        bsi.fermeture_lue = lecture_qui_tombe
        with _ValidationTruquee(ecrite_sans_reponse):
            verifie("validation sans réponse et relecture impossible : incident, issue inconnue",
                    incident(lambda: bsi.fermer(C1)), ("incident", False))

    # ── Une base sans la table : on ferme, sans auteur ni geste — et on le dit ──
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_fermetures(tmp, table=False)
        bsi.ouvre(A1, scope="work/a", type="work", agent_session="ident-a")
        bsi.ouvre(B1, scope="work/b", type="work", agent_session="ident-b")
        s = bsi.fermer(A1, demandeur="ident-a", champs={"result": "success"})
        verifie("sans la table : fermé, non inscrit, sans auteur ni geste",
                (s.issue, s.inscrite, s.auteur, s.geste, _etat(depot, A1)[0]),
                (FERME, False, None, None, "closed"))
        verifie("sans la table : rejouée, déjà fermé", bsi.fermer(A1, demandeur="ident-a").issue, DEJA_FERME)

        def ecrite_sans_reponse(session, vrai):
            vrai(session)
            raise IssueInconnue("réponse perdue")
        with _ValidationTruquee(ecrite_sans_reponse):
            verifie("sans la table, validation sans réponse : aucune preuve possible, incident — pas « fermé »",
                    incident(lambda: bsi.fermer(B1, demandeur="ident-b")), ("incident", False))


SCHEMA_CLES = """
CREATE TABLE signal_cles (
    cle TEXT NOT NULL, sig_id TEXT NOT NULL, contenu TEXT NOT NULL, geste TEXT NOT NULL,
    quand TEXT NOT NULL, PRIMARY KEY (cle))
"""
# SQLite ne borne pas un texte : la borne du message est jouée par un CHECK, que la base refuse
# par une IntegrityError — ce que `_est_un_refus_de_valeur` reconnaît.
SCHEMA_SIGNALS_BORNES = SCHEMA_SIGNALS.replace("payload TEXT", "payload TEXT CHECK (length(payload) <= 200)")


def _base_des_publications(tmp: str, *, table: bool = True, signaux: str = SCHEMA_SIGNALS):
    depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / f"p-{uuid.uuid4().hex}.db"))
    depot.execute(SCHEMA)
    depot.execute(signaux)
    if table:
        depot.execute(SCHEMA_CLES)
    bsi = BSI(depot)
    for sess in ("sess-20261224-1700-work-dest", "sess-20261224-1701-work-autre"):
        bsi.ouvre(sess, scope=f"work/{sess[-4:]}", type="work")
    return depot, bsi


def rappeler_sous_une_cle() -> None:
    """Le rappel d'un signal sous la clé de l'appelant (`bsi.signal.rappel-une-fois`) : ce que le
    CORE en porte — l'intention gardée, le mot, le texte, et la publication. La porte (le moteur)
    établit l'émetteur, lit l'origine et dérive le reste."""
    print("\nRAPPELER SOUS UNE CLÉ — l'intention, le mot, le texte, le rejeu (25/12)\n")
    import sys as _sys
    DEST, R = "sess-20261224-1700-work-dest", "owner@desktop"
    O1, O2 = "sig-20261225-170000-aaaaaaaaaaaa", "sig-20261225-170001-bbbbbbbbbbbb"

    def compte(depot):
        return (depot.query_one("SELECT COUNT(*) AS n FROM signals")["n"],
                depot.query_one("SELECT COUNT(*) AS n FROM signal_cles")["n"])

    def rappel(bsi, origine, mot, cle, message="un message", **plus):
        mot = mot_d_un_rappel(mot)
        return bsi.publier(**{**dict(de=R, pour=DEST, type_="INFO", projet="myeline",
                                     payload=texte_d_un_rappel(origine, mot, message)), **plus},
                           cle=cle, rappel=(origine, mot))

    # ── Les bords : la liste écrite est celle de str.strip, sur toutes les valeurs scalaires ──
    de_python = "".join(chr(c) for c in range(_sys.maxunicode + 1) if chr(c).isspace())
    verifie("les vingt-neuf caractères de bord sont ceux que str.strip retire — toutes les valeurs comparées",
            (len(BORDS_D_UN_RAPPEL), sorted(BORDS_D_UN_RAPPEL) == sorted(de_python)), (29, True))

    # ── Le mot ──
    verifie("le mot : absent ou None, la chaîne vide ; rogné de ses bords, rien de normalisé à l'intérieur",
            (mot_d_un_rappel(None), mot_d_un_rappel(""), mot_d_un_rappel("\x1c\u00a0 à  reprendre\u3000\x1f")),
            ("", "", "à  reprendre"))
    verifie("le mot borné APRÈS le retrait des bords : 500 points de code passent, même bordés",
            len(mot_d_un_rappel("\x1c" + "é" * 500 + "\n")), 500)
    for nom, mot in (("501 points de code", "é" * 501), ("une fin de ligne à l'intérieur", "a\nb"),
                     ("un nombre", 7), ("zéro", 0), ("faux", False), ("une liste", ["a"])):
        refuse(f"le mot refusé avant toute écriture : {nom}", lambda mot=mot: mot_d_un_rappel(mot), MotDeRappelRefuse)

    # ── Le texte, à l'octet ──
    verifie("le texte sans mot ni message : la flèche U+21BB, des espaces U+0020, rien d'autre",
            texte_d_un_rappel(O1, "", None).encode("utf-8"),
            b"\xe2\x86\xbb rappel de " + O1.encode() + " : à reprendre".encode("utf-8"))
    verifie("avec un mot : U+0020, U+2014, U+0020, le mot ; avec un message : U+000A, « > », U+0020, le message",
            texte_d_un_rappel(O1, "vite", "relis la PR 12"),
            f"\u21bb rappel de {O1} : à reprendre \u2014 vite\n> relis la PR 12")
    verifie("le message cité : rogné PUIS aplati — seul U+000A devient une espace, les autres restent",
            texte_d_un_rappel(O1, "", "\x1d\n ligne 1\nligne\t2\r\n \u2028"),
            f"\u21bb rappel de {O1} : à reprendre\n> ligne 1 ligne\t2")
    verifie("… un retour chariot à l'INTÉRIEUR du message reste tel quel",
            texte_d_un_rappel(O1, "", "a\r\nb"), f"\u21bb rappel de {O1} : à reprendre\n> a\r b")
    verifie("le message cité : 300 points de code tels quels, U+2026 seulement au-delà",
            (texte_d_un_rappel(O1, "", "é" * 300).endswith("> " + "é" * 300),
             texte_d_un_rappel(O1, "", "é" * 301).endswith("> " + "é" * 300 + "\u2026")), (True, True))
    verifie("un message d'origine fait de bords seulement : pas de ligne de citation",
            texte_d_un_rappel(O1, "mot", " \n\x1f"), f"\u21bb rappel de {O1} : à reprendre \u2014 mot")

    # ── L'intention : quatre éléments, jamais l'écriture d'une émission ──
    import hashlib as _hashlib
    verifie("l'intention d'un rappel : sha256 du JSON compact [\"rappel\", origine, mot, de], accents non échappés",
            empreinte_du_rappel(O1, "à voir", R),
            _hashlib.sha256(('["rappel","' + O1 + '","à voir","' + R + '"]').encode("utf-8")).hexdigest())
    verifie("… et jamais celle d'une émission, même si les cinq champs d'une émission valaient ces mots",
            empreinte_du_rappel(O1, "", R) == empreinte_du_contenu(R, DEST, "INFO", "myeline", texte_d_un_rappel(O1, "", "un message")),
            False)

    # ── Les vecteurs de l'AUTRE moteur : ce que le second moteur écrit, ce moteur l'écrit à l'octet ──
    # L'EXTRACTION est celle du pilote de ce moteur : ce que son code Rust
    # a écrit, relu dans sa base, recalculé de son côté en JavaScript. La MESURE Python est celle
    # de cet essai : ces mêmes entrées dans les fonctions du CORE, comparées à ses sorties.
    import hashlib as _h
    fichier = Path(__file__).parent / "temoins" / "rappel-vecteurs-second-moteur.json"
    vecteurs = json.loads(fichier.read_text(encoding="utf-8"))
    verifie("le fichier des vecteurs est celui qui a été remis (empreinte, nombre)",
            (_h.sha256(fichier.read_bytes()).hexdigest(), len(vecteurs)),
            ("d1a777a5ff99fd3df2b50355206e52393289df50f0f79040c6be219e995e41c2", 54))
    ecarts, publies, refus = [], 0, 0
    for v in vecteurs:
        try:
            mot = mot_d_un_rappel(v.get("mot"))
        except MotDeRappelRefuse:
            mot = None
        if "texte" in v:
            publies += 1
            if mot is None or (texte_d_un_rappel(v["origine"], mot, v.get("message")),
                               empreinte_du_rappel(v["origine"], mot, v["de"])) != (v["texte"], v["empreinte"]):
                ecarts.append(v["nom"])
        else:
            refus += 1
            if mot is not None or v.get("rien_ecrit") is not True:
                ecarts.append(v["nom"])
    verifie("les vecteurs du second moteur : même texte et même intention à l'octet pour chaque rappel publié, "
            "même refus pour chaque mot refusé — aucun écart",
            (ecarts, publies, refus), ([], 48, 6))

    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_publications(tmp)
        p = rappel(bsi, O1, " vite ", "cle-1")
        ligne = depot.query_one("SELECT * FROM signal_cles")
        verifie("un rappel sous une clé : publié, garanti par la clé, le texte du rappel, en attente",
                (p.issue, p.garantie, p.signal.etat, p.signal.message, p.signal.de, compte(depot)),
                (PUBLIE, "cle", "pending", texte_d_un_rappel(O1, "vite", "un message"), R, (1, 1)))
        verifie("la ligne gardée porte l'INTENTION du rappel (mot rogné), pas l'empreinte de ses cinq champs",
                (ligne["contenu"], ligne["cle"]), (empreinte_du_rappel(O1, "vite", R), empreinte_de_cle("cle-1")))
        r = rappel(bsi, O1, "\x1cvite", "cle-1")
        verifie("le même rappel rejoué (mot aux bords différents) : déjà publié, le même signal, rien de créé",
                (r.issue, r.sig_id, r.garantie, compte(depot)), (DEJA_PUBLIE, p.sig_id, "cle", (1, 1)))
        bsi.accuser(p.sig_id, par=DEST)
        r = rappel(bsi, O1, "vite", "cle-1")
        verifie("rejoué après traitement : déjà publié, dans son état d'aujourd'hui — pas ranimé",
                (r.issue, r.signal.etat, compte(depot)), (DEJA_PUBLIE, "delivered", (1, 1)))
        for nom, essai in (("une autre origine", lambda: rappel(bsi, O2, "vite", "cle-1")),
                           ("un autre mot", lambda: rappel(bsi, O1, "plus tard", "cle-1")),
                           ("sans mot", lambda: rappel(bsi, O1, None, "cle-1")),
                           ("un autre émetteur", lambda: rappel(bsi, O1, "vite", "cle-1", de="sess-un-autre")),
                           ("une émission ordinaire au texte IDENTIQUE",
                            lambda: bsi.publier(de=R, pour=DEST, type_="INFO", projet="myeline",
                                                payload=texte_d_un_rappel(O1, "vite", "un message"), cle="cle-1"))):
            c = essai()
            verifie(f"la clé d'un rappel sous une autre intention ({nom}) : conflit, rien de créé, rien du signal tenu",
                    (c.issue, c.sig_id, c.signal, compte(depot)), (CONFLIT, None, None, (1, 1)))
        e = bsi.publier(de=R, pour=DEST, type_="INFO", projet="myeline",
                        payload=texte_d_un_rappel(O1, "vite", "un message"), cle="cle-emission")
        c = rappel(bsi, O1, "vite", "cle-emission")
        verifie("l'inverse : la clé d'une émission présentée par un rappel au texte identique — conflit",
                (e.issue, c.issue, c.sig_id, compte(depot)), (PUBLIE, CONFLIT, None, (2, 2)))
        s2 = rappel(bsi, O1, "vite", "cle-2")
        verifie("le même rappel sous une AUTRE clé : une autre intention d'appelant, un second signal",
                (s2.issue, s2.sig_id != p.sig_id, compte(depot)), (PUBLIE, True, (3, 3)))

        # Même intention, mais le signal relu n'est plus celui que la porte dérive : incident.
        def incident(fn):
            try:
                return fn()
            except IncidentDePublication as exc:
                return ("incident", exc.rien_ecrit is True)
        avant = compte(depot)
        verifie("même intention, message d'origine changé depuis (le texte dérivé diffère du signal relu) : "
                "incident « rien n'est écrit », ni restitution ni nouvel envoi",
                (incident(lambda: rappel(bsi, O1, "vite", "cle-1", message="un AUTRE message")), compte(depot)),
                (("incident", True), avant))
        verifie("même intention, destinataire dérivé changé : incident, rien de créé",
                (incident(lambda: rappel(bsi, O1, "vite", "cle-1", pour="sess-20261224-1701-work-autre")), compte(depot)),
                (("incident", True), avant))
        depot.execute("UPDATE signals SET created_at = '2020-01-01 00:00:00' WHERE sig_id = %s", (p.sig_id,))
        verifie("même intention, le signal relu n'a plus l'instant que porte la ligne de la clé : incident",
                (incident(lambda: rappel(bsi, O1, "vite", "cle-1")), compte(depot)), (("incident", True), avant))


def publier_sous_une_cle() -> None:
    print("\nPUBLIER SOUS UNE CLÉ — une fois, le rejeu ne crée rien (24/12)\n")
    DEST, AUTRE = "sess-20261224-1700-work-dest", "sess-20261224-1701-work-autre"
    envoi = dict(de="sess-emetteur", pour=DEST, type_="INFO", payload="un message", projet="myeline")

    def compte(depot):
        return (depot.query_one("SELECT COUNT(*) AS n FROM signals")["n"],
                depot.query_one("SELECT COUNT(*) AS n FROM signal_cles")["n"])

    def incident(fn):
        try:
            return fn()
        except IncidentDePublication as exc:
            return ("incident", exc.rien_ecrit)

    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_publications(tmp)
        un, deux = bsi.publier(**envoi), bsi.publier(**envoi)
        verifie("sans clé : publié, sans garantie — et le même envoi rejoué publie de nouveau",
                (un.issue, un.garantie, deux.issue, un.sig_id != deux.sig_id, compte(depot)),
                (PUBLIE, "aucune", PUBLIE, True, (2, 0)))

        p = bsi.publier(**envoi, cle="cle-1")
        ligne = depot.query_one("SELECT * FROM signal_cles")
        verifie("avec une clé : publié, garanti par la clé, le signal relu en attente",
                (p.issue, p.garantie, p.signal.etat, p.signal.message, p.signal.de, compte(depot)),
                (PUBLIE, "cle", "pending", "un message", "sess-emetteur", (3, 1)))
        verifie("la ligne gardée : l'empreinte de la clé, jamais la clé ; le signal, le contenu, le geste",
                (ligne["cle"], ligne["sig_id"], ligne["contenu"], ligne["geste"], "cle-1" in str(dict(ligne))),
                (empreinte_de_cle("cle-1"), p.sig_id,
                 empreinte_du_contenu("sess-emetteur", DEST, "INFO", "myeline", "un message"), p.geste, False))
        r = bsi.publier(**envoi, cle="cle-1")
        verifie("le même envoi rejoué : déjà publié, LE signal d'origine, rien de créé",
                (r.issue, r.sig_id, r.garantie, r.geste, compte(depot)), (DEJA_PUBLIE, p.sig_id, "cle", p.geste, (3, 1)))
        bsi.accuser(p.sig_id, par=DEST)
        r = bsi.publier(**envoi, cle="cle-1")
        verifie("rejoué après traitement : déjà publié, le même signal, dans son état d'aujourd'hui — pas ranimé",
                (r.issue, r.sig_id, r.signal.etat, bsi.signal(p.sig_id).etat, compte(depot)),
                (DEJA_PUBLIE, p.sig_id, "delivered", "delivered", (3, 1)))
        for champ, valeur in (("de", "sess-un-autre-emetteur"), ("pour", AUTRE), ("type_", "HANDOFF"),
                              ("projet", "atelier"), ("payload", "un message "), ("projet", None)):
            c = bsi.publier(**{**envoi, champ: valeur}, cle="cle-1")
            verifie(f"la même clé sous un autre contenu ({champ}) : conflit, rien de créé, rien du signal tenu n'est rendu",
                    (c.issue, c.sig_id, c.signal, c.geste, compte(depot)), (CONFLIT, None, None, None, (3, 1)))
        for champ, valeur in (("projet", " myeline "),):
            verifie("le projet se compare sans ses espaces de bord : le même envoi",
                    bsi.publier(**{**envoi, champ: valeur}, cle="cle-1").issue, DEJA_PUBLIE)
        q = bsi.publier(**envoi, cle="cle-2")
        verifie("une autre clé, le même contenu : un autre signal",
                (q.issue, q.sig_id != p.sig_id, compte(depot)), (PUBLIE, True, (4, 2)))
        avant = compte(depot)
        refuse("sous une clé, l'appelant ne choisit pas l'identifiant du signal",
               lambda: bsi.publier(**envoi, cle="cle-3", sig_id="sig-choisi-par-l-appelant"), ValueError)
        d1, d2 = bsi.publier(**envoi, cle="cle-3"), bsi.publier(**envoi, cle="cle-4")
        verifie("… rien n'est écrit ; deux clés, le même contenu à la même seconde : deux identifiants, "
                "chacun porte le geste de sa tentative",
                (compte(depot)[0] - avant[0], d1.sig_id != d2.sig_id, d1.sig_id.endswith(d1.geste[:12]),
                 d2.sig_id.endswith(d2.geste[:12])), (2, True, True, True))
        verifie("le contenu est une liste, pas une concaténation : « a|b » + « c » n'est pas « a » + « b|c »",
                (empreinte_du_contenu("a|b", "c", "INFO", None, "m") == empreinte_du_contenu("a", "b|c", "INFO", None, "m"),
                 empreinte_du_contenu("a", "b", "INFO", None, "m") == empreinte_du_contenu("a", "b", "INFO", "", "m"),
                 empreinte_de_cle("é") == empreinte_de_cle("e")), (False, False, False))

        avant = compte(depot)
        for nom, cle in (("vide", ""), ("blanche", "   "), ("un nombre", 7), ("un objet", {"cle": "x"}),
                         ("trop longue", "x" * 129), ("faux", False)):
            refuse(f"une clé {nom} est refusée — ce n'est pas « sans clé »", lambda cle=cle: bsi.publier(**envoi, cle=cle),
                   CleInvalide)
        verifie("… et aucune n'a rien écrit ; 128 caractères, c'est encore une clé",
                (compte(depot), bsi.publier(**envoi, cle="x" * 128).issue), (avant, PUBLIE))
        avant = compte(depot)
        refuse("un signal irrecevable est refusé avant la clé (type inconnu)",
               lambda: bsi.publier(**{**envoi, "type_": "PAS_UN_TYPE"}, cle="cle-neuve"), ValueError)
        refuse("… (destinataire inconnu)",
               lambda: bsi.publier(**{**envoi, "pour": "sess-20200101-0000-personne"}, cle="cle-neuve"), ValueError)
        refuse("… (message blanc)", lambda: bsi.publier(**{**envoi, "payload": "  "}, cle="cle-neuve"), ValueError)
        verifie("… et la clé reste libre : le bon envoi publie sous elle",
                (compte(depot), bsi.publier(**envoi, cle="cle-neuve").issue), (avant, PUBLIE))

        # La clé relue sans son signal : ni publié, ni déjà publié.
        depot.execute("DELETE FROM signals WHERE sig_id = %s", (q.sig_id,))
        verifie("une clé qui tient un signal introuvable : incident — pas « déjà publié », et rien n'est recréé",
                (incident(lambda: bsi.publier(**envoi, cle="cle-2")), bsi.signal(q.sig_id)), (("incident", True), None))
        verifie("… sous un autre contenu, c'est d'abord un conflit",
                bsi.publier(**{**envoi, "payload": "autre"}, cle="cle-2").issue, CONFLIT)

    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_publications(tmp)
        # L'identifiant repris par un tiers (reproduit en relecture) : publié sous K avec
        # un identifiant choisi, le signal part (archivé), la clé reste, un AUTRE envoi reprend
        # l'identifiant.
        k = bsi.publier(**envoi, cle="K")
        depot.execute("DELETE FROM signals WHERE sig_id = %s", (k.sig_id,))
        refuse("un identifiant tenu par une clé ne se reprend pas, même son signal parti",
               lambda: bsi.emettre(de="sess-un-tiers", pour=AUTRE, type_="HANDOFF", payload="x", sig_id=k.sig_id),
               ValueError)
        # … et si un écrivain hors du CORE le reprend quand même (la ligne posée à la main) :
        depot.execute("INSERT INTO signals (sig_id, from_sess, to_sess, type, payload, state, created_at) "
                      "VALUES (%s, 'sess-un-tiers', %s, 'HANDOFF', %s, 'pending', %s)",
                      (k.sig_id, AUTRE, "LE MESSAGE D'UN TIERS",          # au MÊME instant que la clé :
                       depot.query_one("SELECT quand FROM signal_cles WHERE cle = %s",   # seul le contenu le voit
                                       (empreinte_de_cle("K"),))["quand"]))
        tiers = bsi.signal(k.sig_id)
        try:
            rendu = bsi.publier(**envoi, cle="K")
        except IncidentDePublication as exc:
            rendu = ("incident", exc.rien_ecrit, "TIERS" in str(exc))
        verifie("la clé tient un identifiant repris par un autre envoi : incident — jamais « déjà publié » "
                "avec le message d'un tiers", (k.issue, tiers.sig_id == k.sig_id, rendu), (PUBLIE, True, ("incident", True, False)))
        verifie("… le signal du tiers n'est pas touché, rien n'est créé",
                (bsi.signal(k.sig_id).message, compte(depot)), ("LE MESSAGE D'UN TIERS", (1, 1)))
        # Repris avec les CINQ MÊMES champs, à un autre instant : le contenu ne le voit pas, la date si.
        m = bsi.publier(**envoi, cle="M")
        bsi.accuser(m.sig_id, par=DEST)
        ligne_m = depot.query_one("SELECT * FROM signals WHERE sig_id = %s", (m.sig_id,))
        depot.execute("DELETE FROM signals WHERE sig_id = %s", (m.sig_id,))
        depot.execute("INSERT INTO signals (sig_id, from_sess, to_sess, type, projet, payload, state, created_at) "
                      "VALUES (%s, %s, %s, %s, %s, %s, 'pending', %s)",
                      (m.sig_id, ligne_m["from_sess"], ligne_m["to_sess"], ligne_m["type"], ligne_m["projet"],
                       ligne_m["payload"], "2027-01-02 09:00:00"))
        verifie("le même identifiant repris avec les cinq mêmes champs, plus tard : incident — l'original "
                "était traité, celui-ci serait rendu « en attente »",
                (incident(lambda: bsi.publier(**envoi, cle="M")), bsi.signal(m.sig_id).etat), (("incident", True), "pending"))
        depot.execute("UPDATE signal_cles SET quand = 'pas une date' WHERE cle = %s", (empreinte_de_cle("M"),))
        depot.execute("UPDATE signals SET created_at = 'pas une date' WHERE sig_id = %s", (m.sig_id,))
        verifie("… deux dates illisibles ne sont pas « la même date » : incident",
                incident(lambda: bsi.publier(**envoi, cle="M")), ("incident", True))
        # Un conflit se prouve sur la ligne de clé seule : la lecture du signal peut tomber.
        vrai_signal = BSI.signal

        def signal_en_panne(self, sig_id):
            raise RuntimeError("signals illisible")
        BSI.signal = signal_en_panne
        try:
            c = bsi.publier(**{**envoi, "payload": "autre chose"}, cle="K")
        finally:
            BSI.signal = vrai_signal
        verifie("un conflit prouvé par la clé reste un conflit, même si le signal tenu ne se lit pas", c.issue, CONFLIT)
        # Le rejeu d'un envoi dont le destinataire n'est plus connu : c'est la clé qui fait foi.
        j = bsi.publier(**envoi, cle="J")
        vrai_inconnu = BSI.destinataire_inconnu
        BSI.destinataire_inconnu = lambda self, pour: f"destinataire inconnu : {pour}"
        try:
            r = bsi.publier(**envoi, cle="J")
            refuse("… alors qu'un envoi NEUF vers lui est refusé, et sa clé reste libre",
                   lambda: bsi.publier(**envoi, cle="J-neuve"), ValueError)
        finally:
            BSI.destinataire_inconnu = vrai_inconnu
        for nom, mal in (("type inconnu", {"type_": "PAS_UN_TYPE"}), ("message blanc", {"payload": "  "}),
                         ("destinataire illisible", {"pour": "!!!"}),
                         ("destinataire qui n'est pas une session", {"pour": "pilote"}),
                         ("destinataire qui n'est pas une session", {"pour": "--help"}),
                         ("destinataire qui n'est pas une session", {"pour": "sess-"})):
            refuse(f"un envoi mal formé ({nom}) sur une clé DÉJÀ TENUE est refusé comme sur une clé libre — "
                   "pas « conflit »", lambda mal=mal: bsi.publier(**{**envoi, **mal}, cle="J"), ValueError)
        verifie("un envoi publié se rejoue « déjà publié » même si son destinataire n'est plus connu",
                (r.issue, r.sig_id, bsi.cle_lue(empreinte_de_cle("J-neuve"))), (DEJA_PUBLIE, j.sig_id, None))

    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_publications(tmp, table=False)
        refuse("une clé donnée, et la base ne garde pas les clés : refusé — pas publié « sans garantie »",
               lambda: bsi.publier(**envoi, cle="cle-1"), CapaciteAbsente)
        verifie("… rien n'est écrit ; sans clé, l'envoi passe comme avant",
                (depot.query_one("SELECT COUNT(*) AS n FROM signals")["n"], bsi.publier(**envoi).garantie), (0, "aucune"))
        depot.execute(SCHEMA_CLES)
        verifie("la table créée pendant que ce moteur tourne est vue à l'envoi suivant",
                bsi.publier(**envoi, cle="cle-1").issue, PUBLIE)

    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_publications(tmp, signaux=SCHEMA_SIGNALS_BORNES)
        long = "SECRET-" + "x" * 300
        try:
            bsi.publier(**{**envoi, "payload": long}, cle="cle-1")
            dit = None
        except EntreeRefusee as exc:
            dit = str(exc)
        verifie("la base refuse une valeur du signal : entrée refusée, et la CLÉ est annulée avec lui",
                (dit is not None, compte(depot)), (True, (0, 0)))
        verifie("… le refus ne recopie rien du message", "SECRET" in (dit or ""), False)
        import traceback
        try:
            bsi.publier(**{**envoi, "payload": long}, cle="cle-1")
        except EntreeRefusee as exc:
            trace = "".join(traceback.format_exception(exc))
            chainee = (exc.__cause__, exc.__suppress_context__)
        verifie("… ni dans sa trace : la cause de la base, qui recopie la valeur, n'y est pas chaînée",
                ("SECRET" in trace, "EntreeRefusee" in trace, chainee), (False, True, (None, True)))
        for nom, champ, valeur, attendue in (("la clé", "cle", "cle-\ud800-SECRET", CleInvalide),
                                             ("le message", "payload", "texte-\ud800-SECRET", ValueError)):
            try:
                bsi.publier(**{**envoi, **({champ: valeur} if champ != "cle" else {})},
                            cle=valeur if champ == "cle" else "cle-u")
                vu = None
            except Exception as exc:                       # noqa: BLE001
                vu = (type(exc) is attendue, "SECRET" in "".join(traceback.format_exception(exc)))
            verifie(f"un texte que l'UTF-8 ne sait pas écrire dans {nom} : refusé, sans rien en recopier",
                    vu, (True, False))
        verifie("… et rien n'est écrit", compte(depot), (0, 0))
        verifie("… la clé reste libre : le même envoi corrigé publie", bsi.publier(**envoi, cle="cle-1").issue, PUBLIE)

    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, bsi = _base_des_publications(tmp)

        def refusee(session, vrai):
            session._annule()
            raise ValidationRefusee("refus joué")
        with _ValidationTruquee(refusee):
            verifie("validation refusée, rien sous la clé : incident, rien n'est écrit — rejouable",
                    (incident(lambda: bsi.publier(**envoi, cle="k1")), compte(depot)), (("incident", True), (0, 0)))

        def refusee_et_devancee(autre):
            def faux(session, vrai):
                session._annule()
                SessionDediee._valide = vrai
                faux.premier = BSI(depot).publier(**{**envoi, **autre}, cle="k2" if not autre else "k3")
                raise ValidationRefusee("refus joué")
            return faux
        f = refusee_et_devancee({})
        with _ValidationTruquee(f):
            v = bsi.publier(**envoi, cle="k2")
        verifie("validation refusée, un autre a publié le MÊME envoi : déjà publié, son signal, un seul",
                (v.issue, v.sig_id, v.geste, f.premier.issue, compte(depot)),
                (DEJA_PUBLIE, f.premier.sig_id, f.premier.geste, PUBLIE, (1, 1)))
        f = refusee_et_devancee({"payload": "le texte d'un autre"})
        with _ValidationTruquee(f):
            v = bsi.publier(**envoi, cle="k3")
        verifie("validation refusée, un autre a publié AUTRE CHOSE sous la clé : conflit",
                (v.issue, v.sig_id, compte(depot)), (CONFLIT, None, (2, 2)))

        def ecrite_sans_reponse(session, vrai):
            vrai(session)
            raise IssueInconnue("réponse perdue")
        with _ValidationTruquee(ecrite_sans_reponse):
            e = bsi.publier(**envoi, cle="k4")
        verifie("validation sans réponse, mais mon geste est sous la clé : publié, prouvé par le geste",
                (e.issue, e.geste == depot.query_one("SELECT geste FROM signal_cles WHERE cle = %s",
                                                     (empreinte_de_cle("k4"),))["geste"], compte(depot)),
                (PUBLIE, True, (3, 3)))

        def dite_refusee_et_pourtant_passee(session, vrai):
            vrai(session)
            raise ValidationRefusee("refus dit à tort")
        with _ValidationTruquee(dite_refusee_et_pourtant_passee):
            e = bsi.publier(**envoi, cle="k4-bis")
        verifie("validation dite refusée, et mon geste est sous la clé : publié — le geste fait foi, pas l'erreur",
                (e.issue, e.geste == depot.query_one("SELECT geste FROM signal_cles WHERE cle = %s",
                                                     (empreinte_de_cle("k4-bis"),))["geste"]), (PUBLIE, True))
        depot.execute("DELETE FROM signals WHERE sig_id = %s", (e.sig_id,))
        depot.execute("DELETE FROM signal_cles WHERE cle = %s", (empreinte_de_cle("k4-bis"),))

        def perdue_sans_reponse(session, vrai):
            session._annule()
            raise IssueInconnue("réponse perdue")
        with _ValidationTruquee(perdue_sans_reponse):
            verifie("validation sans réponse, rien sous la clé : incident, issue inconnue — rien de deviné",
                    (incident(lambda: bsi.publier(**envoi, cle="k5")), compte(depot)), (("incident", False), (3, 3)))

        def perdue_et_devancee(session, vrai):
            session._annule()
            SessionDediee._valide = vrai
            perdue_et_devancee.premier = BSI(depot).publier(**envoi, cle="k6")
            raise IssueInconnue("réponse perdue")
        with _ValidationTruquee(perdue_et_devancee):
            v = bsi.publier(**envoi, cle="k6")
        verifie("validation sans réponse, la clé tenue par un autre geste : déjà publié — une ligne est une preuve",
                (v.issue, v.sig_id, v.geste != None, compte(depot)),          # noqa: E711
                (DEJA_PUBLIE, perdue_et_devancee.premier.sig_id, True, (4, 4)))

        # La relecture qui tombe est un incident, jamais une exception brute.
        vraie = BSI.cle_lue

        def tombe(self, empreinte, depot=None):
            raise RuntimeError("base injoignable : SECRET")
        BSI.cle_lue = tombe
        try:
            try:
                bsi.publier(**envoi, cle="k7")
                dit = None
            except IncidentDePublication as exc:
                dit = (exc.rien_ecrit, "SECRET" in str(exc))
        finally:
            BSI.cle_lue = vraie
        verifie("une relecture impossible : incident, sans rien recopier de l'erreur de la base", dit, (True, False))

    # Deux envois EN MÊME TEMPS sous la même clé : un seul signal, un publié et un déjà publié.
    import threading
    with tempfile.TemporaryDirectory(prefix="core-bsi-") as tmp:
        depot, _ = _base_des_publications(tmp)
        vraie, barriere, fil, issues = BSI.cle_lue, threading.Barrier(2, timeout=20), threading.local(), []

        def lit_puis_attend_l_autre(self, empreinte, depot_=None):
            lu = vraie(self, empreinte, depot_)
            if not getattr(fil, "a_lu", False):
                fil.a_lu = True
                issues.append(("lu", lu))
                barriere.wait()
            return lu

        def envoie():
            issues.append(("issue", BSI(depot).publier(**envoi, cle="ensemble")))
        BSI.cle_lue = lit_puis_attend_l_autre
        try:
            fils = [threading.Thread(target=envoie) for _ in range(2)]
            for f in fils:
                f.start()
            for f in fils:
                f.join(60)
        finally:
            BSI.cle_lue = vraie
        rendues = [x for genre, x in issues if genre == "issue"]
        verifie("deux envois ensemble, chacun a lu la clé LIBRE avant qu'aucun n'écrive",
                ([x for genre, x in issues if genre == "lu"], barriere.broken), ([None, None], False))
        verifie("… un seul publie, l'autre se relit déjà publié, le même signal, un seul écrit",
                (sorted(x.issue for x in rendues), len({x.sig_id for x in rendues}), compte(depot)),
                ([DEJA_PUBLIE, PUBLIE], 1, (1, 1)))
        verifie("… et tous deux nomment le geste du gagnant", len({x.geste for x in rendues}), 1)


def main() -> int:
    identifiants()
    projets()
    cycle()
    expiration()
    verrous()
    identite()
    client_d_une_session()
    rattachement()
    horloge_utc()
    regle_partagee()
    reseau()
    signaux()
    ecrire_un_signal()
    suivre_un_signal()
    accuser_sous_verrou_sur_dolt()
    signaux_d_un_claim_rouvert()
    reouverture()
    destinataire_connu()
    le_plus_ancien_a_egalite()
    rattachement_signe_de_vie()
    fermer_un_claim()
    publier_sous_une_cle()
    rappeler_sous_une_cle()
    print(f"\n  {_ok} garantie(s) tenue(s), {_ko} manquée(s)\n")
    return 1 if _ko else 0


if __name__ == "__main__":
    sys.exit(main())
