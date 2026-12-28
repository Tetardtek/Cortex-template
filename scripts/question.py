#!/usr/bin/env python3
# brain-distribuable: oui
"""brain question — poser à l'owner des questions à trancher, sans se bloquer.

    brain question --depuis <fichier.yml>   poser un formulaire : une LISTE de 1 à 6 questions
    brain question --depuis -               le formulaire lu sur l'entrée standard
    brain question --fiche JEU-51 --entete "…" --question "…" --option "libellé|description" …
                   --code "…" --donnees "…" --tranche "…" --premisse oui|non
                   [--point "JEU-9#12"] [--multiple] [--image capture.png]
                                            une seule question, en ligne de commande
    brain question                          les formulaires : ouverts, à reporter, derniers clos
    brain question --retirer <id> [--questions 3,4]   retirer ses questions encore ouvertes
    brain question --reportee <id> [--questions 3,4]  le tranché est écrit dans la fiche

Co-écrire un formulaire avant de le poser — le brouillon, relu par une session invitée :

    brain question --brouillon <fichier.yml|-> --pese droits,irreversible,auteur | --ordinaire
                                            déposer un brouillon ; ce qu'il pèse se DIT, jamais par défaut
    brain question --brouillons             mes brouillons : ceux que j'écris, ceux où je suis invitée
    brain question --lire <id> [--tout]     le brouillon (questions ou texte, invitations, notes) ; ce qui est
                                            affiché est inscrit « lu » pour cette session
    brain question --lire <id> --depuis-version <V>
                                            une pièce : ce qui a changé depuis la version V, lue en ENTIER avant
    brain question --lire <id> --section <K> [--tout]
                                            un morceau borné du rendu ; inscrit « lu » une fois tous affichés
    brain question --corriger <id> --depuis <fichier.yml|-> [--pese … | --ordinaire]
                                            une version ENTIÈRE à la place de la précédente
    brain question --inviter <id> --claim <sess>        une session de cette machine, sur ce brouillon
    brain question --retirer-invitation <id> --invitation <n>
    brain question --noter <id> --rien | --avis "…" [--remplacer <rang> --depuis <fichier.yml|->]
    brain question --prendre <id> --remplacement <n>
    brain question --refuser <id> --remplacement <n> --motif "…"
    brain question --poser <id>             le formulaire part chez l'owner

  Une PIÈCE — un texte libre à faire relire entre sessions, sans rien poser chez l'owner :
    brain question --piece <fichier|->      déposer la pièce (version 1)
    brain question --corriger <id> --texte <fichier|->      une version ENTIÈRE à la place de la précédente
    brain question --juger <id> --valide [--avis "…"] | --reserve "…" | --attente "…"
                                            le verdict d'une invitée, sur la version qu'elle a lue
    brain question --clore <id> [--actions "…"]             l'auteur clôt, et écrit ce qui est reporté

Le fichier d'un brouillon a la forme d'un formulaire : une LISTE de 1 à 6 questions, sans image. Celui de
`--remplacer` aussi : une liste d'UNE question, proposée à la place de la question <rang> (la première
est la 1). Le projet d'un brouillon est celui du claim de la session qui le dépose.
`--pese` : `droits` (il touche à qui peut faire quoi), `irreversible` (ce qu'il tranche ne se défait
pas), `auteur` (rien de cela, mais son auteur veut une relecture). Un brouillon qui pèse ne se pose
qu'après la note d'une AUTRE session sur sa version courante ; un brouillon ordinaire se pose sans.

On ne note, ne prend, ne refuse et ne pose que ce qu'on a LU : ces gestes exigent un `--lire` de la
version courante par CETTE session (déposer, corriger et prendre affichent le brouillon rendu par le
moteur, et valent lecture). L'auteur ne prend, ne refuse et ne pose qu'après avoir lu TOUTES les notes
en place : une note arrivée depuis, et il relit. Une proposition ne se prend ou ne se refuse que si elle
était affichée, ouverte, à la dernière lecture. La lecture tient à la session et à l'ensemble de ses
claims ouverts : un claim ouvert ou fermé depuis, et il faut relire.
Chaque geste dit au moteur ce que la session a LU : noter dit la version et le claim sous lequel elle a
lu (`lu_par`) ; prendre, refuser et poser disent en plus les numéros de toutes les notes. Le moteur le
compare et refuse si une correction, une note (pour ces trois gestes) ou le claim qui agit a changé
entre la relecture et le geste. Rien n'est alors écrit : relire. Une lecture inscrite avant que le
moteur dise `lu_par` ne porte pas ce claim : la commande fait relire avant d'agir.
Une pièce s'invite, se lit et se corrige comme un brouillon ; elle ne se note pas, elle se JUGE ; elle ne se
pose pas, elle se CLÔT. Un verdict est lié à la version lue : sur la version suivante il est dit « dépassé »,
pas effacé. Changer de verdict : relire d'abord — le nouveau dit lequel il remplace, et un verdict qui ne dit
pas remplacer le dernier est refusé (un vieux verdict relancé après une coupure n'en détrône pas un neuf).
Relancer la même commande après une coupure ne double rien : « ce verdict y était déjà ». Clore est un fait,
pas un accord : une réserve ouverte ou une invitée qui n'a rien dit n'empêchent pas de clore, et la lecture
les montre. Une action reportée qui demande une décision à l'owner passe par un formulaire, pas par ce texte.
`--brouillons` ne montre aucune note : pour lire un avis, `--lire`. La lecture d'une pièce commence par les
repères (ton invitation, ton verdict, l'état de chaque verdict), puis le texte entier, puis les notes. Pour une
invitée, les notes des versions passées sont repliées — une ligne chacune ; `--lire <id> --tout` en donne le
texte. L'auteur lit toujours tout : corriger une pièce et la clore demandent d'avoir lu la version en place et
toutes ses notes — pour corriger, c'est la commande qui le vérifie ; le moteur ne le compare pas encore.
Une pièce déjà lue : `--depuis-version V` ne montre que les lignes retirées et ajoutées depuis V. Elle ne part
que d'une version dont cette session a eu le texte ENTIER (affiché d'un bloc ou par sections) sous son invitation
actuelle — jamais d'une version lue elle-même par différence. Une sortie trop longue pour ton outil : `--section
K`, des morceaux de 4 000 octets au plus, bandeau compris ; rien n'est inscrit lu avant le dernier. Le témoin
atteste ce que la commande a RENDU : pas que ton outil l'ait transmis en entier, ni que ce soit encore dans ton
contexte après une compaction.
🔴 Limites. (1) Face à un moteur d'avant, qui ne dit pas `lu_par` et ignore ces champs, la commande
relit puis agit en deux appels, comme avant : une note passée entre les deux n'est pas vue. (2) La
lecture est inscrite pour l'identité de session : un sous-agent qui la partage en hérite sans avoir lu,
et agit sous le claim de sa session. (3) `lu_par` dit sous quel claim on a lu ; il ne donne aucun droit.

Une question du fichier :

    - fiche: JEU-51                 # obligatoire (PREFIXE-n)
      point: "JEU-9#12"           # facultatif
      entete: Élaboration           # 12 caractères au plus
      question: "…"
      multiple: false
      options:                      # 2 à 4 ; la recommandée en premier, « (recommandé) » dans son libellé
        - libelle: "… (recommandé)"
          description: "…"
      contexte: {code: "…", donnees: "…", tranche: "…"}   # les trois obligatoires
      premisse_verifiee: true
      image: chemin/vers/capture.png  # facultatif : png, jpg, webp, 5 Mo au plus

La réponse libre est toujours ouverte à l'owner : rien à déclarer. Un chemin d'image relatif se
lit depuis le dossier du fichier (depuis le dossier courant pour `-` et la forme courte) ; le
moteur COPIE l'image à la pose — l'original peut partir ensuite.

La réponse revient par un signal de l'owner (`owner@<machine>`), citée telle quelle ; le guetteur
des signaux le relève. Une façade : tout passe par le moteur (`/questions`), signé par la session
qui l'appelle (son identité de session, donnée par son outil → son claim).
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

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

PESE = ("droits", "irreversible", "auteur")       # les mêmes mots que le CORE ; il les juge, pas la commande
# Chaque geste de brouillon, et les SEULES options qui vont avec lui : une option de trop est refusée,
# jamais ignorée (`--corriger 1 --remplacer 2 --depuis q.yml` écrasait le brouillon par une question).
GESTES_DE_BROUILLON = {"brouillon": ("pese", "ordinaire"), "piece": (), "brouillons": (), "lire": ("tout", "depuis_version", "section"),
                       "corriger": ("depuis", "texte", "pese", "ordinaire"), "inviter": ("claim",),
                       "retirer_invitation": ("invitation",), "noter": ("rien", "avis", "remplacer", "depuis"),
                       "juger": ("valide", "reserve", "attente", "avis"), "clore": ("actions",),
                       "prendre": ("remplacement",), "refuser": ("remplacement", "motif"), "poser": ()}
ACCESSOIRES = ("pese", "ordinaire", "claim", "invitation", "rien", "avis", "remplacer", "remplacement", "motif",
               "texte", "valide", "reserve", "attente", "actions", "tout", "depuis_version", "section")
VERDICTS = {"valide": "VALIDÉ", "reserve": "RÉSERVE", "attente": "EN ATTENTE"}
ETATS = {"ouvert": "attend l'owner", "a_reporter": "répondu, à reporter dans la fiche", "clos": "clos"}
ETATS_Q = {"ouverte": "ouverte", "repondue": "répondue", "retiree": "retirée"}


def _positif(texte: str) -> int:
    """Un identifiant ou un rang : un entier à partir de 1."""
    try:
        n = int(texte)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError(f"un entier à partir de 1, pas {texte!r}")
    return n


def analyseur() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="brain question", formatter_class=argparse.RawDescriptionHelpFormatter,
                                description="Poser à l'owner des questions à trancher, sans se bloquer.",
                                epilog=__doc__.split("\n", 1)[1])
    p.add_argument("--depuis", metavar="FICHIER", help="le formulaire en YAML : une liste de 1 à 6 questions "
                                                       "(« - » : l'entrée standard)")
    court = p.add_argument_group("une seule question, en ligne de commande")
    court.add_argument("--fiche", help="la fiche (PREFIXE-n)")
    court.add_argument("--point", help="le point de la fiche, facultatif")
    court.add_argument("--entete", help="12 caractères au plus")
    court.add_argument("--question", help="la question")
    court.add_argument("--option", action="append", metavar="LIBELLÉ|DESCRIPTION",
                       help="2 à 4 fois ; la recommandée en premier, « (recommandé) » dans son libellé")
    court.add_argument("--multiple", action="store_true", help="plusieurs options peuvent se choisir")
    court.add_argument("--code", help="contexte : ce qui est codé aujourd'hui")
    court.add_argument("--donnees", help="contexte : ce que disent les données")
    court.add_argument("--tranche", help="contexte : ce qu'un tranché antérieur dit déjà")
    court.add_argument("--premisse", choices=("oui", "non"), help="la prémisse est-elle vérifiée ?")
    court.add_argument("--image", help="une capture (png, jpg, webp)")
    b = p.add_argument_group("co-écrire un brouillon avant de poser")
    b.add_argument("--brouillon", metavar="FICHIER", help="déposer un brouillon (avec --pese ou --ordinaire)")
    b.add_argument("--piece", metavar="FICHIER", help="déposer une pièce : un texte libre à faire relire")
    b.add_argument("--brouillons", action="store_true", help="mes brouillons : écrits, ou relus sur invitation")
    b.add_argument("--lire", type=_positif, metavar="ID", help="le brouillon entier ; inscrit la version lue")
    b.add_argument("--tout", action="store_true",
                   help="avec --lire, pour une invitée : le texte des notes des versions passées aussi")
    b.add_argument("--depuis-version", type=_positif, metavar="V", dest="depuis_version",
                   help="avec --lire, une pièce : ce qui a changé depuis la version V, dont tu as eu le texte entier "
                        "(pas une version lue par différence) ; le témoin atteste un rendu, pas une réception")
    b.add_argument("--section", type=_positif, metavar="K",
                   help="avec --lire, une pièce : la section K d'une lecture bornée (une sortie trop longue "
                        "pour ton outil) ; la version n'est inscrite lue qu'une fois toutes affichées")
    b.add_argument("--corriger", type=_positif, metavar="ID",
                   help="une version corrigée, avec --depuis (un formulaire) ou --texte (une pièce)")
    b.add_argument("--texte", metavar="FICHIER", help="avec --corriger : le nouveau texte de la pièce")
    b.add_argument("--juger", type=_positif, metavar="ID",
                   help="le verdict d'une invitée sur une pièce : --valide, --reserve ou --attente")
    b.add_argument("--valide", action="store_true", help="avec --juger : validé (avec --avis \"…\" pour une précision)")
    b.add_argument("--reserve", metavar="TEXTE", help="avec --juger : une réserve, et laquelle")
    b.add_argument("--attente", metavar="TEXTE", help="avec --juger : en attente, et de quoi")
    b.add_argument("--clore", type=_positif, metavar="ID", help="clore sa pièce, avec --actions si quelque chose est reporté")
    b.add_argument("--actions", metavar="TEXTE", help="avec --clore : ce qui est remis à plus tard")
    b.add_argument("--inviter", type=_positif, metavar="ID", help="inviter une session, avec --claim")
    b.add_argument("--retirer-invitation", type=_positif, metavar="ID", dest="retirer_invitation",
                   help="retirer une invitation, avec --invitation")
    b.add_argument("--noter", type=_positif, metavar="ID", help="la note d'une invitée : --rien ou --avis")
    b.add_argument("--prendre", type=_positif, metavar="ID", help="prendre une question proposée, avec --remplacement")
    b.add_argument("--refuser", type=_positif, metavar="ID", help="la refuser, avec --remplacement et --motif")
    b.add_argument("--poser", type=_positif, metavar="ID", help="poser le formulaire depuis le brouillon")
    b.add_argument("--pese", metavar="LISTE", help=f"ce que le brouillon pèse : {', '.join(PESE)} (séparés par des virgules)")
    b.add_argument("--ordinaire", action="store_true", help="il ne pèse rien de tout cela — à dire, jamais par défaut")
    b.add_argument("--claim", metavar="SESS", help="avec --inviter : le claim de la session invitée")
    b.add_argument("--invitation", type=_positif, metavar="N", help="avec --retirer-invitation")
    b.add_argument("--rien", action="store_true", help="avec --noter : « rien à ajouter »")
    b.add_argument("--avis", metavar="TEXTE", help="avec --noter : l'avis ; avec --juger --valide : une précision")
    b.add_argument("--remplacer", type=_positif, metavar="RANG",
                   help="avec --noter --avis : proposer à la place de la question RANG celle de --depuis")
    b.add_argument("--remplacement", type=_positif, metavar="N", help="avec --prendre ou --refuser")
    b.add_argument("--motif", metavar="TEXTE", help="avec --refuser")
    p.add_argument("--retirer", type=int, metavar="ID", help="retirer ses questions encore ouvertes")
    p.add_argument("--reportee", type=int, metavar="ID", help="le tranché est écrit dans la fiche")
    p.add_argument("--questions", help="avec --retirer ou --reportee : lesquelles (3,4), sinon toutes")
    p.add_argument("--projet", help="sans geste : les formulaires d'un projet")
    return p


class Refus(Exception):
    """Le moteur a refusé, ou ne répond pas, ou le fichier ne se lit pas : à dire tel quel."""


class IssueInconnue(Refus):
    """Le geste est parti et sa réponse s'est perdue : il a peut-être eu lieu."""


def appeler(methode: str, chemin: str, corps: dict | None = None) -> dict:
    """Le moteur de cette machine (`BRAIN_PORT`, 7700 par défaut), boucle locale."""
    port = os.environ.get("BRAIN_PORT", "7700")
    try:
        donnees = bytes(json.dumps(corps), "utf-8") if corps is not None else None
    except TypeError as exc:
        raise Refus(f"le formulaire porte une valeur qui ne s'écrit pas en JSON ({exc}) — une date sans "
                    "guillemets dans le fichier ? rien n'est envoyé") from None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{chemin}", data=donnees, method=methode,
                                 headers={"Content-Type": "application/json",
                                          **(MARQUE_DE_L_OWNER if _OWNER else {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail")
        except Exception:                                      # noqa: BLE001
            detail = None
        raise Refus(detail or f"le moteur a répondu {e.code}") from None
    except Exception as exc:                                   # noqa: BLE001
        refuse = isinstance(getattr(exc, "reason", exc), ConnectionRefusedError)
        if methode == "GET" or refuse:
            raise Refus(f"moteur injoignable ({exc}) — rien n'est fait : le relancer, puis réessayer") from None
        # La requête est partie, la réponse non : le moteur a pu écrire. Rejouer ferait un doublon.
        raise IssueInconnue(f"réponse du moteur perdue ({exc}) — ISSUE INCONNUE : le geste a pu passer. "
                            "Ne le rejoue pas : relis d'abord (brain question, --brouillons, --lire <id>)") from None


_OWNER = False       # l'owner s'est déclaré pour cette commande (`brain owner …`) : ses appels portent la marque


def _session() -> dict:
    agent = agent_session()
    return {"agent_session": agent} if agent else {}


def _image_absolue(q: dict, base: Path) -> None:
    """Un chemin d'image relatif se lit depuis `base` ; le moteur ne reçoit que de l'absolu."""
    if isinstance(q, dict) and isinstance(q.get("image"), str) and q["image"].strip():
        chemin = Path(q["image"].strip()).expanduser()
        q["image"] = str(chemin if chemin.is_absolute() else (base / chemin).absolute())


def _lire_un_texte(depuis: str) -> str:
    """Le texte d'une pièce, tel quel : un fichier, ou `-` pour l'entrée standard."""
    if depuis == "-":
        return sys.stdin.read()
    try:
        return Path(depuis).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Refus(f"{depuis} : illisible ({getattr(exc, 'strerror', None) or 'pas de l’UTF-8'})") from None


def lire_le_formulaire(depuis: str) -> list:
    try:
        import yaml
    except ImportError:
        raise Refus("ce Python n'a pas pyyaml — `brain question --depuis` en a besoin") from None
    if depuis == "-":
        texte, base = sys.stdin.read(), Path.cwd()
    else:
        f = Path(depuis).expanduser()
        try:
            texte = f.read_text(encoding="utf-8")
        except OSError as exc:
            raise Refus(f"{depuis} : illisible ({exc.strerror})") from None
        base = f.absolute().parent
    try:
        questions = yaml.safe_load(texte)
    except yaml.YAMLError as exc:
        raise Refus(f"{depuis} : YAML illisible — {exc}") from None
    if not isinstance(questions, list):
        raise Refus(f"{depuis} : un formulaire est une LISTE de 1 à 6 questions (chacune commence par « - »)")
    for q in questions:
        _image_absolue(q, base)
    return questions


def la_forme_courte(a, p: argparse.ArgumentParser) -> list:
    manque = [n for n in ("fiche", "entete", "question", "code", "donnees", "tranche", "premisse")
              if getattr(a, n) is None]
    if manque:
        p.error("la forme courte demande --" + ", --".join(manque))
    options = []
    for o in a.option or []:
        if "|" not in o:
            p.error(f"--option « libellé|description », pas {o!r}")
        libelle, description = o.split("|", 1)
        options.append({"libelle": libelle.strip(), "description": description.strip()})
    q = {"fiche": a.fiche, "entete": a.entete, "question": a.question, "multiple": a.multiple,
         "options": options, "contexte": {"code": a.code, "donnees": a.donnees, "tranche": a.tranche},
         "premisse_verifiee": a.premisse == "oui"}
    if a.point:
        q["point"] = a.point
    if a.image:
        q["image"] = a.image
        _image_absolue(q, Path.cwd())
    return [q]


def _liste(texte: str | None) -> list[int] | None:
    if not texte:
        return None
    try:
        return [int(x) for x in texte.replace(" ", "").split(",") if x]
    except ValueError:
        raise Refus(f"--questions : des identifiants séparés par des virgules, pas {texte!r}") from None


def _formulaire(f: dict) -> str:
    lignes = [f"    #{f['id']:<4} {ETATS.get(f['etat'], f['etat'])} · par {f['par']}"
              + (f" · projet {f['projet']}" if f.get("projet") else "")]
    for q in f["questions"]:
        etat = ETATS_Q.get(q["etat"], q["etat"]) + (", à reporter" if q.get("a_reporter") else "")
        lignes.append(f"          Q{q['id']:<4} [{q['entete']}] {q['fiche']}"
                      + (f" · {q['point']}" if q.get("point") else "") + f" — {etat}")
        premiere = (q["question"].splitlines() or [""])[0]
        lignes.append(f"                ? {premiere}" + (" …" if len(q["question"].splitlines()) > 1 else ""))
    return "\n".join(lignes)


# ── Les brouillons : la co-écriture, et « on n'agit que sur ce qu'on a lu » ───────────────

def _dossier_des_lectures() -> Path:
    etat = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(etat) / "brain" / "brouillons-lus"


def _mes_claims(agent: str) -> list[str]:
    """Les claims ouverts que le moteur connaît à cette session (les satellites compris : sa liste
    est celle du réseau). La commande ne devine pas lequel agit — le moteur le sait, ses routes ne
    le rendent pas : elle tient la lecture à l'ENSEMBLE. Une liste qui ne se lit pas en entier est
    refusée : un claim illisible pourrait être le sien."""
    claims = appeler("GET", "/bsi/claims?status=open")
    if not isinstance(claims, list) or not all(
            isinstance(c, dict) and isinstance(c.get("sess_id"), str) and c["sess_id"] for c in claims):
        raise Refus("la liste des claims ouverts est illisible ou incomplète : impossible d'établir sous "
                    "quels claims cette session lit — rien n'est fait")
    return sorted({c["sess_id"] for c in claims if c.get("agent_session") == agent})


def _mes_claims_exiges() -> list[str]:
    agent = agent_session()
    if not agent:
        raise Refus("aucune identité de session : un geste sur un brouillon vient d'une session, et la "
                    "lecture s'inscrit pour elle")
    claims = _mes_claims(agent)
    if not claims:
        raise Refus("aucun claim ouvert ne porte cette session : ouvre le tien (brain sessions --ouvrir …), "
                    "puis relis le brouillon")
    return claims


def _fichier_de_lecture(brouillon: int, claims: list[str]) -> Path:
    cle = json.dumps([os.environ.get("BRAIN_PORT", "7700"), agent_session(), claims, int(brouillon)],
                     ensure_ascii=False)
    return _dossier_des_lectures() / (hashlib.sha256(cle.encode("utf-8")).hexdigest()[:40] + ".json")


def _remplacements_ouverts(b: dict) -> list[int]:
    return sorted(n["remplacement"]["id"] for n in b.get("notes") or []
                  if n.get("remplacement") and n["remplacement"].get("sort") == "ouverte")


def _notes(b: dict) -> list[int]:
    return sorted(n["id"] for n in b.get("notes") or [])


def _lire_au_moteur(brouillon: int) -> dict:
    return appeler("GET", f"/questions/brouillons/{int(brouillon)}?agent_session="
                          f"{urllib.request.quote(agent_session() or '')}")


def _empreinte_du_claim(claim) -> str | None:
    """Le claim sous lequel on a lu, gardé par son empreinte : la lecture inscrite ne porte ni
    identité ni nom de claim. `None` face à un moteur d'avant, qui ne dit pas `lu_par`."""
    if not isinstance(claim, str) or not claim:
        return None
    return hashlib.sha256(claim.encode("utf-8")).hexdigest()[:40]


def _bases_lues(f: Path, invitation) -> dict:
    """Les versions dont cette session a eu le texte ENTIER sous les yeux, par leur empreinte :
    `{"3": "ab12…"}`. Une lecture inscrite d'avant, qui n'en portait pas, vaut pour sa version.
    Elles ne valent que sous l'invitation qui lisait (`None` : l'auteur) : retirée puis réinvitée,
    une session repart de rien — ce qu'elle a lu avant le retrait ne lui donne plus de base."""
    try:
        lu = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(lu, dict) or lu.get("mon_invitation") != invitation:
        return {}
    bases = lu.get("bases")
    if not isinstance(bases, dict):
        bases = ({str(lu["version"]): lu["empreinte"]}
                 if type(lu.get("version")) is int and isinstance(lu.get("empreinte"), str) else {})
    return {v: e for v, e in bases.items() if isinstance(v, str) and isinstance(e, str)}


def _inscrire_la_lecture(b: dict, claims: list[str], repliees: list[int] | None = None,
                         mode: str = "entier", depuis: int | None = None) -> None:
    """Ce qui vient d'être AFFICHÉ à cette session : la version, son empreinte, les notes, les
    propositions encore ouvertes et son propre dernier verdict — par leurs numéros. Ni texte, ni
    identité. `mode` : comment le texte a été affiché — `entier`, `sections` (par morceaux, tous
    affichés) ou `difference` (ce qui a changé depuis `depuis`, lue en entier avant). `bases` : UNE
    entrée par version dont le texte ENTIER a été affiché (d'un bloc ou par sections, jamais par
    différence), sous cette invitation — c'est d'elles seules qu'une différence se propose. Le témoin atteste un RENDU de la commande ; il ne promet pas que l'outil
    du lecteur l'ait transmis en entier, ni qu'il soit encore dans son contexte."""
    f = _fichier_de_lecture(b["id"], claims)
    # Une version lue par DIFFÉRENCE n'est pas une base : son texte entier n'a jamais été affiché.
    bases = {**_bases_lues(f, b.get("mon_invitation")),
             **({} if mode == "difference" else {str(b["version"]): b["empreinte"]})}
    lu = {"version": b["version"], "empreinte": b["empreinte"], "notes": _notes(b),
          "remplacements": _remplacements_ouverts(b), "lu_sous": _empreinte_du_claim(b.get("lu_par")),
          # Une pièce : mon invitation et le numéro de MON dernier verdict sur cette version, tels
          # que lus — ce qu'un verdict dira. Une relance renvoie ces numéros-ci, jamais de plus frais.
          "mon_verdict": b.get("mon_verdict"), "mon_invitation": b.get("mon_invitation"),
          # Les notes dont le texte n'a PAS été affiché (repliées) : cette lecture ne vaut pas
          # « toutes les notes lues », et un geste d'auteur fondé sur elle est refusé.
          "repliees": sorted(repliees or []),
          "mode": mode, "depuis": depuis, "bases": bases,
          "quand": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    _ecrire_un_temoin(f, lu)


def _exiger_lu(brouillon: int, *, remplacement: int | None = None, notes: bool = False,
               courant: dict | None = None, claims: list[str] | None = None) -> tuple[dict, dict]:
    """`(la lecture inscrite, le brouillon relu à l'instant)` — ou le refus, AVANT tout geste.
    `notes` : exiger aussi que toutes les notes en place aient été affichées (les gestes de l'auteur)."""
    f = _fichier_de_lecture(brouillon, claims if claims is not None else _mes_claims_exiges())
    relire = f"relis-le : brain question --lire {brouillon}"
    try:
        lu = json.loads(f.read_text(encoding="utf-8"))
        if (not isinstance(lu, dict) or type(lu.get("version")) is not int
                or not isinstance(lu.get("empreinte"), str) or not isinstance(lu.get("remplacements"), list)
                or not isinstance(lu.get("notes"), list)):
            raise ValueError
    except FileNotFoundError:
        if f.with_suffix(".sections").exists():
            raise Refus(f"brouillon {brouillon} : cette session n'en a affiché que des sections — il n'est inscrit "
                        f"lu qu'une fois toutes affichées ; continue (brain question --lire {brouillon} --section K) "
                        f"ou {relire}") from None
        raise Refus(f"brouillon {brouillon} : cette session ne l'a pas lu sous ses claims actuels — "
                    f"{relire}") from None
    except (OSError, ValueError):
        raise Refus(f"brouillon {brouillon} : la lecture inscrite ne se lit pas — {relire}") from None
    b = courant if courant is not None else _lire_au_moteur(brouillon)
    if b["version"] != lu["version"] or b["empreinte"] != lu["empreinte"]:
        raise Refus(f"brouillon {brouillon} : le texte a changé depuis ta lecture (lue : version "
                    f"{lu['version']} ; en place : version {b['version']}) — {relire}")
    if notes and lu.get("repliees"):
        raise Refus(f"brouillon {brouillon} : ta lecture a replié {len(lu['repliees'])} note(s) sans en afficher le "
                    f"texte — relis-le en entier : brain question --lire {brouillon} --tout")
    if notes and _notes(b) != lu["notes"]:
        raise Refus(f"brouillon {brouillon} : les notes ont changé depuis ta lecture "
                    f"({len(lu['notes'])} lue(s), {len(_notes(b))} en place) — {relire}")
    if remplacement is not None:
        if remplacement not in lu["remplacements"]:
            raise Refus(f"remplacement {remplacement} : il n'était pas affiché, ouvert, à ta dernière "
                        f"lecture du brouillon {brouillon} — {relire}")
        if remplacement not in _remplacements_ouverts(b):
            raise Refus(f"remplacement {remplacement} : il n'est plus ouvert — {relire}")
    return lu, b


def _dit_lu(lu: dict, b: dict) -> dict:
    """Ce que la session a LU, dit au moteur avec le geste : il le compare sous son verrou, et
    refuse si une version, une note ou le claim agissant a changé entre la relecture et le geste.
    `claim_attendu` : le claim sous lequel on a lu. La lecture n'en garde que l'empreinte ; `b`,
    relu à l'instant, le redit — s'il ne correspond plus, c'est qu'il a changé : refus ici même.
    Absent face à un moteur d'avant, qui ne dit pas `lu_par`."""
    dit = {"version": lu["version"], "notes": lu["notes"]}
    if lu.get("lu_sous"):
        if _empreinte_du_claim(b.get("lu_par")) != lu["lu_sous"]:
            raise Refus(f"brouillon {b.get('id')} : le claim qui agit pour cette session n'est plus celui sous "
                        f"lequel tu l'as lu — relis-le : brain question --lire {b.get('id')}")
        dit["claim_attendu"] = b["lu_par"]
    elif b.get("lu_par"):
        # Une lecture inscrite AVANT que le moteur dise `lu_par` : elle ne porte aucune empreinte,
        # et le geste partirait sans `claim_attendu` — le moteur ne comparerait rien. Relire d'abord.
        raise Refus(f"brouillon {b.get('id')} : ta lecture date d'avant que le moteur dise sous quel claim "
                    f"on lit — relis-le : brain question --lire {b.get('id')}")
    return dit


def _oublier_la_lecture(brouillon: int, claims: list[str]) -> None:
    """Posé : la lecture inscrite ne sert plus."""
    for f in (_fichier_de_lecture(brouillon, claims), _fichier_des_sections(brouillon, claims)):
        try:
            f.unlink()
        except OSError:
            pass


def _question_entiere(q: dict, rang: int | None = None, marge: str = "    ") -> list[str]:
    tete = (f"{rang}. " if rang is not None else "") + f"[{q.get('entete')}] {q.get('fiche')}" \
        + (f" · {q['point']}" if q.get("point") else "") + (" — choix multiple" if q.get("multiple") else "")
    lignes = [marge + tete] + [f"{marge}   ? {l}" for l in str(q.get("question") or "").splitlines()]
    for o in q.get("options") or []:
        lignes.append(f"{marge}   ○ {o.get('libelle')} — {o.get('description')}")
    contexte = q.get("contexte") or {}
    for nom, cle in (("codé", "code"), ("données", "donnees"), ("tranché", "tranche")):
        lignes.append(f"{marge}   {nom} : {contexte.get(cle)}")
    lignes.append(f"{marge}   prémisse vérifiée : {'oui' if q.get('premisse_verifiee') else 'non'}")
    # Tout champ que cette commande ne connaît pas se MONTRE : rien n'est inscrit lu sans avoir été affiché.
    for cle in sorted(set(q) - {"entete", "fiche", "point", "multiple", "question", "options", "contexte",
                                "premisse_verifiee"}):
        lignes.append(f"{marge}   {cle} : {q[cle]}")
    return lignes


def _verdict_dit(v: dict) -> str:
    return {"courant": f"{VERDICTS.get(v['genre'], v['genre'])} (note {v['note']})",
            "depasse": f"rien sur cette version — son dernier verdict porte sur la version {v['version']} "
                       f"({VERDICTS.get(v['genre'], v['genre'])}, note {v['note']})",
            "absent": "aucun verdict"}.get(v["etat"], v["etat"])


def _a_replier(b: dict, tout: bool) -> list[int]:
    """Les notes dont le TEXTE n'est pas affiché : celles des versions passées d'une pièce, pour une
    invitée, sauf `--tout`. Jamais pour l'auteur ni pour l'owner : corriger une pièce et la clore
    exigent toutes les notes affichées. Jamais celles de la version courante."""
    if tout or b.get("sorte") != "piece" or b.get("mon_invitation") is None:
        return []
    return [n["id"] for n in b.get("notes") or [] if n["version"] != b["version"]]


def _difference(avant: str, apres: str) -> list[str]:
    """Les lignes retirées (-) et ajoutées (+) d'un texte à l'autre, par endroits (@@), avec une
    ligne de contexte de part et d'autre. Vide : les deux textes sont les mêmes. Le premier
    caractère de chaque ligne est la marque ; tout le reste est la ligne, telle quelle."""
    # Les deux premières lignes, et elles seules, sont l'en-tête (« --- », « +++ »). Jamais un filtre
    # sur le contenu : une ligne retirée « -- option » se rend « --- option » et y passerait.
    return list(difflib.unified_diff(avant.split("\n"), apres.split("\n"), lineterm="", n=1))[2:]


def _brouillon(b: dict, tout: bool = False, depuis: dict | None = None) -> str:
    """Ce qui est affiché ici est ce qui est inscrit « lu ». Une pièce : les REPÈRES d'abord, courts —
    où j'en suis, l'état de chaque verdict sur une ligne, combien de notes suivent — puis le texte
    ENTIER, puis les notes. Un outil qui coupe la sortie au milieu ne fait plus perdre où on en est
    (relevé au premier essai réel : c'étaient les repères, en fin de sortie, qui tombaient).
    `depuis` (`{version, texte}`) : à la place du texte entier, ce qui a changé depuis cette
    version — pour qui l'a lue en entier. Les repères et les notes ne changent pas."""
    piece = b.get("sorte") == "piece"
    etat = {"ouvert": "ouvert", "pose": f"posé — formulaire #{b.get('formulaire')}",
            "clos": "close"}.get(b["etat"], b["etat"])
    lignes = [f"  {'pièce' if piece else 'brouillon'} #{b['id']} · version {b['version']} · {etat} · par {b['par']}"
              + (f" · projet {b['projet']}" if b.get("projet") else ""),
              (f"    empreinte {b['empreinte'][:12]}" if piece else
               f"    pèse : {', '.join(b['pese']) if b.get('pese') else 'rien (ordinaire)'} · empreinte {b['empreinte'][:12]}")]
    notes = b.get("notes") or []
    repliees = set(_a_replier(b, tout))
    fin = b.get("cloture") if piece else None
    if piece:
        if b.get("mon_invitation") is not None:
            mien = next((v for v in b.get("verdicts") or [] if v.get("invitation") == b["mon_invitation"]), None)
            lignes.append(f"    ton invitation : {b['mon_invitation']} · ton verdict : "
                          + (_verdict_dit(mien) if mien else "aucun verdict"))
        # Ce que le moteur tient pour le verdict de chacune SUR CETTE VERSION — pas un consensus.
        for v in b.get("verdicts") or []:
            lignes.append(f"    verdict de {v['claim']} : {_verdict_dit(v)}")
        if fin:
            lignes.append(f"    close par {fin['par']} le {fin.get('quand')} (note {fin['note']}) — une clôture "
                          "n'est pas une validation")
        ici = sum(1 for n in notes if n["version"] == b["version"])
        lignes.append(f"    {len(notes)} note(s) après le texte : {ici} sur cette version, {len(notes) - ici} sur des "
                      "versions passées" + (
                          f" — repliées, leur texte par : brain question --lire {b['id']} --tout" if repliees else ""))
        # Le texte ENTIER, ligne à ligne, sans rien couper : on ne juge que ce qu'on a lu.
        if depuis is None:
            lignes += (["    ┌── le texte"] + [f"    │ {l}" for l in str(b.get("texte") or "").split("\n")]
                       + ["    └──"])
        else:
            change = _difference(str(depuis["texte"]), str(b.get("texte") or ""))
            lignes += ([f"    ┌── ce qui a changé depuis la version {depuis['version']} (− retiré, + ajouté ; "
                        "le reste, que tu as lu, n'est pas réaffiché)"]
                       + [f"    │ {l}" for l in change or ["(rien : le même texte)"]] + ["    └──"])
    for rang, q in enumerate(b.get("questions") or [], 1):
        lignes += _question_entiere(q, rang)
    for i in b.get("invitations") or []:
        lignes.append(f"    invitation {i['id']} : {i['claim']}"
                      + ("" if i.get("active") else f" — retirée le {i.get('retiree_le')}"))
    for n in notes:
        tete = (f"    note {n['id']} · version {n['version']} · {n['claim']} · "
                + ("rien à ajouter" if n["genre"] == "rien" else VERDICTS.get(n["genre"], n["genre"])))
        if n["id"] in repliees:
            lignes.append(tete + " — repliée")
            continue
        lignes.append(tete)
        lignes += [f"       {l}" for l in str(n.get("texte") or "").splitlines()]
        r = n.get("remplacement")
        if r:
            sort = {"ouverte": "OUVERTE", "prise": "prise", "refusee": "refusée"}.get(r["sort"], r["sort"])
            lignes.append(f"       remplacement {r['id']} — à la place de la question {r['rang']} "
                          f"(version {r['version']}) — {sort}" + (f" : {r['motif']}" if r.get("motif") else ""))
            lignes += _question_entiere(r.get("question") or {}, marge="         ")
    if fin:
        lignes += ["    actions reportées :"] + [f"       {l}" for l in str(fin["actions"]).split("\n")] \
            if fin.get("actions") else ["    aucune action reportée"]
    return "\n".join(lignes)


# Ce que le moteur a fait de son réveil, dit pour celle qui lit — sans promettre plus qu'il ne
# sait. Le SIGNAL est posé dans tous les cas. « Déposé » : mis en file, pas une reprise constatée.
# « Non tenté » : le signal reste à relever — par un guetteur s'il y en a un, à la prochaine relève
# sinon ; au premier essai réel ce mot seul a été lu comme un silence.
REVEILS = {"depose": "réveil déposé par le moteur",
           "non_tente": "réveil non tenté, signal disponible à la relève",
           "echoue": "échec du réveil, signal conservé"}


def _reveils(g: dict) -> str:
    dits = []
    for r in g.get("reveils") or []:
        etat = (r.get("reveil") or {}).get("etat", "?")
        dits.append(f"{r['pour']} ({REVEILS.get(etat, etat)})")
    return (" — signal posé pour : " + ", ".join(dits)) if dits else ""


def _ce_qu_il_pese(a, p: argparse.ArgumentParser, *, exige: bool):
    if a.pese is not None and a.ordinaire:
        p.error("--pese ou --ordinaire, pas les deux")
    if a.ordinaire:
        return []
    if a.pese is not None:
        dits = [x.strip() for x in a.pese.split(",") if x.strip()]
        if not dits:
            p.error(f"--pese : au moins un de {', '.join(PESE)} — « rien de cela » se dit par --ordinaire")
        return dits
    if exige:
        p.error(f"un brouillon dit ce qu'il pèse : --pese {','.join(PESE)} (ceux qui valent), ou --ordinaire")
    return None


# Une section : au plus tant d'octets de rendu, coupés entre deux lignes — jamais au milieu d'une
# ligne (une ligne plus longue que la borne fait une section à elle seule, et la dépasse). Un
# outil borné à 4 ko n'aurait rien vu d'une pièce de 12 ko (relevé en relecture).
SECTION_OCTETS = 4000
SECTION_AUTOUR = 700          # réservés au bandeau et à la consigne de fin : le corps prend le reste


def _sections(lignes: list[str], octets: int | None = None) -> list[tuple[int, int]]:
    """Le rendu découpé : `[(première ligne, dernière ligne)]`, comptées de 1. Le même rendu donne
    le même découpage tant que la borne ne change pas — et c'est le découpage, pas la borne, qui
    entre dans la clé des sections vues."""
    octets = SECTION_OCTETS - SECTION_AUTOUR if octets is None else octets
    plages, debut, poids = [], 0, 0
    for i, ligne in enumerate(lignes):
        o = len(ligne.encode("utf-8")) + 1
        if i > debut and poids + o > octets:
            plages.append((debut + 1, i))
            debut, poids = i, 0
        poids += o
    return plages + [(debut + 1, len(lignes))] if lignes else []


def _reprise(lignes: list[str], debut: int) -> str:
    """Si la section commence AU MILIEU de quelque chose — le texte, le corps d'une note, les
    actions reportées — dire de quoi : son titre est resté sur la section d'avant (relevé
    en relecture : 17 sections sur 102). `debut` : le rang de sa première ligne, de 1."""
    if debut <= 1:
        return ""
    premiere = lignes[debut - 1]
    if premiere.startswith(("    │ ", "    └──")) or premiere == "    │":
        return " · suite du texte"
    if not premiere.startswith("       "):
        return ""
    for l in reversed(lignes[:debut - 1]):
        if l.startswith("       "):
            continue
        if l.startswith("    note "):
            return " · suite de la note " + l.split()[1]
        if l.startswith("    actions reportées"):
            return " · suite des actions reportées"
        return ""
    return ""


def _sortie_ecrite() -> None:
    """Vider la sortie AVANT d'inscrire quoi que ce soit : si elle est fermée (un tube coupé avant
    lecture), rien n'a été rendu, et rien ne doit s'inscrire — le témoin d'avant reste ce qu'il
    était."""
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        raise Refus("la sortie n'a pas pu être écrite jusqu'au bout : rien n'est inscrit lu — relis") from None


def _fichier_des_sections(brouillon: int, claims: list[str]) -> Path:
    return _fichier_de_lecture(brouillon, claims).with_suffix(".sections")


def _sections_vues(f: Path, cle: str) -> list[int]:
    """Les sections déjà affichées de CE rendu-ci (`cle`) — aucune si le rendu a changé."""
    try:
        vu = json.loads(f.read_text(encoding="utf-8"))
        if (isinstance(vu, dict) and vu.get("cle") == cle and isinstance(vu.get("vues"), list)
                and all(type(k) is int for k in vu["vues"])):
            return vu["vues"]
    except (OSError, ValueError):
        pass
    return []


def _ecrire_un_temoin(f: Path, contenu: dict) -> None:
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(contenu) + "\n", encoding="utf-8")
        tmp.replace(f)
    except OSError as exc:
        raise Refus(f"la lecture n'a pas pu s'inscrire ({exc.strerror}) : les gestes qui l'exigent "
                    "seront refusés") from None


def _version_au_moteur(brouillon: int, version: int) -> dict:
    return appeler("GET", f"/questions/brouillons/{int(brouillon)}/versions/{int(version)}?agent_session="
                          f"{urllib.request.quote(agent_session() or '')}")


def _la_base(brouillon: int, b: dict, version: int, claims: list[str] | None) -> dict:
    """`{version, texte}` de la version de départ d'une différence — ou le refus. Une session ne
    part que d'une version qu'ELLE a lue en entier sous ses claims actuels (son témoin en garde
    l'empreinte) ; le moteur, lui, relit ses droits à cet appel : retirée, elle ne reçoit rien.
    `claims` à `None` : l'owner, qui lit sans témoin."""
    entier = f"lis le texte entier : brain question --lire {brouillon}"
    if b.get("sorte") != "piece":
        raise Refus(f"brouillon {brouillon} : --depuis-version ne vaut que pour une pièce — {entier}")
    if version > b["version"]:
        raise Refus(f"pièce {brouillon} : pas de version {version} — la version en place est la {b['version']} ; "
                    f"{entier}")
    if version == b["version"]:
        raise Refus(f"pièce {brouillon} : la version {version} est celle en place — rien n'a changé depuis ; {entier}")
    if claims is not None:
        lue = _bases_lues(_fichier_de_lecture(brouillon, claims), b.get("mon_invitation")).get(str(version))
        if lue is None:
            raise Refus(f"pièce {brouillon} : cette session n'a pas eu le texte ENTIER de la version {version} sous "
                        "ses claims et son invitation actuels (une version lue par différence ne compte pas) — "
                        f"une différence ne part que d'un texte lu ; {entier}")
    base = _version_au_moteur(brouillon, version)
    if not isinstance(base, dict) or base.get("version") != version or not isinstance(base.get("texte"), str):
        raise Refus(f"pièce {brouillon} : le moteur n'a pas rendu la version {version} — {entier}")
    if claims is not None and base.get("empreinte") != lue:
        raise Refus(f"pièce {brouillon} : la version {version} que rend le moteur n'est pas celle que tu as lue "
                    f"(empreinte différente) — {entier}")
    return {"version": version, "texte": base["texte"]}


def _montrer_et_inscrire(brouillon: int, tout: bool = False, *, depuis: int | None = None,
                         section: int | None = None) -> None:
    """Affiche le brouillon et inscrit CE QUI EST AFFICHÉ. Les claims sont relevés avant et après
    l'affichage : s'ils ont changé entre-temps, rien n'est inscrit. `depuis` : la différence
    depuis une version lue en entier. `section` : un morceau borné du rendu — la version n'est
    inscrite lue qu'une fois TOUS les morceaux du même rendu affichés."""
    if depuis is not None and section is not None:
        raise Refus("--depuis-version et --section ne vont pas ensemble : une différence trop longue pour ton "
                    f"outil se lit comme un texte — brain question --lire {brouillon} --section 1")
    avant = None if _OWNER else _mes_claims_exiges()         # l'owner lit ; aucun geste, rien à inscrire
    b = _lire_au_moteur(brouillon)
    base = _la_base(brouillon, b, depuis, avant) if depuis is not None else None
    rendu = _brouillon(b, tout, base)
    relire = f"relis : brain question --lire {brouillon}"
    if section is None:
        print(rendu)
    else:
        lignes = rendu.split("\n")
        plages = _sections(lignes)
        if section > len(plages):
            raise Refus(f"brouillon {brouillon} : pas de section {section} — ce rendu en compte {len(plages)}")
        a, z = plages[section - 1]
        quoi = "pièce" if b.get("sorte") == "piece" else "brouillon"
        print(f"  {quoi} #{b['id']} · version {b['version']} · empreinte {b['empreinte'][:12]} · section "
              f"{section} sur {len(plages)} · lignes {a} à {z} sur {len(lignes)}" + _reprise(lignes, a))
        print("\n".join(lignes[a - 1:z]))
    if avant is None:
        return
    _sortie_ecrite()
    if _mes_claims_exiges() != avant:
        raise Refus(f"les claims de cette session ont changé pendant la lecture : rien n'est inscrit — {relire}")
    repliees = _a_replier(b, tout)
    mode = "difference" if base else "entier"
    if section is not None:
        f = _fichier_des_sections(brouillon, avant)
        # La clé lie les sections vues au rendu ET à son découpage effectif : une section affichée
        # sous un autre découpage (une borne ou un format changés entre deux appels) ne compte pas,
        # même si leur nombre est le même — sinon des lignes jamais affichées passeraient pour lues.
        cle = hashlib.sha256(json.dumps([rendu, plages], ensure_ascii=False).encode("utf-8")).hexdigest()
        deja = _sections_vues(f, cle)
        vues = sorted({*deja, section})
        reste = [k for k in range(1, len(plages) + 1) if k not in vues]
        if reste:
            _ecrire_un_temoin(f, {"cle": cle, "version": b["version"], "sur": len(plages), "vues": vues})
            # L'énumération est bornée : avec cent sections, la liste entière ferait dépasser la borne.
            print(f"  ⓘ section {section} sur {len(plages)} affichée — rien n'est inscrit lu tant qu'il en reste : "
                  + (", ".join(map(str, reste)) if len(reste) <= 6 else
                     f"{len(reste)}, dont " + ", ".join(map(str, reste[:5])) + ", …")
                  + f"\n     suivante : brain question --lire {brouillon} --section {reste[0]}"
                  + (" --tout" if tout else "")
                  + "\n     si la pièce ou ses notes changent entre deux sections, le compte repart de zéro.")
            return
        try:
            f.unlink()
        except OSError:
            pass
        mode = "sections"
    _inscrire_la_lecture(b, avant, repliees, mode, base["version"] if base else None)
    print(f"  ⓘ version {b['version']} inscrite lue pour cette session ({len(b.get('notes') or [])} note(s)"
          + (f", dont {len(repliees)} repliée(s)" if repliees else "") + ")"
          + {"entier": "",
             "sections": f" — les {len(plages) if section is not None else 0} sections de ce rendu ont été affichées",
             "difference": f" — par différence depuis la version {depuis} : cela suppose que le texte entier "
                           f"de la version {depuis} est encore sous tes yeux ; après une compaction, {relire}"
                           f"\n     une prochaine différence repartira d'une version lue en entier, pas de celle-ci."
             }[mode])


def _apres_le_geste(g: dict) -> None:
    """Le geste a réussi : montrer ce que le moteur tient maintenant. Si l'affichage échoue, le geste
    reste fait — le dire, sans le faire passer pour un échec du geste."""
    try:
        _montrer_et_inscrire(g["brouillon"])
    except Refus as exc:
        print(f"  ⚠ le geste est FAIT (brouillon #{g['brouillon']}, version {g['version']}), mais son affichage a "
              f"échoué : {exc}\n    Ne le rejoue pas — brain question --lire {g['brouillon']}", file=sys.stderr)


def les_brouillons(a, p: argparse.ArgumentParser) -> None:
    moi = _session()
    base = "/questions/brouillons"
    if _OWNER and not a.brouillons and a.lire is None:
        raise Refus("l'owner lit les brouillons (--brouillons, --lire), il n'y fait aucun geste : écrire, inviter, "
                    "noter et poser sont les gestes des sessions")
    if a.brouillons:
        suffixe = f"?agent_session={urllib.request.quote(moi['agent_session'])}" if moi else ""
        etat = appeler("GET", base + suffixe)
        if not etat.get("presente", True):
            print("  la base de cette instance n'a pas encore les brouillons (tables à créer)")
        elif not etat["brouillons"]:
            print("  aucun brouillon")
        def nombre(valeur):                                 # un moteur d'avant rendait la liste entière
            return valeur if isinstance(valeur, int) else len(valeur or [])
        for b in etat.get("brouillons") or []:
            ouvertes = (b["remplacements_ouverts"] if "remplacements_ouverts" in b
                        else len(_remplacements_ouverts(b)))
            quoi = ("pièce" if b.get("sorte") == "piece" else f"{nombre(b['questions'])} question(s)")
            print(f"    #{b['id']:<4} version {b['version']} · {b['etat']} · par {b['par']} · "
                  f"{quoi} · {nombre(b['notes'])} note(s)"
                  + (f" · {ouvertes} remplacement(s) ouvert(s)" if ouvertes else ""))
    elif a.lire is not None:
        _montrer_et_inscrire(a.lire, a.tout, depuis=a.depuis_version, section=a.section)
    elif a.brouillon is not None:
        g = appeler("POST", base, {"questions": lire_le_formulaire(a.brouillon),
                                   "pese": _ce_qu_il_pese(a, p, exige=True), **moi})
        print(f"  ✅ brouillon #{g['brouillon']} déposé, version {g['version']}")
        _apres_le_geste(g)
    elif a.piece is not None:
        g = appeler("POST", base, {"texte": _lire_un_texte(a.piece), **moi})
        print(f"  ✅ pièce #{g['brouillon']} déposée, version {g['version']}")
        _apres_le_geste(g)
    elif a.juger is not None:
        dits = [n for n in ("valide", "reserve", "attente") if getattr(a, n) not in (None, False)]
        if len(dits) != 1:
            p.error("--juger : --valide, --reserve \"…\" ou --attente \"…\", un seul des trois")
        if a.avis is not None and dits[0] != "valide":
            p.error(f"--avis accompagne --valide ; avec --{dits[0]} le texte est déjà dit")
        lu, relu = _exiger_lu(a.juger)
        if lu.get("mon_invitation") is None:
            raise Refus(f"brouillon {a.juger} : ta lecture ne dit pas sous quelle invitation tu juges (ce n'est "
                        f"pas une pièce, ou tu n'y es pas invitée) — relis-le : brain question --lire {a.juger}")
        corps = {"verdict": dits[0], "version": lu["version"], "invitation": lu["mon_invitation"],
                 "remplace": lu.get("mon_verdict"), **moi,
                 **{k: v for k, v in _dit_lu(lu, relu).items() if k == "claim_attendu"}}
        if dits[0] != "valide":
            corps["texte"] = getattr(a, dits[0])
        elif a.avis is not None:
            corps["texte"] = a.avis                         # un « validé » peut porter une précision
        g = appeler("POST", f"{base}/{a.juger}/verdicts", corps)
        print(f"  ✅ pièce #{g['brouillon']} : " + (
            f"ce verdict y était déjà (note {g['numero']}) — rien n'est écrit, personne n'est réveillé"
            if g.get("deja") else
            f"{VERDICTS[dits[0]]}, note {g['numero']} sur la version {lu['version']}" + _reveils(g)
            + f"\n     pour changer de verdict : relis d'abord — brain question --lire {g['brouillon']}"))
    elif a.clore is not None:
        claims = _mes_claims_exiges()
        b = _lire_au_moteur(a.clore)
        if b.get("etat") == "clos" and b.get("par") in claims:
            # Son auteur, après une issue incertaine : la clôture se retrouve ici, sans rien rejouer.
            print(f"  ✅ pièce #{b['id']} déjà close (note {(b.get('cloture') or {}).get('note')}, "
                  f"version {b['version']})")
            _oublier_la_lecture(a.clore, claims)
            return
        lu, _ = _exiger_lu(a.clore, notes=True, courant=b, claims=claims)
        corps = {**moi, **_dit_lu(lu, b)}
        if a.actions is not None:
            corps["actions"] = a.actions
        g = appeler("POST", f"{base}/{a.clore}/clore", corps)
        print(f"  ✅ pièce #{g['brouillon']} close" + (" (elle l'était déjà)" if g.get("deja") else "")
              + f", version {g['version']}" + _reveils(g)
              + "\n     une clôture n'est pas une validation : les verdicts restent ce qu'ils sont.")
        _oublier_la_lecture(a.clore, claims)
    elif a.corriger is not None:
        if (a.depuis is None) == (a.texte is None):
            p.error("--corriger va avec --depuis <fichier.yml> (un formulaire) ou --texte <fichier> (une pièce)")
        if a.texte is not None:
            if a.pese is not None or a.ordinaire:
                p.error("une pièce ne pèse rien : --texte ne va ni avec --pese ni avec --ordinaire")
            # L'auteur corrige ce qu'il a LU : la version en place et toutes ses notes, affichées.
            # Sans lecture, avec une lecture repliée, ou si un avis est arrivé depuis : il relit.
            # Le texte se lit D'ABORD : `--texte -` attend l'entrée standard, et un avis arrivé
            # pendant la saisie doit encore faire relire. Puis le contrôle, puis l'envoi.
            # Version et notes : un contrôle de la COMMANDE — entre cette relecture et l'envoi le
            # moteur ne les compare pas encore pour une correction. Le claim, lui, part avec le
            # geste (`claim_attendu`) et le moteur le compare, comme pour juger.
            texte = _lire_un_texte(a.texte)
            lu, relu = _exiger_lu(a.corriger, notes=True)
            corps = {"texte": texte, **moi,
                     **{k: v for k, v in _dit_lu(lu, relu).items() if k == "claim_attendu"}}
        else:
            corps = {"questions": lire_le_formulaire(a.depuis), **moi}
            pese = _ce_qu_il_pese(a, p, exige=False)
            if pese is not None:
                corps["pese"] = pese
        g = appeler("POST", f"{base}/{a.corriger}/versions", corps)
        print(f"  ✅ brouillon #{g['brouillon']} : version {g['version']}" + _reveils(g))
        _apres_le_geste(g)
    elif a.inviter is not None:
        if not a.claim:
            p.error("--inviter va avec --claim <sess>")
        g = appeler("POST", f"{base}/{a.inviter}/invitations", {"claim": a.claim, **moi})
        print(f"  ✅ brouillon #{g['brouillon']} : invitation {g['numero']} à {a.claim}" + _reveils(g))
    elif a.retirer_invitation is not None:
        if a.invitation is None:
            p.error("--retirer-invitation va avec --invitation <n>")
        g = appeler("POST", f"{base}/{a.retirer_invitation}/invitations/{a.invitation}/retirer", {**moi})
        print(f"  ✅ brouillon #{g['brouillon']} : invitation {a.invitation} retirée" + _reveils(g))
    elif a.noter is not None:
        if a.rien == (a.avis is not None):
            p.error("--noter : --rien (« rien à ajouter ») ou --avis \"…\", l'un des deux")
        if (a.remplacer is None) != (a.depuis is None) or (a.remplacer is not None and a.rien):
            p.error("--remplacer <rang> et --depuis <fichier.yml> vont ensemble, avec --avis")
        corps = {"genre": "rien" if a.rien else "avis", **moi}
        if a.avis is not None:
            corps["texte"] = a.avis
        if a.remplacer is not None:
            questions = lire_le_formulaire(a.depuis)
            if len(questions) != 1:
                raise Refus(f"{a.depuis} : un remplacement est une liste d'UNE question, pas {len(questions)}")
            corps["remplacement"] = {"rang": a.remplacer, "question": questions[0]}
        lu, relu = _exiger_lu(a.noter)
        g = appeler("POST", f"{base}/{a.noter}/notes",
                    {**corps, "version": lu["version"],
                     **{k: v for k, v in _dit_lu(lu, relu).items() if k == "claim_attendu"}})
        print(f"  ✅ brouillon #{g['brouillon']} : note {g['numero']} sur la version {lu['version']}" + _reveils(g))
    elif a.prendre is not None or a.refuser is not None:
        numero = a.prendre if a.prendre is not None else a.refuser
        if a.remplacement is None:
            p.error("--prendre et --refuser vont avec --remplacement <n>")
        if a.refuser is not None and not a.motif:
            p.error("--refuser va avec --motif \"…\"")
        lu, relu = _exiger_lu(numero, remplacement=a.remplacement, notes=True)
        if a.prendre is not None:
            g = appeler("POST", f"{base}/{numero}/remplacements/{a.remplacement}/prendre",
                        {**moi, **_dit_lu(lu, relu)})
            print(f"  ✅ brouillon #{g['brouillon']} : remplacement {a.remplacement} pris, version {g['version']}"
                  + _reveils(g))
            _apres_le_geste(g)
        else:
            g = appeler("POST", f"{base}/{numero}/remplacements/{a.remplacement}/refuser",
                        {"motif": a.motif, **moi, **_dit_lu(lu, relu)})
            print(f"  ✅ brouillon #{g['brouillon']} : remplacement {a.remplacement} refusé" + _reveils(g))
    elif a.poser is not None:
        claims = _mes_claims_exiges()
        b = _lire_au_moteur(a.poser)
        if b.get("etat") == "pose" and b.get("formulaire") and b.get("par") in claims:
            # Son auteur, après une issue incertaine : le numéro se retrouve ici, sans rien rejouer.
            print(f"  ✅ brouillon #{b['id']} déjà posé : formulaire #{b['formulaire']} (version {b['version']})")
            _oublier_la_lecture(a.poser, claims)
            return
        lu, _ = _exiger_lu(a.poser, notes=True, courant=b, claims=claims)
        g = appeler("POST", f"{base}/{a.poser}/poser", {**moi, **_dit_lu(lu, b)})
        print(f"  ✅ brouillon #{g['brouillon']} posé : formulaire #{g['numero']}, version {g['version']}"
              + (" (il l'était déjà)" if g.get("deja") else "")
              + " — l'owner le voit dans son interface ; sa réponse reviendra par un signal.")
        if g["version"] != lu["version"]:
            print(f"  ⚠ tu avais lu la version {lu['version']}, c'est la version {g['version']} qui est PARTIE : "
                  f"une correction est passée entre la relecture et la pose — brain question --lire {a.poser}",
                  file=sys.stderr)
        _oublier_la_lecture(a.poser, claims)


def main(argv: list[str] | None = None) -> int:
    global _OWNER
    _OWNER, argv = owner_se_declare(sys.argv[1:] if argv is None else argv, "question")
    p = analyseur()
    a = p.parse_args(argv)
    courte = any(getattr(a, n) not in (None, False) for n in
                 ("fiche", "point", "entete", "question", "option", "multiple", "code", "donnees", "tranche",
                  "premisse", "image"))
    brouillons = [n for n in GESTES_DE_BROUILLON if getattr(a, n) is not None and getattr(a, n) is not False]
    accessoires = [n for n in ACCESSOIRES if getattr(a, n) is not None and getattr(a, n) is not False]
    if len(brouillons) > 1:
        p.error("un geste de brouillon à la fois")
    if accessoires and not brouillons:
        p.error("--" + ", --".join(n.replace("_", "-") for n in accessoires) + " : avec un geste de brouillon")
    if brouillons:
        permis = GESTES_DE_BROUILLON[brouillons[0]]
        en_trop = [n for n in (*accessoires, *(("depuis",) if a.depuis is not None else ()),
                               *(("projet",) if a.projet is not None else ()),
                               *(("questions",) if a.questions is not None else ()),
                               *(("retirer",) if a.retirer is not None else ()),
                               *(("reportee",) if a.reportee is not None else ()))
                   if n not in permis]
        if en_trop or courte:
            p.error(f"--{brouillons[0].replace('_', '-')} ne va pas avec "
                    + (", ".join("--" + n.replace("_", "-") for n in en_trop) or "la forme courte")
                    + " : rien n'est fait")
    gestes = [x for x in (a.depuis is not None and not brouillons, courte, a.retirer is not None,
                          a.reportee is not None, bool(brouillons)) if x]
    if len(gestes) > 1:
        p.error("un geste à la fois : --depuis, la forme courte, --retirer, --reportee, ou un geste de brouillon")
    if a.questions and a.retirer is None and a.reportee is None:
        p.error("--questions va avec --retirer ou --reportee")
    try:
        if brouillons:
            les_brouillons(a, p)
        elif a.depuis is not None or courte:
            questions = lire_le_formulaire(a.depuis) if a.depuis is not None else la_forme_courte(a, p)
            f = appeler("POST", "/questions", {"questions": questions, **_session()})
            ids = ", ".join(f"Q{q['id']}" for q in f["questions"])
            print(f"  ✅ formulaire #{f['id']} posé ({ids}) — l'owner le voit dans son interface ; "
                  "sa réponse reviendra par un signal, citée telle quelle. Continue ton travail.")
        elif a.retirer is not None:
            corps = {**_session()}
            if a.questions:
                corps["questions"] = _liste(a.questions)
            f = appeler("POST", f"/questions/{a.retirer}/retirer", corps)
            print(f"  ✅ formulaire #{f['id']} : ses questions ouvertes retirées")
        elif a.reportee is not None:
            corps = {**_session()}
            if a.questions:
                corps["questions"] = _liste(a.questions)
            f = appeler("POST", f"/questions/{a.reportee}/reportee", corps)
            print(f"  ✅ formulaire #{f['id']} : le tranché est noté reporté dans la fiche")
        else:
            chemin = "/questions?recents=10" + (f"&projet={urllib.request.quote(a.projet)}" if a.projet else "")
            etat = appeler("GET", chemin)
            if not etat.get("presente", True):
                print("  la base de cette instance n'a pas encore les questions (tables à créer)")
                return 0
            if not etat["formulaires"]:
                print("  aucune question")
            for f in etat["formulaires"]:
                print(_formulaire(f))
    except Refus as exc:
        print(f"  ❌ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
