#!/usr/bin/env python3
# brain-distribuable: oui
"""brain file — la file de tâches, machine par machine : la voir, y ajouter, prendre le suivant.

    brain file                            la file : par machine, les sans-machine, les propositions — rien ne bouge
    brain file --machine M                la file d'une machine seulement
    brain file --ajouter "<titre>" --chantier C [--fiche F] [--lien L] [--machine M] [--lourde] [--prendre]
                                          une entrée en bas de sa machine (sans --machine : là où il y a de la place) ;
                                          --prendre : ajoutée PRISE par toi, d'un geste — le travail que tu fais
                                          déjà, inscrit (sur cette machine, sans --machine)
    brain file --suivant <machine>        prendre la suivante pour cette machine — le moteur saute une lourde
                                          s'il n'y a pas de place (au plus 2 tâches lourdes en tout)
    brain file --reprendre-entree <id>   reprendre une entrée après la fin des claims qui la tiennent
    brain file --prendre <id> [--machine M]
                                          prendre CETTE entrée, hors de l'ordre : le pilote décide de l'ordre
                                          réel de ses gestes (--machine : pour une entrée sans machine)
    brain file --activite <id> "<étape>"  dire l'étape en cours d'une entrée qu'on tient (« export du décor »)
                                          (sous chaque entrée, ses workers : `bsi-claim.sh open … --entree <id>`)
    brain file --finir <id> [--lien L]    la dire faite, avec sa trace : son lien, ou --lien (une PR
                                          dépôt#n, une fiche FICHE-n) — sans l'un ni l'autre, refusé
    brain file --proposer ordre --machine M --ordre 3,1,2
    brain file --proposer bascule --entree <id> (--machine M | --sans-machine)
    brain file --proposer retrait --entree <id>
    brain file --proposer garer --chantier C
    brain file --proposer reprendre --chantier C
                                          ce que l'owner décidera : réordonner, basculer, retirer, ou mettre
                                          un chantier en pause (garer : ses entrées À VENIR quittent la file
                                          active, gardent machine, rang, fiche, taille ; reprendre : elles
                                          reviennent, même machine, même ordre)

    brain file --decliner <id> --mot "…"  décliner une entrée que l'owner t'a proposée : elle redevient à tous,
                                          l'owner reçoit ton mot par signal (le mot est exigé)
    brain file --proposer-a <session> --entree <id>
                                          [owner] proposer une entrée à venir à une session ouverte : elle reçoit
                                          un signal, la prend (--prendre) ou la décline ; nulle autre ne la prend,
                                          --suivant d'une autre la saute. `--proposer-a - --entree <id>` retire
                                          la proposition

    brain file --inviter <id> --claim <sess> [--mot "…"]
                                          inviter une session (par son claim OUVERT) à devenir exécutant d'une
                                          entrée que tu TIENS : elle reçoit un signal, accepte ou décline — rien
                                          ne lui est confié avant. --mot : la mission et ses limites (exigé si
                                          l'entrée n'a ni fiche ni lien). Un pilote, une session work ou brain,
                                          ou l'owner (`brain owner file --inviter …`)
    brain file --invitations [--entree <id>]
                                          les invitations qui te visent ; --entree : celles d'une entrée que tu
                                          tiens (ce que tu peux révoquer)
    brain file --accepter-invitation <id> accepter : ton claim devient exécutant de l'entrée — toi seule
    brain file --decliner-invitation <id> --mot "…"
                                          décliner, avec un mot : qui t'invitait le reçoit par signal
    brain file --revoquer-invitation <id> (--claim <sess> | --invitation <n>)
                                          retirer TON invitation en attente (celle de l'owner lui est réservée) ;
                                          --invitation : son numéro, lu par --invitations --entree, quand aucun
                                          claim de l'invitée n'est lisible

Une façade : tout passe par le moteur (`/file`), signé par la session qui l'appelle
(`CLAUDE_CODE_SESSION_ID` → son claim). Une session pilote ajoute, prend, finit et propose ;
toute autre session à claim ouvert (work, brain, explore, learning, chill) inscrit et prend son
travail dans son chantier, et ne touche que ses entrées (les finir, en dire l'étape, proposer de
les retirer) — elle ne réordonne pas la file d'une machine. Le moteur le dit, refus compris
(les droits sont au CORE, `core.file.File.autoriser`). Sans claim, une session lit.
Sans session derrière (un shell de l'owner), le moteur compte l'écriture comme celle de
l'owner : provisoire, en attendant une identité propre.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent / "lib"))
try:
    from session_agent import agent_session  # noqa: E402
except ImportError:                 # repli-sans-lib : un banc copie ce script seul — l'identité se lit ici
    def agent_session():
        env = __import__("os").environ
        return next((v for v in (env.get(n, "").strip() for n in
                                 ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID")) if v), None)
# À part, exprès : une lib d'avant la marque (une mise à jour à moitié faite) ne doit pas faire
# perdre l'identité de session ci-dessus — le moteur prendrait la commande pour celle de l'owner.
try:
    from session_agent import MARQUE_DE_L_OWNER, owner_se_declare  # noqa: E402
except ImportError:                 # repli-sans-marque : le mot `owner` reste inconnu, rien n'est marqué
    MARQUE_DE_L_OWNER = {}

    def owner_se_declare(argv, verbe, env=None):
        return False, list(argv)

GENRES = ("ordre", "bascule", "retrait", "garer", "reprendre")


def analyseur() -> argparse.ArgumentParser:
    """Les options du verbe — lues aussi par le test qui juge les instructions des agents."""
    p = argparse.ArgumentParser(prog="brain file",
                                description="La file de tâches, machine par machine.")
    geste = p.add_mutually_exclusive_group()
    geste.add_argument("--ajouter", metavar="TITRE", help="ajouter une entrée en bas de sa machine")
    geste.add_argument("--suivant", metavar="MACHINE", help="prendre la suivante pour cette machine")
    # Hors du groupe : `--ajouter … --prendre` (sans identifiant) ajoute et prend d'un geste.
    p.add_argument("--prendre", metavar="ID", type=int, nargs="?", const=-1,
                   help="prendre cette entrée, hors de l'ordre (--machine : pour une entrée sans machine) ; "
                        "sans ID, avec --ajouter : l'ajouter prise")
    geste.add_argument("--reprendre-entree", metavar="ID", type=int,
                       help="reprendre une entrée orpheline en gardant sa machine et son rang")
    geste.add_argument("--activite", nargs=2, metavar=("ID", "ETAPE"),
                       help="dire l'étape en cours d'une entrée qu'on tient")
    geste.add_argument("--finir", metavar="ID", type=int, help="dire une entrée faite")
    geste.add_argument("--decliner", metavar="ID", type=int,
                       help="décliner une entrée proposée par l'owner (avec --mot)")
    geste.add_argument("--inviter", metavar="ID", type=int,
                       help="inviter une session (--claim) sur une entrée que tu tiens")
    geste.add_argument("--invitations", action="store_true",
                       help="les invitations qui te visent (--entree : celles d'une entrée que tu tiens)")
    geste.add_argument("--accepter-invitation", dest="accepter_invitation", metavar="ID", type=int,
                       help="accepter l'invitation sur cette entrée : ton claim en devient exécutant")
    geste.add_argument("--decliner-invitation", dest="decliner_invitation", metavar="ID", type=int,
                       help="décliner l'invitation sur cette entrée (--mot exigé)")
    geste.add_argument("--revoquer-invitation", dest="revoquer_invitation", metavar="ID", type=int,
                       help="retirer ton invitation en attente (--claim ou --invitation)")
    geste.add_argument("--proposer-a", dest="proposer_a", metavar="SESSION",
                       help="[owner] proposer une entrée (--entree) à une session ouverte ; « - » retire la proposition")
    geste.add_argument("--proposer", choices=GENRES, help="proposer à l'owner : ordre, bascule, retrait, garer ou reprendre")
    p.add_argument("--machine", help="la machine (avec la vue, --ajouter, --prendre, --proposer)")
    p.add_argument("--sans-machine", action="store_true",
                   help="avec --proposer bascule : vers aucune machine (là où il y a de la place)")
    p.add_argument("--chantier", help="avec --ajouter, --proposer garer ou reprendre : le chantier (le nom du projet)")
    p.add_argument("--fiche", help="avec --ajouter : la fiche (PREFIXE-<numéro>)")
    p.add_argument("--lien", help="avec --ajouter : un lien (une PR, une page) ; avec --finir : la trace "
                                  "(une PR dépôt#n, une fiche FICHE-n)")
    p.add_argument("--lourde", action="store_true", help="avec --ajouter : une tâche lourde (compilation…)")
    p.add_argument("--entree", type=int, metavar="ID",
                   help="avec --proposer bascule ou retrait, ou --proposer-a : l'entrée")
    p.add_argument("--mot", help="avec --decliner ou --decliner-invitation : pourquoi (une ligne, exigé) ; "
                                 "avec --inviter : la mission et ses limites")
    p.add_argument("--claim", metavar="SESS", help="avec --inviter ou --revoquer-invitation : le claim de la "
                                                    "session invitée")
    p.add_argument("--invitation", metavar="N", type=int, help="avec --revoquer-invitation : le numéro de "
                                                              "l'invitation, à défaut du claim invité")
    p.add_argument("--ordre", metavar="IDS", help="avec --proposer ordre : les identifiants, séparés par des virgules")
    return p


class Refus(Exception):
    """Le moteur a refusé, ou ne répond pas : le message est à dire tel quel."""


def appeler(methode: str, chemin: str, corps: dict | None = None) -> dict:
    """Le moteur de cette machine (`BRAIN_PORT`, 7700 par défaut), boucle locale."""
    port = os.environ.get("BRAIN_PORT", "7700")
    donnees = bytes(json.dumps(corps), "utf-8") if corps is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{chemin}", data=donnees, method=methode,
                                 headers={"Content-Type": "application/json",
                                          **(MARQUE_DE_L_OWNER if _OWNER else {})})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except Exception:                                      # noqa: BLE001
            detail = None
        raise Refus(detail or f"le moteur a répondu {e.code}") from None
    except Exception as exc:                                   # noqa: BLE001
        raise Refus(f"moteur injoignable ({exc}) — rien n'est fait : le relancer, puis réessayer") from None


_OWNER = False       # l'owner s'est déclaré pour cette commande (`brain owner …`) : ses appels portent la marque


def _session() -> dict:
    agent = agent_session()
    return {"agent_session": agent} if agent else {}


def _ligne(e: dict) -> str:
    marques = (" ⚙️ lourde" if e.get("lourde") else "") + (f" · {e['fiche']}" if e.get("fiche") else "")
    etat = f"prise par {e.get('prise_par')}" if e.get("etat") == "prise" else e.get("etat", "")
    if e.get("proposee_a"):
        etat += f" · proposée à {e['proposee_a']} (depuis {e.get('proposee_le') or '?'})"
    activite = (f"\n          ↳ {e['activite']} (depuis {e.get('activite_le') or '?'})"
                if e.get("etat") == "prise" and e.get("activite") else "")
    executants = "".join(_executant(x) for x in e.get("executants") or [])
    return f"    #{e['id']:<4} [{e['chantier']}] {e['titre']}{marques} — {etat}{activite}{executants}"


def _executant(x: dict) -> str:
    """Un exécutant : son claim, son statut, et chaque heure dite pour ce qu'elle est.

    « rattaché depuis » : quand l'entrée lui a été confiée (par invitation acceptée ou par
    l'ancien chemin — la ligne ne dit pas « accepté », elle ne le sait pas). Le signe de vie
    d'un claim ouvert vient de son ouverture ou de sa dernière prolongation, pas d'un geste
    sur la file : ce n'est pas une dernière activité, et il ne s'écrit plus « vu ». Les heures
    du moteur sont en UTC ; on le dit."""
    statut = x.get("statut") or "état illisible"
    morceaux = [statut]
    if x.get("depuis"):
        morceaux.append(f"rattaché depuis {x['depuis']} UTC")
    # Selon le STATUT, pas selon les dates présentes : un claim rouvert peut garder une date de
    # fermeture résiduelle, et un claim fermé peut n'en avoir aucune (relecture).
    if x.get("statut") == "closed" and x.get("ferme_le"):
        morceaux.append(f"claim fermé le {x['ferme_le']} UTC")
    elif x.get("statut") == "open" and x.get("signe_de_vie"):
        morceaux.append(f"claim ouvert ou prolongé le {x['signe_de_vie']} UTC")
    return f"\n          ⚙ {x['claim']} — " + " · ".join(morceaux)


def montrer(etat: dict) -> None:
    if not etat.get("presente", True):
        print("  la base de cette instance n'a pas encore la file (tables à créer)")
        return
    if not etat["machines"] and not etat["sans_machine"]:
        print("  la file est vide")
    for machine, entrees in etat["machines"].items():
        print(f"  {machine}")
        for e in entrees:
            print(_ligne(e))
    if etat["sans_machine"]:
        print("  là où il y a de la place")
        for e in etat["sans_machine"]:
            print(_ligne(e))
    if etat.get("garees"):
        print("  garées (chantier en pause — hors de la file active)")
        for chantier, entrees in etat["garees"].items():
            print(f"    {chantier} — {len(entrees)} entrée(s)")
            for e in entrees:
                print(_ligne(e).replace("    #", "      #", 1)
                      + f" · {e.get('machine') or 'aucune machine'}, rang {e.get('rang')}")
    if etat["propositions"]:
        print("  proposé à l'owner")
        for p in etat["propositions"]:
            if p["genre"] in ("garer", "reprendre"):
                cible = f"chantier {p.get('chantier')} ({len(p.get('ordre') or [])} entrée(s))"
            else:
                cible = (f"machine {p['machine'] or 'aucune'} : {p['ordre']}" if p["genre"] == "ordre"
                         else f"#{p['entree_id']}" + (f" → {p['machine'] or 'aucune machine'}"
                                                      if p["genre"] == "bascule" else ""))
            print(f"    ?{p['id']:<4} {p['genre']} {cible} — par {p['par']}")


def main(argv: list[str] | None = None) -> int:
    global _OWNER
    _OWNER, argv = owner_se_declare(sys.argv[1:] if argv is None else argv, "file")
    p = analyseur()
    a = p.parse_args(argv)
    if a.reprendre_entree is not None:
        if a.reprendre_entree <= 0 or a.prendre is not None or a.machine:
            p.error("--reprendre-entree demande un ID positif, sans --prendre ni --machine")
    if a.prendre is not None:
        autres = [o for o, v in (("--suivant", a.suivant), ("--activite", a.activite), ("--finir", a.finir),
                                 ("--decliner", a.decliner), ("--proposer-a", a.proposer_a),
                                 ("--proposer", a.proposer), ("--inviter", a.inviter),
                                 ("--invitations", a.invitations),
                                 ("--accepter-invitation", a.accepter_invitation),
                                 ("--decliner-invitation", a.decliner_invitation),
                                 ("--revoquer-invitation", a.revoquer_invitation)) if v]
        if autres:
            p.error(f"--prendre ne va pas avec {', '.join(autres)}")
        if a.prendre == -1 and not a.ajouter:
            p.error("--prendre sans identifiant va avec --ajouter : brain file --ajouter \"<titre>\" --chantier C "
                    "--prendre ; sinon --prendre <id>")
        if a.ajouter and a.prendre != -1:
            p.error("--ajouter … --prendre, sans identifiant : l'entrée ajoutée est celle qu'on prend")
    pour_un_chantier = a.proposer in ("garer", "reprendre")
    if not a.ajouter and (a.fiche or a.lourde or (a.chantier and not pour_un_chantier)):
        p.error("--chantier va avec --ajouter, --proposer garer ou --proposer reprendre ; "
                "--fiche et --lourde avec --ajouter")
    if a.lien and not (a.ajouter or a.finir):
        p.error("--lien va avec --ajouter ou --finir")
    if a.mot and not (a.decliner or a.decliner_invitation or a.inviter):
        p.error("--mot va avec --decliner, --decliner-invitation ou --inviter")
    if a.claim and not (a.inviter or a.revoquer_invitation):
        p.error("--claim va avec --inviter ou --revoquer-invitation")
    if a.invitation is not None and not a.revoquer_invitation:
        p.error("--invitation va avec --revoquer-invitation")
    if a.invitations and (a.ordre or a.sans_machine or a.machine):
        p.error("--invitations se lit seule, ou avec --entree <id>")
    if not (a.proposer or a.proposer_a or a.invitations) and (a.entree or a.ordre or a.sans_machine):
        p.error("--entree, --ordre et --sans-machine vont avec --proposer (--entree aussi avec --invitations)")
    if a.proposer_a and (a.ordre or a.sans_machine):
        p.error("--proposer-a demande --entree <id> seulement")
    try:
        if a.ajouter:
            if not a.chantier:
                p.error("--ajouter demande --chantier")
            prendre = a.prendre == -1
            e = appeler("POST", "/file", {"titre": a.ajouter, "chantier": a.chantier, "fiche": a.fiche,
                                          "lien": a.lien, "machine": a.machine, "lourde": a.lourde,
                                          **({"prendre": True} if prendre else {}), **_session()})
            print(f"  ✅ #{e['id']} ajoutée sur {e['machine'] or 'aucune machine'}, rang {e['rang']}"
                  + (f" — prise par {e.get('prise_par')}" if e.get("etat") == "prise" else ""))
        elif a.suivant:
            r = appeler("POST", "/file/suivant", {"machine": a.suivant, **_session()})
            c = r.get("charge") or {}
            if r.get("entree"):
                print(f"  ✅ prise :\n{_ligne(r['entree'])}")
            else:
                print(f"  rien à prendre pour {a.suivant}"
                      + ("" if c.get("place", True) else " — pas de place pour du lourd"))
            if not c.get("place", True):
                print(f"  ⚙️  {max(c.get('lourdes_prises', 0), c.get('constructions', 0))} tâche(s) "
                      f"lourde(s) en cours sur {c.get('max')} : les lourdes attendent")
        elif a.prendre:
            corps = {**_session(), **({"machine": a.machine} if a.machine else {})}
            e = appeler("POST", f"/file/{a.prendre}/prendre", corps)
            print(f"  ✅ prise :\n{_ligne(e)}")
        elif a.reprendre_entree:
            e = appeler("POST", f"/file/{a.reprendre_entree}/reprendre-entree", _session())
            print(f"  ✅ reprise :\n{_ligne(e)}")
        elif a.activite:
            ident, texte = a.activite
            if not ident.isdigit():
                p.error(f"--activite : un identifiant d'entrée, pas {ident!r}")
            e = appeler("POST", f"/file/{ident}/activite", {"texte": texte, **_session()})
            print(f"  ✅ #{e['id']} : {e['activite']}")
        elif a.finir:
            corps = {**_session(), **({"lien": a.lien} if a.lien else {})}
            e = appeler("POST", f"/file/{a.finir}/finir", corps)
            print(f"  ✅ #{e['id']} faite — {e.get('lien')}")
        elif a.decliner:
            if not a.mot:
                p.error("--decliner demande --mot \"…\" : pourquoi")
            e = appeler("POST", f"/file/{a.decliner}/decliner", {"mot": a.mot, **_session()})
            print(f"  ✅ #{e['id']} déclinée — elle redevient à tous, l'owner a ton mot")
        elif a.inviter:
            if not a.claim:
                p.error("--inviter demande --claim <sess> : le claim ouvert de la session à inviter")
            i = appeler("POST", f"/file/{a.inviter}/invitations",
                        {"claim": a.claim, **({"mot": a.mot} if a.mot else {}), **_session()})
            print(f"  ✅ #{i['entree_id']} : {i['claim']} est invitée — rien ne lui est confié tant qu'elle n'a pas "
                  "accepté" + ("" if i.get("signal") else
                               " — ⚠️ signal : non remis, la prévenir (l'invitation se lit par --invitations)"))
        elif a.invitations:
            q = {**_session(), **({"entree": a.entree} if a.entree else {})}
            r = appeler("GET", "/file/invitations" + (f"?{urllib.parse.urlencode(q)}" if q else ""))
            if not r.get("presente"):
                print("  cette base n'a pas encore la table des invitations")
            elif not r["invitations"]:
                print("  aucune invitation en attente")
            for i in r.get("invitations") or []:
                e = i.get("entree") or {}
                print(f"  #{i['entree_id']} « {e.get('titre')} » [{e.get('chantier')}]"
                      + (f" — fiche {e['fiche']}" if e.get("fiche") else "")
                      + (f" — {e['lien']}" if e.get("lien") else "")
                      + ("" if i.get("valable") else "  ⚠️ CADUQUE : l'entrée a changé de mains")
                      + f"\n      invitation n° {i.get('id')} · invitée : {i.get('claim') or 'aucun claim lisible'}"
                        f" · par {i['par']} (tenant {i['tenant']}) · {i['quand']}"
                      + (f"\n      mission et limites : {i['mot']}" if i.get("mot") else ""))
        elif a.accepter_invitation:
            e = appeler("POST", f"/file/{a.accepter_invitation}/invitations/accepter", _session())
            print(f"  ✅ #{e['id']} : tu en es exécutant — elle reste tenue par {e.get('prise_par')}"
                  + ("" if e.get("signal") else " — ⚠️ signal : non remis, préviens qui t'invitait"))
        elif a.decliner_invitation:
            if not a.mot:
                p.error("--decliner-invitation demande --mot \"…\" : pourquoi")
            i = appeler("POST", f"/file/{a.decliner_invitation}/invitations/decliner", {"mot": a.mot, **_session()})
            print(f"  ✅ #{i['entree_id']} : invitation déclinée"
                  + (" — qui t'invitait a ton mot" if i.get("signal") else " — ⚠️ signal : non remis, le prévenir"))
        elif a.revoquer_invitation:
            if bool(a.claim) == (a.invitation is not None):
                p.error("--revoquer-invitation demande --claim <sess> OU --invitation <n>")
            i = appeler("POST", f"/file/{a.revoquer_invitation}/invitations/revoquer",
                        {**({"claim": a.claim} if a.claim else {"invitation": a.invitation}), **_session()})
            print(f"  ✅ #{i['entree_id']} : invitation n° {i.get('id')} retirée"
                  + (f" ({i['claim']})" if i.get("claim") else "")
                  + ("" if i.get("signal") else " — ⚠️ signal : non remis, la prévenir"))
        elif a.proposer_a:
            if not a.entree:
                p.error("--proposer-a demande --entree <id>")
            retrait = a.proposer_a == "-"
            e = appeler("POST", f"/file/{a.entree}/proposer",
                        {"session": None if retrait else a.proposer_a, **_session()})
            print(f"  ✅ #{e['id']} : proposition retirée" if retrait else
                  f"  ✅ #{e['id']} proposée à {e['proposee_a']}"
                  + ("" if e.get("signal") else " — ⚠️ le signal n'a pas pu partir : la prévenir"))
        elif a.proposer:
            corps = {"genre": a.proposer, **_session()}
            if a.proposer == "ordre":
                if not a.ordre:
                    p.error("--proposer ordre demande --ordre 3,1,2")
                try:
                    ids = [int(x) for x in a.ordre.split(",") if x.strip()]
                except ValueError:
                    p.error(f"--ordre : des identifiants séparés par des virgules, pas {a.ordre!r}")
                corps.update(machine=a.machine, ids=ids)
            elif pour_un_chantier:
                if not a.chantier:
                    p.error(f"--proposer {a.proposer} demande --chantier C")
                if a.entree or a.machine:
                    p.error(f"--proposer {a.proposer} vise un chantier entier : ni --entree ni --machine")
                corps["chantier"] = a.chantier
            else:
                if not a.entree:
                    p.error(f"--proposer {a.proposer} demande --entree <id>")
                corps["entree_id"] = a.entree
                if a.proposer == "bascule":
                    if not a.machine and not a.sans_machine:
                        p.error("--proposer bascule demande --machine M ou --sans-machine")
                    corps["machine"] = None if a.sans_machine else a.machine
            r = appeler("POST", "/file/propositions", corps)
            print(f"  ✅ proposition ?{r['id']} ({r['genre']}) — l'owner décide")
        else:
            chemin = "/file" + (f"?machine={urllib.parse.quote(a.machine)}" if a.machine else "")
            montrer(appeler("GET", chemin))
    except Refus as exc:
        print(f"  ❌ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
