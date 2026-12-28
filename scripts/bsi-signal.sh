#!/usr/bin/env bash
# brain-distribuable: oui
# (Etait `brain-rattachement: ponctuel` jusqu'au 27/09 : « le jour ou le boot
#  appellera `inbox`, cette ligne pourra sauter ». helloWorld 9.6 l'appelle
#  desormais — l'etiquette l'excluait du lock pour rien. Retiree.)
# bsi-signal.sh — emettre, relever et accuser les signaux entre sessions.
#
# La table `signals` existe depuis mars 2026, avec ses types, ses etats et son
# accuse de livraison. Deux sessions d'un même projet s'en sont servies, puis
# plus personne : `brain-status.sh` sait les LIRE, `brain-conciergerie.sh` sait
# les ARCHIVER, et **rien ne savait en EMETTRE**. Aucun ne traversait les
# machines non plus. C'est la famille a — une capacite
# declaree qu'aucun mecanisme n'alimente.
#
#   bsi-signal.sh send <destinataire> --type TYPE [--projet X] --payload "..." [--cle CLE]
#   bsi-signal.sh inbox [<destinataire>]     → ce qui m'attend, ici ET chez les peers
#   bsi-signal.sh inbox --ici [<destinataire>] → ici seulement : aucun peer n'est joint
#   bsi-signal.sh outbox                     → les 20 derniers signaux emis d'ici, et leur etat
#   bsi-signal.sh ack <sig_id>               → marquer delivered, meme chez un peer
#
# Le verbe : `brain signaux` — ce script fait le travail et garde son nom.
#
# TYPE : READY_FOR_REVIEW · REVIEWED · BLOCKED_ON · HANDOFF · CHECKPOINT · INFO
#
# ── Ou vit un signal, et pourquoi ────────────────────────────────────────────
#
# Un signal est ecrit dans la base de CELUI QUI L'EMET, jamais poussee chez le
# destinataire. Le destinataire vient le relever, chez lui et chez ses peers.
#
# C'est le modele deja en place pour les claims (`bsi-query.sh peers`), et il a
# une propriete que l'inverse n'aurait pas : **on peut ecrire a une machine
# eteinte**. Deposer chez le destinataire demanderait qu'il soit joignable au
# moment de l'envoi — c'est-a-dire precisement quand on a le moins de raisons de
# le supposer.
#
# Le prix : relever sa boite interroge les peers par SSH, donc un peer muet doit
# se distinguer d'un peer sans message. Il se distingue — voir `inbox`.
#
# ── Adressage ────────────────────────────────────────────────────────────────
#
# `to_sess` accepte deux formes, toutes deux presentes dans les donnees :
#
#     prod@desktop                       une INSTANCE — stable, survit aux sessions
#     sess-20260101-1000-pilote          une SESSION precise — ephemere
#
# Ecrire a une instance est presque toujours ce qu'on veut : la session qui
# lira n'existe pas encore au moment ou on ecrit.
#
# Il n'ecrit rien hors de la base, et ne joint personne sauf pour `inbox`/`ack`
# sur un peer.

source "$(dirname "${BASH_SOURCE[0]}")/lib/python.sh"  # python3 = celui du venv brain-engine

set -euo pipefail

# La data, quand le programme est ailleurs ; un banc qui copie ce script seul
# n'a pas `lib/donnees.sh` : la position, comme avant.
source "$(dirname "${BASH_SOURCE[0]}")/lib/donnees.sh" 2>/dev/null || brain_donnees() { printf '%s\n' "$1"; }
BRAIN_ROOT="$(brain_donnees "$(cd "$(dirname "$0")/.." && pwd)")" || exit 1
COMPOSE_LOCAL="$BRAIN_ROOT/brain-compose.local.yml"
CMD="${1:-help}"
shift || true

TYPES="READY_FOR_REVIEW REVIEWED BLOCKED_ON HANDOFF CHECKPOINT INFO"

# ── Identite de cette instance ───────────────────────────────────────────────
mon_instance() {
  # Une seule regle, dans scripts/lib/instance.py — puis :
  # elle se plaint au lieu de rendre `inconnue@inconnue`.
  python3 "$BRAIN_ROOT/scripts/lib/instance.py" "$COMPOSE_LOCAL"
}

# ── Les peers declares, actifs seulement ─────────────────────────────────────
peers() {
  python3 - "$COMPOSE_LOCAL" "$BRAIN_ROOT" <<'PYEOF'
import os, sys, yaml
sys.path.insert(0, os.path.join(sys.argv[2], "scripts", "lib"))
from pair import racine_distante
try:
    c = yaml.safe_load(open(sys.argv[1])) or {}
except Exception:
    raise SystemExit
for nom, info in (c.get("peers") or {}).items():
    info = info or {}
    if not info.get("active"):
        continue
    hote = info.get("ssh_host") or (info.get("url", "").split("//")[-1].split(":")[0])
    # Le compte se lit dans la déclaration du peer, sinon le sien — il était
    # écrit en dur au nom de l'owner (la règle de bsi-peer-poll.sh).
    user = info.get("ssh_user") or os.environ.get("USER") or "root"
    try:
        racine = racine_distante(info, sys.argv[2])
    except ValueError as e:
        print(f"  ⚠️  {nom} sauté : {e}", file=sys.stderr)
        continue
    if hote:
        print(f"{nom}\t{user}\t{hote}\t{racine}")
PYEOF
}

# ── 🔴 Tout ce qui part vers un peer est encode, jamais interpole ────────────
#
# Trouve le 24/09 en essayant de casser mon propre script, quelques heures apres
# l'avoir ecrit :
#
#     bsi-signal.sh inbox "prod@desktop'; touch /tmp/PREUVE-INJECTION; echo '"
#     -> le fichier a ete cree SUR LE LAPTOP
#
# Le parametre etait interpole dans la commande SSH entre guillemets simples :
# une quote suffisait a en sortir et a executer n'importe quoi chez le peer.
# Et ca contredisait ce que venait d'affirmer — « si personne n'execute
# ce que l'autre envoie, le canal n'est pas une surface d'execution ». Il
# l'etait, par le parametre et non par le payload.
#
# Deux protections, et les deux servent :
#   valide()  refuse tot et en clair ce qui n'a pas la forme attendue ;
#   b64()     rend l'injection impossible meme si `valide()` evolue mal, car
#             base64 ne produit que [A-Za-z0-9+/=].
valide() {
  local quoi="$1" val="$2" motif="$3"
  [[ "$val" =~ $motif ]] || {
    echo "  ❌ $quoi invalide : « $val »" >&2
    echo "     attendu : $motif" >&2
    exit 1
  }
}

b64() { printf '%s' "$1" | base64 -w0; }

usage() {
  # 🔴 Extraction par MOTIF, pas par numero de ligne. La premiere version
  # faisait `sed -n '4,30p'` : ajouter six lignes d'en-tete a decale la fenetre,
  # et l'aide s'est mise a afficher la declaration de rattachement au lieu de
  # l'usage. Une fenetre figee casse a la premiere insertion — c'est la famille
  # de, une liste en dur qui ne suit pas ce qu'elle decrit.
  # 🔴 L'arret est teste AVANT le `sub`, et l'ordre n'est pas cosmetique :
  # `sub()` modifie `$0`. En retirant le `#`, il rendait la ligne suivante
  # « non commentaire » aux yeux de la regle d'apres, qui sortait des la
  # deuxieme ligne. L'aide n'affichait que son titre. Trouve en jouant l'awk
  # a la main, pas en le relisant.
  awk '/^# bsi-signal\.sh —/{p=1} p&&!/^#/{exit} p{sub(/^# ?/,""); print}' "$0"
  exit 1
}

case "$CMD" in

  # ── send ───────────────────────────────────────────────────────────────────
  send)
    DEST="${1:-}"; shift || true
    TYPE=""; PROJET=""; PAYLOAD=""; CORRIGE=""; CLE=""; CLE_DONNEE=0
    while [[ $# -gt 0 ]]; do
      case "$1" in
        --cle)     CLE="${2:-}"; CLE_DONNEE=1; shift 2 ;;
        --type)    TYPE="${2:-}"; shift 2 ;;
        --projet)  PROJET="${2:-}"; shift 2 ;;
        --payload) PAYLOAD="${2:-}"; shift 2 ;;
        --corrige) CORRIGE="${2:-}"; shift 2 ;;
        *) echo "argument inconnu : $1" >&2; exit 1 ;;
      esac
    done
    [[ -n "$DEST" ]]    || { echo "destinataire manquant" >&2; usage; }
    [[ -n "$TYPE" ]]    || { echo "--type manquant (${TYPES// /, })" >&2; exit 1; }
    [[ -n "$PAYLOAD" ]] || { echo "--payload manquant" >&2; exit 1; }
    # Le destinataire est une instance (`prod@desktop`) ou une session
    # (`sess-...`). Le payload, lui, n'est PAS contraint : il ne part jamais
    # dans une commande, il transite par les parametres SQL de db.execute().
    valide "destinataire" "$DEST" '^[A-Za-z0-9._@-]+$'
    # 🔴 Le type est verifie ICI et pas seulement par l'enum de la base : un
    # type hors enum ferait rendre « 500 sans motif » au moteur, exactement le
    # defaut de. Mieux vaut refuser en clair avant d'ecrire.
    grep -qw -- "$TYPE" <<<"$TYPES" || { echo "type inconnu : $TYPE" >&2
      echo "  attendus : ${TYPES// /, }" >&2; exit 1; }
    # Un signal qui en corrige un autre porte son identifiant, en tête du message : le
    # moteur le rend (`corrige`), et ce qui le lit relie les deux.
    if [[ -n "$CORRIGE" ]]; then
      valide "le signal corrigé" "$CORRIGE" '^sig-[A-Za-z0-9._-]+$'
      PAYLOAD="↺ corrige $CORRIGE : $PAYLOAD"
    fi

    # ── La clé de publication —, 24/12 ──
    # UNE clé par intention d'envoi, tirée ici (ou donnée par `--cle`, pour reprendre un envoi
    # dont la réponse s'est perdue). Le moteur ET le repli publient sous ELLE : si le moteur a
    # écrit sans que sa réponse arrive, le repli ne publie pas une seconde fois — il se relit
    # « déjà publié ». Avant, le repli écrivait un second signal sous un autre identifiant.
    # Une clé donnée n'est pas jugée ici : c'est le CORE qui la refuse (vide, blanche, trop
    # longue), par la route comme par le repli — une seule règle, au même endroit.
    [[ $CLE_DONNEE -eq 1 ]] || CLE="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"

    # ── Par le moteur d'abord —, 29/10 ──
    # Mesuré : 644 signaux sur 644 signés de l'instance — la session émettrice inconnue ;
    # trois comptes rendus à « pilote » acceptés sans un mot. Le moteur signe au nom de
    # la session (son claim, par CLAUDE_CODE_SESSION_ID), refuse un destinataire inconnu,
    # et annonce le signal sur /ws. Il ne répond pas : l'écriture locale d'avant, dite.
    code=0
    BRAIN_SCRIPTS="$(cd "$(dirname "$0")" && pwd)" python3 - "$DEST" "$TYPE" "$PROJET" "$PAYLOAD" "$CLE" "$CLE_DONNEE" <<'PYEOF' || code=$?
import json, os, sys, urllib.request, urllib.error
sys.path.insert(0, os.path.join(os.environ.get("BRAIN_SCRIPTS", ""), "lib"))
try:
    from session_agent import agent_session
except ImportError:                 # repli-sans-lib : un banc copie ce script seul — identité lue ici, trois outils
    def agent_session():
        return next((v for v in (os.environ.get(n, "").strip() for n in
                                 ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID")) if v), None)
to, typ, projet, payload, cle, cle_donnee = sys.argv[1:7]
port = os.environ.get("BRAIN_PORT", "7700")
corps = {"to": to, "type": typ, "payload": payload, "projet": projet or None,
         "agent_session": agent_session(), "cle": cle}
def envoyer(corps):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/bsi/signals", data=json.dumps(corps).encode(),
                                 method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())
# Les codes de sortie de ce bloc. 1 : un refus PROUVÉ, rien n'est écrit. 3 : connexion refusée, rien
# n'est parti — le repli peut publier. 4 : issue inconnue, et la clé A ÉTÉ ENVOYÉE : la reprendre
# ne fera pas de doublon. 5 : issue inconnue SANS garantie — la clé avait été retirée (moteur qui
# ne les garde pas) : elle n'a protégé aucune écriture, et ne doit pas être proposée.
REFUS_PROUVES = (400, 401, 403, 404, 409, 422)
cle_envoyee = True
try:
    try:
        g = envoyer(corps)
    except urllib.error.HTTPError as e:
        # 501 : ce moteur ne garde pas les clés (une base sans la table) — il a refusé AVANT d'écrire,
        # c'est prouvé. Une clé DEMANDÉE reste refusée ; une clé que la commande avait tirée par
        # précaution se retire, et l'envoi part comme avant, sans garantie (relevé par Antigravity :
        # sans cela, tout envoi ordinaire échouait sur un brain neuf).
        if e.code != 501 or cle_donnee == "1":
            raise
        cle_envoyee = False
        g = envoyer({k: v for k, v in corps.items() if k != "cle"})
    # Le reçu se valide EN ENTIER avant le premier affichage — tout ce qui sera lu plus bas : un
    # reçu tronqué après une vraie écriture affichait « signal emis » puis finissait en trace
    # Python, code 1, la clé perdue (reproduit en relecture). `issue` et `garantie` restent
    # facultatifs : un moteur d'avant ne les rend pas.
    if not (isinstance(g, dict) and all(isinstance(g.get(k), str) and g[k] for k in ("sig_id", "from_sess", "to_sess"))
            and isinstance(g.get("reveil") or {}, dict)
            and all(isinstance(g.get(k), str) for k in ("issue", "garantie") if g.get(k) is not None)):
        raise ValueError("réponse de succès illisible")          # écrit ou non : on ne sait pas
    if not cle_envoyee:
        print("     ⓘ ce moteur ne garde pas les clés de publication : publié sans garantie de rejeu.", file=sys.stderr)
except urllib.error.HTTPError as e:
    try:
        detail = json.loads(e.read()).get("detail")
    except Exception:                                            # noqa: BLE001
        detail = None
    if e.code in REFUS_PROUVES or (e.code == 501 and cle_envoyee):
        print(f"  ❌ refusé par le moteur ({e.code}) : {detail or 'sans motif'}", file=sys.stderr)
        sys.exit(1)
    # Tout autre code — 503 (pas d'issue prouvée), 500 (une panne, peut-être APRÈS l'écriture) :
    # un refus ne se déduit pas d'une erreur. Rien n'est rejoué d'ici.
    print(f"  ❌ le moteur n'a pas pu conclure ({e.code}) : {detail or 'sans motif'}", file=sys.stderr)
    sys.exit(4 if cle_envoyee else 5)
except urllib.error.URLError as e:
    # Connexion REFUSÉE : rien n'est parti, le repli peut publier sous la même clé. Tout autre
    # échec (délai dépassé, connexion coupée) : le moteur a PEUT-ÊTRE écrit — issue inconnue.
    if isinstance(e.reason, ConnectionRefusedError):
        sys.exit(3)
    sys.exit(4 if cle_envoyee else 5)
except ConnectionRefusedError:
    sys.exit(3)
except Exception:                                                # noqa: BLE001
    sys.exit(4 if cle_envoyee else 5)
if g.get("issue") == "deja_publie":
    print(f"  ✅ déjà publié : {g['sig_id']} — cet envoi avait abouti, rien n'est refait")
    sys.exit(0)
print(f"  ✅ signal emis : {g['sig_id']}")
if g.get("garantie") != "cle":
    print("     ⓘ ce moteur ne garde pas les clés de publication : rejouer cet envoi le publierait deux fois.")
print(f"     {g['from_sess']}  →  {g['to_sess']}   [{typ}]" + (f"   projet: {projet}" if projet else ""))
if "@" in g["from_sess"]:
    print("     ⓘ signé au nom de l'instance : cette session n'a pas de claim ouvert ici.")
print("     Par le moteur : annoncé sur /ws.")
reveil = g.get("reveil") or {}                   # une session que rien ne réveille (Codex)
if reveil.get("etat") == "depose":
    print("     Réveil : un message déposé dans sa conversation.")
elif reveil.get("etat") == "echoue":
    print(f"     ⓘ pas de réveil ({reveil.get('raison') or 'échec'}) — elle le relèvera au prochain message de l'owner.")
PYEOF
    [[ $code -eq 0 ]] && exit 0
    [[ $code -eq 1 ]] && exit 1
    if [[ $code -eq 5 ]]; then
      # La clé avait été retirée avant l'envoi (ce moteur ne les garde pas) : elle n'a protégé
      # aucune écriture. La proposer ferait un second signal le jour où la table existe.
      echo "  ❌ issue INCONNUE, SANS garantie : le moteur n'a pas conclu, et il ne garde pas les clés de publication." >&2
      echo "     Le signal est peut-être publié. Relève la boîte du destinataire AVANT de renvoyer : rien ici ne peut éviter un doublon." >&2
      exit 2
    fi
    if [[ $code -ne 3 ]]; then
      # Le moteur a PEUT-ÊTRE publié (délai dépassé, réponse perdue, pas d'issue) : on ne rejoue
      # rien tout seul. La même clé permet de reprendre sans doublon — si le moteur la tient.
      echo "  ❌ issue INCONNUE : le moteur n'a pas conclu (pas de réponse à temps, ou pas d'issue prouvée) — le signal est peut-être publié." >&2
      echo "     Vérifie D'ABORD la boîte du destinataire : le signal y est peut-être." >&2
      echo "     S'il n'y est pas, reprends avec : --cle $CLE" >&2
      echo "     (par \`brain signaux --envoyer …\` comme par ce script). Sans doublon UNIQUEMENT si le moteur qui a reçu" >&2
      echo "     l'envoi garde les clés de publication ; un moteur qui les ignore publierait une seconde fois." >&2
      exit 2
    fi
    echo "  ⓘ moteur injoignable (port ${BRAIN_PORT:-7700}) — repli local, sous la même clé, sans annonce" >&2

    FROM="$(mon_instance)"
    BRAIN_SCRIPTS="$(cd "$(dirname "$0")" && pwd)" python3 - "$BRAIN_ROOT" "$CLE" "$FROM" "$DEST" "$TYPE" "$PROJET" "$PAYLOAD" "$CLE_DONNEE" <<'PYEOF'
import sys, os
brain_root, cle, instance, to, typ, projet, payload, cle_donnee = sys.argv[1:9]
sys.path.insert(0, os.path.join(brain_root, "brain-engine"))
sys.path.insert(0, os.path.join(os.environ.get("BRAIN_SCRIPTS", ""), "lib"))
import db
from core.bsi import (BSI, CONFLIT, DEJA_PUBLIE, CapaciteAbsente, EntreeRefusee, IncidentDePublication)
try:
    from session_agent import agent_session
except ImportError:                 # repli-sans-lib : un banc copie ce script seul
    def agent_session():
        return next((v for v in (os.environ.get(n, "").strip() for n in
                                 ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID")) if v), None)
bsi = BSI(db.depot())
# Le MÊME émetteur que la route l'aurait établi : le claim ouvert de la session qui écrit, sinon
# l'instance. Il fait partie du contenu comparé sous la clé — un autre émetteur serait un conflit.
de = bsi.claim_de_la_session(agent_session())
frm = de if de and de in {c.sess_id for c in bsi.ouverts()} else instance
envoi = dict(de=frm, pour=to, type_=typ, payload=payload, projet=projet or None)
try:
    try:
        p = bsi.publier(**envoi, cle=cle)
    except CapaciteAbsente as exc:
        if cle_donnee == "1":           # une clé DEMANDÉE ne se remplace pas par « sans garantie »
            print(f"  ❌ {exc}", file=sys.stderr)
            raise SystemExit(1)
        p = bsi.publier(**envoi)        # la clé n'était qu'une précaution de la commande
        print("     ⓘ cette base ne garde pas les clés : publié sans garantie de rejeu.", file=sys.stderr)
except (ValueError, EntreeRefusee) as exc:
    print(f"  ❌ {exc}", file=sys.stderr)
    raise SystemExit(1)
except IncidentDePublication as exc:
    print(f"  ❌ {exc}", file=sys.stderr)
    print(f"     Pour reprendre sans doublon : --cle {cle}", file=sys.stderr)
    raise SystemExit(2)
if p.issue == CONFLIT:
    print("  ❌ cette clé de publication tient déjà un autre envoi : rien n'est publié", file=sys.stderr)
    raise SystemExit(1)
sig = p.sig_id
if p.issue == DEJA_PUBLIE:
    print(f"  ✅ déjà publié : {sig} — cet envoi avait abouti, rien n'est refait")
    raise SystemExit(0)
print(f"  ✅ signal emis : {sig}")
print(f"     {frm}  →  {to}   [{typ}]" + (f"   projet: {projet}" if projet else ""))
print("     Il reste chez l'emetteur : le destinataire le relevera par `inbox`.")
# L'annonce sur /ws (28/10) : le moteur relit le signal et le diffuse (`bsi:signal:new`),
# pour que l'interface et le compagnon le voient sans relire. Au mieux : le signal est déjà
# écrit, un moteur arrêté ne fait pas échouer l'envoi — il le dit, c'est tout.
import json, urllib.request
port = os.environ.get("BRAIN_PORT", "7700")
try:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/bsi/signals/annonce",
                                 data=json.dumps({"sig_id": sig}).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=1).read()
    print("     Annoncé sur /ws.")
except Exception as exc:                                     # noqa: BLE001
    print(f"     ⓘ non annoncé sur /ws ({type(exc).__name__}) — le signal est écrit quand même.")
PYEOF
    ;;

  # ── inbox ──────────────────────────────────────────────────────────────────
  #
  # 🔴, 27/09. `inbox` ne relevait QUE l'instance. Deux signaux
  # adresses a une session par son identifiant — un HANDOFF et un INFO de la
  # session `learning/<piste>` — n'ont jamais ete montres : trouves par hasard,
  # a la main.
  #
  # On releve desormais l'instance ET des sessions :
  #   dans une session d'agent  → les claims ouverts de CETTE session, retrouves
  #                               par CLAUDE_CODE_SESSION_ID (BRAIN-077) ;
  #   dans un shell humain      → tous les claims ouverts de l'instance : c'est
  #                               l'humain qui regarde, il doit tout voir.
  # Un destinataire passe en argument garde l'ancien sens : lui, et lui seul.
  inbox)
    # `--ici` : la releve reste sur cette machine. Sans lui, chaque peer ACTIF est joint par
    # SSH — un geste ordinaire qui sortait de la machine sans le dire a qui le lancait
    # (deux releves ont joint le laptop le 25/12 a l'insu de la session).
    ICI_SEUL=0
    if [[ "${1:-}" == "--ici" ]]; then ICI_SEUL=1; shift; fi
    INSTANCE="$(mon_instance)"        # une affectation : `set -e` arrete ici si elle echoue
    if [[ -n "${1:-}" ]]; then
      DESTS="$1"
    else
      # L identite se lit DANS ce bloc : lue par une commande imbriquee, une lib absente rendait
      # un argument vide sans faire echouer la releve — et une session d agent passait pour l
      # humain, qui releve les boites de toutes les sessions.
      DESTS="$(BRAIN_SCRIPTS="$(cd "$(dirname "$0")" && pwd)" python3 - "$BRAIN_ROOT" "$INSTANCE" <<'PYEOF'
import sys, os
brain_root, instance = sys.argv[1:3]
sys.path.insert(0, os.path.join(os.environ.get("BRAIN_SCRIPTS", ""), "lib"))
try:
    from session_agent import agent_session
except ImportError:                 # repli-sans-lib : un banc copie ce script seul — identité lue ici, trois outils
    def agent_session():
        return next((v for v in (os.environ.get(n, "").strip() for n in
                                 ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID")) if v), None)
agent = agent_session()
sys.path.insert(0, os.path.join(brain_root, "brain-engine"))
import db
from core.bsi import BSI
bsi = BSI(db.depot())
if agent and bsi.porte_identite:
    sessions = [c.sess_id for c in bsi.de_la_session(agent)]
    if not sessions:
        # Le dire : sans claim identifie, seule l'instance est relevee.
        print("ⓘ aucun claim ouvert ne porte cette session (ouvert avant BRAIN-077, "
              "ou sans identite) — seuls les signaux de l'instance sont releves.",
              file=sys.stderr)
elif agent:
    # Une session, sur une base qui ne sait pas dire a qui est un claim : elle ne peut pas
    # prouver lesquels sont les siens. L instance seule — jamais les boites des autres.
    sessions = []
    print("ⓘ cette base ne dit pas quelle session porte un claim — seuls les signaux de "
          "l'instance sont releves.", file=sys.stderr)
else:
    sessions = [c.sess_id for c in bsi.ouverts()]
for d in [instance] + sessions:
    print(d)
PYEOF
)"
    fi
    echo "📬 signaux en attente pour : $(echo "$DESTS" | paste -sd' ' | sed 's/ / · /g')"
    echo
    echo "🖥  ici ($INSTANCE)"
    python3 - "$BRAIN_ROOT" "$DESTS" <<'PYEOF'
import sys, os
brain_root, dests = sys.argv[1], [d for d in sys.argv[2].splitlines() if d]
sys.path.insert(0, os.path.join(brain_root, "brain-engine"))
import db
place = ", ".join(["%s"] * len(dests))
rows = db.query(
    "SELECT sig_id, from_sess, to_sess, type, projet, payload, created_at FROM signals "
    f"WHERE state = 'pending' AND to_sess IN ({place}) ORDER BY created_at", tuple(dests))
if not rows:
    print("   (aucun)")
for r in rows:
    print(f"   {r['sig_id']}  [{r['type']}]  de {r['from_sess']}  → {r['to_sess']}"
          + (f"  projet {r['projet']}" if r.get('projet') else ""))
    for ligne in (r['payload'] or "").splitlines() or [""]:
        print(f"       {ligne}")
PYEOF
    # 🔴 Un peer muet n'est pas un peer sans message — la confusion que
    # nomme, et que `bsi-query.sh peers` a mis six jours a corriger.
    # Le `bash -lc` est obligatoire : `ssh hote "commande"` lance un shell non
    # interactif ET non-login, qui ne lit ni .bashrc ni .bash_profile — le peer
    # travaillerait sans son environnement.
    #
    # UN appel par destinataire, et la forme d'appel d'avant : un peer qui n'a
    # pas encore cette version repond toujours juste pour l'instance, au lieu de
    # ne plus rien reconnaitre.
    while IFS=$'\t' read -r nom user hote racine; do
      [[ -n "${nom:-}" ]] || continue
      echo
      echo "💻 $nom ($hote)"
      trouve=0; muet=0
      while IFS= read -r dest; do
        [[ -n "$dest" ]] || continue
        err=$(mktemp); code=0
        out=$(ssh -o BatchMode=yes -o ConnectTimeout=5 "$user@$hote" \
              "bash -lc \"cd $racine && bash scripts/bsi-signal.sh inbox-local-b64 '$(b64 "$dest")'\"" \
              2>"$err") || code=$?
        if [[ $code -ne 0 ]]; then
          echo "   ⚠️  injoignable ou en erreur (code $code) — ce n'est PAS « aucun signal »"
          sed 's/^/      /' "$err" | tail -2
          rm -f "$err"; muet=1; break
        fi
        rm -f "$err"
        if [[ -n "${out// }" ]]; then
          echo "   → $dest"
          echo "$out"
          trouve=1
        fi
      done <<< "$DESTS"
      if [[ $trouve -eq 0 && $muet -eq 0 ]]; then
        echo "   (aucun — le peer a repondu)"
      fi
    done < <([[ $ICI_SEUL -eq 1 ]] || peers)
    if [[ $ICI_SEUL -eq 1 ]]; then
      echo
      echo "💻 peers non consultes (--ici) — ce n'est PAS « aucun signal chez eux »"
    fi

    # ── Les orphelins — ─────────────────────────────────────────────
    # Un signal adresse a une session DEJA FERMEE reste `pending` pour toujours :
    # plus personne ne le relevera. On le montre, on ne l'acquitte pas —
    # l'accuse dit « j'en fais quelque chose », c'est a un humain de le dire.
    python3 - "$BRAIN_ROOT" <<'PYEOF'
import sys, os
sys.path.insert(0, os.path.join(sys.argv[1], "brain-engine"))
import db
rows = db.query(
    "SELECT s.sig_id, s.to_sess, s.type, s.created_at FROM signals s "
    "WHERE s.state = 'pending' AND s.to_sess LIKE %s "
    "AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.sess_id = s.to_sess "
    "                AND c.status = 'open') ORDER BY s.created_at", ("sess-%",))
if rows:
    print()
    print(f"🕳  {len(rows)} signal(aux) orphelin(s) ici — adresses a une session "
          "fermee, que plus personne ne relevera :")
    for r in rows:
        print(f"   {r['sig_id']}  [{r['type']}]  → {r['to_sess']}  ({r['created_at']})")
    print("   → montres, pas accuses : c'est a l'owner de dire ce qu'on en fait. Le lui signaler ;")
    print("     sur sa demande seulement : bsi-signal.sh ack <sig_id>")
PYEOF
    ;;

  # ── inbox-local-b64 : ce que le peer execute pour nous, sans recursion ─────
  # Le destinataire arrive en base64 : c'est ce qui rend l'injection impossible.
  # `inbox-local` reste accepte pour un appel a la main, mais rien ne l'emet.
  inbox-local-b64|inbox-local)
    MOI="${1:-}"
    [[ -n "$MOI" ]] || { echo "destinataire manquant" >&2; exit 1; }
    if [[ "$CMD" == "inbox-local-b64" ]]; then
      MOI="$(printf '%s' "$MOI" | base64 -d 2>/dev/null)" || {
        echo "destinataire illisible" >&2; exit 1; }
    fi
    python3 - "$BRAIN_ROOT" "$MOI" <<'PYEOF'
import sys, os
brain_root, moi = sys.argv[1:3]
sys.path.insert(0, os.path.join(brain_root, "brain-engine"))
import db
for r in db.query(
        "SELECT sig_id, from_sess, type, projet, payload FROM signals "
        "WHERE state = 'pending' AND to_sess = %s ORDER BY created_at", (moi,)):
    print(f"   {r['sig_id']}  [{r['type']}]  de {r['from_sess']}"
          + (f"  projet {r['projet']}" if r.get('projet') else ""))
    for ligne in (r['payload'] or "").splitlines() or [""]:
        print(f"       {ligne}")
PYEOF
    ;;

  # ── outbox ─────────────────────────────────────────────────────────────────
  outbox)
    INSTANCE="$(mon_instance)"        # affectation : `set -e` arrete si elle echoue
    python3 - "$BRAIN_ROOT" "$INSTANCE" <<'PYEOF'
import sys, os
brain_root, moi = sys.argv[1:3]
sys.path.insert(0, os.path.join(brain_root, "brain-engine"))
import db
rows = db.query(
    "SELECT sig_id, to_sess, type, state, created_at, delivered_at FROM signals "
    "WHERE from_sess = %s ORDER BY created_at DESC LIMIT 20", (moi,))
if not rows:
    print("  (rien emis depuis cette instance)")
for r in rows:
    etat = "relu" if r['state'] == 'delivered' else "EN ATTENTE"
    print(f"  {r['sig_id']}  →  {r['to_sess']}  [{r['type']}]  {etat}")
PYEOF
    ;;

  # ── ack ────────────────────────────────────────────────────────────────────
  ack)
    SIG="${1:-}"
    [[ -n "$SIG" ]] || { echo "sig_id manquant" >&2; exit 1; }
    # Un sig_id part vers le peer dans une commande SSH. Il n'a aucune raison de
    # contenir une quote, un espace ou un point-virgule : on refuse tout le
    # reste plutot que d'esperer l'echapper correctement sur deux niveaux de
    # shell. L'encodage protege `inbox` ; ici la forme est assez stricte pour
    # que la validation suffise, et elle dit clairement ce qu'elle refuse.
    valide "sig_id" "$SIG" '^[A-Za-z0-9._-]+$'
    # ── Par le moteur d'abord —, 29/10 ──
    # L'accusé écrivait en base sans prévenir le moteur : pas de `bsi:signal:accuse` sur
    # /ws, et l'interface gardait « en attente » des signaux accusés. Le moteur accuse ici ou
    # chez le pair qui tient le signal, et l'annonce. Il ne répond pas : le chemin d'avant.
    code=0
    BRAIN_SCRIPTS="$(cd "$(dirname "$0")" && pwd)" python3 - "$SIG" <<'PYEOF' || code=$?
import json, os, sys, urllib.request, urllib.error, urllib.parse
sys.path.insert(0, os.path.join(os.environ.get("BRAIN_SCRIPTS", ""), "lib"))
try:
    from session_agent import agent_session
except ImportError:                 # repli-sans-lib : un banc copie ce script seul — identité lue ici, trois outils
    def agent_session():
        return next((v for v in (os.environ.get(n, "").strip() for n in
                                 ("CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID")) if v), None)
sig = sys.argv[1]
port = os.environ.get("BRAIN_PORT", "7700")
# Qui accuse : la session Claude Code, par son claim — noté « traité » au suivi.
corps = json.dumps({"agent_session": agent_session()}).encode()
req = urllib.request.Request(f"http://127.0.0.1:{port}/bsi/signals/{urllib.parse.quote(sig)}/accuser",
                             data=corps, method="POST", headers={"Content-Type": "application/json"})
try:
    brut = urllib.request.urlopen(req, timeout=10).read()
except urllib.error.HTTPError as e:
    if e.code == 503:
        # Ce que le moteur DIT dans son corps, jamais ce qu'on déduirait du code : « occupé »
        # (un autre appel tient le signal, rien n'est écrit par celui-ci), « rien écrit » sans
        # dire pourquoi, ou rien — et alors le pair a pu écrire avant la perte de sa réponse.
        # Une clé répétée (`json` garderait la dernière) ou un champ du signal, même nul : la
        # réponse n'est pas un refus net — « non confirmé ». La liste est celle du moteur
        # (`CHAMPS_QU_UN_OCCUPE_NE_PORTE_PAS`) et du banc du moteur Rust.
        du_signal = {"sig_id", "state", "auteur_d_origine", "auteur", "suivis", "payload", "from_sess",
                     "to_sess", "type", "created_at", "delivered_at", "corrige", "projet", "orphelin",
                     "repris_par", "agent_session", "claim", "par", "etat"}

        def sans_doublon(paires):
            cles = [c for c, _ in paires]
            if len(cles) != len(set(cles)):
                raise ValueError("clé répétée")
            return dict(paires)
        try:
            dit = json.loads(e.read(), object_pairs_hook=sans_doublon)
            dit = dit if isinstance(dit, dict) else {}
        except Exception:                                        # noqa: BLE001
            dit = {}
        # Un refus net porte `issue: occupe`, ou PAS d'issue du tout. `rien_ecrit` à côté d'une
        # autre issue (« traite », « deja_traite », n'importe quoi) se contredit : ce n'est plus
        # un refus qu'on sait lire — « non confirmé » (relevé par le juge Antigravity, 25/12).
        if dit.get("rien_ecrit") is True and not (set(dit) & du_signal):
            if "issue" not in dit:
                sys.exit(6)
            if dit["issue"] == "occupe":
                sys.exit(5)
        sys.exit(4)
    sys.exit(1 if e.code == 404 else 2)
except Exception:                                                # noqa: BLE001
    sys.exit(3)
# L'accusé est passé. Ce que le moteur dit du GESTE : traité par cet appel, ou déjà traité —
# et par qui. Une réponse qui ne le dit pas (un moteur d'avant) : on n'en invente rien.
try:
    recu = json.loads(brut)
    recu = recu if isinstance(recu, dict) else {}
except ValueError:
    recu = {}
origine = recu.get("auteur_d_origine") if isinstance(recu.get("auteur_d_origine"), dict) else {}
if recu.get("issue") == "traite":
    print(f"  ✅ {sig} accuse (par le moteur, annoncé sur /ws)")
elif recu.get("issue") == "deja_traite" and origine.get("genre") == "connu" and origine.get("claim"):
    print(f"  ✅ {sig} était déjà traité, par {origine['claim']} — rien n'est refait ni annoncé")
elif recu.get("issue") == "deja_traite" and origine.get("genre") == "inconnu":
    print(f"  ✅ {sig} était déjà traité, auteur d'origine inconnu — rien n'est refait ni annoncé")
elif recu.get("issue") == "deja_traite":
    print(f"  ✅ {sig} était déjà traité — rien n'est refait ni annoncé")
else:
    print(f"  ✅ {sig} accuse (par le moteur)")
PYEOF
    case $code in
      4) echo "  ❌ accusé non confirmé pour $SIG — relève les signaux avant de réessayer" >&2; exit 1 ;;
      5) echo "  ⏳ $SIG occupé : un autre appel l'accuse en ce moment — cet appel n'a rien écrit ; relève les signaux, puis réessaie s'il est encore en attente" >&2; exit 1 ;;
      6) echo "  ❌ accusé de $SIG non fait : le verrou n'a pas été obtenu, cet appel n'a rien écrit — relève les signaux avant de réessayer" >&2; exit 1 ;;
      0) exit 0 ;;
      1) if [[ "$SIG" == sig-brouillon-* ]]; then
           echo "  ❌ $SIG indisponible pour cette session — vérifie ton claim (seul le claim destinataire l'accuse)" >&2
         else
           echo "  ❌ $SIG introuvable en attente, ici ni chez les peers" >&2
         fi
         exit 1 ;;
      2) echo "  ❌ le moteur a refusé l'accusé de $SIG" >&2; exit 1 ;;
    esac
    # Un signal de brouillon ne s'accuse que par le moteur, qui vérifie que le claim de cette
    # session en est le destinataire : ni écriture directe en base, ni relais vers un pair.
    if [[ "$SIG" == sig-brouillon-* ]]; then
      echo "  ❌ moteur injoignable — $SIG est un signal de brouillon : il ne s'accuse que par le moteur, rien n'est écrit" >&2
      exit 1
    fi
    echo "  ⓘ moteur injoignable — accusé en local, sans annonce" >&2
    fait=0
    # D'abord ici. Le signal vit chez SON EMETTEUR, donc l'accuse doit souvent
    # voyager — c'est le prix du choix « on ecrit chez soi », assume plus haut.
    if python3 - "$BRAIN_ROOT" "$SIG" <<'PYEOF'
import sys, os
brain_root, sig = sys.argv[1:3]
sys.path.insert(0, os.path.join(brain_root, "brain-engine"))
import db
r = db.query("SELECT sig_id FROM signals WHERE sig_id = %s AND state = 'pending'", (sig,))
if not r:
    raise SystemExit(1)
db.execute("UPDATE signals SET state = 'delivered', delivered_at = UTC_TIMESTAMP() "
           "WHERE sig_id = %s", (sig,))
raise SystemExit(0)
PYEOF
    then
      echo "  ✅ $SIG accuse ici"
      fait=1
    else
      while IFS=$'\t' read -r nom user hote racine; do
        [[ -n "${nom:-}" ]] || continue
        code=0
        ssh -o BatchMode=yes -o ConnectTimeout=5 "$user@$hote" \
          "bash -lc \"cd $racine && bash scripts/bsi-signal.sh ack '$SIG'\"" \
          >/dev/null 2>&1 || code=$?
        if [[ $code -eq 0 ]]; then
          echo "  ✅ $SIG accuse chez $nom"
          fait=1
          break
        fi
      done < <(peers)
    fi
    [[ $fait -eq 1 ]] || { echo "  ❌ $SIG introuvable en attente, ici ni chez les peers" >&2; exit 1; }
    ;;

  *) usage ;;
esac
