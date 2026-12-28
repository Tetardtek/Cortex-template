#!/usr/bin/env python3
# brain-distribuable: oui
"""brain schema --completer — donner à la base ce que le schéma déclare et qu'elle n'a pas.

    brain schema                                         dit aussi ce qui manque — rien ne bouge
    brain schema --completer                             à blanc : la liste entière, et UNE empreinte
    brain schema --completer --appliquer --empreinte <e> créer les tables, ajouter les colonnes (l'owner)

Une version ajoute des tables à `schema-dolt.sql` ; rien ne les créait chez un brain déjà installé.
Mesuré le 26/12 : un fork mis à jour gardait 19 tables sur 38, et `brain schema` répondait « la base
suit le schéma ». `schema-creer.py` crée UNE table nommée ; cet outil dit et donne tout ce qui
manque, avec les fonctions de `schema-creer.py` — la même extraction, la même empreinte, le même
garde de l'owner.

**Ce qu'il fait** : créer une table absente ; ajouter une colonne absente, à la place que le schéma
lui donne, si elle accepte NULL ou porte un défaut. Un commit Dolt par geste. Interrompu, il se
relance : il reprend à ce qui manque, et commite ce qu'il trouve présent mais hors commit — une
écriture et son commit sont deux instants, la coupure peut tomber entre les deux.
Il ne reprend que ce qu'il reconnaît comme sien, à la colonne près ; un autre changement de forme hors
commit le fait refuser, en le nommant.

**Ce qu'il nomme sans y toucher** : une colonne d'un autre type, un index ou une contrainte qui
manque, une colonne obligatoire sans défaut (l'ajouter inventerait une valeur). Il ne retire rien.

**D'abord, un gel** (`db.freeze`, la règle du brain avant tout geste risqué) : tout ce que la base
porte hors commit — des lignes de n'importe quelle table — se commite à part, avant le premier geste.
Sans lui, le commit d'avant ne contient pas ces lignes : y revenir les perdrait. Le commit du gel est
imprimé ; l'outil ne propose pas d'y revenir par un `reset`, qui perdrait tout ce qui s'écrit depuis.

**Ce qu'il ne garantit pas** : qu'un autre écrivain n'indexe rien entre un geste et son commit — sa
table partirait dans ce commit. L'outil relit chaque commit et le dit ; il ne l'empêche pas. D'où le
conseil d'arrêter le moteur.

Une base SQLite n'est pas son affaire, et il le dit : le moteur y rejoue `schema.sql`.

Codes : 0 rien ne manque, ou fait ; 1 il manque quelque chose, ou une vérification a échoué ;
2 refusé avant d'agir ; 3 `--appliquer` depuis une session ; 4 base injoignable.
"""
from __future__ import annotations

import argparse
import importlib.util
import re
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent
COLONNE = re.compile(r"^`([^`]+)` (.+)$")


def creer():
    spec = importlib.util.spec_from_file_location("schema_creer", ICI / "schema-creer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tables_declarees(texte: str) -> list[str]:
    """Les tables du schéma, dans son ordre. Une table déclarée deux fois est ambiguë : refus."""
    noms = re.findall(r"^CREATE TABLE `([^`]+)`", texte, re.M)
    # Un schéma vide, ou écrit autrement, ne donnerait aucune table — donc « rien ne manque ».
    if not noms or len(noms) != len(re.findall(r"CREATE\s+TABLE", re.sub(r"(?m)^--.*$", "", texte), re.I)):
        raise ValueError("le schéma ne se lit pas en entier : ce qui manque est INCONNU")
    doubles = sorted({n for n in noms if noms.count(n) > 1})
    if doubles:
        raise ValueError(f"déclarée(s) deux fois : {', '.join(doubles)}")
    return noms


def morceaux(sql: str) -> tuple[dict[str, str], set[str]]:
    """Une instruction `CREATE TABLE` en (colonnes dans l'ordre, clés et contraintes)."""
    colonnes, cles = {}, set()
    for ligne in sql.splitlines()[1:]:
        ligne = ligne.strip().rstrip(",")              # jamais les blancs du milieu : un défaut peut en porter
        if ligne.startswith(")"):
            break
        m = COLONNE.match(ligne)
        if m:
            colonnes[m.group(1)] = m.group(2)
        elif ligne:
            cles.add(ligne)
    return colonnes, cles


def ajoutable(definition: str) -> bool:
    d = re.sub(r"'(?:[^']|'')*'", "''", definition).upper()     # un COMMENT qui dit « default » n'en est pas un
    return "AUTO_INCREMENT" not in d and ("NOT NULL" not in d or " DEFAULT " in f" {d} ")


def ajouts(presentes: dict[str, str], voulues: dict[str, str]) -> list[tuple[str, str, str | None]]:
    """[(colonne, définition, après laquelle)] — ce que cet outil ajoute à une table, dans l'ordre."""
    plan, avant = [], None
    for nom, definition in voulues.items():
        if nom not in presentes:
            if not ajoutable(definition):
                continue                                   # la suivante ne se place pas après une absente
            plan.append((nom, definition, avant))
        avant = nom
    return plan


def apres_le_premier_ajout(presentes: dict[str, str], voulues: dict[str, str]) -> list[tuple[str, str]] | None:
    """Les colonnes, dans l'ordre, une fois le premier ajout du plan joué. `None` : rien à ajouter."""
    plan = ajouts(presentes, voulues)
    if not plan:
        return None
    nom, definition, avant = plan[0]
    colonnes = list(presentes.items())
    rang = next((i + 1 for i, (c, _) in enumerate(colonnes) if c == avant), 0)
    return [*colonnes[:rang], (nom, definition), *colonnes[rang:]]


def comparer(db, sc, texte: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """([(table, genre, instruction)], [écarts nommés, jamais corrigés])."""
    gestes, ecarts = [], []
    for table in tables_declarees(texte):
        sql = sc.declaration(table, texte)
        if sql is None:
            raise ValueError(f"{table} : son instruction ne s'extrait pas du schéma")
        if not db.table_exists(table):
            gestes.append((table, "table", sql))
            continue
        relue = db.query_one(f"SHOW CREATE TABLE `{table}`") or {}
        relue = next((v for k, v in relue.items() if k.lower().startswith("create")), "")
        relue = sc._reparer()(relue, ())[0]
        voulues, cles = morceaux(sql)
        presentes, cles_la = morceaux(relue)
        if not presentes:
            raise ValueError(f"{table} : la base ne rend pas ses colonnes")
        for nom, definition, avant in ajouts(presentes, voulues):
            place = f"AFTER `{avant}`" if avant else "FIRST"
            gestes.append((table, "colonne", f"ALTER TABLE `{table}` ADD COLUMN `{nom}` {definition} {place}"))
        for nom, definition in voulues.items():
            if nom not in presentes:
                if not ajoutable(definition):
                    ecarts.append(f"{table}.{nom} manque, et ne s'ajoute pas seule : obligatoire, sans défaut")
            elif presentes[nom] != definition:
                ecarts.append(f"{table}.{nom} : déclarée « {definition} », dans la base « {presentes[nom]} »")
        ecarts += [f"{table} : il manque {c}" for c in sorted(cles - cles_la)]
        ecarts += [f"{table} : la base porte en plus {c}" for c in sorted(cles_la - cles)]
        ecarts += [f"{table}.{c} : dans la base, pas au schéma" for c in presentes if c not in voulues]
    return gestes, ecarts


def hors_commit(db, sc, texte: str) -> tuple[list[str], list[str]]:
    """(reprises, étrangères) : les formes de tables changées dans la base et pas dans son historique.

    Une **reprise** est ce que cet outil laisse s'il est coupé entre une écriture et son commit, et
    rien d'autre. Il commite après chaque geste : il n'en reste donc qu'UNE, une table neuve
    exactement comme le schéma la déclare, ou une table telle que son premier ajout prévu la
    laisse, place comprise. Tout le reste — un renommage, une
    suppression, un type changé, une table que le schéma ignore — est le travail de quelqu'un :
    il se nomme, et rien ne se commite à sa place."""
    declarees = set(tables_declarees(texte))
    reprises, etrangeres = [], []
    for r in db.query("SELECT from_table_name AS a, to_table_name AS b, from_create_statement AS avant, "
                      "to_create_statement AS apres FROM dolt_schema_diff('HEAD', 'WORKING')"):
        a, b = r["a"] or "", r["b"] or ""
        if a and b and a != b:
            etrangeres.append(f"{a} renommée en {b}")
        elif not b:
            etrangeres.append(f"{a} supprimée")
        elif b not in declarees:
            etrangeres.append(f"{b} : le schéma ne la déclare pas")
        else:
            apres = sc._reparer()(r["apres"], ())[0]
            voulue = sc.declaration(b, texte)
            if not a:
                propre = sc.forme(apres) == sc.forme(voulue)
            else:
                cols_avant, cles_avant = morceaux(sc._reparer()(r["avant"], ())[0])
                cols_apres, cles_apres = morceaux(apres)
                voulues, _ = morceaux(voulue)
                propre = (cles_avant == cles_apres
                          and list(cols_apres.items()) == apres_le_premier_ajout(cols_avant, voulues))
            if propre:
                reprises.append(b)
            else:
                etrangeres.append(f"{b} : sa forme a changé, et pas comme cet outil l'aurait fait")
    if len(reprises) > 1:                                  # un commit par geste : une coupure n'en laisse qu'une
        etrangeres += [f"{t} : une coupure de cet outil n'aurait laissé qu'une forme hors commit, il y en a "
                       f"{len(reprises)}" for t in reprises]
        reprises = []
    return reprises, sorted(etrangeres)


def panne_de_connexion(e: BaseException | None) -> bool:
    """Le serveur ne répond pas, ou refuse l'accès — à distinguer d'une faute de lecture."""
    while e is not None:
        if isinstance(e, OSError) or (type(e).__module__.startswith("pymysql")
                                      and type(e).__name__ in ("OperationalError", "InterfaceError")
                                      and e.args and e.args[0] in (0, 1044, 1045, 1049, 2003, 2006, 2013)):
            return True
        e = e.__cause__ or e.__context__
    return False


def analyseur() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="brain schema --completer",
                                description="Donner à la base les tables et colonnes que le schéma déclare.")
    p.add_argument("--etat", action="store_true", help="un résumé, sans les instructions (brain schema, brain maj)")
    p.add_argument("--appliquer", action="store_true", help="créer et ajouter (owner seulement) ; sans lui, à blanc")
    p.add_argument("--empreinte", metavar="E", help="l'empreinte montrée par l'à-blanc — exigée par --appliquer")
    return p


def main(argv=None) -> int:
    a = analyseur().parse_args(argv)
    sc = creer()
    if not sc.SCHEMA.exists():
        print(f"❌ schéma introuvable : {sc.SCHEMA}")
        return 2
    texte = sc.SCHEMA.read_text(encoding="utf-8")
    sys.path.insert(0, str(ICI.parent / "brain-engine"))
    import db                                              # l'accès du moteur, sa configuration
    if db.BACKEND != "dolt":
        print(f"ⓘ base {db.BACKEND} : ce qui y manque n'est PAS jugé ici — cet outil ne lit que Dolt. "
              "Le moteur y rejoue schema.sql.")
        return 0 if a.etat else 2
    base = f"{db.DOLT_DB} sur {db.DOLT_HOST}:{db.DOLT_PORT}"
    try:
        gestes, ecarts = comparer(db, sc, texte)
        flottantes, etrangeres = hors_commit(db, sc, texte)
        gestes = [(t, "commit", f"-- commiter la forme de `{t}`, déjà dans la base et hors commit, "
                                "avec les lignes en cours de cette table") for t in flottantes] + gestes
        etat = db.query("SELECT table_name, staged FROM dolt_status")
        tete = db.query_one("SELECT HASHOF('HEAD') AS h")["h"]
    except ValueError as e:
        print(f"❌ refusé, rien n'a bougé — {e}")
        return 2
    except Exception as e:                                 # noqa: BLE001 — quelle que soit la panne, rien ne bouge
        if panne_de_connexion(e):
            print(f"❌ base injoignable ({base}) : {type(e).__name__}: {e}\n   Rien n'a bougé.")
            return 4
        print(f"❌ la base répond, mais sa forme ne se lit pas ({base}) : {type(e).__name__}: {e}\n   Rien n'a bougé.")
        return 2

    def dire_les_ecarts() -> None:
        if ecarts:
            print(f"⚠ {len(ecarts)} écart(s) que cet outil ne corrige pas :")
            for e in ecarts:
                print(f"     {e}")

    if etrangeres:
        print(f"🔴 dans la base ({base}), un changement de forme hors commit qui n'est pas de cet outil :")
        for e in etrangeres:
            print(f"     {e}")
        print("   Rien ne se complète par-dessus : à commiter ou à défaire par qui l'a commencé, puis relancer.\n"
              "   Rien n'a bougé.")
        return 1 if a.etat else 2

    if not gestes:
        dire_les_ecarts()
        if ecarts:
            return 1
        print("✅ rien ne manque — la base a les tables et les colonnes du schéma")
        return 0

    tables = [t for t, genre, _ in gestes if genre == "table"]
    colonnes = [re.search(r"ADD COLUMN `([^`]+)`", s).group(1) for _, g, s in gestes if g == "colonne"]
    completees = [f"{t}.{c}" for (t, g, _), c in zip([x for x in gestes if x[1] == "colonne"], colonnes)]
    marque = sc.empreinte("\n".join(s for _, _, s in gestes))
    if tables or completees:
        print(f"🔴 il manque à la base ({base}) : {len(tables)} table(s), {len(completees)} colonne(s)")
    if tables:
        print(f"     tables    {', '.join(tables)}")
    if completees:
        print(f"     colonnes  {', '.join(completees)}")
    if flottantes:
        print(f"🔴 présentes dans la base ({base}), mais HORS COMMIT : {', '.join(flottantes)} — un geste interrompu ?")
    if a.etat:
        dire_les_ecarts()
        print("   Les lui donner : brain schema --completer (à blanc, avec la suite à lancer)")
        return 1

    en_cours = sorted({r["table_name"] for r in etat} - set(flottantes))
    if not a.appliquer:
        print("── ce qui serait joué")
        for _, _, s in gestes:
            print(s if s.startswith("--") else s + ";")
    if not a.appliquer:
        dire_les_ecarts()
    if en_cours:
        print(f"ⓘ pas encore commité dans : {', '.join(en_cours)} — tout se commite d'abord, à part (le gel)")
    print(f"── empreinte : {marque}")
    print(f"── la base est au commit {tete}")
    conforme = sc.schema_du_commit()
    if conforme is None:
        print("── ⚠ git ne peut pas dire si le schéma est celui d'un commit (pas un dépôt) : NON VÉRIFIÉ")
    if not a.appliquer:
        print(f"\nÀ BLANC — rien ne bouge. Pour compléter : brain schema --completer --appliquer "
              f"--empreinte {marque} (l'owner).")
        return 1

    qui = sc.session_d_agent()
    if qui:
        print(f"\n❌ compléter la base est un geste d'administration : l'owner le lance. Depuis une session d'agent "
              f"({qui[:8]}…), pose une demande :\n   brain demande --commande \"brain schema --completer --appliquer "
              f"--empreinte {marque}\" --dossier <brain> --pourquoi \"…\"\n   Rien n'a bougé.")
        return 3
    if a.empreinte != marque:
        print(f"\n❌ empreinte {'absente' if not a.empreinte else 'fausse'} : --appliquer exige celle que l'à-blanc "
              "montre, pour que ce qui s'exécute soit ce qui a été lu. Rien n'a bougé.")
        return 2
    if conforme is False:
        print(f"\n❌ {sc.SCHEMA.name} diffère de celui du commit courant. Rien n'a bougé.")
        return 2
    indexees = sorted({r["table_name"] for r in etat if int(r["staged"])} - set(flottantes))
    if indexees:
        print(f"\n❌ l'index de la base porte déjà : {', '.join(indexees)} — à commiter ou à désindexer d'abord. "
              "Rien n'a bougé.")
        return 2

    a_jouer = [g for g in gestes if g[1] != "commit"]     # le gel commite ce qui était resté hors commit
    faits, melanges = 0, []
    try:
        gelees = db.freeze("avant brain schema --completer")
        gel = db.query_one("SELECT HASHOF('HEAD') AS h")["h"]
        print(f"── avant le premier geste, toute la base est au commit {gel}"
              + (f" — gelé : {', '.join(sorted(gelees))}" if gelees else ""))
        for table, genre, sql in a_jouer:
            db.execute(sql, commit_msg=f"{table} : {genre} ajoutée — brain schema --completer", tables=[table])
            faits += 1
            portees = {r["table_name"] for r in db.query(
                "SELECT table_name FROM dolt_diff WHERE commit_hash = HASHOF('HEAD')")}
            if portees != {table}:
                melanges.append(f"le commit de {table} porte : {', '.join(sorted(portees)) or 'rien'}")
        restent, ecarts = comparer(db, sc, texte)
        hors = [n for lot in hors_commit(db, sc, texte) for n in lot]
    except Exception as e:                                 # noqa: BLE001
        print(f"\n❌ interrompu après {faits} geste(s) sur {len(a_jouer)} : {type(e).__name__}: {e}\n"
              "   Relancer brain schema --completer : il dit ce qui manque et ce qui est resté hors commit, et reprend.")
        return 1
    if restent or hors:
        print(f"\n❌ {faits} geste(s) joués, mais il reste {len(restent)} manque(s)"
              + (f" ; encore {len(ecarts)} écart(s)" if ecarts else "")
              + (f", et hors commit : {', '.join(hors)}" if hors else ""))
        return 1
    print(f"\n✅ complétée : {len(tables)} table(s), {len(completees)} colonne(s)"
          + (f", {len(flottantes)} forme(s) commitée(s)" if flottantes else "") + " — relue, rien ne manque, rien hors commit")
    dire_les_ecarts()
    print("   Relancer le moteur : il a lu l'ancienne forme de la base au démarrage.")
    if melanges:
        print("⚠ un autre écrivain est passé pendant l'opération — rien n'est perdu, mais son travail est parti "
              "sous un message qui ne le dit pas :")
        for m in melanges:
            print(f"     {m}")
    return 1 if ecarts or melanges else 0


if __name__ == "__main__":
    sys.exit(main())
