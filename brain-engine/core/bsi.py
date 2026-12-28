"""BSI — claims, locks et signaux. La sixième capacité du CORE. [BRAIN-042]

Rapatrié de `scripts/bsi-claim.sh` le 06/09 : 440 lignes de shell dont l'essentiel
est du métier noyé dans une interface en ligne de commande. **Le CORE porte le
métier, la CLI devient une porte** — c'est le sens de, « un binaire,
plusieurs portes ».

Une session EST un claim. Le claim dit qui travaille, sur quoi, depuis quand, et
il est la seule chose qui empêche deux sessions d'écrire au même endroit sans le
savoir.

── Les quatre règles, et ce qu'elles ont coûté d'apprendre ─────────────────

**1. Un identifiant se valide.** `args[0]` était pris sans être regardé : un
appel mal analysé enregistrait un claim sous le nom de son option. La table en
porte deux — `--type` et `pilote` — et pour chacun la session réelle n'a jamais
existé sous son nom.

**2. Le temps se compte en UTC, des deux côtés.** `NOW()` rendait l'heure locale
quand `opened_at` est écrit en UTC : l'âge était surestimé du décalage — 2 h en
CEST. Une session de 2 h 01 était déclarée périmée sous un TTL de 4 h, et le
claim se fermait sous les pieds de qui travaillait dedans (22/08).

**3. On mesure depuis l'EXPIRATION, pas depuis l'ouverture.** L'âge depuis
l'ouverture ne peut que grandir : dix claims vivants ont été fermés en
« stale-auto-closed », de 9,6 h à 76,8 h, tous de type `pilote` — c'étaient des
sessions longues, pas des oublis.

**4. La session naît avec le claim.** Rien ne planifiait la dérivation : la
table `sessions` ne se remplissait qu'à la main, et le contrôle « registres en
base » rougissait à chaque boot sur un état sain.

── Les signaux — lus ici depuis le 28/10 ───────────────────────────────────

Un signal est un message d'une session à une autre (ou à une instance), écrit dans
la base de celui qui l'émet. Jusqu'au 28/10, seul `bsi-signal.sh` savait les lire,
par du SQL écrit à la main : une route HTTP aurait été une deuxième copie de la
même règle. Le CORE porte la lecture, et la règle de l'**orphelin** avec elle :
un signal en attente, adressé à une session qu'aucun claim ouvert ne porte, ne sera
plus jamais relevé. On le montre, on ne l'accuse pas — c'est à un humain de dire
qu'il en fait quelque chose. L'émission et l'accusé restent au script, pour l'instant.

── Ce que ce module ne fait pas ────────────────────────────────────────────

Il ne connaît **aucun chemin**, ne lit **aucun environnement**, et n'ouvre
**aucune connexion** : il reçoit un `Depot`. C'est ce qui le rend testable sur
une base jetable — l'ancien script ne l'était pas.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from core.persistance import DOLT, Depot, IssueInconnue, ValidationRefusee

log = logging.getLogger("myeline.bsi")

# Ce que cette brique possède. Un module retiré doit emporter ses tables —
# c'est la condition pour qu'un fork puisse n'en installer qu'une partie.
TABLES = frozenset({"claims", "claims_archive", "claim_fermetures", "locks", "signals", "signal_etats",
                    "signal_cles"})

SESS_ID = re.compile(r"^sess-[0-9A-Za-z][\w.-]*$")
TTL_HEURES = 4
ETATS_SIGNAL = ("pending", "delivered", "archived")
# Ce qu'une session dit d'un signal : vu (annoncé par son hook ou son guetteur), en
# cours (pris, avec un lien), traité (l'accusé). Chacun avec qui et quand, dans `signal_etats` —
# une table à part : le schéma sait en ajouter une chez chaque instance, pas une colonne.
SUIVIS = ("vu", "en_cours", "traite")
TYPES_SIGNAL = ("READY_FOR_REVIEW", "REVIEWED", "BLOCKED_ON", "HANDOFF", "CHECKPOINT", "INFO")
# Un destinataire est une instance (`prod@desktop`) ou une session (`sess-…`) : la forme
# que `bsi-signal.sh` accepte déjà, rien de plus large.
DESTINATAIRE = re.compile(r"^[A-Za-z0-9._@-]+$")


class IdentifiantInvalide(ValueError):
    """Un claim ouvert sous le nom d'une option n'appartient à personne."""


def en_utc(valeur) -> datetime | None:
    """Une date, quelle que soit la forme que le backend lui donne.

    ⚠️ **Dolt rend des `datetime`, SQLite des chaînes.** Supposer l'un des deux
    a coûté 43 claims fermés avec 43 durées nulles — un `TypeError` avalé par un
    `except: pass` (22/08). J'avais documenté le piège dans `BSI.ferme()` et je
    suis retombé dedans en écrivant `Verrou.expire`, le 06/09.

    D'où cette fonction : une seule conversion, appelée partout. Une leçon écrite
    à un endroit ne protège pas les autres.
    """
    if valeur is None:
        return None
    if not isinstance(valeur, datetime):
        try:
            valeur = datetime.strptime(str(valeur)[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    return valeur.replace(tzinfo=timezone.utc) if valeur.tzinfo is None else valeur


class ConflitDeVerrou(RuntimeError):
    """Un fichier est déjà tenu par quelqu'un d'autre."""

    def __init__(self, chemin: str, detenteur: str, expire_le) -> None:
        self.chemin, self.detenteur, self.expire_le = chemin, detenteur, expire_le
        super().__init__(
            f"« {chemin} » est tenu par {detenteur} jusqu'à {expire_le}")


class ConflitDeScope(RuntimeError):
    """Deux sessions se disputent la même zone."""

    def __init__(self, existant: str, scope_existant: str, demande: str) -> None:
        self.existant, self.scope_existant, self.demande = existant, scope_existant, demande
        super().__init__(
            f"zone kernel verrouillée par « {existant} » (scope {scope_existant}) — "
            f"fermer ce claim avant d'ouvrir « {demande} »")


class IdentifiantDejaUtilise(RuntimeError):
    """Rouvrir un identifiant qu'un claim FERMÉ porte déjà —.

    `REPLACE INTO` écrasait la ligne fermée sans un mot : son résultat, sa
    durée, son historique disparaissaient. On refuse : une session qui
    continue le travail d'une autre ouvre un NOUVEL identifiant, avec
    `--parent` vers l'ancien () — la filiation se lit, rien ne
    s'efface.

    Pas de « reprise qui archive » : l'ancienne ligne en `claims_archive`,
    puis la nouvelle qui y arrive à son tour, et la conciergerie (qui refuse
    les doublons de `sess_id` entre les deux tables) se bloquerait.
    """

    def __init__(self, sess_id: str, ferme_le: str | None, archive: bool) -> None:
        self.sess_id, self.ferme_le, self.archive = sess_id, ferme_le, archive
        ou = "archivé" if archive else f"fermé le {ferme_le or '?'}"
        super().__init__(
            f"identifiant déjà utilisé : {sess_id} ({ou}) — en choisir un autre ; "
            f"pour continuer ce travail, l'ouvrir avec --parent {sess_id}")


class ClaimDUneAutreSession(RuntimeError):
    """Fermer le claim qu'une AUTRE session a ouvert —, BRAIN-077.

    Le 26/09, une session a fermé le claim d'une autre en relisant un fichier
    commun à toute la machine (`~/.claude/session-role`). La fermeture a réussi
    et rien n'a crié : l'autre session a continué sans claim, invisible.
    """

    def __init__(self, sess_id: str, sienne: str, demandeur: str) -> None:
        self.sess_id, self.sienne, self.demandeur = sess_id, sienne, demandeur
        super().__init__(
            f"{sess_id} appartient à la session {sienne}, pas à {demandeur}")


# ── La fermeture d'un claim, un fait écrit une fois — ──────────────

FERME, DEJA_FERME, ETAT_INCOMPATIBLE, ABSENT = "ferme", "deja_ferme", "etat_incompatible", "absent"
ENCORE_ACTIF = "encore_actif"
_NON_DIT = object()

# Ce qu'une fin de session écrit avec son état. Ni `status`, ni `closed_at`, ni `duration_min` :
# la fonction les fixe, l'appelant ne les choisit pas.
CHAMPS_DE_FIN = ("result", "energy", "intention", "tags", "deliverables", "health_score",
                 "context_at_close", "result_status", "result_json", "mode")


@dataclass(frozen=True)
class Fermeture:
    """Ce que `BSI.fermer` rend : l'issue, et ce qu'une RELECTURE de la base montre.

    `issue` : `ferme` (CETTE tentative a fermé), `deja_ferme` (la relecture établit `closed`,
    par une autre), `etat_incompatible` (ni ouvert ni fermé : rien n'est écrit), `absent`,
    `encore_actif` (un claim qu'on fermait parce qu'il était périmé, et qui a donné signe de
    vie depuis : rien n'est écrit).
    `auteur` : le claim agissant inscrit avec la fermeture ; `None` si aucune ligne ne le dit
    (un claim fermé avant la table, ou par un écrivain sans identité). `inscrite` : une ligne
    de fermeture existe."""
    issue: str
    sess_id: str
    etat: str | None = None
    ferme_le: object = None
    resultat: str | None = None
    duree_min: int | None = None
    auteur: str | None = None
    inscrite: bool = False
    geste: str | None = None


class EntreeRefusee(ValueError):
    """La base a refusé ce qu'on voulait écrire (une valeur trop longue) : tout est annulé,
    le claim reste ouvert. Une entrée invalide, pas une panne."""


class IncidentDeFermeture(RuntimeError):
    """La fermeture n'a pas d'issue PROUVÉE. `rien_ecrit` : vrai si c'est certain (rejouable) ;
    faux si l'on ne sait pas — relire avant tout rejeu. Jamais une issue devinée."""

    def __init__(self, sess_id: str, message: str, *, rien_ecrit: bool) -> None:
        self.sess_id, self.rien_ecrit = sess_id, rien_ecrit
        super().__init__(
            f"fermeture de {sess_id} : {message} — "
            + ("rien n'est écrit" if rien_ecrit else "écrite ou non, relire avant de rejouer"))


# ── L'accusé d'un signal sur Dolt : un verrou nommé, commun aux deux moteurs ──
# Le nom EXACT que prend le moteur Rust (`ranvier.ack.<sig_id>`, convenu avec son pilote) : deux
# moteurs sur un même serveur Dolt se sérialisent par lui. Le changer d'un côté seul rouvre la
# course entre moteurs.
VERROU_DE_L_ACCUSE = "ranvier.ack."


class AccuseOccupe(RuntimeError):
    """Le verrou de l'accusé de CE signal n'a pas été obtenu (Dolt) : cet appel n'a rien écrit.

    `tenu` : vrai SEULEMENT si le serveur a répondu 0 — un autre tient le verrou, c'est certain,
    et la porte peut le dire (`issue: occupe`, convenu entre les deux moteurs et tranché par
    l'owner). Faux quand il a répondu NULL, autre chose ou rien : on ne sait pas
    pourquoi le verrou manque, et rien ne permet de dire qu'un autre traite le signal. Dans les
    deux cas, à l'appelant de relever avant de rejouer."""
    rien_ecrit = True

    def __init__(self, sig_id: str, *, tenu: bool = False) -> None:
        self.sig_id, self.tenu = sig_id, tenu is True
        super().__init__(f"accusé de {sig_id} : verrou "
                         + ("tenu par un autre appel" if self.tenu else "non obtenu, cause inconnue")
                         + " — cet appel n'a rien écrit")


# ── La publication d'un signal sous une clé ──────────────────────────
PUBLIE, DEJA_PUBLIE, CONFLIT = "publie", "deja_publie", "conflit"
GARANTIE_CLE, GARANTIE_AUCUNE = "cle", "aucune"
CLE_MAX = 128


@dataclass(frozen=True)
class Publication:
    """Ce qu'un envoi a FAIT, prouvé par une relecture. `publie` : cet envoi a créé le signal.
    `deja_publie` : la clé tenait déjà le même contenu — rien n'est créé, `sig_id` est celui du
    signal d'origine, rendu dans son état d'aujourd'hui. `conflit` : la clé tient un AUTRE
    contenu — rien n'est créé, et rien du signal qu'elle tient n'est rendu. `garantie` : `cle`
    si le rejeu du même envoi ne créera rien, `aucune` pour un envoi sans clé."""
    issue: str
    sig_id: str | None = None
    garantie: str = GARANTIE_AUCUNE
    signal: "Signal | None" = None
    geste: str | None = None


class CleInvalide(ValueError):
    """La clé reçue n'en est pas une : vide, blanche, pas un texte, ou trop longue. Une clé
    ABSENTE n'est pas invalide — c'est un envoi sans garantie."""


class CapaciteAbsente(RuntimeError):
    """Une clé est donnée et cette base ne sait pas la tenir (pas de `signal_cles`). Refusé :
    publier « sans garantie » ce que l'appelant a demandé de garantir serait lui mentir."""


class IncidentDePublication(RuntimeError):
    """La publication n'a pas d'issue PROUVÉE. `rien_ecrit` : vrai si c'est certain (rejouable
    avec la même clé) ; faux si l'on ne sait pas — rejouer AVEC LA MÊME CLÉ le dira."""

    def __init__(self, message: str, *, rien_ecrit: bool) -> None:
        self.rien_ecrit = rien_ecrit
        super().__init__(
            f"publication : {message} — "
            + ("rien n'est écrit" if rien_ecrit else "écrite ou non, rejouer avec la même clé le dira"))


def empreinte_de_cle(cle: str) -> str:
    """Ce qu'on garde d'une clé : son empreinte, à l'octet près — jamais la clé."""
    return hashlib.sha256(cle.encode("utf-8")).hexdigest()


def empreinte_du_contenu(de: str | None, pour: str, type_: str, projet: str | None, payload: str) -> str:
    """Ce qui fait « le même envoi » : les CINQ champs, l'émetteur établi compris, en une liste
    JSON — pas une concaténation, où « a|b » + « c » vaudrait « a » + « b|c ». Le message tel
    que publié, rien de rogné."""
    return hashlib.sha256(json.dumps([de, pour, type_, projet, payload], ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def empreinte_du_rappel(origine: str, mot: str, de: str | None) -> str:
    """Ce qui fait « le même rappel » : la nature du geste, le signal rappelé, le mot rogné et
    l'émetteur établi — QUATRE éléments, le premier étant la chaîne « rappel ». Une émission
    ordinaire garde cinq éléments (`empreinte_du_contenu`) : deux listes de longueurs différentes
    n'ont jamais la même écriture, donc la clé d'un rappel présentée par une émission — ou
    l'inverse — est un conflit par construction, même à texte identique. La forme est commune aux
    deux moteurs (`contrat/formes.yml`, `partage_dans_le_meme_stockage.rappel_d_un_signal`) : une
    clé posée par l'un se relit par l'autre. Rien de DÉRIVÉ de l'origine n'y entre."""
    return hashlib.sha256(json.dumps(["rappel", origine, mot, de], ensure_ascii=False,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


# Les caractères que les deux moteurs retirent aux BORDS du mot d'un rappel et du message cité —
# les vingt-neuf que `str.strip` reconnaît, écrits ici pour que la convention ne dépende pas d'une
# version de Python (`contrat/formes.yml`, `caracteres_de_bord`). Un essai les compare à `str.strip`.
BORDS_D_UN_RAPPEL = ("\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0\u1680"
                     "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
                     "\u2028\u2029\u202f\u205f\u3000")
MOT_D_UN_RAPPEL_MAX = 500
CITATION_D_UN_RAPPEL_MAX = 300


class MotDeRappelRefuse(ValueError):
    """Le mot d'un rappel n'est pas recevable — jugé AVANT toute écriture : rien n'est publié."""


def mot_d_un_rappel(mot) -> str:
    """Le mot tel qu'il entre dans l'intention et dans le texte : absent ou `None`, la chaîne
    vide ; un autre type qu'un texte, refusé ; sinon rogné de ses bords, puis borné — une seule
    ligne (aucun U+000A), 500 points de code au plus."""
    if mot is None:
        return ""
    if not isinstance(mot, str):
        raise MotDeRappelRefuse("mot : un texte, ou rien")
    mot = mot.strip(BORDS_D_UN_RAPPEL)
    if "\n" in mot or len(mot) > MOT_D_UN_RAPPEL_MAX:
        raise MotDeRappelRefuse(f"mot : une ligne, {MOT_D_UN_RAPPEL_MAX} caractères au plus")
    return mot


def texte_d_un_rappel(origine: str, mot: str, message: str | None) -> str:
    """Le message d'un rappel, à l'octet, commun aux deux moteurs (`texte_du_rappel`) :
    « ↻ rappel de {id} : à reprendre » ; puis, mot non vide, U+0020 U+2014 U+0020 et le mot ;
    puis, message d'origine rogné non vide, U+000A « > » U+0020 et ce message rogné PUIS aplati
    (seul U+000A devient U+0020), coupé à 300 points de code, suivi de U+2026 s'il en dépassait 300."""
    texte = f"\u21bb rappel de {origine} : à reprendre" + (f" \u2014 {mot}" if mot else "")
    cite = (message or "").strip(BORDS_D_UN_RAPPEL).replace("\n", " ")
    if cite:
        texte += "\n> " + cite[:CITATION_D_UN_RAPPEL_MAX] + ("\u2026" if len(cite) > CITATION_D_UN_RAPPEL_MAX else "")
    return texte


class _Devancee(Exception):
    """L'écriture n'a touché aucune ligne : le bloc s'annule, l'issue se relit."""


@dataclass
class Verrou:
    """Un verrou sur UN fichier — là où le claim porte sur un scope.

    Les deux sont complémentaires : le claim dit « je travaille sur ce
    périmètre », le verrou dit « n'écrivez pas ce fichier maintenant ».
    """
    chemin: str
    detenteur: str
    pris_le: datetime | None = None
    expire_le: datetime | None = None
    ttl_min: int = 30

    @property
    def expire(self) -> bool:
        fin = en_utc(self.expire_le)
        return True if fin is None else datetime.now(timezone.utc) >= fin


# La frontière d'un verrou, en SQL — la même que `Verrou.expire` en Python :
# actif tant que l'horloge n'a pas ATTEINT `expires_at`, expiré dès qu'elle y est.
# Le CORE dit la règle ; l'instance écrit (et commite) avec elle — la frontière
# de `POST /bsi/claims`. Les routes, `file-lock.sh` et la conciergerie les
# importent d'ici.
VERROU_ACTIF = "UTC_TIMESTAMP() < expires_at"
VERROU_EXPIRE = "UTC_TIMESTAMP() >= expires_at"


@dataclass
class Claim:
    sess_id: str
    scope: str
    type: str
    zone: str
    ouvert_le: datetime | None = None
    expire_le: datetime | None = None
    projet: str | None = None
    # La session d'agent qui porte le claim (`CLAUDE_CODE_SESSION_ID` pour Claude
    # Code). `None` : claim ancien, base sans la colonne, ou ouvert hors agent.
    agent_session: str | None = None
    # L'outil d'où la session est lancée (`claude-code`, `codex`…). `None` : claim ancien,
    # base sans la colonne, ou ouvert hors agent. Ce qu'on attend d'une session en dépend
    # (un guetteur, des gardes) : le deviner à son identifiant serait deviner.
    client: str | None = None

    @property
    def age_heures(self) -> float | None:
        ouvert = en_utc(self.ouvert_le)
        if ouvert is None:
            return None
        return (datetime.now(timezone.utc) - ouvert).total_seconds() / 3600


@dataclass(frozen=True)
class Suivi:
    """Ce qu'une session a dit d'un signal : `vu`, `en_cours` (avec un lien), `traite`."""
    etat: str
    par: str
    quand: datetime | None = None
    lien: str | None = None


@dataclass
class Signal:
    """Un message d'une session à une autre — ou à une instance (`prod@desktop`)."""
    sig_id: str
    de: str | None
    pour: str
    type: str
    projet: str | None = None
    message: str | None = None
    etat: str = "pending"
    cree_le: datetime | None = None
    livre_le: datetime | None = None
    # En attente, adressé à une SESSION qu'aucun claim ouvert ne porte : personne ne le
    # relèvera. Une instance n'est jamais orpheline — elle survit à ses sessions.
    orphelin: bool = False
    # Qui l'a vu, pris, traité, et quand — du plus ancien au plus récent. Vide sur une base
    # qui n'a pas encore `signal_etats`.
    suivis: tuple[Suivi, ...] = ()
    # Adressé à un claim fermé, dont la même session d'agent a rouvert un claim : celui-ci le
    # relève. Le signal n'est alors pas orphelin.
    repris_par: str | None = None


def cle_d_anciennete(claim) -> tuple:
    """L'ordre « du plus ancien au plus récent » des claims d'une session, le MÊME partout où
    l'on désigne « le sien » (l'auteur d'un geste, le claim qui attend un guetteur) : l'instant
    d'ouverture, puis l'identifiant. Un claim sans date lisible passe après les autres.
    Accepte un `Claim` ou une ligne (`sess_id`, `opened_at`). Pur."""
    ligne = claim if isinstance(claim, dict) else {"sess_id": claim.sess_id, "opened_at": claim.ouvert_le}
    instant = _instant(ligne.get("opened_at"))
    return (instant is None, instant or datetime.max.replace(tzinfo=timezone.utc), str(ligne.get("sess_id") or ""))


def _instant(valeur) -> datetime | None:
    """Une date qu'un APPELANT dit, ou que la base rend, comme un instant UTC à la seconde —
    `None` si rien n'est lisible. Le texte est lu EN ENTIER et strictement (espace ou « T »,
    « Z », un décalage) : `en_utc` le tronque à dix-neuf caractères avant de lire le fuseau,
    et « 08:00:00+02:00 » y devenait 08:00 UTC — deux heures de faux, assez pour fermer un
    claim vivant ou en épargner un mort (relevé en relecture). Pur."""
    if valeur is None:
        return None
    if not isinstance(valeur, datetime):
        try:
            valeur = datetime.fromisoformat(str(valeur).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if valeur.tzinfo is None:
        valeur = valeur.replace(tzinfo=timezone.utc)
    try:
        return valeur.astimezone(timezone.utc).replace(microsecond=0)
    except OverflowError:
        # Aux bords du calendrier (an 1 à +01:00, an 9999 à -01:00), ramener en UTC sort des
        # dates que Python sait écrire : une date qu'on ne peut pas ranger est illisible, pas
        # une panne — le tri la met après les autres (relevé en relecture).
        return None


def _meme_echeance(tenue, dite) -> bool:
    """L'échéance que la base garde est-elle celle que l'appelant dit avoir lue ? Nulle des deux
    côtés, ou le même instant. Une échéance gardée mais ILLISIBLE n'est égale à rien — surtout
    pas à « nulle » : `_instant` rend `None` pour les deux, et un texte illisible passait pour
    une absence d'échéance (relevé en relecture). Pur."""
    if tenue is None or dite is None:
        return tenue is None and dite is None
    a, b = _instant(tenue), _instant(dite)
    return a is not None and a == b


def _refus_dit(champs: dict) -> str:
    """Ce qu'on dit d'une valeur que la base refuse : les champs envoyés et leurs longueurs —
    RIEN du message de la base, qui recopie la valeur. Masquer ne suffisait pas : Dolt 2.5.1
    cite la valeur sans guillemets fiables, une apostrophe dans le texte coupait le masque
    (mesuré en relecture). L'erreur d'origine reste chaînée, pour le journal. Pur."""
    tailles = ", ".join(f"{k} : {len(v)} caractères" for k, v in sorted(champs.items())
                        if isinstance(v, str))
    return f"la base refuse une valeur envoyée ({tailles or 'aucun texte'}) — rien n'est écrit"


def _est_un_refus_de_valeur(exc: BaseException) -> bool:
    """La base a-t-elle refusé la VALEUR (trop longue, contrainte) — et non manqué de répondre ?
    Lu sur le nom de la classe : `DataError` et `IntegrityError` existent sous ce nom dans
    sqlite3 comme dans pymysql, et le CORE n'importe ni l'un ni l'autre ici. Pur."""
    if any(c.__name__ in ("DataError", "IntegrityError") for c in type(exc).__mro__):
        return True
    # Dolt dit une valeur trop longue par une `OperationalError` 1105, son code fourre-tout
    # (mesuré sur Dolt 2.5.1 en relecture : « string '…' is too large for column
    # 'result' »). On reconnaît la PHRASE, jamais le code : un 1105 est aussi une panne.
    return bool(re.search(r"is too large for column|Data too long for column", str(exc)))


def valide(sess_id: str) -> str:
    """L'identifiant, ou rien. Le doute refuse plutôt que d'écrire n'importe quoi."""
    if SESS_ID.match(sess_id):
        return sess_id
    raise IdentifiantInvalide(
        f"identifiant invalide : {sess_id!r} — attendu sess-<AAAAMMJJ>-<HHMM>-<slug>")


def autre_session(sienne: str | None, par: str | None) -> bool:
    """Le claim appartient-il à une AUTRE session que celle qui demande ? — BRAIN-077

    Vrai seulement entre deux identités CONNUES et DIFFÉRENTES. Sans demandeur
    (shell humain, cron, `close-stale`) ou sur un claim sans identité, faux :
    le refus ne doit jamais bloquer un geste légitime, sinon on apprend à le
    contourner.

    Fonction pure, et exportée : la route HTTP de fermeture écrit elle-même et
    n'appelle pas `ferme()`. Sans ce partage, la règle existerait en deux
    exemplaires — deux portes, une règle en double, qui dérive.
    """
    return bool(par and sienne and sienne != par)


def projet_depuis_scope(scope: str, projet: str | None = None) -> str | None:
    """Le projet, déclaré ou déduit du scope. Jamais deviné au-delà.

    Le scope suit `<type>/<projet>[/detail]` ou `<projet>/<detail>`. Hors de ces
    formes on rend `None` : un scope en texte libre ne nomme pas un projet, et
    en fabriquer un remplirait la table de faux noms.
    """
    if projet:
        return projet
    if "/" not in scope:
        return None
    parts = scope.split("/")
    connus = ("work", "brain", "explore", "pilote", "chill", "learning")
    if parts[0] in connus and len(parts) > 1:
        candidat = parts[1].strip()
    elif parts[0] not in connus and " " not in parts[0]:
        candidat = parts[0].strip()
    else:
        return None
    return candidat if candidat and len(candidat) < 30 else None


class BSI:
    """Les claims, posés sur un dépôt."""

    def __init__(self, depot: Depot, ouverts_du_reseau=None) -> None:
        """`ouverts_du_reseau` : une fonction sans argument qui rend les lignes
        des claims ouverts de TOUT le réseau (mêmes colonnes que `ouverts()`),
        quand l'instance en connaît plusieurs — BRAIN-078 : le laptop écrit sur
        sa branche de la base du fixe. Le CORE ne sait rien des branches ;
        l'instance lui dit où regarder. Elle ne sert qu'au VERROU
        (`recouvrements`, `conflit`, donc `ouvre`) : `ouverts()` et ce qui en
        dépend (la fermeture de ses propres claims) restent sur ce dépôt.
        """
        self.depot = depot
        self._porte_identite: bool | None = None
        self._porte_client: bool | None = None
        self._ouverts_du_reseau = ouverts_du_reseau

    @property
    def porte_identite(self) -> bool:
        """La base sait-elle quelle session porte un claim ? — BRAIN-077

        `False` sur une base qui n'a pas encore la colonne `agent_session` : le
        BSI s'y comporte exactement comme avant. Mais l'appelant doit pouvoir le
        DIRE — une identité transmise et silencieusement jetée ressemblerait à
        une identité enregistrée. Demandé une fois par instance.
        """
        if self._porte_identite is None:
            self._porte_identite = self.depot.colonne_existe("claims", "agent_session")
        return self._porte_identite

    @property
    def porte_client(self) -> bool:
        """La base sait-elle depuis quel outil un claim est ouvert ? —

        La même règle que `porte_identite` : `False` sur une base sans la colonne `client`,
        où le BSI se comporte comme avant — et l'appelant peut le DIRE."""
        if self._porte_client is None:
            self._porte_client = self.depot.colonne_existe("claims", "client")
        return self._porte_client

    # ── lecture ─────────────────────────────────────────────────────────────

    @staticmethod
    def _claim(r: dict) -> Claim:
        return Claim(r["sess_id"], r["scope"], r["type"], r.get("zone") or "project",
                     r.get("opened_at"), r.get("expires_at"), r.get("project"),
                     r.get("agent_session"), r.get("client"))

    def ouverts(self) -> list[Claim]:
        identite = ", agent_session" if self.porte_identite else ""
        client = ", client" if self.porte_client else ""
        return [self._claim(r)
                for r in self.depot.query(
                    "SELECT sess_id, scope, type, zone, opened_at, expires_at, project"
                    f"{identite}{client} FROM claims WHERE status = 'open' ORDER BY opened_at")]

    def _ouverts_pour_le_verrou(self) -> list[Claim]:
        """Les claims qui peuvent bloquer : ceux du réseau si l'instance le
        connaît, sinon ceux de ce dépôt. Deux machines ne doivent pas ouvrir le
        même scope noyau parce que chacune ne regardait que sa base."""
        if self._ouverts_du_reseau is None:
            return self.ouverts()
        return [self._claim(r) for r in self._ouverts_du_reseau()]

    def de_la_session(self, agent_session: str) -> list[Claim]:
        """Les claims ouverts que CETTE session d'agent porte — BRAIN-077.

        Une liste et pas un claim : rien n'empêche une session d'en ouvrir deux,
        et choisir à la place de l'appelant serait deviner. Vide si la base ne
        porte pas l'identité — l'appelant le sait par `porte_identite`.
        """
        if not agent_session:
            return []
        return [c for c in self.ouverts() if c.agent_session == agent_session]

    def rattache(self, anciennes: list[str], nouvelle: str) -> list[str]:
        """Les claims ouverts portés par une identité ANCIENNE passent à la
        nouvelle. Rend leurs `sess_id` — vide si rien n'a bougé.

        Une session d'agent peut changer d'identité sans cesser d'être la même :
        parquée puis reprise dans un autre processus, elle en reçoit une neuve.
        Son claim porte alors l'ancienne, et devient « celui d'une autre
        session » — `close` sans argument ne le trouve plus, `close <id>` est
        refusé. Observé le 27/09 après un compactage.

        Le CORE ne sait pas QUI est l'ancienne identité : c'est à l'appelant de
        le PROUVER (une filiation écrite par l'agent), jamais de le deviner. Il
        garantit seulement de ne toucher qu'aux claims OUVERTS, et qu'à ceux-là.
        """
        if not self.porte_identite or not nouvelle:
            return []
        anciennes = [a for a in anciennes if a and a != nouvelle]
        if not anciennes:
            return []
        marques = ", ".join(["%s"] * len(anciennes))
        lus = self.depot.query(
            f"SELECT sess_id, agent_session, expires_at, ttl_hours FROM claims WHERE status = 'open' "
            f"AND agent_session IN ({marques}) ORDER BY opened_at", tuple(anciennes))
        deplaces = []
        for r in lus:
            # Un rattachement est un signe de vie, et il écrit l'ÉCHÉANCE avec l'identité —
            # exprès. La fermeture écrit cette colonne aussi : sur Dolt, un rattachement validé
            # pendant une fermeture n'écrivait qu'`agent_session`, fusionnait sans conflit, et
            # l'ancienne identité fermait le claim du nouveau titulaire (mesuré en
            # relecture sur un Dolt jetable, 24/12). Deux valeurs différentes dans la même
            # colonne : conflit. L'échéance ne recule jamais (une durée choisie tient) et
            # CHANGE toujours — au moins d'une seconde — sinon Dolt n'y verrait aucune écriture.
            #
            # Ce qui a été LU est dans l'écriture : l'ancien titulaire exact et l'échéance
            # (nulle comprise). Entre la lecture et l'écriture, un tiers a pu prendre le claim,
            # une prolongation le porter plus loin, une fermeture passer — sans cette garde on
            # écrasait le tiers, on ramenait l'échéance en arrière, et on rendait pour déplacé
            # un claim qu'on n'avait pas touché (trois bancs d'une relecture). Zéro ligne :
            # on RELIT, et on ne recommence que si le claim est encore ouvert sous une
            # identité ancienne. Une fois.
            for _essai in range(2):
                maintenant = datetime.now(timezone.utc).replace(microsecond=0)
                echeance = maintenant + timedelta(hours=int(r.get("ttl_hours") or TTL_HEURES))
                tenue = _instant(r.get("expires_at"))
                if tenue is not None and tenue >= echeance:
                    echeance = tenue + timedelta(seconds=1)
                garde, bornes = ((" AND expires_at IS NULL", ()) if r.get("expires_at") is None
                                 else (" AND expires_at = %s", (r["expires_at"],)))
                touchees = self.depot.execute(
                    "UPDATE claims SET agent_session = %s, expires_at = %s "
                    "WHERE sess_id = %s AND status = 'open' AND agent_session = %s" + garde,
                    (nouvelle, echeance.strftime("%Y-%m-%d %H:%M:%S"), r["sess_id"],
                     r["agent_session"]) + bornes)
                if touchees == 1:
                    deplaces.append(r["sess_id"])
                    break
                r = self.depot.query_one(
                    f"SELECT sess_id, agent_session, expires_at, ttl_hours FROM claims WHERE "
                    f"sess_id = %s AND status = 'open' AND agent_session IN ({marques})",
                    (r["sess_id"],) + tuple(anciennes))
                if r is None:
                    break
        return deplaces

    def deja_utilise(self, sess_id: str) -> IdentifiantDejaUtilise | None:
        """Le refus, si un claim FERMÉ ou archivé porte déjà cet identifiant.

        Un claim OUVERT n'est pas « déjà utilisé » : le rouvrir rend le même
        claim, sans rien écrire. La route HTTP et le repli du script posent la
        même question ici — une règle, un endroit. `claims_archive` peut
        manquer (base de test, repli SQLite) : on la demande d'abord.
        """
        sess_id = valide(sess_id)
        # `SELECT *` : une base plus ancienne peut ne pas avoir `closed_at`, et une
        # requête qui nomme une colonne absente casserait l'ouverture entière.
        ligne = self.depot.query_one("SELECT * FROM claims WHERE sess_id = %s", (sess_id,))
        if ligne is not None:
            if ligne.get("status") == "open":
                return None
            ferme = ligne.get("closed_at")
            return IdentifiantDejaUtilise(sess_id, str(ferme) if ferme else None, False)
        if self.depot.table_existe("claims_archive") and self.depot.query_one(
                "SELECT sess_id FROM claims_archive WHERE sess_id = %s", (sess_id,)):
            return IdentifiantDejaUtilise(sess_id, None, True)
        return None

    def est_ouvert(self, sess_id: str) -> bool:
        return self.depot.query_one(
            "SELECT sess_id FROM claims WHERE sess_id = %s AND status = 'open'",
            (valide(sess_id),)) is not None

    def perimes(self, heures_min: int | None = None) -> list[Claim]:
        """Les claims dont l'expiration est dépassée.

        Le seuil porte sur le temps écoulé DEPUIS L'EXPIRATION, pas depuis
        l'ouverture : une session longue n'est pas un oubli.
        """
        seuil = "0" if heures_min is None else str(int(heures_min))
        return [Claim(r["sess_id"], r["scope"], r["type"], r.get("zone") or "project",
                      r.get("opened_at"), r.get("expires_at"), r.get("project"))
                for r in self.depot.query(
                    "SELECT sess_id, scope, type, zone, opened_at, expires_at, project "
                    "FROM claims WHERE status = 'open' AND expires_at IS NOT NULL "
                    f"AND TIMESTAMPDIFF(HOUR, expires_at, UTC_TIMESTAMP()) >= {seuil} "
                    "ORDER BY expires_at")]

    # ── conflits ────────────────────────────────────────────────────────────

    def recouvrements(self, scope: str) -> list[Claim]:
        """Tous les claims ouverts dont le scope recouvre `scope`.

        Distinct de `conflit()` : celui-ci répond « qui BLOQUE », celui-là
        « qui SE CHEVAUCHE ». Hors zone `kernel`, un recouvrement ne bloque
        pas — mais il mérite d'être dit, et jusqu'au 11/09 seule une des deux
        portes le disait.

        `scripts/bsi-claim.sh` affichait « ⚠️ SCOPE OVERLAP détecté » avec les
        deux identifiants ; la route HTTP, qui n'avait que `conflit()`, se
        taisait. Basculer le script sur la route aurait donc **perdu
        l'avertissement** — une perte qu'aucune comparaison d'écritures ne
        montre, puisque les deux écrivent la même ligne.

        Le CORE dit ce qui se recouvre ; l'appelant décide s'il bloque, avertit
        ou se tait. C'est la même frontière que partout ailleurs.
        """
        return [claim for claim in self._ouverts_pour_le_verrou()
                if scope.startswith(claim.scope) or claim.scope.startswith(scope)]

    def conflit(self, scope: str, zone: str = "project") -> Claim | None:
        """Le claim qui bloque, s'il y en a un.

        Un recouvrement de scope en zone `kernel` bloque ; ailleurs il se
        signale et laisse passer — deux sessions peuvent travailler en
        parallèle sur des projets disjoints. Ce qui se signale sans bloquer est
        rendu par `recouvrements()`.
        """
        for claim in self.recouvrements(scope):
            if claim.zone == "kernel" or zone == "kernel":
                return claim
        return None

    # ── écriture ────────────────────────────────────────────────────────────

    def ouvre(self, sess_id: str, *, scope: str, type: str = "explore",
              zone: str = "project", projet: str | None = None,
              mode: str | None = None, ttl_heures: int = TTL_HEURES,
              agent_session: str | None = None, client: str | None = None) -> Claim:
        """Ouvre un claim. Lève `ConflitDeScope` si la zone est verrouillée,
        `IdentifiantDejaUtilise` si un claim fermé porte déjà ce `sess_id`.

        `agent_session` n'est écrit que si la base porte la colonne : le claim
        rendu dit alors ce qui a VRAIMENT été enregistré (`None` sinon), pas ce
        qui a été demandé. `client` suit la même règle.
        """
        sess_id = valide(sess_id)
        if self.est_ouvert(sess_id):
            return self.ouverts_par_id(sess_id)
        refus = self.deja_utilise(sess_id)
        if refus is not None:
            raise refus

        bloquant = self.conflit(scope, zone)
        if bloquant is not None:
            raise ConflitDeScope(bloquant.sess_id, bloquant.scope, sess_id)

        maintenant = datetime.now(timezone.utc)
        expire = maintenant + timedelta(hours=ttl_heures)
        fmt = "%Y-%m-%d %H:%M:%S"
        colonnes = ["sess_id", "type", "scope", "status", "opened_at", "zone",
                    "mode", "ttl_hours", "expires_at", "project"]
        valeurs = [sess_id, type, scope, "open", maintenant.strftime(fmt), zone,
                   mode, ttl_heures, expire.strftime(fmt),
                   projet_depuis_scope(scope, projet)]
        enregistree = agent_session if self.porte_identite else None
        if enregistree:
            colonnes.append("agent_session")
            valeurs.append(enregistree)
        outil = (client or None) if self.porte_client else None
        if outil:
            colonnes.append("client")
            valeurs.append(outil)
        # INSERT, plus REPLACE : l'absence vient d'être vérifiée, et une
        # ouverture concurrente du même identifiant doit échouer — pas écraser.
        self.depot.execute(
            f"INSERT INTO claims ({', '.join(colonnes)}) "
            f"VALUES ({', '.join(['%s'] * len(colonnes))})",
            tuple(valeurs))
        return Claim(sess_id, scope, type, zone, maintenant, expire,
                     projet_depuis_scope(scope, projet), enregistree or None, outil)

    def ouverts_par_id(self, sess_id: str) -> Claim | None:
        for c in self.ouverts():
            if c.sess_id == sess_id:
                return c
        return None

    def ferme(self, sess_id: str, *, resultat: str = "success",
              par: str | None = None, meme_si_autre: bool = False) -> int | None:
        """Ferme un claim et rend sa durée en minutes.

        La durée se calcule en UTC des deux côtés. Un `opened_at` peut arriver
        en `datetime` ou en chaîne selon le backend : accepter les deux formes
        est ce qui manquait quand 43 claims fermés portaient 43 durées nulles,
        un `TypeError` avalé par un `except: pass` (22/08).

        `par` : la session d'agent qui demande la fermeture. Si le claim porte
        une AUTRE session, `ClaimDUneAutreSession` — sauf `meme_si_autre`, levée
        nommée. Sans `par` (shell humain, cron, `close-stale`), ou sur un claim
        qui ne porte pas d'identité, rien ne change : le refus ne s'applique
        qu'entre deux identités connues et différentes. — BRAIN-077
        """
        sess_id = valide(sess_id)
        identite = ", agent_session" if self.porte_identite else ""
        ligne = self.depot.query_one(
            f"SELECT opened_at{identite} FROM claims "
            "WHERE sess_id = %s AND status = 'open'",
            (sess_id,))
        if ligne is None:
            return None

        sienne = ligne.get("agent_session")
        if autre_session(sienne, par) and not meme_si_autre:
            raise ClaimDUneAutreSession(sess_id, sienne, par)

        ouvert = en_utc(ligne.get("opened_at"))
        duree = (None if ouvert is None else
                 max(1, int((datetime.now(timezone.utc) - ouvert).total_seconds() / 60)))

        self.depot.execute(
            "UPDATE claims SET status = 'closed', closed_at = %s, result = %s, "
            "duration_min = %s WHERE sess_id = %s AND status = 'open'",
            (datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
             resultat, duree, sess_id))
        return duree

    @property
    def garde_les_fermetures(self) -> bool:
        """La base porte-t-elle `claim_fermetures` ? Sans elle, une fermeture n'a ni auteur ni
        geste : `fermer` ferme quand même, et le dit par `inscrite = False`."""
        # Seul « oui » est retenu : une base mise à jour pendant que ce moteur tourne (la table
        # créée après coup) doit être vue à la fermeture suivante.
        if not getattr(self, "_garde_fermetures", False):
            self._garde_fermetures = self.depot.table_existe("claim_fermetures")
        return self._garde_fermetures

    def fermeture_lue(self, sess_id: str, depot=None) -> dict | None:
        """La ligne du claim et, s'il y en a une, sa ligne de fermeture — lues à l'instant.
        `None` : aucun claim de ce nom ici."""
        # UNE requête : lire le claim puis sa fermeture en deux fois montrerait, entre deux
        # validations, un claim « ouvert » avec une fermeture inscrite — une orpheline qui
        # n'existe pas (vu en essai, six fermetures ensemble).
        depot = depot or self.depot
        identite = ", c.agent_session" if self.porte_identite else ""
        if self.garde_les_fermetures:
            fait, jointure = (", f.sess_id AS f_sess, f.par AS f_par, f.geste AS f_geste, "
                              "f.quand AS f_quand",
                              " LEFT JOIN claim_fermetures f ON f.sess_id = c.sess_id")
        else:
            fait, jointure = "", ""
        lu = depot.query_one(
            f"SELECT c.sess_id, c.status, c.opened_at, c.closed_at, c.expires_at, c.result, c.duration_min"
            f"{identite}{fait} FROM claims c{jointure} WHERE c.sess_id = %s", (sess_id,))
        if lu is None:
            return None
        ligne = ({"par": lu["f_par"], "geste": lu["f_geste"], "quand": lu["f_quand"]}
                 if lu.get("f_sess") else None)
        return {**{k: v for k, v in lu.items() if not k.startswith("f_")}, "fermeture": ligne}

    def _issue_relue(self, sess_id: str, geste: str | None, lu: dict | None) -> Fermeture | None:
        """L'issue que la lecture `lu` ÉTABLIT pour la tentative `geste` — `None` si le claim
        est encore ouvert : la lecture seule ne dit alors rien de cette tentative."""
        if lu is None:
            return Fermeture(ABSENT, sess_id)
        fait = lu.get("fermeture") or {}
        commun = dict(sess_id=sess_id, etat=lu["status"], ferme_le=lu.get("closed_at"),
                      resultat=lu.get("result"), duree_min=lu.get("duration_min"),
                      auteur=fait.get("par") or None, inscrite=bool(fait), geste=fait.get("geste"))
        if lu["status"] == "open":
            return None
        if lu["status"] != "closed":
            return Fermeture(ETAT_INCOMPATIBLE, **commun)
        mienne = geste is not None and fait.get("geste") == geste
        return Fermeture(FERME if mienne else DEJA_FERME, **commun)

    def fermer(self, sess_id: str, *, demandeur: str | None = None, meme_si_autre: bool = False,
               champs: dict | None = None, duree_min: int | None = None,
               si_expire_le=_NON_DIT) -> Fermeture:
        """Ferme un claim UNE fois, et dit l'issue de CETTE tentative. —

        Le seul chemin de fermeture : la route, la fermeture des claims oubliés et les replis
        des scripts passent tous ici, pour que l'état et son auteur s'écrivent ENSEMBLE — une
        transaction sur une connexion à part : l'état d'abord (`WHERE status = 'open'`), puis
        la ligne de `claim_fermetures`, qui porte un `geste` tiré pour cette tentative.

        Pourquoi un geste : sur Dolt, deux transactions qui écrivent les MÊMES valeurs
        fusionnent sans conflit (mesuré le 23/12) — même auteur, même seconde, même
        résultat, et les deux se croiraient premières. Deux gestes font toujours deux lignes
        différentes sous la même clé : conflit certain. Et « mon geste y est » est la seule
        preuve qu'une tentative a fermé — jamais l'auteur et l'heure.

        Le moteur date seul : ni la date ni la durée ne viennent de l'appelant, sauf
        `duree_min` que l'appelant a mesurée lui-même. `demandeur` : l'identité de session qui
        demande ; son plus ancien claim ouvert, lu au registre AVANT l'écriture, est l'auteur
        inscrit (aucun : pas d'auteur). Un claim d'une autre session : `ClaimDUneAutreSession`,
        sauf `meme_si_autre`.

        `si_expire_le` : pour qui ferme un claim PÉRIMÉ — l'échéance qu'il a lue en le
        choisissant. Si elle a bougé depuis (un signe de vie entre le choix et l'écriture), rien
        n'est écrit : `encore_actif`. La condition est dans l'écriture, pas dans une lecture
        d'avant.

        L'issue vient toujours de ce qui est RELU, jamais du seul compte des lignes : zéro
        ligne touchée, c'est fermé, mais aussi en pause, échoué, ou disparu. Sans preuve :
        `IncidentDeFermeture` — jamais une issue devinée. La base refuse une valeur :
        `EntreeRefusee`, tout est annulé.

        🔴 Limite, sur une base sans `claim_fermetures` : ni auteur ni geste — la fusion
        silencieuse de Dolt y reste entière, et une issue inconnue n'y a pas de preuve."""
        sess_id = valide(sess_id)
        champs = dict(champs or {})
        inconnus = sorted(set(champs) - set(CHAMPS_DE_FIN))
        if inconnus:
            raise ValueError(f"fermer : champ(s) hors d'une fin de session : {', '.join(inconnus)}")
        if si_expire_le is not _NON_DIT and si_expire_le is not None and _instant(si_expire_le) is None:
            raise ValueError(f"fermer : échéance illisible : {si_expire_le!r}")
        avant = self.fermeture_lue(sess_id)
        # Les droits AVANT l'état : à qui n'a pas la main sur ce claim, on ne dit pas non plus
        # qu'il est déjà fermé, ni par qui (variante « refus sur claim fermé » du cas).
        sienne = (avant or {}).get("agent_session")
        if avant is not None and autre_session(sienne, demandeur) and not meme_si_autre:
            raise ClaimDUneAutreSession(sess_id, sienne, demandeur)
        issue = self._issue_relue(sess_id, None, avant)
        if issue is not None:
            return issue
        # Une fermeture déjà inscrite pour ce claim ouvert (une base abîmée) : rien à contrôler
        # ici, la clé primaire refuse la seconde ligne, le bloc s'annule — un incident, et
        # l'orpheline n'est jamais complétée (essai : « une ligne de fermeture sur un claim ouvert »).
        auteur = self.claim_de_la_session(demandeur) if demandeur else None

        maintenant = datetime.now(timezone.utc).replace(microsecond=0)
        if duree_min is None:
            ouvert = en_utc(avant.get("opened_at"))
            duree_min = (None if ouvert is None else
                         max(1, int((maintenant - ouvert).total_seconds() / 60)))
        quand = maintenant.strftime("%Y-%m-%d %H:%M:%S")
        geste = uuid.uuid4().hex
        garde = self.garde_les_fermetures
        # L'échéance lue par l'appelant, ramenée à la forme que les deux stockages comparent
        # (une date naïve en UTC, à la seconde) : un `datetime` avec fuseau ou un texte en
        # « T…Z » ne feraient jamais l'égalité, et tout périmé se dirait « encore actif ».
        condition, bornes, attendue = "", (), si_expire_le
        if attendue is not _NON_DIT:
            tenue = avant.get("expires_at")
            if not _meme_echeance(tenue, attendue):
                # Déjà plus celle que l'appelant a lue : rien à tenter.
                return Fermeture(ENCORE_ACTIF, sess_id, etat="open")
            # Dans l'écriture, la valeur TELLE QUE LA BASE LA GARDE (relue à l'instant, égale
            # en instant à celle de l'appelant) : un texte en « T…Z » stocké par SQLite ne
            # ferait jamais l'égalité avec une forme reconstruite.
            if tenue is None:
                condition = " AND expires_at IS NULL"
            else:
                condition, bornes = " AND expires_at = %s", (tenue,)
        # `expires_at` est écrit AVEC la fermeture, exprès : un signe de vie écrit cette même
        # colonne. Sur Dolt, deux transactions qui touchent des colonnes DIFFÉRENTES d'une
        # ligne fusionnent sans conflit — une prolongation validée pendant la fermeture
        # laissait un claim fermé à l'échéance repoussée, et la fermeture se disait faite
        # (reproduit en relecture sur un Dolt jetable, 24/12). Deux valeurs
        # différentes dans la même colonne : conflit, et l'issue se relit.
        #
        # Il faut qu'elle CHANGE : une échéance qui tombait déjà à la seconde de la fermeture
        # ne serait pas une écriture pour Dolt (relevé en relecture) — une seconde
        # plus tôt, alors.
        echeance = quand if _instant(avant.get("expires_at")) != maintenant else (
            maintenant - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")
        # Le titulaire lu pour juger les droits est AUSSI dans l'écriture : un claim rattaché
        # à une autre session entre la lecture et l'écriture n'est pas fermé selon les droits
        # d'avant. 🔴 Limite sur Dolt : un rattachement validé PENDANT cette transaction écrit
        # une autre colonne et fusionne — il n'y a pas de valeur à lui opposer ici.
        if self.porte_identite:
            condition += " AND agent_session IS NULL" if sienne is None else " AND agent_session = %s"
            bornes += () if sienne is None else (sienne,)
        colonnes = ["status = 'closed'", "closed_at = %s", "expires_at = %s", "duration_min = %s"]
        valeurs: list = [quand, echeance, duree_min]
        for champ in CHAMPS_DE_FIN:
            if champ in champs:
                colonnes.append(f"{champ} = %s")
                valeurs.append(champs[champ])

        def relit(rien_ecrit: bool) -> tuple[Fermeture | None, dict | None]:
            """L'issue que la base montre MAINTENANT pour ce geste. Une relecture qui tombe est un
            incident, jamais une exception brute — `rien_ecrit` dit ce qu'on savait avant elle."""
            try:
                lu = self.fermeture_lue(sess_id)
            except Exception as exc:                       # noqa: BLE001
                raise IncidentDeFermeture(sess_id, f"relecture impossible ({exc})",
                                          rien_ecrit=rien_ecrit) from exc
            return self._issue_relue(sess_id, geste, lu), lu

        def non_ecrite(cause: str, origine: BaseException | None = None) -> Fermeture:
            """Rien de CE geste n'est écrit, c'est certain : l'issue est ce qui se relit — fermé
            par un autre, en pause, disparu, ou ranimé. Encore ouvert sans raison : incident."""
            issue, lu = relit(True)
            if issue is not None:
                return issue
            if attendue is not _NON_DIT and not _meme_echeance(lu.get("expires_at"), attendue):
                return Fermeture(ENCORE_ACTIF, sess_id, etat="open")
            nouvelle = lu.get("agent_session")
            if nouvelle != sienne and autre_session(nouvelle, demandeur) and not meme_si_autre:
                raise ClaimDUneAutreSession(sess_id, nouvelle, demandeur) from origine
            raise IncidentDeFermeture(sess_id, cause, rien_ecrit=True) from origine

        try:
            with self.depot.session_dediee() as session, session.transaction():
                try:
                    touchees = session.execute(
                        f"UPDATE claims SET {', '.join(colonnes)} "
                        "WHERE sess_id = %s AND status = 'open'" + condition,
                        tuple(valeurs) + (sess_id,) + bornes)
                except Exception as exc:
                    # Seule l'écriture des VALEURS de l'appelant peut être une entrée refusée :
                    # une ligne de fermeture que la base refuse (une course, une orpheline)
                    # n'est pas une faute de l'appelant.
                    if _est_un_refus_de_valeur(exc):
                        raise EntreeRefusee(_refus_dit(champs)) from exc
                    raise
                if touchees != 1:
                    raise _Devancee()
                if garde:
                    inscrites = session.execute(
                        "INSERT INTO claim_fermetures (sess_id, par, geste, quand) "
                        "VALUES (%s, %s, %s, %s)", (sess_id, auteur, geste, quand))
                    if inscrites != 1:
                        refus = RuntimeError("la fermeture n'a pas pu s'inscrire")
                        session.condamne(refus)
                        raise refus
        except _Devancee:
            return non_ecrite("le claim se lit ouvert et l'écriture ne l'a pas trouvé")
        except ValidationRefusee as exc:
            # Elle peut précéder le COMMIT : elle ne prouve AUCUNE autre fermeture.
            return non_ecrite(f"validation refusée ({exc})", exc)
        except (EntreeRefusee, ClaimDUneAutreSession):
            raise
        except IssueInconnue as exc:
            issue, _ = relit(False)
            # Deux issues seulement ont une PREUVE ici : mon geste y est (fermé), ou le claim
            # est fermé sous un autre geste (déjà fermé — avec la table). Encore ouvert (la
            # validation peut aboutir après cette lecture), fermé sans table, en pause, disparu :
            # on ne sait pas ce que CETTE tentative a fait — pas d'issue.
            # « Fermé sous un autre geste » veut dire qu'un autre geste TIENT la clé : fermé sans
            # aucune ligne (un écrivain hors du protocole), ma validation peut encore aboutir
            # et inscrire le mien — pas une preuve (relevé en relecture).
            if issue is None or issue.issue not in (FERME, DEJA_FERME) or (
                    issue.issue == DEJA_FERME and not issue.geste):
                raise IncidentDeFermeture(sess_id, f"validation sans réponse ({exc})",
                                          rien_ecrit=False) from exc
            return issue
        except Exception as exc:                           # noqa: BLE001
            # Une erreur DANS le bloc, avant toute validation : la session l'a annulé. La
            # ligne refusée par sa clé, c'est une course perdue (relu fermé : déjà fermé) ou
            # une orpheline (relu ouvert : incident) — la relecture les distingue.
            return non_ecrite(f"{type(exc).__name__} : {exc}", exc)

        issue, _ = relit(False)
        if not garde and issue is not None and issue.issue == DEJA_FERME:
            # Sans table, pas de geste à relire : la preuve est la ligne touchée dans la
            # transaction validée. La limite de Dolt est dite plus haut.
            return Fermeture(FERME, sess_id, issue.etat, issue.ferme_le, issue.resultat,
                             issue.duree_min)
        if issue is None or issue.issue != FERME:
            raise IncidentDeFermeture(sess_id, "validée, et la relecture ne montre pas ce geste",
                                      rien_ecrit=False)
        return issue

    def touche(self, sess_id: str, ttl_heures: int = TTL_HEURES) -> bool:
        """Repousse l'expiration — la session est vivante."""
        sess_id = valide(sess_id)
        expire = (datetime.now(timezone.utc) + timedelta(hours=ttl_heures))
        n = self.depot.execute(
            "UPDATE claims SET expires_at = %s WHERE sess_id = %s AND status = 'open'",
            (expire.strftime("%Y-%m-%d %H:%M:%S"), sess_id))
        return n != 0

    # ── verrous ─────────────────────────────────────────────────────────────
    #
    # Le TTL se compte en MINUTES, pas en heures : un verrou de fichier protège
    # une écriture, pas une séance. Et la comparaison se fait en UTC des deux
    # côtés — le défaut du 22/08 sur les claims vaut ici aussi.
    #
    # La frontière est écrite UNE fois, dans `VERROU_ACTIF` et `VERROU_EXPIRE`
    # (plus haut). Jusqu'au 1/10 elle était écrite quatorze fois — ici,
    # `server.py`, `file-lock.sh`, la conciergerie — et la conciergerie disait
    # `>` / `<=` là où le reste disait `>=` / `<` : un verrou à sa seconde
    # d'expiration y était « actif » au diagnostic et survivait au nettoyage.

    # ── les signaux ─────────────────────────────────────────────────────────

    def _signal(self, r: dict, ouverts: set[str]) -> Signal:
        orphelin = (r["state"] == "pending" and r["to_sess"].startswith("sess-")
                    and r["to_sess"] not in ouverts)
        return Signal(r["sig_id"], r.get("from_sess"), r["to_sess"], r["type"],
                      r.get("projet"), r.get("payload"), r["state"],
                      r.get("created_at"), r.get("delivered_at"), orphelin)

    def _lire_signaux(self, suite: str, params: tuple) -> list[Signal]:
        """La seule lecture de la table — `suite` : le WHERE et l'ORDER BY."""
        ouverts = self._ids_ouverts()
        signaux = [self._signal(r, ouverts) for r in self.depot.query(
            "SELECT sig_id, from_sess, to_sess, type, projet, payload, state, "
            "created_at, delivered_at FROM signals" + suite, params)]
        suivis = self._suivis([s.sig_id for s in signaux])
        for s in signaux:
            s.suivis = tuple(suivis.get(s.sig_id, ()))
        # Le 29/10, deux sessions ont rouvert leur claim sous leur pilote : neuf signaux en
        # attente sont restés sur l'ancien identifiant, orphelins, et un n'a été vu par personne.
        repris = self.repris_par(sorted({s.pour for s in signaux if s.orphelin}))
        for s in signaux:
            if s.pour in repris:
                s.orphelin, s.repris_par = False, repris[s.pour]
        return signaux

    def repris_par(self, fermes: list[str]) -> dict[str, str]:
        """{claim fermé : le claim ouvert que la même session d'agent porte aujourd'hui} — le
        plus ancien des ouverts, le sien. Rien sur une base sans identité."""
        if not fermes or not self.porte_identite:
            return {}
        ouverts: dict[str, str] = {}
        # La MÊME clé que `claim_de_la_session` : à date égale, « repris par » désignait un claim
        # et « le sien » un autre (relevé en relecture, 24/12).
        for c in sorted(self.ouverts(), key=cle_d_anciennete):
            if c.agent_session:
                ouverts.setdefault(c.agent_session, c.sess_id)
        rendus = {}
        for r in self.depot.query(
                "SELECT sess_id, agent_session FROM claims WHERE status <> 'open' AND sess_id IN ("
                + ", ".join(["%s"] * len(fermes)) + ")", tuple(fermes)):
            if r.get("agent_session") in ouverts:
                rendus[r["sess_id"]] = ouverts[r["agent_session"]]
        return rendus

    def anciens_de_la_session(self, agent_session: str) -> list[str]:
        """Les claims FERMÉS que cette session d'agent a portés : ce qui leur reste adressé est
        à elle (une réouverture n'emporte pas les signaux)."""
        if not agent_session or not self.porte_identite:
            return []
        return [r["sess_id"] for r in self.depot.query(
            "SELECT sess_id FROM claims WHERE agent_session = %s AND status <> 'open'",
            (agent_session,))]

    @property
    def suit_les_signaux(self) -> bool:
        """La base porte-t-elle `signal_etats` ? Une instance pas encore à jour ne l'a pas :
        ses signaux se lisent, sans suivi, et `marquer` le dit."""
        if getattr(self, "_suit", None) is None:
            self._suit = self.depot.table_existe("signal_etats")
        return self._suit

    def _suivis(self, sig_ids: list[str]) -> dict[str, list[Suivi]]:
        if not sig_ids or not self.suit_les_signaux:
            return {}
        rendus: dict[str, list[Suivi]] = {}
        # Par paquets : une boîte de centaines de signaux ne fait pas une requête géante.
        for i in range(0, len(sig_ids), 200):
            paquet = sig_ids[i:i + 200]
            for r in self.depot.query(
                    "SELECT sig_id, etat, par, quand, lien FROM signal_etats WHERE sig_id IN ("
                    + ", ".join(["%s"] * len(paquet)) + ") ORDER BY quand, id", tuple(paquet)):
                rendus.setdefault(r["sig_id"], []).append(
                    Suivi(r["etat"], r["par"], r.get("quand"), r.get("lien")))
        return rendus

    def _ids_ouverts(self) -> set[str]:
        # Ceux du RÉSEAU quand l'instance le connaît : un signal adressé à une session
        # du laptop n'est pas orphelin parce que ce dépôt-ci ne la porte pas.
        return {c.sess_id for c in self._ouverts_pour_le_verrou()}

    def signaux(self, *, etat: str | None = "pending",
                pour: list[str] | None = None) -> list[Signal]:
        """Les signaux de ce dépôt, du plus ancien au plus récent.

        `etat=None` : tous les états. `pour` : seulement ces destinataires (instances
        ou sessions) — une liste VIDE rend une liste vide, jamais « tout ».
        Un état inconnu lève `ValueError` : filtrer sur une faute de frappe rendrait
        « aucun signal », qui ressemble à une boîte vide.
        """
        if etat is not None and etat not in ETATS_SIGNAL:
            raise ValueError(f"état de signal inconnu : {etat!r} — attendu {', '.join(ETATS_SIGNAL)}")
        if pour is not None and not pour:
            return []
        conditions, params = [], []
        if etat is not None:
            conditions.append("state = %s")
            params.append(etat)
        if pour:
            conditions.append(f"to_sess IN ({', '.join(['%s'] * len(pour))})")
            params.extend(pour)
        ou = (" WHERE " + " AND ".join(conditions)) if conditions else ""
        return self._lire_signaux(ou + " ORDER BY created_at, sig_id", tuple(params))

    def signal(self, sig_id: str) -> Signal | None:
        trouves = self._lire_signaux(" WHERE sig_id = %s", (sig_id,))
        return trouves[0] if trouves else None

    def destinataire_inconnu(self, pour: str) -> str | None:
        """Le refus, si `pour` n'est ni une instance ni une session connue —.

        Le 28/10, trois comptes rendus adressés à « pilote » ont été acceptés sans un
        mot : aucune session ne s'appelle ainsi, personne ne les a relevés. Une instance
        (`<nom>@<machine>`) passe ; une session doit exister — ici, quel que soit son état
        (un signal à une session fermée se lit encore), dans l'archive, ou ouverte chez
        un pair. Sinon : le refus, avec les sessions ouvertes, pour corriger.
        """
        if "@" in (pour or ""):
            return None
        ouvertes = sorted({c.sess_id for c in self._ouverts_pour_le_verrou()})
        # La FORME d'abord : l'archive garde des claims d'avant la validation des
        # identifiants (`pilote`, `--help`, mai 2026) — connus, mais pas des sessions.
        if not SESS_ID.match(pour or ""):
            proches = [o for o in ouvertes if (pour or "").lower() in o.lower()]
            return (f"destinataire inconnu : {pour!r} n'est ni une instance (nom@machine) ni un "
                    f"identifiant de session (sess-…) — " + (f"voulais-tu {', '.join(proches)} ?" if proches
                    else f"sessions ouvertes : {', '.join(ouvertes) or 'aucune'}"))
        if self.depot.query_one("SELECT sess_id FROM claims WHERE sess_id = %s", (pour,)):
            return None
        if self.depot.table_existe("claims_archive") and self.depot.query_one(
                "SELECT sess_id FROM claims_archive WHERE sess_id = %s", (pour,)):
            return None
        if pour in ouvertes:
            return None
        proches = [o for o in ouvertes if pour.lower() in o.lower()]
        return (f"destinataire inconnu : {pour!r} n'est ni une instance (nom@machine) ni une "
                f"session connue — " + (f"voulais-tu {', '.join(proches)} ?" if proches else
                                         f"sessions ouvertes : {', '.join(ouvertes) or 'aucune'}"))

    def claim_de_la_session(self, agent_session: str | None) -> str | None:
        """Le claim d'une session Claude Code, pour signer ce qu'elle émet —.
        Plusieurs ouverts (un pilote qui ouvre aussi ceux de ses workers) : le plus ancien,
        le sien. Aucun : `None` — l'appelant signe alors au nom de l'instance, et le dit."""
        # À date d'ouverture ÉGALE, l'identifiant départage : sans second critère, « le plus
        # ancien » était celui que la base rendait en premier — et depuis que ce claim est
        # l'AUTEUR inscrit d'une fermeture, deux bases de mêmes lignes inscrivaient deux auteurs
        # (reproduit en relecture, 24/12 : insertion AB → A, BA → B). L'instant, pas le
        # texte : une date en « T…Z » se range mal à côté d'une date à espace.
        claims = sorted(self.de_la_session(agent_session or ""), key=cle_d_anciennete)
        return claims[0].sess_id if claims else None

    def emettre(self, *, de: str, pour: str, type_: str, payload: str,
                projet: str | None = None, sig_id: str | None = None) -> Signal:
        """Écrit un signal `pending` — la même ligne que `bsi-signal.sh send`.

        Le type et le destinataire se vérifient ICI : un type hors de l'énumération
        ferait rendre à la base une erreur sans motif. `de` n'est pas vérifié : c'est
        à la porte (le moteur) de ne jamais le prendre tel que l'appelant l'envoie.
        """
        self._signal_recevable(pour, type_, payload)
        if sig_id is not None and self.garde_les_cles and self.depot.query_one(
                "SELECT cle FROM signal_cles WHERE sig_id = %s", (sig_id,)) is not None:
            # Un identifiant qu'une clé de publication tient ne se réattribue pas, même après
            # l'archivage de son signal : le rejeu de la clé rendrait cet autre envoi.
            raise ValueError(f"l'identifiant {sig_id} est tenu par une clé de publication : il ne se reprend pas")
        maintenant = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        sig_id = sig_id or f"sig-{maintenant:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        self.depot.execute(self._INSERT_SIGNAL, (sig_id, de, pour, type_, projet or None, payload, maintenant))
        return self.signal(sig_id)

    _INSERT_SIGNAL = ("INSERT INTO signals (sig_id, from_sess, to_sess, type, projet, payload, state, created_at) "
                      "VALUES (%s, %s, %s, %s, %s, %s, 'pending', %s)")

    def _signal_recevable(self, pour: str, type_: str, payload: str) -> None:
        """Ce qui se refuse AVANT d'écrire, avec ou sans clé — la même règle pour les deux."""
        self._signal_bien_forme(pour, type_, payload)
        self._destinataire_connu(pour)

    @staticmethod
    def _signal_bien_forme(pour: str, type_: str, payload: str) -> None:
        """La FORME du signal, qui ne dépend d'aucun état : elle se juge sur l'envoi seul."""
        if type_ not in TYPES_SIGNAL:
            raise ValueError(f"type de signal inconnu : {type_!r} — attendu {', '.join(TYPES_SIGNAL)}")
        if not DESTINATAIRE.match(pour or ""):
            raise ValueError(f"destinataire illisible : {pour!r}")
        if not (payload or "").strip():
            raise ValueError("un signal sans message n'en est pas un")

    def _destinataire_connu(self, pour: str) -> None:
        """Ce qui dépend de l'ÉTAT d'aujourd'hui : le destinataire existe-t-il encore ?"""
        refus = self.destinataire_inconnu(pour)
        if refus:
            raise ValueError(refus)

    @property
    def garde_les_cles(self) -> bool:
        """La base porte-t-elle `signal_cles` ? Seul « oui » est retenu : une table créée
        pendant que ce moteur tourne doit être vue à l'envoi suivant."""
        if not getattr(self, "_garde_cles", False):
            self._garde_cles = self.depot.table_existe("signal_cles")
        return self._garde_cles

    def cle_lue(self, empreinte: str, depot=None) -> dict | None:
        """La ligne que tient une empreinte de clé, lue à l'instant — `None` si aucune."""
        return (depot or self.depot).query_one(
            "SELECT cle, sig_id, contenu, geste, quand FROM signal_cles WHERE cle = %s", (empreinte,))

    def publier(self, *, de: str, pour: str, type_: str, payload: str, projet: str | None = None,
                cle: str | None = None, sig_id: str | None = None,
                rappel: tuple[str, str] | None = None) -> Publication:
        """Publie un signal — UNE fois par clé. Sans clé : `emettre`, et `garantie: aucune`.

        Avec une clé (fournie par l'appelant, tranché de l'owner) : le même
        envoi rejoué ne crée rien et rend le signal d'origine (`deja_publie`) ; la même clé sous
        un autre contenu est un `conflit`, qui ne crée rien non plus. La clé et le signal
        s'écrivent ENSEMBLE, dans une transaction sur une connexion à part ; l'issue est
        toujours RELUE dans la base, par le geste de cette tentative — jamais déduite d'une
        erreur ni de l'ordre des appels.

        🔴 Sur Dolt, deux transactions qui écrivent les mêmes valeurs fusionnent sans conflit :
        chaque tentative écrit donc son `geste` (un uuid) dans la ligne de la clé — deux envois
        concurrents de même clé se heurtent à la validation, et celui qui perd se relit
        `deja_publie` ou `conflit`. Tous les écrivains à clé passent par ICI (la route et le
        repli de la commande) : un écrivain hors du protocole ne serait tenu par rien.

        Ce que l'appelant fait de l'issue : un RÉVEIL ne part qu'après `publie`. `de` n'est pas
        vérifié — c'est à la porte de l'établir ; il fait partie du contenu comparé.

        `rappel` : `(origine, mot)` — cet envoi est le rappel d'un signal, et l'intention gardée sous
        la clé est celle d'un rappel (`empreinte_du_rappel`). 🔴 Précondition, que le CORE ne
        refait PAS : c'est la PORTE qui construit ensemble le texte et l'intention — elle passe le
        mot déjà validé et rogné (`mot_d_un_rappel`), et un `payload`, un `pour`, un `type_` et un
        `projet` dérivés de la MÊME origine (`texte_d_un_rappel`). Sans clé, `rappel` n'a aucun
        effet : rien n'est gardé, chaque rappel publie (relevé par les deux relecteurs).

        Lève `CleInvalide` (clé vide, blanche, pas un texte, plus de 128 caractères),
        `CapaciteAbsente` (clé donnée, table absente), `ValueError` (signal irrecevable),
        `EntreeRefusee` (la base refuse une valeur du signal : rien n'est écrit, la clé non
        plus), `IncidentDePublication` (pas d'issue prouvée)."""
        if cle is None:
            signal = self.emettre(de=de, pour=pour, type_=type_, payload=payload, projet=projet, sig_id=sig_id)
            return Publication(PUBLIE, signal.sig_id if signal else sig_id, GARANTIE_AUCUNE, signal)
        if not isinstance(cle, str) or not cle.strip() or len(cle) > CLE_MAX:
            raise CleInvalide(f"clé de publication invalide — un texte non blanc d'au plus {CLE_MAX} caractères")
        if sig_id is not None:
            # Sous une clé, l'identifiant du signal est TIRÉ ICI, jamais choisi par l'appelant. Deux
            # clés différentes qui imposaient le même identifiant, pour le même contenu à la même
            # seconde, écrivaient la même ligne de signal : sur Dolt les deux validations passaient,
            # deux « publié » pour un seul signal (mesuré en relecture, limite vue en
            # relecture). Un identifiant tiré par tentative rend les deux lignes distinctes.
            raise ValueError("un envoi sous clé ne choisit pas l'identifiant de son signal")
        # La forme d'abord, que la clé soit tenue ou libre : un envoi mal formé est refusé pareil
        # dans les deux cas — sur une clé tenue il aurait été dit « conflit » (relevé par Antigravity).
        self._signal_bien_forme(pour, type_, payload)
        if "@" not in pour and not SESS_ID.match(pour):
            # Ni une instance ni un identifiant de session : c'est encore de la FORME, que
            # `destinataire_inconnu` juge avant tout état (« pilote », « --help », « sess- »). Elle
            # se refuse donc ici, avant le rejeu — sur une clé tenue elle était dite « conflit »
            # (relevé en relecture). Le texte du refus reste le sien, avec ses suggestions.
            raise ValueError(self.destinataire_inconnu(pour))
        if not self.garde_les_cles:
            raise CapaciteAbsente("cette base ne garde pas les clés de publication (table signal_cles absente) : "
                                  "l'envoi sous clé est refusé, rien n'est publié")
        projet = (projet or "").strip() or None           # le même contenu, d'où que vienne l'envoi
        # Un texte que l'UTF-8 ne sait pas écrire (une moitié de paire isolée) : refusé ici, sans
        # rien en recopier — l'erreur brute de l'encodage porte la clé ou le message.
        try:
            tenue = empreinte_de_cle(cle)
        except UnicodeError:
            raise CleInvalide("clé de publication invalide — elle ne s'écrit pas en UTF-8") from None
        # L'INTENTION gardée sous la clé. Une émission : ses cinq champs. Un rappel (`rappel` :
        # l'origine et le mot rogné) : la nature du geste, l'origine, le mot, l'émetteur — rien de
        # ce que la porte a dérivé de l'origine. Le signal lui-même s'écrit pareil dans les deux cas.
        try:
            attendu = empreinte_du_contenu(de, pour, type_, projet, payload)
            contenu = attendu if rappel is None else empreinte_du_rappel(rappel[0], rappel[1], de)
        except UnicodeError:
            raise ValueError("signal illisible — un de ses textes ne s'écrit pas en UTF-8") from None
        geste = uuid.uuid4().hex

        def relue(rien_ecrit: bool) -> Publication | None:
            """L'issue que la base montre MAINTENANT pour cette tentative — `None` si la clé
            n'y est pas. Une relecture qui tombe est un incident, jamais une exception brute."""
            try:
                ligne = self.cle_lue(tenue)
                if ligne is None:
                    return None
                # Le conflit se prouve sur la ligne de clé SEULE : on ne charge pas le signal
                # qu'elle tient, et une panne de cette lecture ne défait pas un conflit prouvé.
                if ligne["contenu"] != contenu:
                    return Publication(CONFLIT, None, GARANTIE_CLE)
                signal = self.signal(ligne["sig_id"])
            except Exception as exc:                       # noqa: BLE001
                raise IncidentDePublication(f"relecture impossible ({type(exc).__name__})",
                                            rien_ecrit=rien_ecrit) from exc
            if signal is None:
                # La clé tient un signal qui n'est plus là : ni « publié » ni « déjà publié ».
                raise IncidentDePublication("la clé tient un signal introuvable", rien_ecrit=rien_ecrit)
            publie_le = _instant(ligne["quand"])
            # Les cinq valeurs RELUES contre celles de cet envoi : pour une émission ce sont celles
            # de l'intention ; pour un rappel, celles que la porte dérive de l'origine et du mot —
            # l'intention ne les porte pas, et un signal remplacé sous le même identifiant
            # tiendrait sinon pour le rappel d'origine.
            if (empreinte_du_contenu(signal.de, signal.pour, signal.type, signal.projet or None,
                                     signal.message) != attendu
                    or publie_le is None or _instant(signal.cree_le) != publie_le):
                # Le signal relu sous cet identifiant n'est PAS celui que la clé a publié — archivé
                # depuis, et son identifiant repris par un autre envoi (reproduit en
                # relecture, sur SQLite et sur Dolt). Rien n'en est rendu : ce serait le message d'un
                # tiers. Le contenu seul ne suffit pas : repris avec les mêmes cinq champs, le
                # signal neuf serait « en attente » là où l'original était traité — la clé et son
                # signal sont écrits au même instant, et cet instant se compare aussi.
                raise IncidentDePublication("la clé tient un signal qui n'est plus le sien",
                                            rien_ecrit=rien_ecrit)
            mienne = ligne["geste"] == geste
            return Publication(PUBLIE if mienne else DEJA_PUBLIE, signal.sig_id, GARANTIE_CLE, signal,
                               ligne["geste"])

        def non_ecrite(cause: str, origine: BaseException | None = None) -> Publication:
            """La tentative a échoué ou a été annulée : l'issue est ce qui se relit sous la clé.
            Rien sous la clé : incident, rien n'est écrit, rejouable. Une ligne : elle fait foi,
            quel que soit son geste — le mien y compris (une validation dite refusée et pourtant
            passée) : un geste est tiré par tentative, le lire sous la clé prouve la publication."""
            issue = relue(True)
            if issue is None:
                raise IncidentDePublication(cause, rien_ecrit=True) from origine
            return issue

        # Le chemin court du rejeu : la clé est déjà tenue, rien à tenter. Il passe AVANT le
        # contrôle du DESTINATAIRE, qui dépend de l'état d'aujourd'hui : un envoi publié hier se rejoue « déjà publié » même si son
        # destinataire s'est fermé depuis (relevé par Antigravity) — c'est le contenu sous la
        # clé qui fait foi, et il a été jugé recevable quand il a été publié.
        deja = relue(True)
        if deja is not None:
            return deja
        self._destinataire_connu(pour)
        maintenant = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        # La part tirée au sort est celle du geste : douze caractères, propres à cette tentative.
        sig_id = f"sig-{maintenant:%Y%m%d-%H%M%S}-{geste[:12]}"
        try:
            with self.depot.session_dediee() as session, session.transaction():
                inscrites = session.execute(
                    "INSERT INTO signal_cles (cle, sig_id, contenu, geste, quand) VALUES (%s, %s, %s, %s, %s)",
                    (tenue, sig_id, contenu, geste, maintenant))
                if inscrites != 1:
                    refus = RuntimeError("la clé n'a pas pu s'inscrire")
                    session.condamne(refus)
                    raise refus
                try:
                    ecrits = session.execute(self._INSERT_SIGNAL,
                                             (sig_id, de, pour, type_, projet, payload, maintenant))
                except Exception as exc:
                    # Seule l'écriture du SIGNAL peut être une entrée refusée : une clé que la
                    # base refuse est une course perdue, pas une faute de l'appelant.
                    if _est_un_refus_de_valeur(exc):
                        # `from None` : l'erreur de la base recopie la valeur refusée, et une trace
                        # chaînée la porterait dans les journaux (relevé en relecture).
                        raise EntreeRefusee("le signal est refusé par la base : rien n'est publié, "
                                            "la clé reste libre") from None
                    raise
                if ecrits != 1:
                    refus = RuntimeError("le signal n'a pas pu s'écrire")
                    session.condamne(refus)
                    raise refus
        except EntreeRefusee:
            raise
        except ValidationRefusee as exc:
            # Elle peut précéder le COMMIT : elle ne prouve AUCUNE autre publication.
            return non_ecrite(f"validation refusée ({type(exc).__name__})", exc)
        except IssueInconnue as exc:
            issue = relue(False)
            # Une ligne sous la clé est une PREUVE, quel que soit son geste : le mien (publié),
            # ou un autre (déjà publié, ou conflit). Aucune ligne : ma validation peut encore
            # aboutir après cette lecture — pas d'issue.
            if issue is None:
                raise IncidentDePublication("validation sans réponse", rien_ecrit=False) from exc
            return issue
        except Exception as exc:                           # noqa: BLE001
            # Une erreur DANS le bloc, avant toute validation : la session l'a annulé. La clé
            # refusée par sa clé primaire, c'est une course perdue — la relecture dit laquelle.
            return non_ecrite(type(exc).__name__, exc)
        issue = relue(False)
        if issue is None or issue.issue != PUBLIE:
            raise IncidentDePublication("validée, et la relecture ne montre pas ce geste", rien_ecrit=False)
        return issue

    def accuser(self, sig_id: str, par: str | None = None) -> Signal | None:
        """`pending` → `delivered`, comme `bsi-signal.sh ack`. `None` si le signal n'est pas
        ICI (il vit chez son émetteur : peut-être chez un peer). Un signal déjà accusé est
        rendu tel quel : accuser deux fois ne change rien.

        `par` : qui l'accuse — noté `traite` dans le suivi, si la base le porte.
        Un seul auteur : celui dont l'écriture a fait passer le signal. Sur Dolt, deux
        transactions concurrentes qui posent la même seconde fusionnent sans conflit — les deux
        se croyaient premières (mesuré le 23/12). L'accusé y prend donc un verrou nommé
        AVANT d'ouvrir sa transaction (`VERROU_DE_L_ACCUSE`) : la seconde ne lit qu'après la
        validation de la première. Verrou non obtenu : `AccuseOccupe`, rien n'est écrit — `tenu` dit
        si un autre le tient à coup sûr (le serveur a répondu 0) ou si l'on ne sait pas.
        🔴 Limites : le verrou vaut sur UN serveur Dolt, entre écrivains qui le prennent tous ;
        l'accusé inscrit dans une transaction déjà ouverte (ci-dessous) ne le prend pas.

        L'état et son auteur passent ENSEMBLE, ou pas du tout : une seule transaction, sur une
        connexion à part. Si l'auteur ne peut pas s'inscrire, le signal reste en attente et
        l'erreur remonte — plus de signal « accusé » que personne n'a traité, qu'un second
        accusé ne réparait pas (rejeu d'une relecture, 23/12).

        Appelé depuis une transaction DÉJÀ ouverte (un geste de brouillon accuse ses signaux
        dans la sienne), l'accusé s'y inscrit : il n'en ouvre pas une seconde, qui attendrait
        la première sur SQLite, et son sort est celui du geste entier."""
        return self.accuser_et_dire(sig_id, par)[0]

    def accuser_et_dire(self, sig_id: str, par: str | None = None) -> tuple[Signal | None, bool]:
        """`accuser`, et si CET appel a fait la transition : (le signal, vrai) pour le seul
        appel dont l'écriture l'a fait passer de `pending` à `delivered` ; (le signal, faux)
        pour tout autre — déjà accusé, ou devancé entre la lecture et l'écriture ; (None, faux)
        s'il n'est pas ici.

        L'issue se lit dans le compte des lignes que l'écriture a touchées, dans sa transaction :
        jamais d'une relecture, de l'ordre des appels ni du suivi. Elle n'est écrite nulle part
        et ne voyage pas avec le signal — à l'appelant de la dire à qui a fait le geste. Dans
        une transaction déjà ouverte, elle vaut si cette transaction est validée."""
        actuel = self.signal(sig_id)
        if actuel is None or actuel.etat != "pending":
            return actuel, False
        fait: list[bool] = []
        maintenant = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
        suivi = bool(par) and self.suit_les_signaux

        def ecrit(depot) -> None:
            touchees = depot.execute(
                "UPDATE signals SET state = 'delivered', delivered_at = %s "
                "WHERE sig_id = %s AND state = 'pending'", (maintenant, sig_id))
            # Le premier qui accuse le traite : lu `pending` puis accusé par un autre entre-temps,
            # l'UPDATE ne touche rien — on ne se dit pas son auteur.
            fait.append(bool(touchees))
            if touchees and suivi and not self._poser(sig_id, "traite", par, None, maintenant,
                                                      depot=depot):
                # L'inscription n'a levé aucune erreur et n'a pourtant rien écrit (contre-essai
                # en relecture : un déclencheur qui l'ignore). Le bloc est condamné : même
                # un appelant qui avale l'erreur ne validera pas un accusé sans auteur.
                refus = RuntimeError(f"l'auteur de l'accusé de {sig_id} n'a pas pu s'inscrire : "
                                     "rien n'est validé")
                depot.condamne(refus)
                raise refus

        if self.depot.en_transaction:
            ecrit(self.depot)
        else:
            with self.depot.session_dediee() as session:
                verrou = None
                if session.config.backend == DOLT:
                    # Le verrou AVANT la transaction : ouverte d'abord, elle garderait l'instantané
                    # d'avant l'écriture de l'autre, et son UPDATE toucherait encore une ligne
                    # (mesuré par le pilote du moteur Rust, 25/12 : cet ordre, 16 passages sur 16).
                    # Sans attente, comme le moteur Rust : tenu ailleurs, on le dit et on sort.
                    verrou = VERROU_DE_L_ACCUSE + sig_id
                    pris = session.query_one("SELECT GET_LOCK(%s, 0) AS pris", (verrou,))
                    reponse = pris.get("pris") if pris else None
                    # Le serveur répond par un ENTIER : 1 (obtenu), 0 (tenu ailleurs), ou NULL. Tout
                    # le reste n'est pas une réponse — `True == 1`, `1.0 == 1` et `False == 0` en
                    # Python : on compare le type aussi, dans les deux sens (relevé par le pilote
                    # du moteur Rust). Ni verrou supposé acquis, ni « tenu par un autre » supposé.
                    if not (type(reponse) is int and reponse == 1):
                        raise AccuseOccupe(sig_id, tenu=type(reponse) is int and reponse == 0)
                try:
                    with session.transaction():
                        ecrit(session)
                finally:
                    if verrou is not None:
                        # Ne lève pas : après une validation, l'accusé reste fait.
                        rendu = session.nettoie("SELECT RELEASE_LOCK(%s) AS rendu", (verrou,))
                        if not rendu or rendu.get("rendu") != 1:
                            log.warning("verrou %s non rendu (%s) : la fermeture le libère", verrou, rendu)
        return self.signal(sig_id), fait == [True]

    def marquer(self, sig_id: str, etat: str, par: str, lien: str | None = None) -> Signal | None:
        """`vu` ou `en_cours` (avec un lien : une PR, une fiche), par une session ou une
        instance. `None` si le signal n'est pas ICI. Vu deux fois par la même : une ligne ;
        repris en cours : le lien et l'heure suivent. `traite` passe par `accuser`.

        Lève `ValueError` sur un état, un auteur ou un lien illisibles, et sur une base sans
        `signal_etats` : elle n'est pas à jour, et le dire vaut mieux qu'un suivi perdu."""
        if etat not in ("vu", "en_cours"):
            raise ValueError(f"état de suivi inconnu : {etat!r} — attendu vu ou en_cours "
                             "(traité : accuser le signal)")
        if not DESTINATAIRE.match(par or ""):
            raise ValueError(f"auteur illisible : {par!r}")
        if lien is not None and (len(lien) > 255 or any(c in lien for c in "\n\r")):
            raise ValueError("un lien tient sur une ligne, en 255 caractères au plus")
        if not self.suit_les_signaux:
            raise ValueError("cette base n'a pas encore la table signal_etats — la mettre à jour")
        if self.signal(sig_id) is None:
            return None
        self._poser(sig_id, etat, par, lien or None,
                    datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0))
        return self.signal(sig_id)

    def _poser(self, sig_id: str, etat: str, par: str, lien: str | None, quand, depot=None) -> bool:
        """`depot` : la session dédiée d'une transaction en cours, pour y écrire avec le reste.
        Rend vrai si la ligne y est (déjà là, mise à jour, ou insérée — UNE ligne, comptée)."""
        depot = depot or self.depot
        deja = depot.query_one(
            "SELECT id FROM signal_etats WHERE sig_id = %s AND etat = %s AND par = %s",
            (sig_id, etat, par))
        if deja and etat != "en_cours":
            return True
        if deja:
            depot.execute("UPDATE signal_etats SET lien = %s, quand = %s WHERE id = %s",
                          (lien, quand, deja["id"]))
            return True
        return depot.execute(
            "INSERT INTO signal_etats (sig_id, etat, par, lien, quand) VALUES (%s, %s, %s, %s, %s)",
            (sig_id, etat, par, lien, quand)) == 1

    def verrous(self, *, actifs_seulement: bool = True) -> list[Verrou]:
        sql = ("SELECT filepath, holder, claimed_at, expires_at, ttl_min FROM locks")
        if actifs_seulement:
            sql += f" WHERE {VERROU_ACTIF}"
        return [Verrou(r["filepath"], r["holder"], r.get("claimed_at"),
                       r.get("expires_at"), r.get("ttl_min") or 30)
                for r in self.depot.query(sql + " ORDER BY filepath")]

    def verrou_de(self, chemin: str) -> Verrou | None:
        r = self.depot.query_one(
            "SELECT filepath, holder, claimed_at, expires_at, ttl_min "
            "FROM locks WHERE filepath = %s", (chemin,))
        return Verrou(r["filepath"], r["holder"], r.get("claimed_at"),
                      r.get("expires_at"), r.get("ttl_min") or 30) if r else None

    def prend(self, chemin: str, detenteur: str, *, ttl_min: int = 30) -> Verrou:
        """Prend le verrou. Lève `ConflitDeVerrou` s'il est tenu par un autre.

        Un verrou **expiré** ne bloque pas : il est remplacé. C'est ce qui évite
        qu'une session morte gèle un fichier indéfiniment — et c'est pour ça que
        le TTL existe.
        """
        existant = self.verrou_de(chemin)
        if existant and existant.detenteur != detenteur and not existant.expire:
            raise ConflitDeVerrou(chemin, existant.detenteur, existant.expire_le)

        maintenant = datetime.now(timezone.utc)
        expire = maintenant + timedelta(minutes=ttl_min)
        fmt = "%Y-%m-%d %H:%M:%S"
        # Retirer puis poser : un `REPLACE` sur `filepath` supposerait une
        # contrainte d'unicité que le schéma ne déclare pas — la clé est `id`.
        self.depot.execute("DELETE FROM locks WHERE filepath = %s", (chemin,))
        self.depot.execute(
            "INSERT INTO locks (filepath, holder, claimed_at, expires_at, ttl_min) "
            "VALUES (%s, %s, %s, %s, %s)",
            (chemin, detenteur, maintenant.strftime(fmt),
             expire.strftime(fmt), ttl_min))
        return Verrou(chemin, detenteur, maintenant, expire, ttl_min)

    def relache(self, chemin: str, detenteur: str) -> bool:
        """Relâche le verrou. Refuse si un autre le tient.

        Rend `False` plutôt que de lever : relâcher ce qu'on ne tient pas est
        souvent un doublon de nettoyage, pas une faute. Mais on ne le retire
        jamais au nom de quelqu'un d'autre.
        """
        existant = self.verrou_de(chemin)
        if existant is None:
            return False
        if existant.detenteur != detenteur:
            return False
        self.depot.execute("DELETE FROM locks WHERE filepath = %s", (chemin,))
        return True
