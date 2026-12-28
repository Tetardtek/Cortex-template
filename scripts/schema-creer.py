#!/usr/bin/env python3
# brain-distribuable: oui
"""brain schema --creer <table> — créer dans la base UNE table que le schéma déclare.

    brain schema --creer <table>                                à blanc : la base visée, ce qui serait
                                                                créé, son empreinte — rien ne bouge
    brain schema --creer <table> --appliquer --empreinte <e>    la créer, puis vérifier

Une table arrive dans `schema-dolt.sql` par une PR relue ; rien ne la créait ensuite dans une
base qui existe déjà — `dolt-setup.sh` rejoue le schéma entier, avec ses `DROP`, sur une base
neuve. Et la base refuse, exprès, à l'utilisateur local de la ligne de commande d'écrire sur
`main` (`dolt-laptop.sh`) : la création passe donc par l'accès du moteur (`brain-engine/db.py`),
dans un commit Dolt qui ne porte que cette table.

**Ce que l'outil fait, et rien d'autre** :
- UNE table, nommée par celui qui le lance, telle que `brain-engine/schema-dolt.sql` la déclare —
  l'instruction est reprise du fichier, jamais reçue en argument ;
- à blanc par défaut : il montre la base visée, l'instruction et son EMPREINTE, et ne touche à rien ;
- `--appliquer` exige cette empreinte : ce qui s'exécute est ce qui a été montré, au caractère
  près — un schéma retouché entre la lecture et le geste est refusé ;
- il refuse d'appliquer un `schema-dolt.sql` qui diffère de celui du commit courant (git) ; là où
  git ne peut pas le dire (un paquet installé, pas un dépôt), il le DIT et s'en remet à l'empreinte ;
- il refuse de créer si l'index de la base porte déjà une autre table : elle partirait dans le
  commit de celle-ci ;
- une table déjà là n'est pas recréée : il dit si elle colle à la déclaration ; restée hors commit
  (un commit échoué après la création : statut `new table`), `--appliquer` la commite, seule — les
  lignes en cours d'une table déjà commitée ne sont jamais commitées ici ;
- après la création, il vérifie : la table existe, elle se relit comme elle est déclarée, et le
  commit de tête ne porte qu'elle.

**Ce que l'outil ne garantit pas** — dit ici pour qu'on ne le lise pas plus fort qu'il n'est :
- « l'owner seul applique » est un PANNEAU, pas une barrière : le refus lit l'identité de session
  dans l'environnement ; sans elle, l'outil applique. La base elle-même ne distingue pas (l'accès
  du moteur est ouvert à toute la machine). Le panneau évite le geste par mégarde, rien de plus ;
- que le commit courant soit le tronc relu : il compare le fichier à `HEAD`, pas à la forge ;
- entre son contrôle de l'index et son commit, une autre connexion peut indexer une table : la
  vérification d'après le voit et le dit (code 1), elle ne l'empêche pas.

Il ne retire rien, ne modifie aucune table existante (une colonne ajoutée à une table déjà créée
n'est pas son affaire), et ne change aucun droit de la base.

Codes : 0 fait ou rien à faire ; 1 une vérification a échoué, ou une table est restée hors commit ;
2 refusé avant d'agir (table inconnue du schéma, base SQLite, nom illisible, empreinte absente ou
fausse, schéma retouché, index déjà chargé) ; 3 `--appliquer` depuis une session ; 4 base injoignable.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent
SCHEMA = ICI.parent / "brain-engine" / "schema-dolt.sql"
NOM = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def declaration(table: str, texte: str) -> str | None:
    """L'instruction `CREATE TABLE` de `table` dans le schéma versionné — elle seule, sans le
    `DROP` qui la précède dans le fichier. `None` : le schéma ne la déclare pas."""
    lignes, dedans = [], False
    for ligne in texte.splitlines():
        if not dedans and ligne == f"CREATE TABLE `{table}` (":
            dedans = True
        if dedans:
            lignes.append(ligne)
            if ligne.startswith(") ENGINE="):
                return "\n".join(lignes).rstrip(";")
    return None


def _reparer():
    """La réparation des défauts d'`enum` — celle de `dolt-dump-reparer.py`, pas une seconde."""
    spec = importlib.util.spec_from_file_location("dolt_dump_reparer", ICI / "dolt-dump-reparer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.reparer


def forme(sql: str) -> str:
    """Une instruction réduite à ce qui la définit : les blancs, le compteur d'`AUTO_INCREMENT`
    que la base ajoute en tête de ses options, et le point-virgule ne comptent pas."""
    sql = re.sub(r"\s+AUTO_INCREMENT=\d+", "", sql)
    return re.sub(r"\s+", " ", sql).strip().rstrip(";").strip()


def forme_relue(sql: str) -> str:
    """Ce que la base relit, ramené à l'écriture du schéma : Dolt rend le défaut d'un `enum` en
    INDEX (`DEFAULT '1'`), le schéma versionné le porte en littéral (`DEFAULT 'ouverte'`) —
    `dolt-schema-gen.sh` fait la même réécriture pour produire le fichier."""
    return forme(_reparer()(sql, ())[0])


def empreinte(sql: str) -> str:
    return hashlib.sha256(forme(sql).encode("utf-8")).hexdigest()[:12]


def schema_du_commit() -> bool | None:
    """Le fichier du schéma est-il celui du commit courant ? `None` : git ne peut pas le dire
    (pas un dépôt, fichier non suivi, git absent)."""
    depot = SCHEMA.parent.parent
    try:
        suivi = subprocess.run(["git", "-C", str(depot), "ls-files", "--error-unmatch", str(SCHEMA)],
                               capture_output=True, text=True)
        if suivi.returncode != 0:
            return None
        r = subprocess.run(["git", "-C", str(depot), "diff", "--quiet", "HEAD", "--", str(SCHEMA)],
                           capture_output=True, text=True)
    except OSError:
        return None
    return {0: True, 1: False}.get(r.returncode)


def analyseur() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="brain schema --creer",
                                description="Créer dans la base UNE table que le schéma déclare.")
    p.add_argument("table", help="la table, telle que schema-dolt.sql la nomme")
    p.add_argument("--appliquer", action="store_true",
                   help="la créer (owner seulement) ; sans lui, à blanc")
    p.add_argument("--empreinte", metavar="E",
                   help="l'empreinte de l'instruction, telle que l'à-blanc l'a montrée — exigée par --appliquer")
    return p


def session_d_agent() -> str | None:
    sys.path.insert(0, str(ICI / "lib"))
    from session_agent import agent_session
    return agent_session()


def main(argv=None) -> int:
    a = analyseur().parse_args(argv)
    table = a.table
    if not NOM.match(table):
        print(f"❌ nom de table illisible : {table!r} — des minuscules, des chiffres, des tirets bas")
        return 2
    if not SCHEMA.exists():
        print(f"❌ schéma introuvable : {SCHEMA}")
        return 2
    sql = declaration(table, SCHEMA.read_text(encoding="utf-8"))
    if sql is None:
        print(f"❌ {table} n'est pas déclarée dans {SCHEMA.name} — une table se déclare d'abord, par une PR relue")
        return 2
    marque = empreinte(sql)

    sys.path.insert(0, str(ICI.parent / "brain-engine"))
    import db                                              # l'accès du moteur, sa configuration
    if db.BACKEND != "dolt":
        print(f"❌ base {db.BACKEND} : cet outil crée dans la base Dolt. Une base SQLite reçoit ses tables "
              "de schema.sql, rejoué par le moteur.")
        return 2
    base = f"{db.DOLT_DB} sur {db.DOLT_HOST}:{db.DOLT_PORT}"
    if "/" in db.DOLT_DB:
        base += f" — ⚠ une BRANCHE autre que main ({db.DOLT_DB.split('/', 1)[1]})"

    try:
        existe = db.table_exists(table)
        etat = db.query("SELECT table_name, staged, status FROM dolt_status")
        # « Hors commit » ne vaut que pour une table NOUVELLE : une table déjà commitée dont des
        # lignes sont en cours d'écriture est `modified` — ses données ne sont pas à nous.
        nouvelles = sorted({r["table_name"] for r in etat if r["status"] == "new table"})
        indexees = sorted({r["table_name"] for r in etat if int(r["staged"])})
    except Exception as e:                                 # noqa: BLE001 — quelle que soit la panne, rien n'est créé
        print(f"❌ base injoignable ({base}) : {type(e).__name__}: {e}\n   Rien n'a été créé.")
        return 4

    conforme = schema_du_commit()

    def refus_d_appliquer() -> int | None:
        """Les refus communs à tout ce qui écrit — dans l'ordre où on les corrige."""
        qui = session_d_agent()
        if qui:
            print(f"\n❌ créer une table est un geste d'administration : l'owner le lance. Depuis une session "
                  f"d'agent ({qui[:8]}…), prépare-le et pose une demande :\n"
                  f"   brain demande --commande \"brain schema --creer {table} --appliquer --empreinte {marque}\" "
                  "--dossier <brain> --pourquoi \"…\"\n   Rien n'a été créé.")
            return 3
        if a.empreinte != marque:
            print(f"\n❌ empreinte {'absente' if not a.empreinte else 'fausse'} : --appliquer exige celle que l'à-blanc "
                  f"montre, pour que ce qui s'exécute soit ce qui a été lu. Relire l'instruction ci-dessus, "
                  f"puis : brain schema --creer {table} --appliquer --empreinte {marque}\n   Rien n'a été créé.")
            return 2
        if conforme is False:
            print(f"\n❌ {SCHEMA.name} diffère de celui du commit courant : une déclaration retouchée sur le "
                  "disque ne se crée pas. Rien n'a été créé.")
            return 2
        autres = [t for t in indexees if t != table]
        if autres:
            print(f"\n❌ l'index de la base porte déjà : {', '.join(autres)} — elles partiraient dans le commit "
                  f"de {table}. À commiter ou à désindexer d'abord. Rien n'a été créé.")
            return 2
        return None

    ok = True

    def dire(vrai: bool, texte: str) -> None:
        nonlocal ok
        ok = ok and vrai
        print(f"  {'✅' if vrai else '❌'} {texte}")

    def verifier() -> None:
        print("\n── vérifications")
        dire(db.table_exists(table), f"{table} existe dans la base")
        relue = db.query_one(f"SHOW CREATE TABLE `{table}`") or {}
        relue = next((v for k, v in relue.items() if k.lower().startswith("create")), "")
        dire(forme_relue(relue) == forme(sql), "elle se relit comme elle est déclarée")
        portees = sorted(r["table_name"] for r in db.query(
            "SELECT table_name FROM dolt_diff WHERE commit_hash = HASHOF('HEAD')"))
        dire(portees == [table], f"le commit de tête ne porte qu'elle (il porte : {', '.join(portees) or 'rien'})")
        dire(table not in db.dirty_tables(), "elle n'est pas restée hors commit")

    if existe:
        relue = db.query_one(f"SHOW CREATE TABLE `{table}`") or {}
        relue = next((v for k, v in relue.items() if k.lower().startswith("create")), "")
        colle = forme_relue(relue) == forme(sql)
        if not colle:
            print(f"❌ {table} existe déjà dans {base} — et ne colle PAS à la déclaration. Rien n'est touché : "
                  "une table déjà créée ne se modifie pas ici.")
            print("── déclarée\n" + sql + "\n── dans la base\n" + relue)
            return 1
        if table not in nouvelles:
            print(f"✅ {table} existe déjà dans {base} — elle colle à la déclaration. Rien à faire.")
            return 0
        print(f"⚠ {table} existe dans {base} et colle à la déclaration, mais elle est restée HORS COMMIT : "
              "le premier commit large d'une autre session l'emporterait sous son message.")
        if not a.appliquer:
            print(f"   Pour la commiter, seule : brain schema --creer {table} --appliquer --empreinte {marque} (l'owner).")
            return 1
        refus = refus_d_appliquer()
        if refus is not None:
            return refus
        db._dolt_commit(f"table {table} commitée (créée hors commit) — brain schema --creer", [table])
        verifier()
        if not ok:
            print("\n❌ une vérification a échoué — à lire avant de continuer.")
        return 0 if ok else 1

    print(f"── la base visée : {base}")
    print(f"── ce qui serait créé ({SCHEMA.name})" if not a.appliquer else f"── ce qui est créé ({SCHEMA.name})")
    print(sql + ";")
    print(f"── empreinte : {marque}")
    if conforme is None:
        print(f"── ⚠ git ne peut pas dire si {SCHEMA.name} est celui d'un commit (pas un dépôt) : NON VÉRIFIÉ — "
              "seule l'empreinte lie ce qui est lu à ce qui s'exécute.")
    elif conforme is False:
        print(f"── ⚠ {SCHEMA.name} diffère de celui du commit courant : --appliquer sera refusé.")
    if not a.appliquer:
        print(f"\nÀ BLANC — rien ne bouge. Pour la créer : brain schema --creer {table} --appliquer "
              f"--empreinte {marque} (l'owner).")
        return 0

    refus = refus_d_appliquer()
    if refus is not None:
        return refus

    db.execute(sql, commit_msg=f"table {table} créée — brain schema --creer", tables=[table])
    verifier()
    if not ok:
        print("\n❌ la table est créée, mais une vérification a échoué — à lire avant de continuer.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
