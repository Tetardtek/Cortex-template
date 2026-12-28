#!/usr/bin/env python3
"""Ce que la file de tâches et les épingles garantissent.

    python3 core/test_file.py

Tout sur une base jetable : ajouter, prendre le suivant selon la place, finir,
réordonner, basculer, proposer et décider, épingler. Les droits (qui fait quoi :
`File.autoriser`) vivent ici ; la porte les applique, et la suite du
moteur éprouve qu'elle le fait.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from datetime import datetime, timedelta                    # noqa: E402

from core.file import (                                     # noqa: E402
    BORD, LIEN, SEUIL_ETAPE, TYPES_SANS_ECART, Acteur, DejaPrise, EtatDuClaim, EtatInterdit, File, Inconnue,
    Interdit, OrdreIncomplet, PasInvitee, PasTenue,
    ProposeeAUneAutre, RefusDeFile, SansEntree, SansTrace, TablesAbsentes, appartenance, du_projet_du_chantier, entree_exigee,
)
from core.persistance import SQLITE, Config, Depot          # noqa: E402

_ok = _ko = 0

SCHEMA = (
    """CREATE TABLE file_entrees (
        id INTEGER PRIMARY KEY AUTOINCREMENT, titre TEXT NOT NULL, chantier TEXT NOT NULL,
        fiche TEXT, lien TEXT, machine TEXT, rang INTEGER NOT NULL DEFAULT 0,
        lourde INTEGER NOT NULL DEFAULT 0, etat TEXT NOT NULL DEFAULT 'a_venir',
        prise_par TEXT, creee_par TEXT NOT NULL, creee_le TEXT NOT NULL, prise_le TEXT,
        close_le TEXT)""",
    """CREATE TABLE file_propositions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, genre TEXT NOT NULL, entree_id INTEGER,
        machine TEXT, ordre TEXT, par TEXT NOT NULL, etat TEXT NOT NULL DEFAULT 'ouverte',
        decidee_par TEXT, creee_le TEXT NOT NULL, decidee_le TEXT)""",
    """CREATE TABLE epingles (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fiche TEXT NOT NULL, cible TEXT NOT NULL,
        rang INTEGER NOT NULL DEFAULT 0, par TEXT, quand TEXT NOT NULL,
        UNIQUE (fiche, cible))""",
)
# Arrivée après les trois autres : une base de la première file ne l'a pas.
ACTIVITES = """CREATE TABLE file_activites (
    id INTEGER PRIMARY KEY AUTOINCREMENT, entree_id INTEGER NOT NULL, texte TEXT NOT NULL,
    par TEXT NOT NULL, quand TEXT NOT NULL)"""
# Arrivée avec les exécutants : une base d'avant ne l'a pas.
EXECUTANTS = """CREATE TABLE file_executants (
    id INTEGER PRIMARY KEY AUTOINCREMENT, entree_id INTEGER NOT NULL, claim TEXT NOT NULL,
    depuis TEXT NOT NULL, UNIQUE (entree_id, claim))"""
# Arrivée avec l'invitation d'un exécutant : une base d'avant ne l'a pas.
INVITATIONS = """CREATE TABLE file_invitations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, entree_id INTEGER NOT NULL, session TEXT NOT NULL,
    tenant TEXT NOT NULL, par TEXT NOT NULL, mot TEXT, quand TEXT NOT NULL, claim TEXT, accepte_le TEXT,
    UNIQUE (entree_id, session))"""
# La table telle qu'elle a d'abord été déclarée, sans `claim` ni `accepte_le` : une base à moitié mise à jour.
INVITATIONS_D_AVANT = """CREATE TABLE file_invitations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, entree_id INTEGER NOT NULL, session TEXT NOT NULL,
    tenant TEXT NOT NULL, par TEXT NOT NULL, mot TEXT, quand TEXT NOT NULL, UNIQUE (entree_id, session))"""
# Une base d'avant ne l'a pas.
ORDRE_APPLIQUE = "ALTER TABLE file_propositions ADD COLUMN ordre_applique TEXT"
# Arrivée avec garer un chantier : une base d'avant ne l'a pas.
CHANTIER = "ALTER TABLE file_propositions ADD COLUMN chantier TEXT"
# Arrivée avec la proposition d'une entrée : une base d'avant ne l'a pas.
PROPOSEE = ("ALTER TABLE file_entrees ADD COLUMN proposee_a TEXT",
            "ALTER TABLE file_entrees ADD COLUMN proposee_le TEXT")
PILOTE = "sess-20261029-1000-pilote-mon-projet"
AUTRE = "sess-20261029-1001-pilote-autre"
WORKER = "sess-20261029-1100-work-mon-projet"
WORKER2 = "sess-20261029-1101-work-mon-projet"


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
    except Exception as exc:                                # noqa: BLE001
        _ko += 1
        print(f"  ❌ {nom} — refusé, mais par {type(exc).__name__} : {exc}")
    else:
        _ko += 1
        print(f"  ❌ {nom} — rien n'a été refusé")


def base(tmp: str, tables: bool = True, activites: bool = True, executants: bool = True,
         ordre_applique: bool = True, chantier: bool = True, proposee: bool = True,
         invitations: bool = True) -> File:
    depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "f.db"))
    if tables:
        for sql in SCHEMA:
            depot.execute(sql)
        if ordre_applique:
            depot.execute(ORDRE_APPLIQUE)
        if chantier:
            depot.execute(CHANTIER)
        if proposee:
            for sql in PROPOSEE:
                depot.execute(sql)
        if activites:
            depot.execute(ACTIVITES)
        if executants:
            depot.execute(EXECUTANTS)
        if invitations:
            depot.execute(INVITATIONS_D_AVANT if invitations == "d'avant" else INVITATIONS)
    return File(depot)


def refuse_en_disant(nom: str, fn, exception, *mots: str) -> None:
    """Un refus de la bonne classe ET dont le message dit ce qu'il doit (un refus muet ou à côté
    passait pour tenu le 30/10)."""
    global _ok, _ko
    try:
        fn()
    except exception as exc:
        manquants = [m for m in mots if m not in str(exc)]
        if manquants:
            _ko += 1
            print(f"  ❌ {nom} — le message ne dit pas {manquants} : {exc}")
        else:
            _ok += 1
            print(f"  ✅ {nom}")
    except Exception as exc:                                # noqa: BLE001
        _ko += 1
        print(f"  ❌ {nom} — refusé, mais par {type(exc).__name__} : {exc}")
    else:
        _ko += 1
        print(f"  ❌ {nom} — rien n'a été refusé")


def titres(entrees) -> list[str]:
    return [e.titre for e in entrees]


def ajouter_et_lister() -> None:
    print("\nAJOUTER : EN BAS DE SA MACHINE, LES SANS-MACHINE À PART\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        a = f.ajouter(titre="a", chantier="mon-projet", par="owner", machine="desktop")
        f.ajouter(titre="b", chantier="mon-projet", par=PILOTE, machine="desktop", fiche="MON-12")
        f.ajouter(titre="c", chantier="autre", par="owner", machine="laptop", lourde=True)
        f.ajouter(titre="d", chantier="mon-projet", par="owner")
        verifie("une entrée naît à venir, au rang 1, avec qui l'a créée",
                (a.etat, a.rang, a.creee_par), ("a_venir", 1, "owner"))
        e = f.lister()
        verifie("par machine, dans l'ordre", {m: titres(l) for m, l in e.machines.items()},
                {"desktop": ["a", "b"], "laptop": ["c"]})
        verifie("les sans-machine à part", titres(e.sans_machine), ["d"])
        verifie("une seule machine, si on la demande", list(f.lister("laptop").machines), ["laptop"])
        verifie("lourde et fiche se gardent",
                (e.machines["laptop"][0].lourde, e.machines["desktop"][1].fiche), (True, "MON-12"))
        refuse("sans titre : refusé", lambda: f.ajouter(titre=" ", chantier="x", par="owner"), RefusDeFile)
        refuse("un titre sur deux lignes : refusé",
               lambda: f.ajouter(titre="a\nb", chantier="x", par="owner"), RefusDeFile)
        refuse("un chantier avec des espaces : refusé",
               lambda: f.ajouter(titre="t", chantier="mon projet", par="owner"), RefusDeFile)
        refuse("une fiche illisible : refusée",
               lambda: f.ajouter(titre="t", chantier="x", par="owner", fiche="mon-12"), RefusDeFile)
        refuse("une machine illisible : refusée",
               lambda: f.ajouter(titre="t", chantier="x", par="owner", machine="a b"), RefusDeFile)


def suivant_et_prendre() -> None:
    print("\nLE SUIVANT : SA MACHINE D'ABORD, PUIS LES SANS-MACHINE ; LE LOURD SELON LA PLACE\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        lourde = f.ajouter(titre="compiler", chantier="mon-projet", par="owner", machine="desktop",
                           lourde=True)
        f.ajouter(titre="relire", chantier="mon-projet", par="owner", machine="desktop")
        libre = f.ajouter(titre="libre", chantier="mon-projet", par="owner")
        verifie("avec de la place : la première de la machine, même lourde",
                f.suivant("desktop", place_pour_du_lourd=True).titre, "compiler")
        verifie("sans place : la lourde est sautée, la légère passe",
                f.suivant("desktop", place_pour_du_lourd=False).titre, "relire")
        verifie("une machine sans file : la première sans machine",
                f.suivant("laptop", place_pour_du_lourd=False).titre, "libre")
        verifie("suivant ne prend rien", f.entree(lourde.id).etat, "a_venir")

        verifie("aucune lourde prise", f.lourdes_prises(), 0)
        p = f.prendre(lourde.id, par=PILOTE)
        verifie("une lourde prise se compte", f.lourdes_prises(), 1)
        verifie("prise, par qui", (p.etat, p.prise_par, p.prise_le is not None), ("prise", PILOTE, True))
        refuse("prise deux fois : DejaPrise", lambda: f.prendre(lourde.id, par=AUTRE), DejaPrise)
        verifie("une prise n'est plus « suivante »",
                f.suivant("desktop", place_pour_du_lourd=True).titre, "relire")
        verifie("une prise reste en tête de sa machine",
                titres(f.lister().machines["desktop"]), ["compiler", "relire"])

        q = f.prendre(libre.id, par=AUTRE, machine="laptop")
        verifie("une sans-machine prise reçoit la machine qui la prend", q.machine, "laptop")

        fini = f.finir(lourde.id, par=PILOTE, lien="myeline#1")
        verifie("finie, elle ne compte plus", f.lourdes_prises(), 0)
        verifie("finie", (fini.etat, fini.close_le is not None), ("faite", True))
        refuse("finir deux fois : refusé", lambda: f.finir(lourde.id, par=PILOTE, lien="myeline#1"), EtatInterdit)
        refuse("prendre une faite : refusé", lambda: f.prendre(lourde.id, par=PILOTE), EtatInterdit)
        verifie("une faite sort de la file", titres(f.lister().machines["desktop"]), ["relire"])
        verifie("… et se lit dans les closes, si on les demande",
                titres(f.lister(closes=5).closes), ["compiler"])
        refuse("une entrée inconnue : Inconnue", lambda: f.prendre(999, par=PILOTE), Inconnue)
        refuse("suivant sans machine : refusé",
               lambda: f.suivant("", place_pour_du_lourd=True), RefusDeFile)

        # La course : l'écriture ne passe que si l'entrée est ENCORE à venir.
        r = f.ajouter(titre="course", chantier="mon-projet", par="owner", machine="desktop")
        f.depot.execute("UPDATE file_entrees SET etat = 'prise', prise_par = %s WHERE id = %s",
                        (AUTRE, r.id))
        # La vue d'avant la course : l'entrée lue « à venir », prise juste après par une autre.
        avant = f.entree(r.id).__dict__ | {"etat": "a_venir", "prise_par": None}
        vues = iter([type(r)(**avant)])
        f._connue = lambda i: next(vues, None) or File._connue(f, i)
        try:
            f.prendre(r.id, par=PILOTE)
            verifie("deux sessions prennent la même : la seconde est refusée", "passée", "refusée")
        except DejaPrise:
            verifie("deux sessions prennent la même : la seconde est refusée", "refusée", "refusée")
        finally:
            del f._connue
        verifie("… et la première la garde", f.entree(r.id).prise_par, AUTRE)


def ordre_et_bascule() -> None:
    print("\nRÉORDONNER : LA LISTE EXACTE ; BASCULER : UNE À VENIR SEULEMENT\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        a, b, c = (f.ajouter(titre=t, chantier="mon-projet", par="owner", machine="desktop")
                   for t in "abc")
        f.reordonner("desktop", [c.id, a.id, b.id])
        verifie("dans l'ordre donné", titres(f.lister().machines["desktop"]), ["c", "a", "b"])
        refuse("une entrée oubliée : OrdreIncomplet",
               lambda: f.reordonner("desktop", [c.id, a.id]), OrdreIncomplet)
        refuse("une entrée de trop : OrdreIncomplet",
               lambda: f.reordonner("desktop", [c.id, a.id, b.id, 99]), OrdreIncomplet)
        refuse("un identifiant deux fois : OrdreIncomplet",
               lambda: f.reordonner("desktop", [c.id, a.id, a.id, b.id]), OrdreIncomplet)
        f.prendre(c.id, par=PILOTE)
        refuse("une prise dans l'ordre : refusée (elle ne se réordonne pas)",
               lambda: f.reordonner("desktop", [c.id, b.id, a.id]), OrdreIncomplet)
        f.reordonner("desktop", [b.id, a.id])
        verifie("les prises gardent leur place, devant",
                titres(f.lister().machines["desktop"]), ["c", "b", "a"])

        x = f.basculer(a.id, "laptop")
        verifie("basculée, en bas de sa nouvelle machine", (x.machine, x.rang), ("laptop", 1))
        verifie("elle a quitté sa machine", titres(f.lister().machines["desktop"]), ["c", "b"])
        y = f.basculer(b.id, None)
        verifie("basculée sur aucune machine : là où il y a de la place", y.machine, None)
        refuse("une prise ne bascule pas", lambda: f.basculer(c.id, "laptop"), EtatInterdit)
        refuse("basculer là où elle est déjà : refusé", lambda: f.basculer(a.id, "laptop"), RefusDeFile)
        z = f.retirer(a.id)
        verifie("retirée", z.etat, "retiree")
        refuse("retirée deux fois : refusé", lambda: f.retirer(a.id), EtatInterdit)
        verifie("une machine vide ne s'affiche plus", "laptop" in f.lister().machines, False)


def croise(depot, glisse) -> None:
    """Le prochain dépôt est suivi, AVANT que la brique ne relise quoi que ce soit, d'un second
    dépôt qui se glisse (`glisse()`) — l'intercalage que deux écritures simultanées produisent."""
    vraie = depot.insere

    def puis(sql, params=()):
        depot.insere = vraie
        ident = vraie(sql, params)
        glisse()
        return ident
    depot.insere = puis


def deux_depots_croises() -> None:
    print("\nDEUX DÉPÔTS QUI SE CROISENT : CHACUN REÇOIT LE SIEN\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        autre = []
        croise(f.depot, lambda: autre.append(
            f.ajouter(titre="même titre", chantier="second", par=PILOTE, machine="laptop")))
        a = f.ajouter(titre="même titre", chantier="premier", par=PILOTE, machine="desktop")
        verifie("le témoin : la seconde entrée s'est bien glissée", len(autre), 1)
        verifie("même auteur, même titre : l'entrée rendue est la SIENNE",
                (a.chantier, a.machine, autre[0].chantier), ("premier", "desktop", "second"))
        x, y = (f.ajouter(titre=t, chantier="mon-projet", par="owner", machine="desktop") for t in "xy")
        autre.clear()
        croise(f.depot, lambda: autre.append(f.proposer("retrait", par=PILOTE, entree_id=y.id)))
        p = f.proposer("retrait", par=PILOTE, entree_id=x.id)
        verifie("le témoin : la seconde proposition s'est bien glissée", len(autre), 1)
        verifie("même auteur : la proposition rendue est la SIENNE",
                (p.entree_id, autre[0].entree_id), (x.id, y.id))


def propositions() -> None:
    print("\nPROPOSER, ACCEPTER, REFUSER\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        a, b = (f.ajouter(titre=t, chantier="mon-projet", par="owner", machine="desktop") for t in "ab")
        p = f.proposer("ordre", par=PILOTE, machine="desktop", ordre=[b.id, a.id])
        verifie("une proposition naît ouverte, avec son ordre",
                (p.etat, p.par, p.ordre), ("ouverte", PILOTE, (b.id, a.id)))
        verifie("rien ne bouge avant la décision", titres(f.lister().machines["desktop"]), ["a", "b"])
        verifie("la file montre les propositions ouvertes", [x.id for x in f.lister().propositions], [p.id])
        p = f.accepter(p.id, par="owner")
        verifie("acceptée : elle s'applique", titres(f.lister().machines["desktop"]), ["b", "a"])
        verifie("… et se ferme, avec qui l'a décidée", (p.etat, p.decidee_par), ("acceptee", "owner"))
        refuse("accepter deux fois : refusé", lambda: f.accepter(p.id, par="owner"), EtatInterdit)

        q = f.proposer("bascule", par=PILOTE, entree_id=a.id, machine="laptop")
        r = f.proposer("retrait", par=PILOTE, entree_id=a.id)
        f.refuser(r.id, par="owner")
        verifie("refusée : rien ne bouge, elle se ferme",
                (f.entree(a.id).etat, f.proposition(r.id).etat), ("a_venir", "refusee"))
        f.prendre(a.id, par=PILOTE)
        refuse("acceptée après que la file a bougé : le refus le dit",
               lambda: f.accepter(q.id, par="owner"), EtatInterdit)
        verifie("… et elle reste ouverte, à refuser", f.proposition(q.id).etat, "ouverte")
        refuse("proposer ce qui ne pourrait pas s'appliquer : refusé tout de suite",
               lambda: f.proposer("bascule", par=PILOTE, entree_id=a.id, machine="laptop"), EtatInterdit)
        refuse("un ordre incomplet ne se propose pas",
               lambda: f.proposer("ordre", par=PILOTE, machine="desktop", ordre=[]), OrdreIncomplet)
        refuse("un genre inconnu : refusé",
               lambda: f.proposer("supprimer", par=PILOTE, entree_id=a.id), RefusDeFile)
        refuse("une proposition inconnue : Inconnue", lambda: f.refuser(999, par="owner"), Inconnue)
        s = f.proposer("retrait", par=PILOTE, entree_id=b.id)
        f.accepter(s.id, par="owner")
        verifie("un retrait accepté retire", f.entree(b.id).etat, "retiree")

        # Un ordre proposé, puis le pilote prend la première (vu le 30/10 : « en trop : [48] ») :
        # la prise tombe de l'ordre, le reste s'applique.
        c, d, e = (f.ajouter(titre=t, chantier="mon-projet", par="owner", machine="laptop") for t in "cde")
        o = f.proposer("ordre", par=PILOTE, machine="laptop", ordre=[c.id, e.id, d.id])
        f.prendre(c.id, par=PILOTE)
        f.accepter(o.id, par="owner")
        verifie("une entrée prise depuis tombe de l'ordre ; le reste s'applique",
                [(x.titre, x.etat) for x in f.lister().machines["laptop"]],
                [("c", "prise"), ("e", "a_venir"), ("d", "a_venir")])
        # Une entrée à venir arrivée depuis : la proposition est périmée, le refus le dit.
        o2 = f.proposer("ordre", par=PILOTE, machine="laptop", ordre=[d.id, e.id])
        g = f.ajouter(titre="g", chantier="mon-projet", par="owner", machine="laptop")
        refuse("une entrée arrivée depuis manque : refusé", lambda: f.accepter(o2.id, par="owner"), OrdreIncomplet)
        verifie("… et elle reste ouverte, à refuser", f.proposition(o2.id).etat, "ouverte")
        f.retirer(g.id)


def garer_un_chantier() -> None:
    print("\nGARER UN CHANTIER, LE REPRENDRE\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        a = f.ajouter(titre="a", chantier="mon-jeu", par="owner", machine="desktop", fiche="JEU-1")
        b = f.ajouter(titre="b", chantier="mon-jeu", par="owner", machine="desktop", lourde=True)
        c = f.ajouter(titre="c", chantier="autre", par="owner", machine="desktop")
        d = f.ajouter(titre="d", chantier="mon-jeu", par="owner", machine="laptop")
        e = f.ajouter(titre="e", chantier="mon-jeu", par="owner")
        pris = f.ajouter(titre="pris", chantier="mon-jeu", par="owner", machine="desktop")
        f.prendre(pris.id, par=PILOTE)
        faite = f.ajouter(titre="faite", chantier="mon-jeu", par="owner", machine="desktop")
        f.prendre(faite.id, par=PILOTE)
        f.finir(faite.id, par=PILOTE, lien="MON-1")
        avant = {x.id: (x.machine, x.rang, x.fiche, x.lourde) for x in (a, b, d, e)}

        garees = f.garer("mon-jeu")
        verifie("garer prend toutes les entrées À VENIR du chantier", sorted(titres(garees)), ["a", "b", "d", "e"])
        verifie("… pas les prises ni les closes",
                (f.entree(pris.id).etat, f.entree(faite.id).etat), ("prise", "faite"))
        verifie("… ni un autre chantier", f.entree(c.id).etat, "a_venir")
        verifie("elles gardent machine, rang, fiche et taille",
                {x.id: (x.machine, x.rang, x.fiche, x.lourde) for x in garees}, avant)
        etat = f.lister()
        verifie("les colonnes actives ne les montrent plus",
                {m: titres(l) for m, l in etat.machines.items()}, {"desktop": ["pris", "c"]})
        verifie("… ni les sans-machine", titres(etat.sans_machine), [])
        verifie("elles sont rendues à part, par chantier, dans l'ordre de leur machine",
                {k: titres(v) for k, v in etat.garees.items()}, {"mon-jeu": ["e", "a", "b", "d"]})
        verifie("une machine demandée ne voit que ses garées",
                titres(f.lister("laptop").garees["mon-jeu"]), ["d"])
        verifie("une machine ne reste dans la file que par ses entrées actives",
                list(f.lister("laptop").machines), ["laptop"])
        verifie("la file ne propose jamais une garée", f.suivant("laptop", place_pour_du_lourd=True), None)
        refuse("une garée ne se prend pas", lambda: f.prendre(a.id, par=PILOTE), EtatInterdit)
        refuse("… ne se retire pas, le refus dit quoi faire",
               lambda: f.retirer(a.id), EtatInterdit)
        refuse("… ne se finit pas", lambda: f.finir(a.id, par=PILOTE, lien="MON-2"), EtatInterdit)
        refuse("… ne se bascule pas", lambda: f.basculer(a.id, "laptop"), EtatInterdit)
        # Le refus dit le chemin (reprendre le chantier), pas seulement « déjà garee ».
        for geste, fn in (("retirer", lambda: f.retirer(a.id)),
                          ("finir", lambda: f.finir(a.id, par=PILOTE, lien="MON-2"))):
            try:
                fn()
                dit = ""
            except EtatInterdit as exc:
                dit = str(exc)
            verifie(f"{geste} une garée : le refus dit de reprendre le chantier", "--proposer reprendre" in dit, True)
        refuse("garer deux fois : plus rien à garer", lambda: f.garer("mon-jeu"), EtatInterdit)
        refuse("un chantier illisible : refusé", lambda: f.garer("a b"), RefusDeFile)
        refuse("un chantier sans entrée : refusé", lambda: f.garer("inconnu"), EtatInterdit)
        refuse("reprendre un chantier sans garée : refusé", lambda: f.reprendre("autre"), EtatInterdit)

        # Reprendre : même machine, même ordre.
        repris = f.reprendre("mon-jeu")
        verifie("reprendre rend les entrées", sorted(titres(repris)), ["a", "b", "d", "e"])
        etat = f.lister()
        verifie("… sur leur machine, dans leur ordre",
                {m: titres(l) for m, l in etat.machines.items()},
                {"desktop": ["pris", "a", "b", "c"], "laptop": ["d"]})
        verifie("… et les sans-machine le restent", titres(etat.sans_machine), ["e"])
        verifie("… plus rien de garé", etat.garees, {})
        verifie("… rang, fiche, taille intacts",
                {x.id: (x.machine, x.rang, x.fiche, x.lourde) for x in (f.entree(i) for i in avant)}, avant)

        # Un rang pris entre-temps : en bas, et les suivantes avec elle (l'ordre ne s'inverse pas).
        f.garer("mon-jeu")
        n = f.ajouter(titre="n", chantier="autre", par="owner", machine="desktop")
        verifie("le rang de a est pris par une arrivée (même rang que a)", n.rang > 0, True)
        f.depot.execute("UPDATE file_entrees SET rang = %s WHERE id = %s", (f.entree(a.id).rang, n.id))
        f.reprendre("mon-jeu")
        verifie("rang pris : a va en bas, b la suit (ordre relatif tenu)",
                titres(f.lister().machines["desktop"]), ["pris", "n", "c", "a", "b"])
        verifie("une machine sans collision garde son rang", f.entree(d.id).rang, avant[d.id][1])

        # Les propositions.
        f.garer("mon-jeu")
        p = f.proposer("reprendre", par=PILOTE, chantier="mon-jeu")
        verifie("reprendre se propose : le chantier et les entrées touchées",
                (p.genre, p.chantier, p.etat, sorted(p.ordre)), ("reprendre", "mon-jeu", "ouverte", sorted([a.id, b.id, d.id, e.id])))
        verifie("rien ne bouge avant la décision", f.lister().garees.keys(), {"mon-jeu"})
        p = f.accepter(p.id, par="owner")
        verifie("acceptée : le chantier reprend, ce qui s'est appliqué est gardé",
                (p.etat, sorted(p.ordre_applique), p.modifiee, f.lister().garees),
                ("acceptee", sorted(p.ordre), False, {}))
        g = f.proposer("garer", par=PILOTE, chantier="mon-jeu")
        verifie("garer se propose", (g.genre, g.chantier, g.entree_id, g.machine), ("garer", "mon-jeu", None, None))
        verifie("la file montre la proposition ouverte", [x.id for x in f.lister().propositions], [g.id])
        refuse("garer un chantier qui n'a rien à venir : refusé tout de suite",
               lambda: f.proposer("garer", par=PILOTE, chantier="inconnu"), EtatInterdit)
        refuse("reprendre ce qui n'est pas garé : refusé tout de suite",
               lambda: f.proposer("reprendre", par=PILOTE, chantier="mon-jeu"), EtatInterdit)
        refuse("sans chantier : refusé", lambda: f.proposer("garer", par=PILOTE), RefusDeFile)
        refuse("un retrait ne vise pas un chantier",
               lambda: f.proposer("retrait", par=PILOTE, entree_id=c.id, chantier="mon-jeu"), RefusDeFile)
        refuse("retirer une garée ne se propose pas", lambda: (f.garer("autre"),
               f.proposer("retrait", par=PILOTE, entree_id=c.id)), EtatInterdit)
        f.reprendre("autre")
        f.accepter(g.id, par="owner")
        verifie("garer accepté : le chantier est garé", sorted(titres(f.lister().garees["mon-jeu"])), ["a", "b", "d", "e"])
        h = f.proposer("reprendre", par=PILOTE, chantier="mon-jeu")
        f.refuser(h.id, par="owner")
        verifie("refusée : rien ne bouge", (f.proposition(h.id).etat, len(f.lister().garees["mon-jeu"])), ("refusee", 4))
        r = f.rejouer(h.id)
        verifie("une reprise passée se rejoue : un geste neuf", (sorted(titres(r)), f.lister().garees, f.proposition(h.id).etat),
                (["a", "b", "d", "e"], {}, "refusee"))
        # Proposé garer, puis une entrée est prise depuis : elle tombe, le reste se gare.
        k = f.proposer("garer", par=PILOTE, chantier="mon-jeu")
        f.prendre(a.id, par=PILOTE)
        k = f.accepter(k.id, par="owner")
        verifie("une entrée prise depuis tombe du garage (et la trace le dit)",
                (sorted(k.ordre_applique), f.entree(a.id).etat, k.modifiee), (sorted([b.id, d.id, e.id]), "prise", False))

    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, chantier=False)
        f.ajouter(titre="x", chantier="mon-jeu", par="owner", machine="desktop")
        refuse("une base sans la colonne chantier : garer ne se propose pas, et le dit",
               lambda: f.proposer("garer", par=PILOTE, chantier="mon-jeu"), TablesAbsentes)
        verifie("… mais garer par l'owner direct reste possible", len(f.garer("mon-jeu")), 1)


def accepter_modifiee() -> None:
    print("\nACCEPTER UN ORDRE RÉARRANGÉ : « ACCEPTÉE, MODIFIÉE », L'ORDRE APPLIQUÉ GARDÉ\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        a, b, c, d = (f.ajouter(titre=t, chantier="mon-projet", par="owner", machine="desktop")
                      for t in "abcd")
        p = f.proposer("ordre", par=PILOTE, machine="desktop", ordre=[d.id, c.id, b.id, a.id])
        f.prendre(d.id, par=PILOTE)
        # L'owner garde la prise dans son ordre (la fenêtre la montre barrée) : elle tombe.
        p = f.accepter(p.id, par="owner", ordre=[d.id, a.id, c.id, b.id])
        verifie("l'ordre de l'owner s'applique, pas celui proposé",
                titres(e for e in f.lister().machines["desktop"] if e.etat == "a_venir"), ["a", "c", "b"])
        verifie("… la proposition se ferme acceptée, modifiée, l'ordre appliqué gardé",
                (p.etat, p.decidee_par, p.modifiee, p.ordre_applique, p.ordre),
                ("acceptee", "owner", True, (a.id, c.id, b.id), (d.id, c.id, b.id, a.id)))

        e = f.ajouter(titre="e", chantier="mon-projet", par="owner", machine="desktop")
        q = f.proposer("ordre", par=PILOTE, machine="desktop", ordre=[e.id, a.id, c.id, b.id])
        q = f.accepter(q.id, par="owner", ordre=[e.id, a.id, c.id, b.id])
        verifie("accepter avec l'ordre proposé lui-même : acceptée, pas modifiée",
                (q.etat, q.modifiee, q.ordre_applique), ("acceptee", False, (e.id, a.id, c.id, b.id)))
        f.prendre(e.id, par=PILOTE)
        r = f.proposer("ordre", par=PILOTE, machine="desktop", ordre=[c.id, b.id, a.id])
        f.prendre(c.id, par=PILOTE)
        r = f.accepter(r.id, par="owner")
        verifie("acceptée telle quelle, une prise tombée depuis : pas modifiée",
                (r.modifiee, r.ordre_applique), (False, (b.id, a.id)))

        g = f.ajouter(titre="g", chantier="autre", par="owner", machine="laptop")
        s_ = f.proposer("ordre", par=PILOTE, machine="desktop", ordre=[b.id, a.id])
        refuse("une entrée d'une autre machine dans l'ordre de l'owner : refusée",
               lambda: f.accepter(s_.id, par="owner", ordre=[a.id, b.id, g.id]), OrdreIncomplet)
        refuse("un ordre de l'owner incomplet : refusé",
               lambda: f.accepter(s_.id, par="owner", ordre=[a.id]), OrdreIncomplet)
        verifie("… et la proposition reste ouverte", f.proposition(s_.id).etat, "ouverte")
        t = f.proposer("retrait", par=PILOTE, entree_id=g.id)
        refuse("un retrait ne se réarrange pas", lambda: f.accepter(t.id, par="owner", ordre=[g.id]),
               RefusDeFile)
        verifie("… il reste ouvert, l'entrée à venir", (f.proposition(t.id).etat, f.entree(g.id).etat),
                ("ouverte", "a_venir"))

    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, ordre_applique=False)
        a, b = (f.ajouter(titre=t, chantier="mon-projet", par="owner", machine="desktop") for t in "ab")
        p = f.proposer("ordre", par=PILOTE, machine="desktop", ordre=[b.id, a.id])
        verifie("une base sans ordre_applique : la proposition se lit", f.proposition(p.id).ordre_applique, ())
        refuse("… un ordre réarrangé y est refusé (il ne serait pas gardé)",
               lambda: f.accepter(p.id, par="owner", ordre=[a.id, b.id]), TablesAbsentes)
        verifie("… avant d'appliquer : rien n'a bougé",
                (titres(f.lister().machines["desktop"]), f.proposition(p.id).etat), (["a", "b"], "ouverte"))
        p = f.accepter(p.id, par="owner")
        verifie("… accepter tel quel y passe", (p.etat, titres(f.lister().machines["desktop"])),
                ("acceptee", ["b", "a"]))


def passees_et_rejouer() -> None:
    print("\nLES PROPOSITIONS PASSÉES : RÉCENTES D'ABORD ; LES REJOUER, UN GESTE NEUF\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        a, b, c = (f.ajouter(titre=t, chantier="mon-projet", par="owner", machine="desktop")
                   for t in "abc")
        p1 = f.proposer("ordre", par=PILOTE, machine="desktop", ordre=[c.id, b.id, a.id])
        p2 = f.proposer("retrait", par=PILOTE, entree_id=a.id)
        p3 = f.proposer("bascule", par=PILOTE, entree_id=b.id, machine="laptop")
        f.accepter(p1.id, par="owner")
        f.refuser(p2.id, par="owner")
        verifie("les passées : décidées seulement, les plus récentes d'abord",
                [p.id for p in f.propositions_passees()], [p2.id, p1.id])
        verifie("… la limite tient", [p.id for p in f.propositions_passees(1)], [p2.id])
        refuse("une limite hors bornes : refusée", lambda: f.propositions_passees(0), RefusDeFile)
        refuse("rejouer une ouverte : refusé (elle s'accepte)", lambda: f.rejouer(p3.id), EtatInterdit)

        # La file bouge : a prise, d arrivée depuis.
        f.reordonner("desktop", [a.id, b.id, c.id])
        f.prendre(a.id, par=PILOTE)
        d = f.ajouter(titre="d", chantier="mon-projet", par="owner", machine="desktop")
        noms = {e.id: (e.titre, e.etat) for e in f.entrees_des([f.proposition(p1.id)]).values()}
        verifie("les entrées d'une proposition, dans leur état d'aujourd'hui",
                noms, {a.id: ("a", "prise"), b.id: ("b", "a_venir"), c.id: ("c", "a_venir")})
        # Décidées il y a longtemps : un rejeu qui toucherait l'origine se verrait (pas la même seconde).
        f.depot.execute("UPDATE file_propositions SET decidee_le = '2026-10-01 10:00:00' WHERE etat <> 'ouverte'")
        avant = f.proposition(p1.id)
        f.rejouer(p1.id)
        verifie("rejouée : son ordre s'applique, la prise tombe, l'arrivée depuis suit",
                titres(e for e in f.lister().machines["desktop"] if e.etat == "a_venir"), ["c", "b", "d"])
        verifie("… la proposition d'origine ne change pas", f.proposition(p1.id), avant)
        f.rejouer(p1.id, ordre=[a.id, d.id, b.id, c.id])
        verifie("rejouée réarrangée : l'ordre de l'owner, la prise tombe",
                titres(e for e in f.lister().machines["desktop"] if e.etat == "a_venir"), ["d", "b", "c"])
        verifie("… la proposition d'origine ne change toujours pas", f.proposition(p1.id), avant)
        refuse("rejouée réarrangée, une entrée oubliée : refusé",
               lambda: f.rejouer(p1.id, ordre=[b.id, c.id]), OrdreIncomplet)
        avant2 = f.proposition(p2.id)
        f.rejouer(p2.id)
        verifie("un retrait refusé, rejoué : l'entrée se retire — l'origine reste refusée",
                (f.entree(a.id).etat, f.proposition(p2.id)), ("retiree", avant2))
        refuse("rejouer ce qui ne peut plus s'appliquer : le refus le dit",
               lambda: f.rejouer(p2.id), EtatInterdit)
        refuse("un retrait rejoué ne se réarrange pas", lambda: f.rejouer(p2.id, ordre=[a.id]), RefusDeFile)


def epingles() -> None:
    print("\nLES ÉPINGLES : UNE FICHE, UNE CIBLE, L'ORDRE DONNÉ\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e1 = f.epingler("MON-29", BORD, par="owner")
        e2 = f.epingler("MON-30", BORD)
        f.epingler("MON-29", "mon-projet")
        verifie("en dernier, dans leur cible", [(e.fiche, e.rang) for e in f.epingles(BORD)],
                [("MON-29", 1), ("MON-30", 2)])
        verifie("toutes, par cible", [(e.cible, e.fiche) for e in f.epingles()],
                [("bord", "MON-29"), ("bord", "MON-30"), ("mon-projet", "MON-29")])
        refuse("épinglée deux fois au même endroit : refusé",
               lambda: f.epingler("MON-29", BORD), RefusDeFile)
        refuse("une fiche illisible : refusée", lambda: f.epingler("mon 29", BORD), RefusDeFile)
        refuse("une cible illisible : refusée", lambda: f.epingler("MON-31", "mon projet"), RefusDeFile)
        f.ordonner_epingles(BORD, [e2.id, e1.id])
        verifie("dans l'ordre donné", [e.fiche for e in f.epingles(BORD)], ["MON-30", "MON-29"])
        refuse("un ordre qui en oublie une : refusé",
               lambda: f.ordonner_epingles(BORD, [e2.id]), OrdreIncomplet)
        f.desepingler(e2.id)
        verifie("désépinglée", [e.fiche for e in f.epingles(BORD)], ["MON-29"])
        refuse("désépingler une inconnue : Inconnue", lambda: f.desepingler(e2.id), Inconnue)


def activites() -> None:
    print("\nL'ACTIVITÉ D'UNE ENTRÉE PRISE : CHAQUE ÉTAPE RESTE, LA DERNIÈRE EST EN COURS\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="builder", chantier="mon-projet", par="owner", machine="desktop")
        autre = f.ajouter(titre="autre", chantier="mon-projet", par="owner", machine="desktop")
        refuse("à venir : pas d'activité", lambda: f.dire_activite(e.id, "export", par=PILOTE), EtatInterdit)
        f.prendre(e.id, par=PILOTE)
        f.dire_activite(e.id, "export du décor HD", par=PILOTE)
        pris = f.dire_activite(e.id, "construction signée", par=PILOTE)
        verifie("la dernière étape est l'activité", (pris.activite, pris.activite_par),
                ("construction signée", PILOTE))
        verifie("chaque étape reste, dans l'ordre", [a.texte for a in f.activites(e.id)],
                ["export du décor HD", "construction signée"])
        liste = {x.id: x for x in f.lister().machines["desktop"]}
        verifie("la file la porte, l'autre entrée n'en a pas",
                (liste[e.id].activite, liste[autre.id].activite), ("construction signée", None))
        refuse("sur deux lignes : refusée", lambda: f.dire_activite(e.id, "a\nb", par=PILOTE), RefusDeFile)
        refuse("vide : refusée", lambda: f.dire_activite(e.id, " ", par=PILOTE), RefusDeFile)
        refuse("une inconnue : Inconnue", lambda: f.dire_activite(999, "x", par=PILOTE), Inconnue)
        fin = f.finir(e.id, par=PILOTE, lien="MON-12")
        verifie("faite : sa dernière activité se lit encore", fin.activite, "construction signée")
        refuse("faite : plus d'activité", lambda: f.dire_activite(e.id, "dépôt", par=PILOTE), EtatInterdit)
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, activites=False)
        e = f.ajouter(titre="t", chantier="x", par="owner", machine="desktop")
        f.prendre(e.id, par=PILOTE)
        verifie("une base de la première file : la file se lit, sans activité",
                f.lister().machines["desktop"][0].activite, None)
        verifie("et l'historique est vide, sans erreur", f.activites(e.id), [])
        refuse("dire une activité : TablesAbsentes, qui le dit",
               lambda: f.dire_activite(e.id, "export", par=PILOTE), TablesAbsentes)


def executants() -> None:
    print("\nLES EXÉCUTANTS : UNE ENTRÉE PRISE SE CONFIE À SES WORKERS\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="builder", chantier="mon-projet", par="owner", machine="desktop")
        autre = f.ajouter(titre="autre", chantier="mon-projet", par="owner", machine="desktop")
        refuse("à venir : refusée, prends-la d'abord", lambda: f.confier(e.id, WORKER), EtatInterdit)
        try:
            f.confiable(e.id)
        except EtatInterdit as exc:
            verifie("le refus dit quoi faire", "prends-la d'abord" in str(exc), True)
        verifie("… et l'entrée reste à venir, sans exécutant",
                (f.entree(e.id).etat, f.entree(e.id).executants), ("a_venir", []))
        refuse("une inconnue : Inconnue", lambda: f.confier(999, WORKER), Inconnue)
        refuse("un identifiant illisible : Inconnue", lambda: f.confiable("x"), Inconnue)
        f.prendre(e.id, par=PILOTE)
        verifie("prise : confiable, sans rien écrire",
                (f.confiable(e.id).id, f.entree(e.id).executants), (e.id, []))
        x = f.confier(e.id, WORKER)
        verifie("confiée : le lien, depuis maintenant", (x.entree_id, x.claim, x.depuis is not None),
                (e.id, WORKER, True))
        f.confier(e.id, WORKER2)
        verifie("deux workers sur une entrée, le plus ancien d'abord",
                [c.claim for c in f.entree(e.id).executants], [WORKER, WORKER2])
        refuse("confiée deux fois au même claim : refusé", lambda: f.confier(e.id, WORKER), RefusDeFile)
        refuse("un claim vide : refusé", lambda: f.confier(e.id, " "), RefusDeFile)
        liste = {x.id: x for x in f.lister().machines["desktop"]}
        verifie("la file les porte, l'autre entrée n'en a pas",
                ([c.claim for c in liste[e.id].executants], liste[autre.id].executants),
                ([WORKER, WORKER2], []))
        f.finir(e.id, par=PILOTE, lien="myeline#2")
        refuse("faite : refusée", lambda: f.confier(e.id, "sess-20261029-1102-work-x"), EtatInterdit)
        verifie("faite : ses exécutants se lisent encore",
                [c.claim for c in f.lister(closes=5).closes[0].executants], [WORKER, WORKER2])
        f.prendre(autre.id, par=PILOTE)
        f.retirer(autre.id)
        refuse("retirée : refusée", lambda: f.confier(autre.id, WORKER), EtatInterdit)
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, executants=False)
        e = f.ajouter(titre="t", chantier="x", par="owner", machine="desktop")
        f.prendre(e.id, par=PILOTE)
        verifie("une base sans la table : la file se lit, sans exécutants",
                f.lister().machines["desktop"][0].executants, [])
        verifie("… confiable se juge quand même (la table n'y est pour rien)", f.confiable(e.id).id, e.id)
        refuse("confier : TablesAbsentes, qui le dit", lambda: f.confier(e.id, WORKER), TablesAbsentes)
        try:
            f.confier(e.id, WORKER)
        except TablesAbsentes as exc:
            verifie("le refus nomme la table", "file_executants" in str(exc), True)


def claim(sess, type_="pilote", statut="open", agent="agent-p", parent=None, ouvert="2026-10-30 08:00:00",
          expire="2026-10-30 20:00:00", ferme=None, projet="mon-projet") -> EtatDuClaim:
    return EtatDuClaim(sess, statut, type_, parent, agent, projet, ouvert, ferme, expire)


def message(fn) -> str:
    try:
        fn()
    except RefusDeFile as exc:
        return str(exc)
    return "(rien refusé)"


def gardes() -> None:
    print("\nLES GARDES DU GESTE : LE REFUS DIT QUOI FAIRE\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        # Un worker s'ouvre sur une entrée.
        refuse("un worker sans entrée : SansEntree", lambda: entree_exigee(PILOTE, None), SansEntree)
        verifie("… le refus donne la commande, avec le parent",
                "--parent " + PILOTE + " --entree <id>" in message(lambda: entree_exigee(PILOTE, " ")), True)
        verifie("sans parent : rien à exiger", entree_exigee(None, None), None)
        verifie("un worker avec son entrée : passe", entree_exigee(PILOTE, 12), None)

        # Un pilote ne confie que ce qu'il tient.
        e = f.ajouter(titre="builder", chantier="mon-projet", par="owner", machine="desktop")
        f.prendre(e.id, par=AUTRE)
        refuse("une entrée tenue par un autre pilote : PasTenue",
               lambda: f.confiable(e.id, pilote=PILOTE), PasTenue)
        verifie("… le refus nomme qui la tient et dit quoi faire",
                all(m in message(lambda: f.confier(e.id, WORKER, pilote=PILOTE))
                    for m in (AUTRE, "brain file --prendre")), True)
        verifie("… et rien n'est confié", f.entree(e.id).executants, [])
        repris = "sess-20261030-0900-pilote-mon-projet"
        verifie("un claim de la même session (le pilote repris) la tient : confiable",
                f.confiable(e.id, pilote=repris, claims_du_pilote=[AUTRE]).id, e.id)
        verifie("son propre claim la tient : confiée", f.confier(e.id, WORKER, pilote=AUTRE).claim, WORKER)
        g = f.ajouter(titre="à l'owner", chantier="mon-projet", par="owner", machine="desktop")
        f.prendre(g.id, par="owner")
        refuse("prise par l'owner : un pilote ne la confie pas", lambda: f.confiable(g.id, pilote=PILOTE),
               PasTenue)
        verifie("sans pilote nommé : seule la prise compte", f.confiable(g.id).id, g.id)

        # Une entrée ne se ferme pas sans trace.
        refuse("finir sans lien : SansTrace", lambda: f.finir(g.id, par="owner"), SansTrace)
        verifie("… le refus donne la commande", f"brain file --finir {g.id} --lien" in
                message(lambda: f.finir(g.id, par="owner")), True)
        verifie("… et l'entrée reste prise", f.entree(g.id).etat, "prise")
        refuse("un lien illisible : refusé", lambda: f.finir(g.id, par="owner", lien="ma PR"), RefusDeFile)
        for lien in ("mon-projet#312", "mon-org/mon-projet#312", "MON-355", "https://forge/pulls/3"):
            verifie(f"« {lien} » est une trace", bool(LIEN.match(lien)), True)
        fin = f.finir(g.id, par="owner", lien="brain#1")
        verifie("finie avec son lien, qui devient le sien", (fin.etat, fin.lien), ("faite", "brain#1"))
        h = f.ajouter(titre="avec lien", chantier="mon-projet", par="owner", machine="desktop",
                      lien="atelier#5")
        verifie("le lien de l'entrée suffit", (f.finir(h.id, par="owner").lien), "atelier#5")


def garde_de_la_pr() -> None:
    print("\nLA GARDE D'UNE PR : LA SESSION TIENT UNE ENTRÉE PRISE\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        p = claim(PILOTE)
        g = f.garde_de_la_pr([p], machine="desktop")
        verifie("un pilote sans entrée : concerné, refusé", (g.concernee, g.tient), (True, False))
        verifie("… le refus donne les deux commandes, chantier et machine remplis",
                all(m in (g.refus or "") for m in ('brain file --ajouter "<titre>" --chantier mon-projet '
                                                   '--machine desktop', "brain file --prendre <id>")), True)
        e = f.ajouter(titre="la PR", chantier="mon-projet", par=PILOTE, machine="desktop")
        verifie("une entrée à venir ne suffit pas", f.garde_de_la_pr([p]).tient, False)
        f.prendre(e.id, par=PILOTE)
        g = f.garde_de_la_pr([p])
        verifie("prise : il tient, et la garde dit laquelle", (g.tient, [x.id for x in g.entrees], g.refus),
                (True, [e.id], None))
        verifie("un claim fermé de la même session la tient aussi (le pilote repris)",
                f.garde_de_la_pr([claim(PILOTE, statut="closed"),
                                  claim("sess-20261030-0900-pilote-mon-projet")]).tient, True)
        w = claim(WORKER, type_="work", parent=PILOTE, agent="agent-w")
        verifie("un worker sans entrée confiée : refusé, et le refus parle du pilote",
                (f.garde_de_la_pr([w]).tient, "--parent " + PILOTE in (f.garde_de_la_pr([w]).refus or "")),
                (False, True))
        f.confier(e.id, WORKER, pilote=PILOTE)
        verifie("le worker tient l'entrée qu'on lui confie", f.garde_de_la_pr([w]).tient, True)
        seul = "sess-20261030-0800-work-seul"
        for type_ in ("work", "brain", "explore", "learning", "chill"):
            g = f.garde_de_la_pr([claim(seul, type_=type_, agent="agent-s")], machine="desktop")
            verifie(f"une session {type_} sans entrée : concernée, refusée",
                    (g.concernee, g.tient), (True, False))
        verifie("… le refus lui donne SON geste : ajouter et prendre d'un coup, dans son chantier",
                all(m in (g.refus or "") for m in (seul, 'brain file --ajouter "<titre>" --chantier mon-projet '
                                                         '--machine desktop --prendre')), True)
        s = f.ajouter(titre="la sienne", chantier="mon-projet", par=seul, machine="desktop", prendre=True)
        verifie("ajoutée prise d'un seul geste : elle la tient, la garde passe",
                (s.etat, s.prise_par, f.garde_de_la_pr([claim(seul, type_="work", agent="agent-s")]).tient),
                ("prise", seul, True))
        g = f.garde_de_la_pr([])
        verifie("une session sans claim : pas concernée, et c'est dit", (g.concernee, bool(g.raison)),
                (False, True))
        f.finir(e.id, par=PILOTE, lien="myeline#9")
        verifie("finie : il ne tient plus rien", f.garde_de_la_pr([p]).tient, False)


def ecarts() -> None:
    print("\nLES ÉCARTS : CE QUI NE SE REFUSE PAS, ET SE SIGNALE\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        maintenant = datetime(2026, 10, 30, 12, 0, 0)
        seule = claim(PILOTE)
        verifie("un pilote vivant qui ne tient rien : hors de la file",
                [(x.genre, x.cible) for x in f.ecarts({PILOTE: seule}, maintenant=maintenant)],
                [("session_hors_file", PILOTE)])
        verifie("… depuis l'ouverture de son claim",
                str(f.ecarts({PILOTE: seule}, maintenant=maintenant)[0].depuis), "2026-10-30 08:00:00")
        x = "sess-20261030-0800-work-x"
        verifie("une session work vivante qui ne tient rien : hors de la file aussi",
                [(y.genre, y.cible, y.chantier) for y in f.ecarts({x: claim(x, type_="work", agent="agent-x")},
                                                                  maintenant=maintenant)],
                [("session_hors_file", x, "mon-projet")])
        verifie("une session brain aussi",
                [y.genre for y in f.ecarts({x: claim(x, type_="brain", agent="agent-x")}, maintenant=maintenant)],
                ["session_hors_file"])
        w1, w2 = "sess-20261031-0800-work-x", "sess-20261031-0900-work-x"
        t = f.ajouter(titre="la sienne", chantier="mon-projet", par=w1, machine="desktop", prendre=True)
        f.depot.execute("UPDATE file_entrees SET prise_le = %s WHERE id = %s", (str(maintenant), t.id))
        verifie("une session work qui tient par un autre claim de sa session (reprise) : pas d'écart",
                f.ecarts({w1: claim(w1, type_="work", statut="closed", agent="agent-x", ferme="2026-10-30 11:00:00"),
                          w2: claim(w2, type_="work", agent="agent-x")}, maintenant=maintenant), [])
        f.finir(t.id, par=w2, lien="MON-359")
        for type_ in TYPES_SANS_ECART:
            verifie(f"une session {type_} n'est pas jugée (l'exception, à trancher par l'owner)",
                    f.ecarts({x: claim(x, type_=type_, agent="agent-x")}, maintenant=maintenant), [])
        verifie("les exceptions sont explore, learning, chill — et seulement elles",
                TYPES_SANS_ECART, ("explore", "learning", "chill"))
        e = f.ajouter(titre="builder", chantier="mon-projet", par=PILOTE, machine="desktop")
        f.prendre(e.id, par=PILOTE)
        f.depot.execute("UPDATE file_entrees SET prise_le = '2026-10-30 11:30:00' WHERE id = %s", (e.id,))
        verifie("il la tient, prise il y a 30 min : aucun écart",
                f.ecarts({PILOTE: seule}, maintenant=maintenant), [])
        tard = maintenant + timedelta(minutes=31)
        x = f.ecarts({PILOTE: seule}, maintenant=tard)
        verifie("plus d'1 h sans étape : entree_sans_etape, depuis la prise",
                [(y.genre, y.cible, str(y.depuis)) for y in x],
                [("entree_sans_etape", f"#{e.id}", "2026-10-30 11:30:00")])
        verifie("… le texte dit la commande", f"brain file --activite {e.id}" in x[0].texte, True)
        verifie("… et porte le chantier de l'entrée (l'interface la montre au chantier)",
                (x[0].chantier, x[0].entree, x[0].claim), ("mon-projet", e.id, PILOTE))
        verifie("le seuil est d'une heure (tranché de l'owner)", SEUIL_ETAPE, timedelta(hours=1))
        f.depot.execute("INSERT INTO file_activites (entree_id, texte, par, quand) VALUES "
                        "(%s, 'export', %s, '2026-10-30 12:10:00')", (e.id, PILOTE))
        verifie("une étape écrite remet le compteur à zéro", f.ecarts({PILOTE: seule}, maintenant=tard), [])

        ferme = claim(PILOTE, statut="closed", ferme="2026-10-30 12:20:00", agent="agent-mort")
        x = f.ecarts({PILOTE: ferme}, maintenant=tard)
        verifie("tenue par un claim fermé : orpheline, depuis sa fermeture",
                [(y.genre, y.claim, str(y.depuis)) for y in x],
                [("entree_orpheline", PILOTE, "2026-10-30 12:20:00")])
        plante = claim(PILOTE, expire="2026-10-30 12:15:00", agent="agent-mort")
        verifie("tenue par un claim ouvert sans signe de vie : orpheline (planté)",
                [("planté" in y.texte, y.genre) for y in f.ecarts({PILOTE: plante}, maintenant=tard)],
                [(True, "entree_orpheline")])
        verifie("tenue par un claim introuvable : orpheline",
                [y.genre for y in f.ecarts({}, maintenant=tard)], ["entree_orpheline"])
        verifie("un claim illisible (None) : pas jugé", f.ecarts({PILOTE: None}, maintenant=tard), [])
        repris = claim("sess-20261030-1230-pilote-mon-projet", agent="agent-mort")
        verifie("fermé, mais sa session vit sous un autre claim : tenue",
                f.ecarts({PILOTE: ferme, repris.sess_id: repris}, maintenant=tard), [])
        verifie("en pause : il vit, pas orpheline",
                f.ecarts({PILOTE: claim(PILOTE, statut="paused", expire="2026-10-30 09:00:00")},
                         maintenant=tard), [])
        g = f.ajouter(titre="à l'owner", chantier="mon-projet", par="owner", machine="desktop")
        f.prendre(g.id, par="owner")
        f.depot.execute("UPDATE file_entrees SET prise_le = '2026-10-30 12:30:00' WHERE id = %s", (g.id,))
        verifie("prise par l'owner : jamais orpheline", f.ecarts({PILOTE: seule}, maintenant=tard), [])

        # Un worker : il tient l'entrée qu'on lui confie, sinon il travaille hors de la file.
        w = claim(WORKER, type_="work", parent=PILOTE)
        verifie("un worker vivant sans entrée confiée : hors de la file",
                [(y.genre, y.cible) for y in f.ecarts({PILOTE: seule, WORKER: w}, maintenant=tard)],
                [("session_hors_file", WORKER)])
        f.confier(e.id, WORKER, pilote=PILOTE)
        verifie("confiée : plus d'écart", f.ecarts({PILOTE: seule, WORKER: w}, maintenant=tard), [])
        f.finir(e.id, par=PILOTE, lien="myeline#3")
        x = f.ecarts({PILOTE: seule}, maintenant=tard)
        verifie("finie : le pilote est hors de la file depuis la fin de sa dernière entrée",
                [(y.genre, y.depuis is not None and str(y.depuis) > "2026-10-30 08:00:00") for y in x],
                [("session_hors_file", True)])


def reprise_entree() -> None:
    print("\nLA REPRISE EXPLICITE D'UNE ENTRÉE ORPHELINE\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        nouveau = "sess-20261220-0100-work-mon-projet"
        e = f.ajouter(titre="suite", chantier="mon-projet", par=PILOTE, machine="desktop",
                      lourde=True, fiche="MON-366", lien="myeline#2")
        claims = {PILOTE: claim(PILOTE, statut="closed")}

        def reprendre():
            return f.reprendre_entree(e.id, par=nouveau, claims=claims)

        refuse("à venir : on la prend", reprendre, EtatInterdit)
        f.prendre(e.id, par=PILOTE)
        f.dire_activite(e.id, "première étape", par=PILOTE)
        refuse_en_disant("prendre ne reprend jamais implicitement", lambda: f.prendre(e.id, par=nouveau),
                         DejaPrise, "--reprendre-entree", str(e.id))
        for projet in ("mon-projet", "mon-projet-site"):
            acteur = Acteur.du_claim(claim(nouveau, type_="work", projet=projet))
            verifie(f"reprise du chantier par {projet}", f.autoriser("reprendre_entree", acteur, entree_id=e.id), None)
        for projet in (None, "ailleurs"):
            acteur = Acteur.du_claim(claim(PILOTE, type_="work", projet=projet))
            refuse(f"même créateur, projet {projet} : refus",
                   lambda: f.autoriser("reprendre_entree", acteur, entree_id=e.id), Interdit)
        for acteur in (Acteur.l_owner(), Acteur.du_claim(claim(nouveau, projet="ailleurs"))):
            verifie(f"droits du {acteur.role}", f.autoriser("reprendre_entree", acteur, entree_id=e.id), None)

        claims.clear()
        refuse("claim introuvable", reprendre, DejaPrise)
        claims[PILOTE] = None
        refuse("claim illisible", reprendre, DejaPrise)
        for statut in ("paused", "waiting_human", "open", "inconnu"):
            claims[PILOTE] = claim(PILOTE, statut=statut)
            refuse(f"tenant {statut} même expiré", reprendre, DejaPrise)
        claims[PILOTE] = claim(PILOTE, statut="closed")
        claims[WORKER2] = claim(WORKER2, expire=None)
        refuse("autre claim de la même session", reprendre, DejaPrise)
        del claims[WORKER2]
        f.confier(e.id, WORKER)
        refuse("exécutant introuvable", reprendre, DejaPrise)
        for statut in ("open", "paused", "waiting_human"):
            claims[WORKER] = claim(WORKER, statut=statut, agent="worker")
            refuse(f"exécutant {statut}", reprendre, DejaPrise)
        verifie("aucun refus ne modifie la prise", f.entree(e.id).prise_par, PILOTE)
        claims[WORKER] = claim(WORKER, statut="failed", agent="worker")
        r = reprendre()
        verifie("même entrée, même place, même travail",
                (r.id, r.etat, r.prise_par, r.machine, r.rang, r.lourde, r.fiche, r.lien, r.creee_par),
                (e.id, "prise", nouveau, e.machine, e.rang, e.lourde, e.fiche, e.lien, PILOTE))
        verifie("l'historique porte les deux tenants", [(a.par, a.texte) for a in f.activites(e.id)],
                [(PILOTE, "première étape"), (nouveau, f"Reprise de {PILOTE}")])
        verifie("le nouveau claim tient l'entrée", [x.id for x in f.tenues([nouveau])], [e.id])
        ancien = Acteur.du_claim(claim(WORKER2, type_="work"), claims=[WORKER])
        refuse("un ancien worker revenu sous un autre claim ne finit plus l'entrée",
               lambda: f.autoriser("finir", ancien, entree_id=e.id), Interdit)
        verifie("l'ancienne délégation ne passe plus la garde de PR", f.tenues(ancien.siens), [])
        refuse("pas de deuxième reprise", reprendre, DejaPrise)
        f.finir(e.id, par=nouveau)
        refuse("faite : refus", reprendre, EtatInterdit)

    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, activites=False, executants=False)
        e = f.ajouter(titre="ancienne base", chantier="mon-projet", par=PILOTE, prendre=True)
        claims = {PILOTE: claim(PILOTE, expire=None)}
        refuse("un claim ouvert sans échéance reste vivant", reprendre, DejaPrise)
        claims[PILOTE] = claim(PILOTE, agent=None, expire=None)
        refuse("un tenant ouvert sans agent_session reste protégé", reprendre, DejaPrise)
        claims[PILOTE] = claim(PILOTE, statut="failed")
        verifie("claim failed, base sans tables facultatives", reprendre().prise_par, nouveau)
        e = f.ajouter(titre="manuelle", chantier="mon-projet", par="owner", prendre=True)
        refuse("une prise manuelle n'est pas un claim fermé", reprendre, EtatInterdit)

    # La même conversation reprend son travail deux jours plus tard.
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        ancien = "sess-20260101-1000-brain-myeline"
        nouveau = "sess-20260103-1000-brain-myeline"
        e = f.ajouter(titre="MON-366", chantier="myeline", par=ancien, prendre=True)
        claims = {ancien: claim(ancien, type_="brain", statut="closed", agent="conversation", projet="myeline"),
                  nouveau: claim(nouveau, type_="brain", expire=None, agent="conversation", projet="myeline")}
        refuse("un tiers ne prend pas le travail de la conversation revenue",
               lambda: f.reprendre_entree(e.id, par=WORKER, claims=claims), DejaPrise)
        claims[WORKER2] = claim(WORKER2, agent="conversation", expire=None)
        refuse("un troisième claim vivant de la conversation bloque encore", reprendre, DejaPrise)
        del claims[WORKER2]
        verifie("le repreneur lui-même ne bloque pas", reprendre().prise_par, nouveau)

    # La seconde porte écrit exactement entre la lecture et l'écriture de la première.
    from unittest.mock import patch
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        autre = File(Depot(f.depot.config))
        claims = {PILOTE: claim(PILOTE, statut="stale")}

        def pendant(action, concurrent, erreur):
            e = f.ajouter(titre="course", chantier="mon-projet", par=PILOTE, prendre=True)
            execute = f.depot.execute

            def intercaler(sql, params):
                concurrent(e.id)
                return execute(sql, params)

            with patch.object(f.depot, "execute", intercaler):
                refuse(action.__name__ + " après " + concurrent.__name__, lambda: action(e.id), erreur)
            return f.entree(e.id)

        def reprise(i):
            return f.reprendre_entree(i, par=nouveau, claims=claims)

        def transfert(i):
            autre.reprendre_entree(i, par=WORKER2, claims=claims)

        def fin(i):
            f.finir(i, par=PILOTE, lien="myeline#2")

        def delegation(i):
            f.confier(i, WORKER, pilote=PILOTE)

        def nouveau_worker(i):
            autre.confier(i, WORKER, pilote=PILOTE)

        verifie("une seule reprise gagne", pendant(reprise, transfert, DejaPrise).prise_par, WORKER2)
        verifie("l'ancien tenant ne clôt pas la reprise", pendant(fin, transfert, EtatInterdit).etat, "prise")
        verifie("pas de délégation tardive", pendant(delegation, transfert, EtatInterdit).executants, [])
        verifie("la délégation protège la prise", pendant(reprise, nouveau_worker, DejaPrise).prise_par, PILOTE)


def droits() -> None:
    print("\nLES DROITS : LA FILE OUVERTE À TOUTES LES SESSIONS, CHACUNE À SES ENTRÉES\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        owner = Acteur.l_owner()
        pilote = Acteur.du_claim(claim(PILOTE))
        moi = "sess-20261031-0900-work-mon-projet"
        repris = "sess-20261031-1000-work-mon-projet"
        session = Acteur.du_claim(claim(moi, type_="work"), claims=[repris])
        autre = Acteur.du_claim(claim("sess-20261031-0901-brain-ailleurs", type_="brain", projet="ailleurs"))
        verifie("un claim pilote a les droits du pilote, tout autre type ceux d'une session",
                [Acteur.du_claim(claim(PILOTE, type_=t)).role for t in ("pilote", "work", "brain", "explore",
                                                                        "learning", "chill")],
                ["pilote", "session", "session", "session", "session", "session"])
        verifie("… et un worker (un parent) est une session",
                Acteur.du_claim(claim(WORKER, type_="work", parent=PILOTE)).role, "session")
        a, b = (f.ajouter(titre=t, chantier="mon-projet", par=PILOTE, machine="desktop") for t in "ab")

        # Réordonner la file d'une machine : l'owner seul.
        verifie("l'owner réordonne", f.autoriser("ordre", owner), None)
        refuse_en_disant("une session work qui réordonne la file d'une machine : Interdit, et le refus dit "
                         "qui ordonne et ce qu'elle fait à la place",
                         lambda: f.autoriser("ordre", session), Interdit,
                         "une session ne réordonne pas la file d'une machine", "l'owner l'ordonne",
                         "brain file --ajouter", "--chantier mon-projet --prendre")
        refuse_en_disant("un pilote qui réordonne : Interdit, il le propose", lambda: f.autoriser("ordre", pilote),
                         Interdit, "réservé à l'owner", "brain file --proposer")
        for geste in ("basculer", "retirer", "accepter", "refuser", "rejouer", "proposer_a"):
            refuse_en_disant(f"une session ne {geste} pas : Interdit", lambda g=geste: f.autoriser(g, session),
                             Interdit, "réservé à l'owner")
        refuse_en_disant("une session ne propose pas d'ordre", lambda: f.autoriser("proposer", session, genre="ordre"),
                         Interdit, "ne propose pas de ordre", "--proposer retrait")
        verifie("un pilote propose tout (ses droits d'origine)",
                [f.autoriser("proposer", pilote, genre=g) for g in ("ordre", "bascule", "retrait", "garer",
                                                                    "reprendre")], [None] * 5)

        # Inscrire et prendre son travail, dans son chantier.
        verifie("une session ajoute dans son chantier", f.autoriser("ajouter", session, chantier="mon-projet"), None)
        refuse_en_disant("… pas dans celui d'un autre : Interdit, qui dit le sien",
                         lambda: f.autoriser("ajouter", session, chantier="ailleurs"), Interdit,
                         "--chantier mon-projet", "pas ailleurs")
        sous = Acteur.du_claim(claim("sess-20261031-0902-work-site", type_="work", projet="mon-projet-site"))
        verifie("un sous-projet ajoute au chantier dont il est", f.autoriser("ajouter", sous, chantier="mon-projet"),
                None)
        refuse_en_disant("un claim sans projet n'ajoute pas : il le dit",
                         lambda: f.autoriser("ajouter", Acteur.du_claim(claim(moi, type_="work", projet=None)),
                                             chantier="mon-projet"), Interdit, "--project")
        verifie("un pilote ajoute partout (ses droits d'origine)", f.autoriser("ajouter", pilote, chantier="ailleurs"),
                None)
        verifie("une session prend une entrée de son chantier", f.autoriser("prendre", session, entree_id=a.id), None)
        refuse_en_disant("… pas celle d'un autre chantier : Interdit",
                         lambda: f.autoriser("prendre", autre, entree_id=a.id), Interdit,
                         f"l'entrée {a.id} est du chantier mon-projet", "--chantier ailleurs --prendre")
        f.proposer_a(b.id, autre.par)
        verifie("… sauf celle que l'owner lui propose", f.autoriser("prendre", autre, entree_id=b.id), None)
        verifie("suivant d'une session : son chantier seulement",
                (f.suivant("desktop", place_pour_du_lourd=True, par=autre.par, chantier_de=autre).id,
                 f.suivant("desktop", place_pour_du_lourd=True, par=moi, chantier_de=session).id), (b.id, a.id))
        f.proposer_a(b.id, None)
        verifie("… rien de son chantier : rien",
                f.suivant("desktop", place_pour_du_lourd=True, par=autre.par, chantier_de=autre), None)

        # Ne toucher que ses entrées.
        f.prendre(a.id, par=PILOTE)
        refuse_en_disant("une session qui finit l'entrée d'une autre : Interdit, qui dit à qui elle est",
                         lambda: f.autoriser("finir", session, entree_id=a.id), Interdit,
                         f"l'entrée {a.id} n'est pas à toi", f"tenue par {PILOTE}", "que ses entrées")
        refuse_en_disant("… ni n'en dit l'étape", lambda: f.autoriser("activite", session, entree_id=a.id),
                         Interdit, f"tenue par {PILOTE}")
        refuse_en_disant("… ni ne propose de la retirer",
                         lambda: f.autoriser("proposer", session, entree_id=a.id, genre="retrait"), Interdit,
                         "que ses entrées")
        refuse_en_disant("à venir, ajoutée par un autre : pas à elle non plus",
                         lambda: f.autoriser("finir", session, entree_id=b.id), Interdit, f"ajoutée par {PILOTE}")
        c = f.ajouter(titre="la mienne", chantier="mon-projet", par=moi, machine="desktop")
        verifie("ajoutée par elle, à venir : à elle (la finir, proposer de la retirer)",
                (f.autoriser("finir", session, entree_id=c.id),
                 f.autoriser("proposer", session, entree_id=c.id, genre="retrait")), (None, None))
        f.prendre(c.id, par=repris)
        verifie("prise par un autre claim de sa session (reprise) : à elle",
                (f.autoriser("finir", session, entree_id=c.id), f.autoriser("activite", session, entree_id=c.id)),
                (None, None))
        refuse_en_disant("un pilote ne dit pas l'étape de ce qu'une session tient",
                         lambda: f.autoriser("activite", pilote, entree_id=c.id), Interdit,
                         f"tenue par {repris}", "seule la session qui la tient")
        verifie("un pilote finit (ses droits d'origine)", f.autoriser("finir", pilote, entree_id=c.id), None)
        verifie("l'owner fait tout", [f.autoriser(g, owner, entree_id=c.id) for g in ("finir", "activite", "retirer")],
                [None] * 3)
        refuse_en_disant("un geste inconnu : refusé", lambda: f.autoriser("effacer", owner), RefusDeFile,
                         "geste inconnu")
        refuse("une entrée inconnue : Inconnue", lambda: f.autoriser("finir", session, entree_id=999), Inconnue)
        verifie("Interdit est un refus de la file", issubclass(Interdit, RefusDeFile), True)


def proposer_une_entree() -> None:
    print("\nPROPOSER UNE ENTRÉE À UNE SESSION : ELLE LA PREND OU LA DÉCLINE\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        a, b = (f.ajouter(titre=t, chantier="mon-projet", par="owner", machine="desktop") for t in "ab")
        verifie("une entrée neuve n'est proposée à personne", (a.proposee_a, a.proposee_le), (None, None))
        p = f.proposer_a(a.id, PILOTE)
        verifie("proposée : à qui, depuis quand",
                (p.proposee_a, p.proposee_le is not None, p.etat), (PILOTE, True, "a_venir"))
        verifie("… la file la rend ainsi", f.lister().machines["desktop"][0].proposee_a, PILOTE)
        verifie("suivant d'une autre : saute la proposée",
                f.suivant("desktop", place_pour_du_lourd=True, par=AUTRE).id, b.id)
        verifie("suivant sans qui demande : saute aussi la proposée",
                f.suivant("desktop", place_pour_du_lourd=True).id, b.id)
        verifie("suivant de la session visée : la sienne, première du rang",
                f.suivant("desktop", place_pour_du_lourd=True, par=PILOTE).id, a.id)
        verifie("… ou l'un des claims de sa session",
                f.suivant("desktop", place_pour_du_lourd=True, par=AUTRE, claims=(PILOTE,)).id, a.id)
        refuse_en_disant("prendre explicitement par une autre : refusé, le message nomme la visée",
                         lambda: f.prendre(a.id, par=AUTRE), ProposeeAUneAutre,
                         f"proposée à {PILOTE}", "--decliner", AUTRE)
        verifie("… rien n'a bougé", (f.entree(a.id).etat, f.entree(a.id).proposee_a), ("a_venir", PILOTE))
        verifie("l'owner reprend (outrepasse) la sienne : la proposition tombe",
                (lambda e: (e.etat, e.prise_par, e.proposee_a, e.proposee_le))(
                    f.prendre(a.id, par="owner", outrepasse=True)), ("prise", "owner", None, None))

        c = f.ajouter(titre="c", chantier="mon-projet", par="owner", machine="desktop")
        f.proposer_a(c.id, PILOTE)
        e = f.prendre(c.id, par=PILOTE)
        verifie("la visée la prend : prise, la proposition tombe",
                (e.etat, e.prise_par, e.proposee_a, e.proposee_le), ("prise", PILOTE, None, None))

        d = f.ajouter(titre="d", chantier="mon-projet", par="owner", machine="desktop")
        f.proposer_a(d.id, PILOTE)
        refuse_en_disant("décliner par une autre : refusé",
                         lambda: f.decliner(d.id, par=AUTRE, mot="pas moi"), ProposeeAUneAutre,
                         PILOTE, "seule la session visée")
        refuse_en_disant("décliner sans mot : refusé, il dit lequel",
                         lambda: f.decliner(d.id, par=PILOTE, mot="  "), RefusDeFile, "mot")
        verifie("… l'entrée reste proposée", f.entree(d.id).proposee_a, PILOTE)
        r = f.decliner(d.id, par=PILOTE, mot="je suis sur autre chose")
        verifie("décliner : l'entrée n'est plus proposée, toujours à venir",
                (r.proposee_a, r.proposee_le, r.etat), (None, None, "a_venir"))
        verifie("… et une autre session la prend à nouveau", f.prendre(d.id, par=AUTRE).prise_par, AUTRE)
        g = f.ajouter(titre="g", chantier="mon-projet", par="owner", machine="desktop")
        refuse_en_disant("décliner ce qui n'est proposé à personne : refusé",
                         lambda: f.decliner(g.id, par=PILOTE, mot="non"), EtatInterdit, "à personne")

        h = f.ajouter(titre="h", chantier="mon-projet", par="owner", machine="desktop")
        f.proposer_a(h.id, PILOTE)
        verifie("proposer à une autre remplace", f.proposer_a(h.id, AUTRE).proposee_a, AUTRE)
        verifie("retirer la proposition : l'entrée est à tous",
                f.proposer_a(h.id, None).proposee_a, None)
        refuse_en_disant("proposer une entrée prise : refusé", lambda: f.proposer_a(c.id, AUTRE),
                         EtatInterdit, "à venir")
        refuse_en_disant("proposer à ce qui n'est pas une session : refusé",
                         lambda: f.proposer_a(h.id, "pilote"), RefusDeFile, "session illisible")
        refuse("proposer une entrée inconnue", lambda: f.proposer_a(999, PILOTE), Inconnue)

    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, proposee=False)
        a = f.ajouter(titre="a", chantier="mon-projet", par="owner", machine="desktop")
        verifie("une base sans les colonnes : la file se lit, rien n'est proposé", a.proposee_a, None)
        refuse_en_disant("… proposer y est refusé, il nomme la colonne",
                         lambda: f.proposer_a(a.id, PILOTE), TablesAbsentes, "proposee_a")
        verifie("… prendre y passe", f.prendre(a.id, par=PILOTE).etat, "prise")


def base_pas_a_jour() -> None:
    print("\nUNE BASE SANS LES TABLES : DIT, JAMAIS PERDU\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, tables=False)
        verifie("la lecture passe, et dit la file absente", f.lister().presente, False)
        verifie("aucune épingle, sans erreur", f.epingles(), [])
        refuse("ajouter : TablesAbsentes, qui le dit",
               lambda: f.ajouter(titre="t", chantier="x", par="owner"), TablesAbsentes)
        refuse("épingler : TablesAbsentes", lambda: f.epingler("MON-1", BORD), TablesAbsentes)
        try:
            f.ajouter(titre="t", chantier="x", par="owner")
        except TablesAbsentes as exc:
            verifie("le refus nomme la table", "file_entrees" in str(exc), True)
        verifie("TablesAbsentes est un refus de la file (un ValueError)",
                issubclass(TablesAbsentes, ValueError), True)


def chantier_de_la_file() -> None:
    print("\nUN CHANTIER SE DÉRIVE DE LA FILE : SON PROJET, SES SOUS-PROJETS, SES ENTRÉES\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        verifie("sans entrée : aucun chantier", f.chantiers(), [])
        f.ajouter(titre="c", chantier="mon-jeu", par="owner", fiche="JEU-1")
        a = f.ajouter(titre="a", chantier="atelier", par="owner", fiche="MON-353")
        b = f.ajouter(titre="b", chantier="atelier", par="owner", fiche="ATL-35")
        f.ajouter(titre="sans fiche", chantier="atelier", par="owner")
        r = f.ajouter(titre="retirée", chantier="fantome", par="owner", fiche="MON-1")
        f.retirer(r.id)
        verifie("un chantier existe dès qu'une entrée le porte (les retirées n'en font pas)",
                f.chantiers(), ["atelier", "mon-jeu"])
        verifie("les fiches de la file d'un chantier, avec leur entrée",
                f.fiches_du_chantier("atelier"), {"MON-353": a.id, "ATL-35": b.id})
        verifie("une entrée retirée ne porte pas sa fiche", f.fiches_du_chantier("fantome"), {})
        verifie("un autre chantier n'emprunte rien", f.fiches_du_chantier("mon-jeu").get("MON-353"), None)
        verifie("chantier vide : rien", f.fiches_du_chantier(""), {})
        d = f.ajouter(titre="doublon", chantier="atelier", par="owner", fiche="MON-353")
        verifie("une fiche portée deux fois se dit par la plus récente de même état",
                f.fiches_du_chantier("atelier")["MON-353"], d.id)
        f.retirer(d.id)
        verifie("la retirée ne compte plus", f.fiches_du_chantier("atelier")["MON-353"], a.id)
        verifie("sous-projet : mon-jeu-site est de mon-jeu",
                du_projet_du_chantier("mon-jeu-site", "mon-jeu"), True)
        verifie("un nom qui commence pareil sans tiret n'est pas un sous-projet",
                du_projet_du_chantier("atelierx", "atelier"), False)
        verifie("le projet l'emporte sur la file",
                appartenance("atelier", "ATL-1", "atelier", {"ATL-1": 9}), {"par": "projet"})
        verifie("une fiche d'un autre projet entre par la file",
                appartenance("myeline", "MON-353", "atelier", {"MON-353": 69}), {"par": "file", "entree": 69})
        verifie("ni l'un ni l'autre : hors du chantier",
                appartenance("myeline", "MON-9", "atelier", {"MON-353": 69}), None)
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, tables=False)
        verifie("base sans les tables : ni chantiers ni fiches", (f.chantiers(), f.fiches_du_chantier("x")), ([], {}))


def retrait_executant() -> None:
    print("\nRETIRER UN EXÉCUTANT SANS REPRENDRE L'ENTRÉE\n")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="mission", chantier="mon-projet", par=PILOTE, machine="desktop", lien="mon-projet#7")
        pilote = Acteur.du_claim(claim(PILOTE))
        ancien = Acteur.du_claim(claim(WORKER, type_="work", parent=PILOTE, agent="agent-a"))
        successeur = Acteur.du_claim(claim(WORKER2, type_="work", parent=PILOTE, agent="agent-b"))
        neuf = "sess-20261222-0900-work-mon-projet"
        revenu = Acteur.du_claim(claim(neuf, type_="work", parent=PILOTE, agent="agent-a"), claims=[WORKER])

        def retirer(qui=WORKER, motif="muet depuis deux heures", par=PILOTE):
            return f.retirer_executant(e.id, qui, par=par, motif=motif)

        refuse("à venir : rien à retirer", retirer, EtatInterdit)
        f.prendre(e.id, par=PILOTE)
        refuse_en_disant("prise, jamais confiée : PasTenue, qui le dit", retirer, PasTenue, "aucun exécutant")
        f.confier(e.id, WORKER, pilote=PILOTE)
        refuse_en_disant("confiée à un autre : PasTenue, qui dit à qui",
                         lambda: retirer(WORKER2), PasTenue, WORKER)
        refuse("sans motif : refusé", lambda: retirer(motif=" "), RefusDeFile)
        refuse("un motif sur deux lignes : refusé", lambda: retirer(motif="a\nb"), RefusDeFile)
        refuse("une inconnue : Inconnue", lambda: f.retirer_executant(999, WORKER, par=PILOTE, motif="m"), Inconnue)
        verifie("… et aucun refus n'a rien retiré", [x.claim for x in f.entree(e.id).executants], [WORKER])

        # Les droits : tenir CETTE entrée, ou être l'owner. Le rôle de pilote ne suffit pas.
        verifie("le pilote qui la tient : permis", f.autoriser("retirer_executant", pilote, entree_id=e.id), None)
        verifie("l'owner : permis", f.autoriser("retirer_executant", Acteur.l_owner(), entree_id=e.id), None)
        refuse_en_disant("l'exécutant lui-même : interdit — confiée n'est pas tenue",
                         lambda: f.autoriser("retirer_executant", ancien, entree_id=e.id), Interdit, "TIENT")
        # Un claim de type pilote à qui l'entrée est seulement CONFIÉE : il a le rôle, pas la tenue.
        f.confier(e.id, AUTRE, pilote=PILOTE)
        refuse_en_disant("un pilote seulement exécutant : interdit — confiée n'est pas tenue",
                         lambda: f.autoriser("retirer_executant", Acteur.du_claim(claim(AUTRE, agent="agent-o")),
                                             entree_id=e.id), Interdit, "une entrée confiée ne donne pas ce droit")
        f.retirer_executant(e.id, AUTRE, par=PILOTE, motif="témoin")
        verifie("… retiré par le tenant, l'autre exécutant reste",
                [x.claim for x in f.entree(e.id).executants], [WORKER])
        long = "x" * (200 - len(f"Retrait de {WORKER} : "))
        refuse_en_disant("un motif qui ferait déborder la trace : refusé, et dit la place qui reste",
                         lambda: retirer(motif=long + "x"), RefusDeFile, "motif", str(len(long)))
        verifie("… sans rien retirer ni tracer",
                ([x.claim for x in f.entree(e.id).executants], f.activites(e.id)[-1].texte),
                ([WORKER], f"Retrait de {AUTRE} : témoin"))
        refuse("un autre pilote, qui ne la tient pas : interdit",
               lambda: f.autoriser("retirer_executant", Acteur.du_claim(claim(AUTRE)), entree_id=e.id), Interdit)
        refuse("sans entrée : interdit", lambda: f.autoriser("retirer_executant", pilote), Interdit)
        # Pilote ET tenant : une session ordinaire qui tient son entrée et l'a confiée ne retire
        # pas seule (tranché : « le pilote qui tient l'entrée », ou l'owner).
        seule = "sess-20261222-0800-work-mon-projet"
        s = f.ajouter(titre="la sienne", chantier="mon-projet", par=seule, machine="desktop")
        f.prendre(s.id, par=seule)
        f.confier(s.id, WORKER2, pilote=seule)
        refuse_en_disant("une session ordinaire qui tient son entrée : interdit, et renvoyée à l'owner",
                         lambda: f.autoriser("retirer_executant",
                                             Acteur.du_claim(claim(seule, type_="work", agent="agent-s")),
                                             entree_id=s.id), Interdit, "sans être pilote", "owner")
        refuse("… de type brain : pareil",
               lambda: f.autoriser("retirer_executant", Acteur.du_claim(claim(seule, type_="brain", agent="agent-s")),
                                   entree_id=s.id), Interdit)
        verifie("… la même, de type pilote : permis",
                f.autoriser("retirer_executant", Acteur.du_claim(claim(seule, agent="agent-s")), entree_id=s.id),
                None)
        verifie("… et l'owner, pour elle : permis",
                f.autoriser("retirer_executant", Acteur.l_owner(), entree_id=s.id), None)
        refuse("une autre session du même chantier, qui ne la tient pas : interdit",
               lambda: f.autoriser("retirer_executant",
                                   Acteur.du_claim(claim("sess-20261222-0801-work-mon-projet", type_="work",
                                                         agent="agent-t")), entree_id=s.id), Interdit)
        f.retirer(s.id)

        # Le témoin : avant le retrait, l'exécutant a ses droits, et ses écritures passent.
        for geste in ("finir", "activite"):
            verifie(f"témoin — avant le retrait, l'exécutant peut : {geste}",
                    f.autoriser(geste, ancien, entree_id=e.id), None)
        f.dire_activite(e.id, "première étape", par=WORKER, tenue_par=ancien.siens)
        verifie("témoin — son étape s'écrit", f.entree(e.id).activite, "première étape")

        # Le retrait : le claim visé est OUVERT, l'entrée reste au pilote, la trace est datée.
        r = retirer()
        verifie("retiré : l'entrée reste prise par le pilote, sans exécutant",
                (r.etat, r.prise_par, r.executants), ("prise", PILOTE, []))
        trace = f.activites(e.id)[-1]
        verifie("la trace : qui est retiré, pourquoi, par qui, datée",
                (trace.texte, trace.par, trace.quand is not None),
                (f"Retrait de {WORKER} : muet depuis deux heures", PILOTE, True))
        refuse("retiré deux fois : PasTenue", retirer, PasTenue)

        # L'ancien revient — sous son claim, puis sous un claim neuf de la même session.
        for nom, acteur in (("sous son claim", ancien), ("sous un claim neuf de sa session", revenu)):
            for geste in ("finir", "activite"):
                refuse(f"l'ancien revient {nom} : {geste} interdit",
                       lambda a=acteur, g=geste: f.autoriser(g, a, entree_id=e.id), Interdit)
            refuse(f"l'ancien revient {nom} : il ne se remet pas lui-même",
                   lambda a=acteur: f.autoriser("retirer_executant", a, entree_id=e.id), Interdit)
        verifie("il ne tient plus rien : la garde d'une PR le refuse",
                f.garde_de_la_pr([claim(WORKER, type_="work", parent=PILOTE, agent="agent-a")]).tient, False)

        # Le successeur : confié après le retrait, il a les droits ; le pilote les garde.
        f.confier(e.id, WORKER2, pilote=PILOTE)
        for nom, acteur in (("le successeur", successeur), ("le pilote", pilote)):
            verifie(f"{nom} : finir permis", f.autoriser("finir", acteur, entree_id=e.id), None)
        f.dire_activite(e.id, "reprise", par=WORKER2, tenue_par=successeur.siens)
        verifie("le successeur dit son étape", f.entree(e.id).activite, "reprise")
        refuse("retirer l'ancien ne retire pas le successeur : l'ancien n'y est plus", retirer, PasTenue)
        f.confier(e.id, neuf, pilote=PILOTE)
        f.retirer_executant(e.id, neuf, par="owner", motif="l'owner tranche")
        verifie("deux exécutants, un retiré (par l'owner) : l'autre reste",
                [x.claim for x in f.entree(e.id).executants], [WORKER2])
        verifie("… et le successeur finit, vérifié à l'écriture",
                f.finir(e.id, par=WORKER2, tenue_par=successeur.siens).etat, "faite")

    # La course : autorisé, puis retiré, puis l'écriture — elle se joue dans l'écriture même.
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="course", chantier="mon-projet", par=PILOTE, machine="desktop", lien="mon-projet#8")
        f.prendre(e.id, par=PILOTE)
        f.confier(e.id, WORKER, pilote=PILOTE)
        ancien = Acteur.du_claim(claim(WORKER, type_="work", parent=PILOTE, agent="agent-a"))
        verifie("course — l'exécutant est autorisé à finir", f.autoriser("finir", ancien, entree_id=e.id), None)
        verifie("course — … et à dire son étape", f.autoriser("activite", ancien, entree_id=e.id), None)
        f.retirer_executant(e.id, WORKER, par=PILOTE, motif="remplacé")
        refuse_en_disant("course — retiré avant d'écrire : la fin est refusée, et dit pourquoi",
                         lambda: f.finir(e.id, par=WORKER, tenue_par=ancien.siens), PasTenue, "retirée")
        refuse_en_disant("course — … l'étape aussi",
                         lambda: f.dire_activite(e.id, "encore moi", par=WORKER, tenue_par=ancien.siens),
                         PasTenue, "retirée")
        a = f.entree(e.id)
        verifie("course — rien n'est écrit : l'entrée reste prise, la dernière activité est le retrait",
                (a.etat, a.activite), ("prise", f"Retrait de {WORKER} : remplacé"))
        refuse("aucun claim donné : une entrée prise ne s'écrit pas",
               lambda: f.finir(e.id, par=WORKER, tenue_par=()), PasTenue)
        verifie("le pilote, qui la tient, finit", f.finir(e.id, par=PILOTE, tenue_par=[PILOTE]).etat, "faite")

    # Entre le retrait et sa trace, un autre finit l'entrée : le retrait a eu lieu, il se dit.
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="finie entre-temps", chantier="mon-projet", par=PILOTE, machine="desktop",
                      lien="mon-projet#13")
        f.prendre(e.id, par=PILOTE)
        f.confier(e.id, WORKER, pilote=PILOTE)
        vrai = f.depot.execute

        def execute(sql, params=()):
            n = vrai(sql, params)
            if sql.startswith("DELETE FROM file_executants"):
                vrai("UPDATE file_entrees SET etat = 'faite' WHERE id = %s", (e.id,))
            return n

        f.depot.execute = execute
        dit = message(lambda: f.retirer_executant(e.id, WORKER, par=PILOTE, motif="muet"))
        f.depot.execute = vrai
        r = f.entree(e.id)
        verifie("finie entre le retrait et la trace : le retrait est fait, sans refus, et tracé quand même",
                (dit, r.etat, r.executants, [x.texte for x in f.activites(e.id)][-1:]),
                ("(rien refusé)", "faite", [], [f"Retrait de {WORKER} : muet"]))

    # Entre la lecture et le retrait, l'entrée change de mains : rien n'est retiré, rien n'est tracé.
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="reprise entre-temps", chantier="mon-projet", par=PILOTE, machine="desktop")
        f.prendre(e.id, par=PILOTE)
        f.confier(e.id, WORKER, pilote=PILOTE)
        vrai = f.depot.execute

        def execute(sql, params=()):
            if sql.startswith("DELETE FROM file_executants"):
                vrai("UPDATE file_entrees SET prise_par = %s WHERE id = %s", (AUTRE, e.id))
            return vrai(sql, params)

        f.depot.execute = execute
        dit = message(lambda: f.retirer_executant(e.id, WORKER, par=PILOTE, motif="muet"))
        f.depot.execute = vrai
        verifie("reprise par un autre juste avant le retrait : refusé, l'exécutant reste, aucune trace",
                ("modifiée entre-temps" in dit, [x.claim for x in f.entree(e.id).executants], f.activites(e.id)),
                (True, [WORKER], []))

    # Ce que la vérification à l'écriture ne casse pas.
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="à venir", chantier="mon-projet", par=WORKER, machine="desktop", lien="mon-projet#9")
        verifie("une entrée à venir n'a pas de tenant : qui l'a ajoutée la finit",
                f.finir(e.id, par=WORKER, tenue_par=[WORKER]).etat, "faite")
        g = f.ajouter(titre="reprise", chantier="mon-projet", par=PILOTE, machine="desktop", lien="mon-projet#10")
        f.prendre(g.id, par=PILOTE)
        nouveau = "sess-20261030-0900-pilote-mon-projet"
        verifie("un pilote repris sous un claim neuf finit ce que l'ancien a pris",
                f.finir(g.id, par=nouveau, tenue_par=[PILOTE, nouveau]).etat, "faite")
        h = f.ajouter(titre="owner", chantier="mon-projet", par=PILOTE, machine="desktop", lien="mon-projet#11")
        f.prendre(h.id, par=PILOTE)
        verifie("sans tenue_par (l'owner) : rien n'est vérifié", f.finir(h.id, par="owner").etat, "faite")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, executants=False)
        e = f.ajouter(titre="t", chantier="mon-projet", par=PILOTE, machine="desktop", lien="mon-projet#12")
        f.prendre(e.id, par=PILOTE)
        refuse_en_disant("une base sans la table des exécutants : TablesAbsentes, qui la nomme",
                         lambda: f.retirer_executant(e.id, WORKER, par=PILOTE, motif="m"),
                         TablesAbsentes, "file_executants")
        refuse("… et un autre claim n'y finit pas l'entrée du pilote",
               lambda: f.finir(e.id, par=WORKER, tenue_par=[WORKER]), PasTenue)
        verifie("… le pilote, si", f.finir(e.id, par=PILOTE, tenue_par=[PILOTE]).etat, "faite")
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, activites=False)
        e = f.ajouter(titre="t", chantier="mon-projet", par=PILOTE, machine="desktop")
        f.prendre(e.id, par=PILOTE)
        f.confier(e.id, WORKER, pilote=PILOTE)
        refuse_en_disant("une base sans la table des activités : pas de retrait sans trace",
                         lambda: f.retirer_executant(e.id, WORKER, par=PILOTE, motif="m"),
                         TablesAbsentes, "file_activites")
        verifie("… et rien n'est retiré", [x.claim for x in f.entree(e.id).executants], [WORKER])


def invitation_executant() -> None:
    print("\nL'INVITATION : LE PILOTE INVITE, L'EXÉCUTANT ACCEPTE\n")
    S, S2 = "agent-a", "agent-b"                       # des identités de session, pas des claims
    NEUF = "sess-20261222-0900-work-mon-projet"

    def invitee(session, sess=WORKER, type_="work"):
        """L'acteur que la porte construit pour une session : son claim, et son identité lue au BSI."""
        return Acteur.du_claim(claim(sess, type_=type_, parent=PILOTE, agent=session))

    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="mission", chantier="mon-projet", par=PILOTE, machine="desktop", lien="mon-projet#20")
        pilote = Acteur.du_claim(claim(PILOTE))
        a, b = invitee(S), invitee(S2, WORKER2)
        refuse_en_disant("à venir : on n'invite pas, et le refus dit de la prendre",
                         lambda: f.inviter(e.id, S, par=PILOTE), EtatInterdit, "prends-la d'abord")
        f.prendre(e.id, par=PILOTE)

        # Qui invite, qui révoque : le pilote qui TIENT l'entrée, ou l'owner — comme le retrait.
        for geste in ("inviter", "revoquer_invitation"):
            if geste == "inviter":
                verifie("inviter — le pilote qui la tient : permis",
                        message(lambda: f.autoriser("inviter", pilote, entree_id=e.id)), "(rien refusé)")
            else:                                           # révoquer se juge sur UNE invitation : plus bas
                refuse_en_disant("revoquer_invitation — le pilote qui la tient, sans dire laquelle : refusé",
                                 lambda: f.autoriser("revoquer_invitation", pilote, entree_id=e.id),
                                 Interdit, "dis laquelle")
            verifie(f"{geste} — l'owner : permis", f.autoriser(geste, Acteur.l_owner(), entree_id=e.id), None)
            refuse(f"{geste} — un autre pilote, qui ne la tient pas : interdit",
                   lambda g=geste: f.autoriser(g, Acteur.du_claim(claim(AUTRE)), entree_id=e.id), Interdit)
            refuse(f"{geste} — sans entrée : interdit", lambda g=geste: f.autoriser(g, pilote), Interdit)
        f.confier(e.id, AUTRE, pilote=PILOTE)
        refuse_en_disant("un pilote seulement exécutant n'invite pas : confiée n'est pas tenue",
                         lambda: f.autoriser("inviter", Acteur.du_claim(claim(AUTRE, agent="agent-o")),
                                             entree_id=e.id), Interdit, "une entrée confiée ne donne pas ce droit")
        refuse("un exécutant de type work n'invite pas",
               lambda: f.autoriser("inviter", Acteur.du_claim(claim(WORKER, type_="work"), claims=[AUTRE]),
                                   entree_id=e.id), Interdit)
        f.retirer_executant(e.id, AUTRE, par=PILOTE, motif="témoin")
        seule = "sess-20261222-0800-work-mon-projet"
        s = f.ajouter(titre="la sienne", chantier="mon-projet", par=seule, machine="desktop")
        f.prendre(s.id, par=seule)
        # Une session qui produit (work, brain) invite sur l'entrée qu'elle TIENT ; les autres types, non.
        sienne = {ty: Acteur.du_claim(claim(seule, type_=ty, agent="agent-s")) for ty in
                  ("work", "brain", "explore", "learning", "chill", None)}
        for ty in ("work", "brain"):
            verifie(f"une session {ty} qui tient son entrée : elle y invite",
                    message(lambda a=sienne[ty]: f.autoriser("inviter", a, entree_id=s.id)), "(rien refusé)")
            refuse_en_disant(f"… une session {ty} n'invite pas sur l'entrée d'un pilote, même de son chantier",
                             lambda a=sienne[ty]: f.autoriser("inviter", a, entree_id=e.id), Interdit, "TIENT")
            refuse_en_disant(f"… et ne retire toujours pas un exécutant de la sienne : l'owner",
                             lambda a=sienne[ty]: f.autoriser("retirer_executant", a, entree_id=s.id),
                             Interdit, "inviter, pas en retirer", "owner")
        for ty in ("explore", "learning", "chill", None):
            refuse_en_disant(f"une session {ty or 'sans type'} qui tient son entrée n'invite pas : renvoyée à l'owner",
                             lambda a=sienne[ty]: f.autoriser("inviter", a, entree_id=s.id), Interdit, "owner")
            refuse(f"… et ne révoque pas", lambda a=sienne[ty]: f.autoriser("revoquer_invitation", a, entree_id=s.id,
                                                                            invitee="agent-x"), Interdit)
        # Elle n'annule que SA propre invitation — pas celle de l'owner sur la même entrée.
        ix = f.inviter(s.id, "agent-x", par=seule, mot="la mienne")
        iy = f.inviter(s.id, "agent-y", par="owner", mot="celle de l'owner")
        lues = {i.session: i for i in f.invitations(entree_id=s.id)}
        verifie("une invitation porte son numéro, dès sa création — et c'est celui de la base",
                (isinstance(ix.id, int), ix.id != iy.id, lues["agent-x"].id, lues["agent-y"].id),
                (True, True, ix.id, iy.id))
        verifie("l'invitation rendue par `inviter` est celle qui se relit",
                (ix.session, ix.par, ix.mot, ix.tenant, ix.valable, ix.claim),
                ("agent-x", seule, "la mienne", lues["agent-x"].tenant, True, None))
        verifie("sa propre invitation : elle l'annule",
                message(lambda: f.autoriser("revoquer_invitation", sienne["work"], entree_id=s.id,
                                            invitee="agent-x")), "(rien refusé)")
        repris = Acteur.du_claim(claim("sess-20261222-0830-work-mon-projet", type_="work", agent="agent-s"),
                                 claims=[seule])
        verifie("… faite sous un ancien claim de sa session : aussi",
                message(lambda: f.autoriser("revoquer_invitation", repris, entree_id=s.id, invitee="agent-x")),
                "(rien refusé)")
        refuse_en_disant("celle de l'owner sur son entrée : elle ne l'annule pas",
                         lambda: f.autoriser("revoquer_invitation", sienne["work"], entree_id=s.id, invitee="agent-y"),
                         Interdit, "owner", "réservée")
        refuse_en_disant("sans dire laquelle : refusé",
                         lambda: f.autoriser("revoquer_invitation", sienne["brain"], entree_id=s.id),
                         Interdit, "dis laquelle")
        refuse("une session qui n'est pas invitée : rien à annuler, refusé",
               lambda: f.autoriser("revoquer_invitation", sienne["work"], entree_id=s.id, invitee="agent-z"), Interdit)
        verifie("l'owner annule l'une et l'autre",
                [message(lambda x=x: f.autoriser("revoquer_invitation", Acteur.l_owner(), entree_id=s.id, invitee=x))
                 for x in ("agent-x", "agent-y")], ["(rien refusé)"] * 2)
        verifie("… après ces jugements, rien n'a bougé : autoriser n'écrit pas",
                [x.session for x in f.invitations(entree_id=s.id)], ["agent-x", "agent-y"])
        # Le droit et le geste portent sur la MÊME invitation : le geste juge lui-même.
        refuse_en_disant("le geste nu : autorisée sur la sienne, elle n'efface pas celle de l'owner",
                         lambda: f.revoquer_invitation(s.id, "agent-y", sienne["work"]), Interdit, "owner")
        for nom, faux in (("sans acteur", None), ("une chaîne à la place de l'acteur", seule)):
            refuse(f"le geste nu, {nom} : refusé", lambda x=faux: f.revoquer_invitation(s.id, "agent-x", x), Interdit)
        verifie("… après ces refus, les deux invitations attendent toujours",
                [x.session for x in f.invitations(entree_id=s.id)], ["agent-x", "agent-y"])
        verifie("le geste, par celle qui l'a faite : la sienne tombe, celle de l'owner reste",
                (f.revoquer_invitation(s.id, "agent-x", sienne["work"]).session,
                 [x.session for x in f.invitations(entree_id=s.id)]), ("agent-x", ["agent-y"]))
        verifie("le geste, par l'owner : la sienne tombe",
                (f.revoquer_invitation(s.id, "agent-y", Acteur.l_owner()).par, f.invitations(entree_id=s.id)),
                ("owner", []))

        # Le pilote aussi n'annule que SA propre invitation : celle de l'owner lui est réservée.
        f.inviter(e.id, "agent-q", par=PILOTE, mot="du pilote")
        f.inviter(e.id, "agent-r", par="owner", mot="de l'owner")
        verifie("un pilote qui tient l'entrée annule sa propre invitation",
                message(lambda: f.autoriser("revoquer_invitation", pilote, entree_id=e.id, invitee="agent-q")),
                "(rien refusé)")
        refuse_en_disant("… pas celle de l'owner : elle lui est réservée, il la lui signale",
                         lambda: f.autoriser("revoquer_invitation", pilote, entree_id=e.id, invitee="agent-r"),
                         Interdit, "réservée", "signale")
        refuse_en_disant("… et le geste nu ne l'efface pas non plus",
                         lambda: f.revoquer_invitation(e.id, "agent-r", pilote), Interdit, "réservée")
        refuse_en_disant("un pilote doit dire laquelle",
                         lambda: f.autoriser("revoquer_invitation", pilote, entree_id=e.id), Interdit, "dis laquelle")
        refuse_en_disant("une session qui n'y est pas invitée : rien à annuler",
                         lambda: f.autoriser("revoquer_invitation", pilote, entree_id=e.id, invitee="agent-z"),
                         Interdit, "pas d'invitation en attente")
        repris_p = Acteur.du_claim(claim("sess-20261222-0930-pilote-mon-projet"), claims=[PILOTE])
        verifie("le pilote repris sous un claim neuf annule l'invitation faite sous l'ancien",
                message(lambda: f.autoriser("revoquer_invitation", repris_p, entree_id=e.id, invitee="agent-q")),
                "(rien refusé)")
        verifie("l'owner annule celle du pilote comme la sienne",
                [message(lambda x=x: f.autoriser("revoquer_invitation", Acteur.l_owner(), entree_id=e.id, invitee=x))
                 for x in ("agent-q", "agent-r")], ["(rien refusé)"] * 2)
        verifie("… après ces jugements et ces refus, les deux invitations attendent toujours",
                [(x.session, x.par) for x in f.invitations(entree_id=e.id)], [("agent-q", PILOTE), ("agent-r", "owner")])
        verifie("le pilote annule la sienne ; celle de l'owner reste",
                (f.revoquer_invitation(e.id, "agent-q", pilote).session,
                 [x.session for x in f.invitations(entree_id=e.id)]), ("agent-q", ["agent-r"]))
        f.revoquer_invitation(e.id, "agent-r", Acteur.l_owner())
        refuse_en_disant("une entrée sans fiche ni lien ne s'invite pas sans dire la mission",
                         lambda: f.inviter(s.id, S, par="owner"), RefusDeFile, "mission")
        verifie("… avec un mot, si", f.inviter(s.id, S, par="owner", mot="relire le plan").mot, "relire le plan")
        f.retirer(s.id)

        # Sans invitation, personne n'accepte — ni par le droit, ni par le geste nu.
        for geste in ("accepter_invitation", "decliner_invitation"):
            refuse_en_disant(f"{geste} sans invitation : interdit, et dit qui invite",
                             lambda g=geste: f.autoriser(g, a, entree_id=e.id), Interdit, "pas invitée")
        refuse_en_disant("le geste nu, sans invitation : PasInvitee",
                         lambda: f.accepter_invitation(e.id, a), PasInvitee, "pas invitée")
        verifie("… et rien n'est confié", f.entree(e.id).executants, [])

        # Inviter : rien n'est confié ; l'invitée voit la mission et ses limites.
        i = f.inviter(e.id, S, par=PILOTE, mot="lecture seule, pas de fusion")
        verifie("invitée : la session, le tenant, qui invite, les limites, datée, en attente",
                (i.entree_id, i.session, i.tenant, i.par, i.mot, i.quand is not None, i.claim),
                (e.id, S, PILOTE, PILOTE, "lecture seule, pas de fusion", True, None))
        verifie("inviter ne confie rien : aucun exécutant, aucun droit",
                (f.entree(e.id).executants, f.tenues([WORKER]), a.a_lui(f.entree(e.id))), ([], [], False))
        refuse("… invitée, pas exécutante : finir reste interdit",
               lambda: f.autoriser("finir", a, entree_id=e.id), Interdit)
        verifie("l'invitée lit son invitation : l'entrée et les limites",
                [(x.entree_id, x.mot, x.valable) for x in f.invitations(session=S)],
                [(e.id, "lecture seule, pas de fusion", True)])
        verifie("… une autre session n'en voit aucune", f.invitations(session=S2), [])
        refuse_en_disant("invitée deux fois : refusé", lambda: f.inviter(e.id, S, par=PILOTE), RefusDeFile, "déjà")
        for nom, mauvaise in (("vide", " "), ("un joker", "*"), ("avec un espace", "agent a"), ("un motif SQL", "%")):
            refuse(f"une session {nom} : refusée", lambda m=mauvaise: f.inviter(e.id, m, par=PILOTE), RefusDeFile)
        refuse("des limites sur deux lignes : refusé", lambda: f.inviter(e.id, S2, par=PILOTE, mot="a\nb"), RefusDeFile)
        refuse("une inconnue : Inconnue", lambda: f.inviter(999, S, par=PILOTE), Inconnue)
        j = f.inviter(e.id, S2, par="owner", mot="invitée par l'owner")
        verifie("l'owner invite : le tenant noté est celui qui TIENT l'entrée, pas l'owner",
                (j.tenant, j.par, [x.session for x in f.invitations(entree_id=e.id)]), (PILOTE, "owner", [S, S2]))
        verifie("… lue en base, pareil", [(x.tenant, x.par) for x in f.invitations(session=S2)], [(PILOTE, "owner")])
        f.revoquer_invitation(e.id, S2, Acteur.l_owner())
        verifie("révoquer l'une laisse l'autre", [x.session for x in f.invitations(entree_id=e.id)], [S])
        f.inviter(e.id, S2, par=PILOTE)

        # Elle seule : le droit se lit sur l'identité de l'acteur, jamais sur une valeur déclarée.
        for geste in ("accepter_invitation", "decliner_invitation"):
            verifie(f"{geste} — la session invitée : permis", f.autoriser(geste, a, entree_id=e.id), None)
            refuse_en_disant(f"{geste} — l'owner : interdit, il invite ou révoque",
                             lambda g=geste: f.autoriser(g, Acteur.l_owner(), entree_id=e.id), Interdit, "owner")
            refuse(f"{geste} — le pilote qui a invité : interdit",
                   lambda g=geste: f.autoriser(g, pilote, entree_id=e.id), Interdit)
            refuse(f"{geste} — une session non invitée : interdit",
                   lambda g=geste: f.autoriser(g, invitee("agent-c", NEUF), entree_id=e.id), Interdit)
            refuse_en_disant(f"{geste} — un claim sans identité de session : interdit",
                             lambda g=geste: f.autoriser(g, Acteur.du_claim(claim(WORKER, type_="work", agent=None)),
                                                         entree_id=e.id), Interdit, "identité")
            refuse(f"{geste} — sans entrée : interdit", lambda g=geste: f.autoriser(g, a), Interdit)
        refuse("le geste nu : une session non invitée n'accepte pas l'invitation d'une autre",
               lambda: f.accepter_invitation(e.id, invitee("agent-c", NEUF)), PasInvitee)
        for nom, faux in (("l'owner", Acteur.l_owner()), ("un claim sans identité", Acteur.du_claim(claim(WORKER, agent=None))),
                          ("une chaîne à la place de l'acteur", S)):
            refuse(f"le geste nu : {nom} n'accepte pas", lambda x=faux: f.accepter_invitation(e.id, x), Interdit)
            refuse(f"le geste nu : {nom} ne décline pas", lambda x=faux: f.decliner_invitation(e.id, x), Interdit)
        verifie("… après tous ces refus, les deux invitations attendent toujours, rien n'est confié",
                ([x.session for x in f.invitations(entree_id=e.id)], f.entree(e.id).executants), ([S, S2], []))

        # Accepter : SON claim devient exécutant, l'invitation est consommée et garde ce claim.
        x = f.accepter_invitation(e.id, a)
        verifie("acceptée : le claim de l'invitée est exécutant, depuis maintenant",
                (x.entree_id, x.claim, x.depuis is not None), (e.id, WORKER, True))
        verifie("… l'entrée reste au pilote ; l'invitation n'attend plus, celle de l'autre si",
                (f.entree(e.id).prise_par, [c.claim for c in f.entree(e.id).executants],
                 [y.session for y in f.invitations(entree_id=e.id, caduques=True)]), (PILOTE, [WORKER], [S2]))
        verifie("… et l'exécutant sait de quelle session il est", (f.session_de(e.id, WORKER), f.session_de(e.id, AUTRE)),
                (S, None))
        refuse("elle vaut une fois : la même session, sous un second claim, ne passe pas",
               lambda: f.accepter_invitation(e.id, invitee(S, NEUF)), PasInvitee)
        refuse("… et le droit le dit aussi", lambda: f.autoriser("accepter_invitation", invitee(S, NEUF), entree_id=e.id),
               Interdit)
        refuse_en_disant("une session déjà exécutante ne se réinvite pas : la retirer d'abord",
                         lambda: f.inviter(e.id, S, par=PILOTE), RefusDeFile, "déjà exécutante", "retire")
        refuse_en_disant("une invitation acceptée ne se révoque pas : le refus dit que c'est un retrait",
                         lambda: f.revoquer_invitation(e.id, S, pilote), Interdit, "déjà acceptée", "retire")
        refuse("… pour l'owner non plus : rien à révoquer", lambda: f.revoquer_invitation(e.id, S, Acteur.l_owner()),
               PasInvitee)
        verifie("… l'exécutant est toujours là", [c.claim for c in f.entree(e.id).executants], [WORKER])

        # Le retiré ne revient que réinvité — sans que l'appelant du retrait ait rien à demander.
        f.retirer_executant(e.id, WORKER, par=PILOTE, motif="muet")
        verifie("le retrait défait son invitation, pas celle de l'autre",
                (f.session_de(e.id, WORKER), [y.session for y in f.invitations(entree_id=e.id)]), (None, [S2]))
        f.revoquer_invitation(e.id, S2, pilote)
        refuse_en_disant("le retiré revient sous un claim neuf : refusé, pas d'invitation",
                         lambda: f.accepter_invitation(e.id, invitee(S, NEUF)), PasInvitee, "pas invitée")
        refuse("… et sous son ancien claim non plus", lambda: f.accepter_invitation(e.id, a), PasInvitee)
        f.inviter(e.id, S, par=PILOTE)
        verifie("réinvité par le pilote, il revient", f.accepter_invitation(e.id, invitee(S, NEUF)).claim, NEUF)
        f.retirer_executant(e.id, NEUF, par=PILOTE, motif="remplacé")

        # Un exécutant de l'ancienne porte (confié sans invitation) se retire comme avant.
        f.confier(e.id, WORKER2, pilote=PILOTE)
        f.inviter(e.id, S2, par=PILOTE)
        f.retirer_executant(e.id, WORKER2, par=PILOTE, motif="confié sans invitation")
        verifie("… et son retrait ne touche à aucune invitation en attente",
                [y.session for y in f.invitations(entree_id=e.id)], [S2])

        # Décliner : elle seule, et l'entrée le dit.
        d = f.decliner_invitation(e.id, b, mot="hors de ma portée")
        verifie("déclinée : elle tombe, et l'entrée le dit, par le claim de l'invitée",
                (d.session, f.invitations(entree_id=e.id), f.activites(e.id)[-1].texte, f.activites(e.id)[-1].par),
                (S2, [], "Invitation déclinée : hors de ma portée", WORKER2))
        refuse("déclinée : elle n'accepte plus", lambda: f.accepter_invitation(e.id, b), PasInvitee)
        refuse("décliner sans invitation : PasInvitee", lambda: f.decliner_invitation(e.id, b), PasInvitee)
        f.inviter(e.id, S2, par=PILOTE)
        refuse("un mot de refus trop long : refusé", lambda: f.decliner_invitation(e.id, b, mot="x" * 161), RefusDeFile)
        verifie("… sans rien faire tomber", [y.session for y in f.invitations(entree_id=e.id)], [S2])
        verifie("le plus long mot permis tient dans la trace",
                (f.decliner_invitation(e.id, b, mot="x" * 160).session, len(f.activites(e.id)[-1].texte) <= 200),
                (S2, True))
        refuse("révoquer une session non invitée : PasInvitee",
               lambda: f.revoquer_invitation(e.id, S2, Acteur.l_owner()), PasInvitee)

        # Un claim déjà exécutant (par l'ancienne porte) n'accepte pas une seconde fois.
        f.confier(e.id, WORKER, pilote=PILOTE)
        f.inviter(e.id, S, par=PILOTE)
        refuse_en_disant("un claim déjà exécutant : refusé, l'invitation attend toujours",
                         lambda: f.accepter_invitation(e.id, a), RefusDeFile, "déjà confiée")
        verifie("… un seul lien, l'invitation intacte",
                ([c.claim for c in f.entree(e.id).executants], [y.session for y in f.invitations(entree_id=e.id)]),
                ([WORKER], [S]))

    # Caduque : l'entrée change de tenant, ou n'est plus prise.
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="reprise", chantier="mon-projet", par=PILOTE, machine="desktop", lien="mon-projet#21")
        f.prendre(e.id, par=PILOTE)
        f.inviter(e.id, S, par=PILOTE)
        f.inviter(e.id, S2, par=PILOTE)
        f.accepter_invitation(e.id, invitee(S2, WORKER2))
        nouveau = "sess-20261222-0100-pilote-mon-projet"
        f.reprendre_entree(e.id, par=nouveau, claims={PILOTE: claim(PILOTE, statut="closed"),
                                                      WORKER2: claim(WORKER2, statut="closed")})
        verifie("l'entrée change de tenant : l'invitation ne se lit plus comme valable",
                (f.invitations(entree_id=e.id), [x.valable for x in f.invitations(entree_id=e.id, caduques=True)]),
                ([], [False]))
        refuse_en_disant("… et ne s'accepte plus : caduque, à refaire par qui tient l'entrée",
                         lambda: f.accepter_invitation(e.id, invitee(S)), PasInvitee, "caduque", nouveau)
        verifie("… rien n'est confié, et elle reste lisible comme caduque",
                (f.entree(e.id).executants, len(f.invitations(entree_id=e.id, caduques=True))), ([], 1))
        for session in (S, S2):                              # S : caduque ; S2 : acceptée par un claim détaché
            dit = "(rien refusé)"
            try:
                f.inviter(e.id, session, par=nouveau)
            except Exception as exc:                        # noqa: BLE001 — une contrainte de la base compte
                dit = f"{type(exc).__name__} : {exc}"
            verifie(f"le nouveau tenant réinvite {session} : la ligne morte est remplacée, sans refus", dit, "(rien refusé)")
        verifie("… deux invitations valables, au nom du nouveau tenant",
                [(x.session, x.tenant, x.valable) for x in f.invitations(entree_id=e.id, caduques=True)],
                [(S, nouveau, True), (S2, nouveau, True)])
        f.finir(e.id, par=nouveau)
        refuse_en_disant("l'entrée est faite : l'invitation ne s'accepte plus",
                         lambda: f.accepter_invitation(e.id, invitee(S)), PasInvitee, "caduque")

    # La course : deux acceptations de la même invitation, une seule passe.
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="course", chantier="mon-projet", par=PILOTE, machine="desktop", lien="mon-projet#23")
        f.prendre(e.id, par=PILOTE)
        f.inviter(e.id, S, par=PILOTE)
        vrai, vu = f.depot.execute, []

        def execute(sql, params=()):
            if sql.startswith("UPDATE file_invitations") and not vu:
                vu.append(1)                              # l'autre acceptation passe juste avant
                File(f.depot).accepter_invitation(e.id, invitee(S, WORKER2))
            return vrai(sql, params)

        f.depot.execute = execute
        dit = message(lambda: f.accepter_invitation(e.id, invitee(S)))
        f.depot.execute = vrai
        verifie("deux acceptations en même temps : une seule passe, l'autre est refusée",
                ("plus valable" in dit, [c.claim for c in f.entree(e.id).executants]), (True, [WORKER2]))

    # L'entrée change de mains entre la lecture et l'écriture — de l'invitation, puis de l'acceptation.
    with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp)
        e = f.ajouter(titre="entre-temps", chantier="mon-projet", par=PILOTE, machine="desktop", lien="mon-projet#24")
        f.prendre(e.id, par=PILOTE)
        vrai = f.depot.execute

        def reprise_avant(debut):
            def execute(sql, params=()):
                if sql.startswith(debut):
                    vrai("UPDATE file_entrees SET prise_par = %s WHERE id = %s", (AUTRE, e.id))
                return vrai(sql, params)
            return execute

        f.depot.execute = reprise_avant("INSERT INTO file_invitations")
        dit = message(lambda: f.inviter(e.id, S, par=PILOTE))
        f.depot.execute = vrai
        verifie("reprise juste avant l'invitation : refusée, aucune invitation au nom de l'ancien tenant",
                ("modifiée entre-temps" in dit, f.invitations(entree_id=e.id, caduques=True)), (True, []))
        vrai("UPDATE file_entrees SET prise_par = %s WHERE id = %s", (PILOTE, e.id))
        f.inviter(e.id, S, par=PILOTE)
        f.depot.execute = reprise_avant("UPDATE file_invitations")
        dit = message(lambda: f.accepter_invitation(e.id, invitee(S)))
        f.depot.execute = vrai
        verifie("reprise juste avant de consommer l'invitation : refusée, rien de confié, rien de consommé",
                ("plus valable" in dit, f.entree(e.id).executants,
                 [x.claim for x in f.invitations(entree_id=e.id, caduques=True)]), (True, [], [None]))
        vrai("UPDATE file_entrees SET prise_par = %s WHERE id = %s", (PILOTE, e.id))
        f.depot.execute = reprise_avant("INSERT INTO file_executants")
        dit = message(lambda: f.accepter_invitation(e.id, invitee(S)))
        f.depot.execute = vrai
        verifie("reprise entre la consommation et le lien : refusée, rien de confié au nom de l'ancien tenant",
                ("rien n'est" in dit, f.entree(e.id).executants), (True, []))

    # Une base d'avant — sans la table, ou avec la table d'avant ses deux colonnes : rien ne
    # s'invite, rien ne plante, et le reste marche comme avant.
    for forme, etat in (("sans la table", False), ("à moitié mise à jour", "d'avant")):
      with tempfile.TemporaryDirectory(prefix="core-file-") as tmp:
        f = base(tmp, invitations=etat)
        e = f.ajouter(titre="t", chantier="mon-projet", par=PILOTE, machine="desktop", lien="mon-projet#22")
        f.prendre(e.id, par=PILOTE)
        print(f"  — une base {forme}")
        for nom, geste in (("inviter", lambda: f.inviter(e.id, S, par=PILOTE)),
                           ("accepter", lambda: f.accepter_invitation(e.id, invitee(S))),
                           ("révoquer", lambda: f.revoquer_invitation(e.id, S, Acteur.l_owner())),
                           ("décliner", lambda: f.decliner_invitation(e.id, invitee(S)))):
            refuse_en_disant(f"une base {forme} : {nom} → TablesAbsentes, qui la nomme",
                             geste, TablesAbsentes, "file_invitations")
        refuse("… le droit d'accepter : interdit, personne n'y est invité",
               lambda: f.autoriser("accepter_invitation", invitee(S), entree_id=e.id), Interdit)
        verifie("… les invitations se lisent vides, sans erreur",
                (f.invitations(entree_id=e.id), f.session_de(e.id, WORKER)), ([], None))
        f.confier(e.id, WORKER, pilote=PILOTE)
        dit = "(rien refusé)"
        try:
            f.retirer_executant(e.id, WORKER, par=PILOTE, motif="m")
        except Exception as exc:                            # noqa: BLE001 — une erreur brute de la base compte
            dit = f"{type(exc).__name__} : {exc}"
        verifie("… confier et retirer marchent comme avant : retiré, sans erreur, AVEC sa trace",
                (dit, f.entree(e.id).executants, f.activites(e.id)[-1].texte),
                ("(rien refusé)", [], f"Retrait de {WORKER} : m"))


def main() -> int:
    ajouter_et_lister()
    chantier_de_la_file()
    suivant_et_prendre()
    ordre_et_bascule()
    propositions()
    deux_depots_croises()
    garer_un_chantier()
    proposer_une_entree()
    accepter_modifiee()
    passees_et_rejouer()
    epingles()
    activites()
    executants()
    gardes()
    reprise_entree()
    retrait_executant()
    invitation_executant()
    droits()
    garde_de_la_pr()
    ecarts()
    base_pas_a_jour()
    print(f"\n  {_ok} garantie(s) tenue(s), {_ko} manquée(s)\n")
    return 1 if _ko else 0


if __name__ == "__main__":
    sys.exit(main())
