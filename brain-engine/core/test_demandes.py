#!/usr/bin/env python3
"""Ce que les demandes à l'owner garantissent.

    python3 core/test_demandes.py

Tout sur une base jetable : poser, lancer, finir, refuser, retirer, et une base
sans la table. Les droits (qui fait quoi) et les signaux ne sont pas ici : c'est
la porte qui les tient, et la suite du moteur qui les éprouve.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.demandes import (                                 # noqa: E402
    DETAIL_MAX, SORTIE_MAX, Demandes, EtatInterdit, Inconnue, RefusDeDemande, TablesAbsentes,
)
from core.persistance import SQLITE, Config, Depot          # noqa: E402

_ok = _ko = 0

SCHEMA = """CREATE TABLE demandes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, commande TEXT NOT NULL, dossier TEXT NOT NULL,
    pourquoi TEXT NOT NULL, par TEXT NOT NULL, etat TEXT NOT NULL DEFAULT 'ouverte',
    surveiller INTEGER NOT NULL DEFAULT 0, code INTEGER, sortie TEXT, lancee_par TEXT,
    decidee_par TEXT, mot TEXT, creee_le TEXT NOT NULL, lancee_le TEXT, finie_le TEXT,
    pr TEXT, fiche TEXT, detail TEXT)"""
SESSION = "sess-20261029-1000-work-mon-projet"
OWNER = "owner@desktop"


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


def base(tmp: str, table: bool = True) -> Demandes:
    depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "d.db"))
    if table:
        depot.execute(SCHEMA)
    return Demandes(depot)


def poser(d: Demandes, commande: str = "python3 scripts/brain-forge.py merge 12", **plus):
    return d.poser(commande=commande, dossier=plus.pop("dossier", "~/Dev/mon-projet"),
                   pourquoi=plus.pop("pourquoi", "fusionner la PR relue"), par=plus.pop("par", SESSION), **plus)


def le_cycle() -> None:
    print("\nPOSER, LANCER, FINIR : LE CODE DE SORTIE DÉCIDE\n")
    with tempfile.TemporaryDirectory(prefix="core-demandes-") as tmp:
        d = base(tmp)
        a = poser(d, surveiller=True)
        verifie("une demande naît ouverte, avec qui l'a posée",
                (a.etat, a.par, a.surveiller, a.code), ("ouverte", SESSION, True, None))
        b = poser(d, "git commit -F msg.txt", dossier="/srv/u/x")
        verifie("les actives, les plus anciennes d'abord", [x.id for x in d.lister()], [a.id, b.id])
        lancee = d.lancer(a.id, par=OWNER)
        verifie("lancée, par qui", (lancee.etat, lancee.lancee_par), ("lancee", OWNER))
        refuse("lancée deux fois : un seul clic passe", lambda: d.lancer(a.id, par=OWNER), EtatInterdit)
        fin = d.finir(a.id, code=0, sortie="✅ PR #12 fusionnée")
        verifie("code 0 : réussie, la sortie gardée", (fin.etat, fin.code, fin.sortie),
                ("reussie", 0, "✅ PR #12 fusionnée"))
        d.lancer(b.id, par=OWNER)
        verifie("un autre code : échouée, sans sortie si on ne la renvoie pas",
                (d.finir(b.id, code=1).etat, d.demande(b.id).sortie), ("echouee", None))
        refuse("finir une finie : refusé", lambda: d.finir(b.id, code=0), EtatInterdit)
        verifie("closes : hors des actives, lisibles si on les demande",
                (d.lister(), [x.id for x in d.lister(closes=5)]), ([], [b.id, a.id]))
        longue = "x" * (SORTIE_MAX + 100) + "FIN"
        c = poser(d, "make")
        d.lancer(c.id, par=OWNER)
        s = d.finir(c.id, code=2, sortie=longue).sortie
        verifie("une longue sortie : sa fin seulement", (s.endswith("FIN"), len(s) <= SORTIE_MAX + 2), (True, True))
        refuse("un code illisible : refusé", lambda: d.finir(poser(d, "ls").id, code="x"), RefusDeDemande)


def refuser_et_retirer() -> None:
    print("\nREFUSER (L'OWNER), RETIRER (LA SESSION) : SEULEMENT UNE OUVERTE\n")
    with tempfile.TemporaryDirectory(prefix="core-demandes-") as tmp:
        d = base(tmp)
        a, b = poser(d), poser(d, "ls")
        r = d.refuser(a.id, par=OWNER, mot="pas avant la relecture")
        verifie("refusée, avec le mot", (r.etat, r.decidee_par, r.mot), ("refusee", OWNER, "pas avant la relecture"))
        verifie("retirée", d.retirer(b.id, par=SESSION).etat, "retiree")
        refuse("lancer une refusée : refusé", lambda: d.lancer(a.id, par=OWNER), EtatInterdit)
        c = poser(d, "make")
        d.lancer(c.id, par=OWNER)
        refuse("retirer une lancée : refusé", lambda: d.retirer(c.id, par=SESSION), EtatInterdit)
        verifie("par session", [x.id for x in d.lister(par="sess-autre")], [])
        refuse("une inconnue : Inconnue", lambda: d.lancer(999, par=OWNER), Inconnue)


def la_forme() -> None:
    print("\nLA FORME : UNE COMMANDE, UN DOSSIER ABSOLU, POURQUOI SUR UNE LIGNE\n")
    with tempfile.TemporaryDirectory(prefix="core-demandes-") as tmp:
        d = base(tmp)
        refuse("sans commande", lambda: poser(d, " "), RefusDeDemande)
        refuse("un dossier relatif", lambda: poser(d, dossier="Dev/x"), RefusDeDemande)
        refuse("pourquoi sur deux lignes", lambda: poser(d, pourquoi="a\nb"), RefusDeDemande)
        refuse("un caractère nul dans la commande", lambda: poser(d, "ls\0rm"), RefusDeDemande)
        refuse("une commande trop longue", lambda: poser(d, "x" * 5000), RefusDeDemande)
        verifie("une commande sur plusieurs lignes passe (un heredoc)",
                poser(d, "cat <<'X'\nbonjour\nX").commande, "cat <<'X'\nbonjour\nX")


def la_demande_enrichie() -> None:
    print("\nLA DEMANDE ENRICHIE : PR, FICHE, DÉTAIL — FACULTATIFS, VALIDÉS\n")
    with tempfile.TemporaryDirectory(prefix="core-demandes-") as tmp:
        d = base(tmp)
        nue = poser(d)
        verifie("sans rien de plus : trois champs vides", (nue.pr, nue.fiche, nue.detail), (None, None, None))
        md = "## Pourquoi\n\n- une **fusion**\n- <script>alert(1)</script>"
        a = poser(d, pr="brain#5", fiche="ATL-33", detail=md)
        verifie("posée, relue", (d.demande(a.id).pr, d.demande(a.id).fiche, d.demande(a.id).detail),
                ("brain#5", "ATL-33", md))
        verifie("vides ou blancs : pas de valeur", (poser(d, pr=" ", fiche="", detail="  \n").pr,), (None,))
        for mauvaise in ("brain", "brain#", "#12", "brain#0", "brain#1x", "a b#3", "brain/x#3", "brain#1\nx", "../x#3"):
            refuse(f"pr {mauvaise!r} : refusée", lambda m=mauvaise: poser(d, pr=m), RefusDeDemande)
        verifie("la fiche numéro 0, celle d'un mandat, est une fiche", poser(d, fiche="ATL-0").fiche, "ATL-0")
        for mauvaise in ("atl-33", "ATL33", "ATL-", "ATL-00", "ATL-03", "R-3", "ATL-3 ; rm", "-33"):
            refuse(f"fiche {mauvaise!r} : refusée", lambda m=mauvaise: poser(d, fiche=m), RefusDeDemande)
        refuse("détail trop long", lambda: poser(d, detail="x" * (DETAIL_MAX + 1)), RefusDeDemande)
        refuse("détail avec un caractère nul", lambda: poser(d, detail="a\0b"), RefusDeDemande)
        verifie("détail à la limite : passe", len(poser(d, detail="x" * DETAIL_MAX).detail), DETAIL_MAX)
        refuse("pourquoi reste obligatoire et sur une ligne", lambda: poser(d, pourquoi="a\nb", pr="brain#1"),
               RefusDeDemande)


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
    with tempfile.TemporaryDirectory(prefix="core-demandes-") as tmp:
        d = base(tmp)
        autre = []
        croise(d.depot, lambda: autre.append(poser(d, dossier="/srv/u/second")))
        a = poser(d, dossier="/srv/u/premier")
        verifie("le témoin : le second dépôt s'est bien glissé", len(autre), 1)
        verifie("même session, même commande : deux demandes distinctes", a.id != autre[0].id, True)
        verifie("le premier reçoit SA demande, pas la plus récente", (a.dossier, autre[0].dossier),
                ("/srv/u/premier", "/srv/u/second"))


def base_pas_a_jour() -> None:
    print("\nUNE BASE SANS LA TABLE : DIT, JAMAIS PERDU\n")
    with tempfile.TemporaryDirectory(prefix="core-demandes-") as tmp:
        d = base(tmp, table=False)
        verifie("la lecture passe, vide, et dit la table absente", (d.lister(), d.presente), ([], False))
        refuse("poser : TablesAbsentes", lambda: poser(d), TablesAbsentes)


def main() -> int:
    le_cycle()
    refuser_et_retirer()
    la_forme()
    la_demande_enrichie()
    deux_depots_croises()
    base_pas_a_jour()
    print(f"\n  {_ok} garantie(s) tenue(s), {_ko} manquée(s)\n")
    return 1 if _ko else 0


if __name__ == "__main__":
    sys.exit(main())
