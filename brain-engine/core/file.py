"""La file de tâches et les épingles — le travail à venir, machine par machine.

Le pilote d'un chantier tenait sa file dans son carnet, dans l'ordre qu'il donnait
par signal : l'owner ne pouvait ni la réordonner ni faire passer une tâche d'une
machine à l'autre. La file vit maintenant dans la base, et chacun y fait ce que
son rôle permet.

── Ce que la file porte ────────────────────────────────────────────────────

**Une file par machine**, pour tous les chantiers : chaque entrée dit le sien.
Une entrée peut n'avoir **aucune machine** — « là où il y a de la place » : la
première machine qui la prend la reçoit. Une entrée a un rang dans sa machine,
elle est lourde ou non, et passe par quatre états :

    a_venir  →  prise  →  faite
         ↘        ↘
          retiree  retiree

et un cinquième, **garee** (`a_venir  ⇄  garee`), pour un chantier mis en pause : ses
entrées à venir quittent la file active des machines, sans perdre ni machine, ni rang, ni
fiche, ni taille, et restent visibles au chantier (`EtatDeLaFile.garees`). Les prises et les
closes ne bougent pas. Reprendre le chantier les remet à venir, sur la même machine, dans le
même ordre relatif : chacune retrouve son rang s'il est libre, sinon elle va en bas de la file
de sa machine — et dès qu'une va en bas, celles qui la suivent aussi, pour que l'ordre ne
s'inverse jamais. Une entrée ajoutée à un chantier garé est active (la pause ne vise que ce qui
existait).

Une **proposition** est ce qu'une session pilote demande sans pouvoir le faire :
réordonner une machine, basculer une entrée, la retirer, garer un chantier ou le reprendre. L'owner l'accepte (elle
s'applique alors) ou la refuse.

Un ordre proposé, l'owner peut l'**accepter réarrangé** : il donne son ordre, c'est le
sien qui s'applique, et la proposition se ferme « acceptée, modifiée » — l'ordre
réellement appliqué est gardé (`ordre_applique`), le pilote voit ce qui a changé. Une
proposition décidée reste en base : les **passées** se relisent, récentes d'abord, et
se **rejouent** — un geste neuf de l'owner, qui applique cet ordre (ou cette bascule, ce
retrait) maintenant ; la proposition d'origine ne change pas. Une base sans la colonne
`ordre_applique` accepte tel quel, et refuse l'ordre réarrangé : il ne serait pas
gardé.

Une entrée prise a une **activité** : ce que fait celui qui la tient, étape par
étape (« export du décor », « construction signée », « dépôt »). Chaque étape
dite reste (`file_activites`, un historique) ; la dernière est l'activité en
cours. Une base sans cette table lit la file sans activité.

Une entrée prise a des **exécutants** : les claims des workers à qui le pilote
l'a confiée (`file_executants` : l'entrée, le claim, depuis quand). Le pilote la
prend d'abord, puis la confie en ouvrant le claim du worker ; une entrée à venir
ne se confie pas (« prends-la d'abord »), une close non plus. Ce module garde le
lien ; l'état du claim (ouvert, fermé, son dernier signe de vie) est au BSI, que
le moteur lit à côté. Une base sans cette table lit la file sans exécutants.

Le pilote **invite**, l'exécutant **accepte** (`file_invitations`) : le pilote qui tient une
entrée prise — ou une session work ou brain sur l'entrée qu'elle tient — invite une session
précise : une identité, son claim n'existe pas forcément encore. Rien ne lui est confié : elle lit l'invitation (l'entrée, ses limites), l'accepte —
son claim devient exécutant, l'invitation est consommée et garde ce claim — ou la décline.
Une invitation en attente ne vaut que tant que l'entrée est prise par le tenant qui l'a
faite ; retirer un exécutant défait la sienne, il ne revient que réinvité. Qui tient l'entrée
n'annule que sa propre invitation — celle de l'owner lui est réservée, le pilote compris — et une
session work ou brain ne retire pas un exécutant inscrit : l'owner le fait. Accepter et
décliner sont des droits de la session invitée, elle seule (`autoriser`), pas même l'owner.
Une base sans cette table n'invite pas.

Une session du chantier peut **reprendre une entrée** prise dont le tenant et les
exécutants ont fini. Elle garde sa place, son lien et ses activités. Les délégations
de l'ancienne prise prennent fin. Ce transfert explicite ne remet jamais l'entrée à
venir et ne reprend pas un chantier garé.

L'owner peut **proposer une entrée à venir à une session** (`proposer_a` : `proposee_a`,
`proposee_le`) — le sens inverse d'une proposition du pilote. Elle la prend (`prendre`) ou la
**décline avec un mot** (`decliner`) ; `suivant` et `prendre` d'une autre session la refusent
(`ProposeeAUneAutre`, qui dit à qui elle est). Le signal à la session, et celui du refus à
l'owner, sont à la porte. Une base sans ces deux colonnes se lit sans proposition, et refuse
d'en poser.

── Les gardes : tenues ici, pas par la mémoire d'un modèle ─────────

Une règle que le modèle doit se rappeler dérive (le 30/10, un pilote a travaillé une
fiche sans l'inscrire, une heure après avoir dit qu'il le ferait). Une garde se tient
seule, et son refus enseigne la règle au moment du geste — il dit QUOI FAIRE :

- **un worker s'ouvre sur une entrée** (`entree_exigee`) : `--parent` sans `--entree`
  est refusé ;
- **un pilote ne confie que ce qu'il tient** (`confiable(…, pilote=…)`) : l'entrée est
  prise par son claim, ou par un claim de la même session (un pilote repris après un
  plantage a un nouveau claim) ;
- **une entrée ne se ferme pas sans trace** (`finir`) : son lien, ou celui donné à la fin
  (une PR `dépôt#12`, une fiche `MON-12`, une adresse) — l'owner compris ;
- **une PR se rattache à une entrée tenue** (`garde_de_la_pr`) : la session qui l'ouvre
  tient une entrée prise (par l'un de ses claims, ou confiée à l'un d'eux).

Ce qui ne se refuse pas se **signale** (`ecarts`) : une session vivante qui ne tient
rien, une entrée prise sans étape écrite depuis plus d'une heure (tranché de l'owner), une
entrée tenue par un claim fermé, planté ou introuvable. Les refus ne touchent que les
gestes qui produisent — jamais lire.

Ce module ne lit pas les claims : l'appelant lui passe leur état (`EtatDuClaim`).

── Les droits : la file ouverte à toutes les sessions ──────────────

Auparavant, seule une session pilote écrivait la file ; une session work, brain ou
explore travaillait hors d'elle, invisible, et la garde d'une PR ne pouvait pas l'exiger
d'elle. Les droits vivent maintenant ICI (`File.autoriser`), la porte les applique (403) :

    l'owner      tout
    un pilote    ajoute, prend (le suivant ou une entrée), finit, dit l'étape de ce qu'il
                 tient, décline ce qu'on lui propose, PROPOSE (ordre, bascule, retrait,
                 garer, reprendre) — l'owner décide
    une session  (work, brain, explore, learning, chill — et un worker) inscrit et prend son
                 travail DANS SON CHANTIER (le projet de son claim, ou l'un de ses sous-projets
                 l'est du chantier), et ne touche QUE ses entrées (prises par l'un de ses
                 claims ; à venir, ajoutées par l'un d'eux) : les finir, en dire l'étape,
                 proposer de les retirer ; elle décline ce qu'on lui propose ; elle ne
                 réordonne pas la file d'une machine (l'owner l'ordonne, un pilote le propose)

Les gardes du geste valent pour toute session à claim ouvert : une PR se rattache à une
entrée tenue, quel que soit le type (un geste qui produit est un geste qui produit). Une
seule exception, à trancher par l'owner : une session `explore`, `learning` ou `chill`
vivante qui ne tient rien n'est pas un écart (`TYPES_SANS_ECART`) — elle lit, réfléchit,
découvre ; si elle ouvre une PR, la garde la juge comme les autres.

Une **épingle** met une fiche (`MON-12`) sur le tableau de bord (cible `bord`)
ou sur un chantier (cible = le nom du projet), dans l'ordre que l'owner donne :
l'interface montre ce qu'on lui épingle, elle ne code rien en dur.

── Ce que ce module ne fait pas ────────────────────────────────────────────

Il ne sait **pas qui est qui** : l'owner, une session pilote, un worker — la porte (le
moteur) lit les claims et lui passe qui agit (`Acteur`, `par`) ; ce que chacun a le DROIT de
faire est ici (`autoriser`), et la porte l'applique.
Il ne **mesure pas la charge** : `suivant()` reçoit « place pour du lourd :
oui / non » de l'appelant. Comme `bsi`, il ne connaît aucun chemin, ne lit
aucun environnement et reçoit un `Depot`.

Une base qui n'a pas encore ses tables (une instance pas à jour) se lit sans
erreur — la file y est dite absente — et toute écriture lève `TablesAbsentes`,
qui le dit : une tâche perdue en silence serait pire qu'un refus.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from core.persistance import Depot

# Ce que cette brique possède.
TABLES = frozenset({"file_entrees", "file_propositions", "file_activites", "file_executants",
                    "file_invitations", "epingles"})

ETATS = ("a_venir", "prise", "garee", "faite", "retiree")
ACTIVES = ("a_venir", "prise")
GENRES = ("ordre", "bascule", "retrait", "garer", "reprendre")
# Les genres qui visent un chantier entier, pas une entrée.
GENRES_DE_CHANTIER = ("garer", "reprendre")
ETATS_PROPOSITION = ("ouverte", "acceptee", "refusee")
# La cible d'une épingle qui n'est pas un chantier : le tableau de bord.
BORD = "bord"

# Un nom de machine ou de chantier : un mot, sans espace — ce que `brain-compose` déclare.
NOM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# Une fiche : un préfixe en capitales, un tiret, un numéro (`MON-12`).
FICHE = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")
# La trace d'une entrée finie : une PR (`mon-projet#312`, `mon-org/mon-projet#312`), une fiche
# (`MON-355`) ou une adresse.
LIEN = re.compile(r"^(?:[A-Za-z0-9][A-Za-z0-9._/-]*#\d+|[A-Z][A-Z0-9]*-\d+|https?://\S+)$")
# L'identité d'une session (celle de son outil : un UUID, un fil) — un mot, sans espace ni joker.
SESSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
# Un claim du BSI (`sess-…`) — ce qui n'en est pas un (`owner`) ne se juge pas orphelin.
CLAIM = re.compile(r"^sess-[0-9A-Za-z][\w.-]*$")
# Une entrée prise sans étape écrite depuis plus longtemps : un écart (tranché de l'owner, 30/10).
SEUIL_ETAPE = timedelta(hours=1)
# Les claims finis : ce qu'ils tenaient est orphelin. `paused`, `waiting_human` attendent, ils vivent.
CLAIMS_FINIS = ("closed", "stale", "failed")

# Qui agit dans la file.
OWNER = "owner"
ROLES = (OWNER, "pilote", "session")
# Les sessions qui ne produisent pas : vivantes sans entrée, elles ne sont pas un écart. Une PR
# qu'elles ouvriraient se garde comme les autres. À trancher par l'owner.
TYPES_SANS_ECART = ("explore", "learning", "chill")
# Les sessions qui produisent : sur l'entrée qu'elles TIENNENT, elles invitent un exécutant
# comme un pilote — et n'annulent que leur propre invitation. Retirer un exécutant inscrit
# reste au pilote qui tient l'entrée et à l'owner (tranché de l'owner).
TYPES_QUI_INVITENT = ("work", "brain")
# Les gestes d'écriture de la file, et ceux que l'owner seul fait (un pilote les propose).
GESTES = ("ajouter", "suivant", "prendre", "reprendre_entree", "finir", "activite", "decliner", "proposer",
          "retirer_executant", "inviter", "revoquer_invitation", "accepter_invitation", "decliner_invitation",
          "ordre", "basculer", "retirer", "accepter", "refuser", "rejouer", "proposer_a")
GESTES_DE_L_OWNER = ("ordre", "basculer", "retirer", "accepter", "refuser", "rejouer", "proposer_a")


# ── Les refus ───────────────────────────────────────────────────────────────

class RefusDeFile(ValueError):
    """Tout refus de la file : ce qui est demandé ne peut pas se faire, et pourquoi."""


class Inconnue(RefusDeFile):
    """L'entrée, la proposition ou l'épingle n'existe pas."""


class DejaPrise(RefusDeFile):
    """Une autre session a pris l'entrée — la première arrivée l'a."""


class EtatInterdit(RefusDeFile):
    """Le geste ne vaut pas dans l'état où est l'entrée (finir une retirée, basculer une prise…)."""


class OrdreIncomplet(RefusDeFile):
    """Un ordre qui ne liste pas exactement ce qu'il ordonne : une entrée oubliée tomberait au
    hasard, une entrée de trop viendrait d'ailleurs."""


class TablesAbsentes(RefusDeFile):
    """La base n'a pas encore les tables de la file ou des épingles : la mettre à jour."""


class SansEntree(RefusDeFile):
    """Un worker ouvert sans l'entrée qu'on lui confie : il travaillerait relié à rien."""


class PasInvitee(RefusDeFile):
    """Aucune invitation valable de cette session sur cette entrée."""


class PasTenue(RefusDeFile):
    """Un pilote confie une entrée qu'il ne tient pas."""


class ProposeeAUneAutre(RefusDeFile):
    """L'entrée a été proposée par l'owner à une autre session : celle-ci la prend ou la décline,
    personne d'autre."""


class SansTrace(RefusDeFile):
    """Une entrée qu'on finit sans lien : elle se fermerait sans trace."""


class Interdit(RefusDeFile):
    """Le rôle de qui agit ne permet pas ce geste (la porte : 403) — le refus dit ce qu'il peut
    faire à la place."""


def _maintenant() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _date(valeur) -> datetime | None:
    """Une date de la base (un `datetime` de Dolt, une chaîne de SQLite), en UTC naïf."""
    if not valeur:
        return None
    if isinstance(valeur, datetime):
        if valeur.tzinfo is not None:
            valeur = valeur.astimezone(timezone.utc).replace(tzinfo=None)
        return valeur
    try:
        return _date(datetime.fromisoformat(str(valeur).replace("Z", "+00:00").replace("T", " ")))
    except ValueError:
        return None


# ── Ce qui se lit ───────────────────────────────────────────────────────────

@dataclass
class Entree:
    id: int
    titre: str
    chantier: str
    machine: str | None
    rang: int
    etat: str
    lourde: bool = False
    fiche: str | None = None
    lien: str | None = None
    prise_par: str | None = None
    creee_par: str | None = None
    creee_le: datetime | None = None
    prise_le: datetime | None = None
    close_le: datetime | None = None
    # La dernière étape dite par qui la tient (`file_activites`) ; `None` : aucune, ou une base
    # sans la table.
    activite: str | None = None
    activite_par: str | None = None
    activite_le: datetime | None = None
    # Les claims à qui l'entrée est confiée (`file_executants`), le plus ancien d'abord ; vide :
    # aucun, ou une base sans la table.
    executants: list[Executant] = field(default_factory=list)
    # La session à qui l'owner l'a PROPOSÉE, et depuis quand (`None` : à personne, ou une base
    # sans ces colonnes). Elle la prend ou la décline ; nulle autre ne la prend.
    proposee_a: str | None = None
    proposee_le: datetime | None = None


@dataclass
class Executant:
    """Un claim à qui une entrée est confiée — un worker lancé par le pilote."""
    entree_id: int
    claim: str
    depuis: datetime | None = None


@dataclass
class Invitation:
    """Une session invitée par qui tient l'entrée à en devenir exécutant — pas encore un droit :
    elle l'accepte (son claim devient exécutant) ou la décline. Elle vaut une fois, et seulement
    tant que l'entrée est prise par le même tenant (`valable`)."""
    entree_id: int
    session: str
    tenant: str
    par: str
    mot: str | None = None
    quand: datetime | None = None
    # En attente : `claim` est vide, et elle est `valable` tant que l'entrée est prise par
    # `tenant`. Acceptée : `claim` est celui qui l'a consommée — elle ne vaut plus rien, elle
    # dit seulement quelle session est derrière cet exécutant.
    valable: bool = True
    claim: str | None = None
    acceptee_le: datetime | None = None
    # Son numéro dans la base : de quoi la désigner sans dire l'identité de la session invitée
    # (la porte ne la montre pas à qui invite). `None` : construite hors de la base.
    id: int | None = None


@dataclass
class Activite:
    id: int
    entree_id: int
    texte: str
    par: str
    quand: datetime | None = None


@dataclass
class Proposition:
    id: int
    genre: str
    par: str
    etat: str
    entree_id: int | None = None
    # Bascule : la machine visée (`None` : aucune). Ordre : la machine ordonnée.
    machine: str | None = None
    # Ordre : les identifiants, dans l'ordre proposé.
    ordre: tuple[int, ...] = ()
    decidee_par: str | None = None
    creee_le: datetime | None = None
    decidee_le: datetime | None = None
    # Ordre accepté : ce qui s'est réellement appliqué (les prises ou closes depuis tombées,
    # l'ordre de l'owner s'il l'a réarrangé). Vide : pas un ordre accepté, ou une base sans
    # la colonne.
    ordre_applique: tuple[int, ...] = ()
    # Garer, reprendre : le chantier visé ; `ordre` porte alors les entrées touchées.
    chantier: str | None = None

    @property
    def modifiee(self) -> bool:
        """Acceptée, modifiée par l'owner : l'ordre appliqué n'est pas l'ordre proposé (les
        entrées tombées depuis mises à part)."""
        if not self.ordre_applique:
            return False
        garde = set(self.ordre_applique)
        return tuple(i for i in self.ordre if i in garde) != self.ordre_applique


@dataclass
class Epingle:
    id: int
    fiche: str
    cible: str
    rang: int
    par: str | None = None
    quand: datetime | None = None


@dataclass
class EtatDuClaim:
    """Ce que les gardes et les écarts savent d'un claim — lu au BSI par l'appelant."""
    sess_id: str
    statut: str | None = None
    type: str | None = None
    parent: str | None = None
    agent_session: str | None = None
    projet: str | None = None
    ouvert_le: datetime | None = None
    ferme_le: datetime | None = None
    # `expires_at` : `touch` le repousse à chaque signe de vie ; passé, le claim est planté.
    expire_le: datetime | None = None

    def vivant(self, maintenant: datetime) -> bool:
        """Ouvert, et un signe de vie dans sa durée (`expires_at` pas encore passé)."""
        expire = _date(self.expire_le)
        return self.statut == "open" and (expire is None or expire > maintenant)

    @property
    def concerne(self) -> bool:
        """Sa vie hors de la file est-elle un écart ? Toute session qui produit : un pilote, un
        worker, une session work ou brain — pas `explore`, `learning`, `chill`
        (`TYPES_SANS_ECART`, à trancher par l'owner). La garde d'une PR, elle, juge toute session
        à claim ouvert."""
        return bool(self.parent) or self.type not in TYPES_SANS_ECART


@dataclass
class Garde:
    """Ce que la garde d'une PR répond pour une session."""
    concernee: bool
    tient: bool
    entrees: list[Entree] = field(default_factory=list)
    refus: str | None = None
    raison: str = ""


@dataclass
class Ecart:
    """Ce qui ne se refuse pas, mais se signale.

    `genre` : `session_hors_file` (une session vivante qui ne tient aucune entrée prise),
    `entree_sans_etape` (une entrée prise sans étape écrite depuis plus que le seuil),
    `entree_orpheline` (une entrée tenue par un claim fermé, planté ou introuvable).
    `cible` : le claim ou `#<id>` ; `depuis` : depuis quand l'écart dure. `chantier` : celui de
    l'entrée, ou le projet du claim hors de la file (`None` : il n'en a pas) — de quoi le montrer
    au chantier."""
    genre: str
    cible: str
    texte: str
    depuis: datetime | None = None
    entree: int | None = None
    claim: str | None = None
    chantier: str | None = None


GENRES_ECART = ("session_hors_file", "entree_sans_etape", "entree_orpheline")


@dataclass
class Acteur:
    """Qui écrit dans la file : l'owner, ou une session par son claim (le plus ancien ouvert de
    sa session Claude Code). `claims` : tous ceux de cette session, lui compris — une session
    reprise après un plantage tient encore ce que son ancien claim a pris."""
    role: str
    par: str
    claims: tuple[str, ...] = ()
    projet: str | None = None
    type: str | None = None
    # L'identité de sa session (`agent_session` de son claim), lue au BSI par la porte : ce qui
    # dit qu'une invitation est la sienne. `None` : l'owner, ou un claim sans identité.
    session: str | None = None

    @classmethod
    def l_owner(cls) -> "Acteur":
        return cls(OWNER, OWNER)

    @classmethod
    def du_claim(cls, claim: EtatDuClaim, claims=()) -> "Acteur":
        """Un claim de type `pilote` a les droits du pilote ; tout autre type, ceux d'une session."""
        role = "pilote" if claim.type == "pilote" else "session"
        siens = tuple(sorted({claim.sess_id, *[c for c in claims if c]}))
        return cls(role, claim.sess_id, siens, claim.projet or None, claim.type, claim.agent_session or None)

    @property
    def siens(self) -> set[str]:
        return {self.par, *self.claims}

    def a_lui(self, e: "Entree") -> bool:
        """L'entrée est-elle la sienne ? Prise par l'un de ses claims, ou confiée à l'un d'eux ;
        à venir, ajoutée par l'un d'eux."""
        siens = self.siens
        if e.etat == "prise":
            return e.prise_par in siens or any(x.claim in siens for x in e.executants)
        return e.etat == "a_venir" and e.creee_par in siens

    def de_son_chantier(self, chantier: str | None) -> bool:
        """Le chantier est-il le sien ? Le projet de son claim, ou un chantier dont il est un
        sous-projet (`mon-jeu-site` est de `mon-jeu`). Un claim sans projet : non."""
        return bool(self.projet and chantier) and du_projet_du_chantier(self.projet, chantier)


def entree_exigee(parent: str | None, entree) -> None:
    """Un worker (un `parent`) s'ouvre sur l'entrée que son pilote lui confie — sinon le refus,
    avec la commande. Sans parent : rien à exiger."""
    if parent and (entree is None or str(entree).strip() == ""):
        raise SansEntree(
            f"un worker s'ouvre sur l'entrée qu'on lui confie : bsi-claim.sh open <sess_id> "
            f"--parent {parent} --entree <id> — l'entrée que le pilote tient "
            f"(brain file --prendre <id>, puis brain file pour la voir)")


@dataclass
class EtatDeLaFile:
    """La file telle qu'on la montre : par machine, les sans-machine à part, ce qui est proposé."""
    machines: dict[str, list[Entree]] = field(default_factory=dict)
    sans_machine: list[Entree] = field(default_factory=list)
    propositions: list[Proposition] = field(default_factory=list)
    # Les dernières faites ou retirées, si on les demande — les plus récentes d'abord.
    closes: list[Entree] = field(default_factory=list)
    # Les entrées garées, par chantier (chacun dans l'ordre de sa machine puis de son rang) : hors
    # des colonnes actives, visibles au chantier.
    garees: dict[str, list[Entree]] = field(default_factory=dict)
    # `False` sur une base sans les tables : la file n'y existe pas encore (≠ une file vide).
    presente: bool = True


# ── Les contrôles de forme ─────────────────────────────────────────────────

def _une_ligne(nom: str, valeur: str | None, maxi: int, requis: bool = False) -> str | None:
    if valeur is None or not str(valeur).strip():
        if requis:
            raise RefusDeFile(f"{nom} : requis")
        return None
    valeur = str(valeur).strip()
    if len(valeur) > maxi or any(c in valeur for c in "\n\r"):
        raise RefusDeFile(f"{nom} : une ligne, {maxi} caractères au plus")
    return valeur


def machine_valide(machine: str | None) -> str | None:
    """Le nom d'une machine, ou `None` (aucune : « là où il y a de la place »)."""
    if machine is None or machine == "":
        return None
    if not NOM.match(str(machine)):
        raise RefusDeFile(f"machine illisible : {machine!r} — un mot, sans espace")
    return str(machine)


def _ids(ids) -> list[int]:
    try:
        rendus = [int(i) for i in ids]
    except (TypeError, ValueError):
        raise RefusDeFile(f"un ordre est une liste d'identifiants : {ids!r}") from None
    if len(set(rendus)) != len(rendus):
        raise OrdreIncomplet("un identifiant apparaît deux fois dans l'ordre")
    return rendus


def du_projet_du_chantier(projet: str, chantier: str) -> bool:
    """Un projet est-il celui du chantier, ou l'un de ses sous-projets (`<chantier>-…`) ?"""
    return bool(chantier) and (projet == chantier or projet.startswith(chantier + "-"))


def appartenance(projet: str, fiche: str, chantier: str, par_la_file: dict[str, int]) -> dict | None:
    """D'où vient l'appartenance d'une fiche à un chantier ?

    `{"par": "projet"}` si la fiche est du projet du chantier (ou d'un sous-projet) ;
    `{"par": "file", "entree": <id>}` si une entrée de la file marquée de ce chantier la porte
    (`File.fiches_du_chantier`) ; `None` sinon. Le projet passe avant la file : une fiche qui est
    des deux se dit du projet."""
    if du_projet_du_chantier(projet, chantier):
        return {"par": "projet"}
    if fiche in par_la_file:
        return {"par": "file", "entree": par_la_file[fiche]}
    return None


class File:
    """La file et les épingles, posées sur un dépôt."""

    def __init__(self, depot: Depot) -> None:
        self.depot = depot
        self._file: bool | None = None
        self._epingles: bool | None = None
        self._activites: bool | None = None
        self._executants: bool | None = None
        self._table_invitations: bool | None = None
        self._ordre_applique: bool | None = None
        self._chantier_proposition: bool | None = None
        self._proposition_d_entree: bool | None = None

    # ── la base est-elle à jour ? ───────────────────────────────────────────

    @property
    def a_la_file(self) -> bool:
        """La base porte-t-elle `file_entrees` et `file_propositions` ? Demandé une fois."""
        if self._file is None:
            self._file = (self.depot.table_existe("file_entrees")
                          and self.depot.table_existe("file_propositions"))
        return self._file

    @property
    def a_les_epingles(self) -> bool:
        if self._epingles is None:
            self._epingles = self.depot.table_existe("epingles")
        return self._epingles

    @property
    def a_les_activites(self) -> bool:
        if self._activites is None:
            self._activites = self.depot.table_existe("file_activites")
        return self._activites

    @property
    def a_les_executants(self) -> bool:
        """La base porte-t-elle `file_executants` ? Sans elle, la file se lit sans exécutants."""
        if self._executants is None:
            self._executants = self.depot.table_existe("file_executants")
        return self._executants

    @property
    def a_les_invitations(self) -> bool:
        """La base porte-t-elle `file_invitations`, AVEC `claim` et `accepte_le` ? Sans la table,
        ou avec une table d'avant ces deux colonnes (une base à moitié mise à jour), rien ne
        s'invite et rien n'y est lu ni écrit — le reste de la file marche comme avant."""
        if self._table_invitations is None:
            self._table_invitations = (self.depot.table_existe("file_invitations")
                                       and self.depot.colonne_existe("file_invitations", "claim")
                                       and self.depot.colonne_existe("file_invitations", "accepte_le"))
        return self._table_invitations

    @property
    def a_l_ordre_applique(self) -> bool:
        """`file_propositions` porte-t-elle `ordre_applique` ? Sans elle, un ordre s'accepte tel
        quel, pas réarrangé."""
        if self._ordre_applique is None:
            self._ordre_applique = (self.a_la_file
                                    and self.depot.colonne_existe("file_propositions", "ordre_applique"))
        return self._ordre_applique

    @property
    def a_le_chantier(self) -> bool:
        """`file_propositions` porte-t-elle `chantier` ? Sans elle, garer et reprendre ne se
        proposent pas (le chantier visé ne serait pas gardé)."""
        if self._chantier_proposition is None:
            self._chantier_proposition = (self.a_la_file
                                          and self.depot.colonne_existe("file_propositions", "chantier"))
        return self._chantier_proposition

    @property
    def a_la_proposition(self) -> bool:
        """`file_entrees` porte-t-elle `proposee_a` et `proposee_le` ? Sans elles, l'owner ne
        propose pas une entrée à une session (rien ne s'en souviendrait)."""
        if self._proposition_d_entree is None:
            self._proposition_d_entree = (self.a_la_file
                                          and self.depot.colonne_existe("file_entrees", "proposee_a")
                                          and self.depot.colonne_existe("file_entrees", "proposee_le"))
        return self._proposition_d_entree

    def _exige_la_file(self) -> None:
        if not self.a_la_file:
            raise TablesAbsentes("cette base n'a pas encore les tables file_entrees et "
                                 "file_propositions — la mettre à jour")

    def _exige_les_epingles(self) -> None:
        if not self.a_les_epingles:
            raise TablesAbsentes("cette base n'a pas encore la table epingles — la mettre à jour")

    # ── lire ────────────────────────────────────────────────────────────────

    @staticmethod
    def _entree(r: dict) -> Entree:
        return Entree(int(r["id"]), r["titre"], r["chantier"], r.get("machine"), int(r["rang"] or 0),
                      r["etat"], bool(r.get("lourde")), r.get("fiche"), r.get("lien"),
                      r.get("prise_par"), r.get("creee_par"), r.get("creee_le"),
                      r.get("prise_le"), r.get("close_le"),
                      proposee_a=r.get("proposee_a"), proposee_le=r.get("proposee_le"))

    @property
    def _colonnes(self) -> str:
        """Le SELECT d'une entrée ; `proposee_a`, `proposee_le` si la base les porte."""
        return ("SELECT id, titre, chantier, machine, rang, etat, lourde, fiche, lien, prise_par, "
                "creee_par, creee_le, prise_le, close_le"
                + (", proposee_a, proposee_le" if self.a_la_proposition else "") + " FROM file_entrees")

    def entree(self, entree_id: int) -> Entree | None:
        self._exige_la_file()
        r = self.depot.query_one(self._colonnes + " WHERE id = %s", (int(entree_id),))
        return self._completes([self._entree(r)])[0] if r else None

    def _completes(self, entrees: list[Entree]) -> list[Entree]:
        """Chaque entrée avec sa dernière activité et ses exécutants — une requête pour toutes."""
        self._avec_executants(entrees)
        if not entrees or not self.a_les_activites:
            return entrees
        ids = [e.id for e in entrees]
        marques = ", ".join(["%s"] * len(ids))
        derniere = {}
        for r in self.depot.query(
                f"SELECT entree_id, texte, par, quand FROM file_activites WHERE entree_id IN ({marques}) "
                "ORDER BY quand, id", tuple(ids)):
            derniere[int(r["entree_id"])] = r
        for e in entrees:
            r = derniere.get(e.id)
            if r:
                e.activite, e.activite_par, e.activite_le = r["texte"], r["par"], r["quand"]
        return entrees

    def _avec_executants(self, entrees: list[Entree]) -> None:
        if not entrees or not self.a_les_executants:
            return
        par_id = {e.id: e for e in entrees}
        marques = ", ".join(["%s"] * len(par_id))
        for r in self.depot.query(
                f"SELECT entree_id, claim, depuis FROM file_executants WHERE entree_id IN ({marques}) "
                "ORDER BY depuis, id", tuple(par_id)):
            par_id[int(r["entree_id"])].executants.append(
                Executant(int(r["entree_id"]), r["claim"], r["depuis"]))

    def _connue(self, entree_id) -> Entree:
        try:
            ident = int(entree_id)
        except (TypeError, ValueError):
            raise Inconnue(f"entrée illisible : {entree_id!r}") from None
        e = self.entree(ident)
        if e is None:
            raise Inconnue(f"entrée inconnue : {ident}")
        return e

    def _actives_de(self, machine: str | None) -> list[Entree]:
        """Les entrées actives d'une machine (`None` : celles sans machine), prises d'abord,
        puis à venir dans leur rang."""
        if machine is None:
            lignes = self.depot.query(
                self._colonnes + " WHERE machine IS NULL AND etat IN ('a_venir', 'prise') "
                "ORDER BY rang, id")
        else:
            lignes = self.depot.query(
                self._colonnes + " WHERE machine = %s AND etat IN ('a_venir', 'prise') "
                "ORDER BY rang, id", (machine,))
        entrees = self._completes([self._entree(r) for r in lignes])
        return [e for e in entrees if e.etat == "prise"] + [e for e in entrees if e.etat == "a_venir"]

    def lister(self, machine: str | None = None, *, closes: int = 0) -> EtatDeLaFile:
        """La file : par machine (toutes, ou `machine` seule), les sans-machine à part, les
        propositions ouvertes ; et les `closes` dernières faites ou retirées, si on les demande.

        Une base sans les tables : `presente=False`, rien d'autre — pas d'erreur à la lecture."""
        if not self.a_la_file:
            return EtatDeLaFile(presente=False)
        machine = machine_valide(machine)
        etat = EtatDeLaFile()
        if machine:
            noms = [machine]
        else:
            noms = [r["machine"] for r in self.depot.query(
                "SELECT DISTINCT machine FROM file_entrees WHERE machine IS NOT NULL "
                "AND etat IN ('a_venir', 'prise') ORDER BY machine")]
        for nom in noms:
            etat.machines[nom] = self._actives_de(nom)
        etat.sans_machine = self._actives_de(None)
        etat.propositions = self.propositions()
        etat.garees = self._garees(machine)
        if closes:
            etat.closes = self._completes([self._entree(r) for r in self.depot.query(
                self._colonnes + " WHERE etat IN ('faite', 'retiree') ORDER BY close_le DESC, id DESC "
                "LIMIT %s", (int(closes),))])
        return etat

    def _garees(self, machine: str | None = None, chantier: str | None = None) -> dict[str, list[Entree]]:
        """Les entrées garées, par chantier — dans l'ordre de leur machine puis de leur rang."""
        sql = self._colonnes + " WHERE etat = 'garee'"
        params: tuple = ()
        if machine:
            sql += " AND machine = %s"
            params += (machine,)
        if chantier:
            sql += " AND chantier = %s"
            params += (chantier,)
        garees: dict[str, list[Entree]] = {}
        for e in self._completes([self._entree(r) for r in self.depot.query(
                sql + " ORDER BY chantier, machine, rang, id", params)]):
            garees.setdefault(e.chantier, []).append(e)
        return garees

    def chantiers(self) -> list[str]:
        """Les chantiers de la file : un chantier existe dès qu'une entrée le porte (hors les
        retirées), triés. Une base sans les tables : aucun."""
        if not self.a_la_file:
            return []
        return [r["chantier"] for r in self.depot.query(
            "SELECT DISTINCT chantier FROM file_entrees WHERE etat <> 'retiree' ORDER BY chantier")]

    def fiches_du_chantier(self, chantier: str) -> dict[str, int]:
        """Les fiches que la file rattache à `chantier` : `{fiche: id de l'entrée qui la porte}`.

        Toute entrée marquée de ce chantier qui porte une fiche, hors les retirées (une entrée
        retirée n'a jamais été le travail). Une fiche portée par plusieurs entrées se dit par la
        plus utile : une entrée active avant une garée avant une faite, puis la plus récente.
        Une base sans les tables : rien."""
        if not self.a_la_file or not chantier:
            return {}
        urgence = {"prise": 0, "a_venir": 1, "garee": 2, "faite": 3}
        rangees = self.depot.query(
            "SELECT id, fiche, etat FROM file_entrees WHERE chantier = %s AND fiche IS NOT NULL "
            "AND etat <> 'retiree'", (chantier,))
        choisies: dict[str, tuple[int, int]] = {}
        for r in rangees:
            cle = (urgence.get(r["etat"], 4), -int(r["id"]))
            if r["fiche"] not in choisies or cle < choisies[r["fiche"]]:
                choisies[r["fiche"]] = cle
        return {fiche: -cle[1] for fiche, cle in choisies.items()}

    # ── écrire ──────────────────────────────────────────────────────────────

    def _rang_en_bas(self, machine: str | None) -> int:
        if machine is None:
            r = self.depot.query_one(
                "SELECT MAX(rang) AS m FROM file_entrees WHERE machine IS NULL "
                "AND etat IN ('a_venir', 'prise')")
        else:
            r = self.depot.query_one(
                "SELECT MAX(rang) AS m FROM file_entrees WHERE machine = %s "
                "AND etat IN ('a_venir', 'prise')", (machine,))
        return int((r or {}).get("m") or 0) + 1

    def ajouter(self, *, titre: str, chantier: str, par: str, machine: str | None = None,
                fiche: str | None = None, lien: str | None = None, lourde: bool = False,
                prendre: bool = False) -> Entree:
        """Une entrée à venir, en bas de sa machine (ou des sans-machine).

        `prendre` : ajoutée PRISE par `par`, d'un seul geste — une session inscrit le travail
        qu'elle fait déjà, et personne ne le lui prend entre les deux (`brain file --ajouter …
        --prendre`)."""
        self._exige_la_file()
        titre = _une_ligne("titre", titre, 255, requis=True)
        chantier = _une_ligne("chantier", chantier, 64, requis=True)
        if not NOM.match(chantier):
            raise RefusDeFile(f"chantier illisible : {chantier!r} — le nom du projet, sans espace")
        fiche = _une_ligne("fiche", fiche, 64)
        if fiche and not FICHE.match(fiche):
            raise RefusDeFile(f"fiche illisible : {fiche!r} — attendu PREFIXE-<numéro>")
        lien = _une_ligne("lien", lien, 255)
        par = _une_ligne("par", par, 128, requis=True)
        machine = machine_valide(machine)
        quand = _maintenant()
        # L'identifiant de CETTE ligne, pas « la plus récente de cet auteur pour ce titre ».
        return self.entree(self.depot.insere(
            "INSERT INTO file_entrees (titre, chantier, fiche, lien, machine, rang, lourde, etat, "
            "creee_par, creee_le, prise_par, prise_le) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (titre, chantier, fiche, lien, machine, self._rang_en_bas(machine), 1 if lourde else 0,
             "prise" if prendre else "a_venir", par, quand, par if prendre else None,
             quand if prendre else None)))

    @staticmethod
    def _a_d_autres(e: Entree, par: str | None, claims=()) -> bool:
        """L'entrée est-elle proposée à quelqu'un d'autre que `par` (ou l'un de ses `claims`) ?
        Sans `par`, toute entrée proposée est à quelqu'un d'autre."""
        if not e.proposee_a:
            return False
        return e.proposee_a not in {p for p in (par, *claims) if p}

    def suivant(self, machine: str, *, place_pour_du_lourd: bool, par: str | None = None,
                claims=(), chantier_de=None) -> Entree | None:
        """La prochaine entrée pour `machine` : la première à venir de la machine, sinon la
        première sans machine. Une lourde est sautée quand l'appelant dit qu'il n'y a pas de
        place pour du lourd — la suivante légère passe. Rien n'est pris : voir `prendre`.

        Une entrée proposée à une autre session est sautée aussi : `par` (et ses `claims`, ceux
        de la même session) dit qui demande ; sans lui, toute entrée proposée est sautée.

        `chantier_de` (un `Acteur` de rôle session) : seules ses entrées comptent — celles de son
        chantier, et celles qu'on lui propose ; une session ne prend pas le travail d'un autre
        chantier."""
        self._exige_la_file()
        machine = machine_valide(machine)
        if machine is None:
            raise RefusDeFile("suivant : pour quelle machine ?")
        for groupe in (machine, None):
            for e in self._actives_de(groupe):
                if e.etat != "a_venir":
                    continue
                if e.lourde and not place_pour_du_lourd:
                    continue
                if self._a_d_autres(e, par, claims):
                    continue
                if chantier_de is not None and not (chantier_de.de_son_chantier(e.chantier)
                                                    or e.proposee_a in chantier_de.siens):
                    continue
                return e
        return None

    def lourdes_prises(self) -> int:
        """Combien d'entrées lourdes sont prises en ce moment, toutes machines confondues — ce
        que la porte compte, avec la charge mesurée, pour dire s'il reste de la place."""
        self._exige_la_file()
        r = self.depot.query_one(
            "SELECT COUNT(*) AS n FROM file_entrees WHERE etat = 'prise' AND lourde = 1")
        return int((r or {}).get("n") or 0)

    def prendre(self, entree_id: int, *, par: str, machine: str | None = None, claims=(),
                outrepasse: bool = False) -> Entree:
        """À venir → prise, par `par`. Une entrée sans machine reçoit celle qui la prend.

        La première arrivée l'a : l'écriture ne passe que si l'entrée est ENCORE à venir —
        deux sessions qui prennent la même en même temps, une seule l'obtient.

        Une entrée proposée à une session ne se prend que par elle (`par`, ou l'un de ses `claims`) :
        une autre, `ProposeeAUneAutre` ; la proposition tombe à la prise. `outrepasse` : l'owner,
        qui l'a proposée, la reprend."""
        self._exige_la_file()
        e = self._connue(entree_id)
        par = _une_ligne("par", par, 128, requis=True)
        machine = machine_valide(machine)
        if e.etat == "prise":
            raise DejaPrise(f"entrée {e.id} déjà prise par {e.prise_par} — si elle est orpheline : "
                            f"brain file --reprendre-entree {e.id}")
        if e.etat != "a_venir":
            raise EtatInterdit(f"entrée {e.id} {e.etat} : seule une entrée à venir se prend")
        if not outrepasse and self._a_d_autres(e, par, claims):
            raise ProposeeAUneAutre(
                f"entrée {e.id} proposée à {e.proposee_a} : elle la prend ou la décline "
                f"(brain file --decliner {e.id} --mot \"…\") — pas {par}. Pour une autre entrée : "
                "brain file --suivant <machine>")
        cible = e.machine or machine
        rang = e.rang if e.machine else self._rang_en_bas(cible)
        # La proposition tombe avec la prise : l'entrée prise est à celui qui la tient.
        tombe = ", proposee_a = NULL, proposee_le = NULL" if self.a_la_proposition else ""
        n = self.depot.execute(
            "UPDATE file_entrees SET etat = 'prise', prise_par = %s, prise_le = %s, machine = %s, "
            f"rang = %s{tombe} WHERE id = %s AND etat = 'a_venir'",
            (par, _maintenant(), cible, rang, e.id))
        if not n:
            actuelle = self._connue(e.id)
            raise DejaPrise(f"entrée {e.id} prise entre-temps par {actuelle.prise_par}")
        return self._connue(e.id)

    def reprendre_entree(self, entree_id: int, *, par: str, claims: dict[str, EtatDuClaim | None]) -> Entree:
        """Transfère directement une prise orpheline. La porte fournit les claims
        du tenant, des exécutants et les autres claims de leurs sessions, après autorisation.
        Plus strict que ecarts() : un claim absent ou encore ouvert, même expiré, peut
        déclencher une alerte mais ne permet jamais de reprendre le travail.
        Un autre claim non fini de la même session bloque, sauf le repreneur lui-même.

        Ces écritures ne sont pas atomiques. Après le transfert, une panne peut laisser
        les anciennes délégations (et leurs droits) ou empêcher la trace de reprise."""
        e = self._connue(entree_id)
        par = _une_ligne("par", par, 128, requis=True)
        if e.etat != "prise" or not CLAIM.match(e.prise_par or ""):
            raise EtatInterdit(f"entrée {e.id} : seule une entrée prise par un claim se reprend")
        tenants = {e.prise_par, *(x.claim for x in e.executants)}
        if par in tenants:
            raise DejaPrise(f"entrée {e.id} déjà tenue par {par}")
        sessions = {c.agent_session for c in claims.values()
                    if c and c.sess_id != par and c.agent_session and c.statut not in CLAIMS_FINIS}
        for tenant in tenants:
            c = claims.get(tenant)
            if not c or c.statut not in CLAIMS_FINIS or c.agent_session in sessions:
                raise DejaPrise(f"entrée {e.id} : fin de session non confirmée pour {tenant}")

        # Une délégation arrivée pendant la vérification impose de relire les claims.
        garde = (" AND (SELECT COUNT(*) FROM file_executants WHERE entree_id = %s) = %s"
                 if self.a_les_executants else "")
        params = (e.id, len(e.executants)) if garde else ()
        n = self.depot.execute(
            "UPDATE file_entrees SET prise_par = %s, prise_le = %s "
            "WHERE id = %s AND etat = 'prise' AND prise_par = %s" + garde,
            (par, _maintenant(), e.id, e.prise_par, *params))
        if not n:
            raise DejaPrise(f"entrée {e.id} modifiée entre-temps : relire la file")
        # Un worker qui revient sous un autre claim hérite des droits de ses anciens
        # claims. Détacher uniquement les délégations vérifiées, jamais celles du repreneur.
        if e.executants:
            marques = ", ".join(["%s"] * len(e.executants))
            self.depot.execute(
                f"DELETE FROM file_executants WHERE entree_id = %s AND claim IN ({marques})",
                (e.id, *(x.claim for x in e.executants)))
        if self.a_les_activites:
            return self.dire_activite(e.id, f"Reprise de {e.prise_par}", par=par)
        return self._connue(e.id)

    # ── les droits ─────────────────────────────────────────────────

    def autoriser(self, geste: str, acteur: Acteur, *, entree_id=None, chantier: str | None = None,
                  genre: str | None = None, invitee: str | None = None) -> None:
        """Le geste est-il permis à `acteur` ? Rien, ou `Interdit` — qui dit quoi faire à la place.

        L'owner fait tout. Un pilote garde ses droits d'origine (ajouter, prendre, finir, dire
        l'étape de ce qu'il tient, décliner, proposer). Une session inscrit et prend son travail
        dans son chantier, et ne touche que ses entrées (`Acteur.a_lui`). Ce qui est réservé à
        l'owner (`GESTES_DE_L_OWNER`) : un pilote le propose, une session non. Les règles du
        geste lui-même (l'état de l'entrée, la proposition à une autre…) restent au geste."""
        if geste not in GESTES:
            raise RefusDeFile(f"geste inconnu : {geste!r} — attendu {', '.join(GESTES)}")
        if geste in ("accepter_invitation", "decliner_invitation"):
            # Elle seule : la session invitée, par son identité — AVANT la sortie de l'owner, qui
            # n'accepte pas à la place d'un autre (il invite, ou il révoque).
            verbe = "accepter" if geste == "accepter_invitation" else "décliner"
            if acteur.role == OWNER or not acteur.session:
                raise Interdit(f"{verbe} une invitation : seule la session invitée le fait — "
                               + ("l'owner invite ou révoque, il n'accepte pas pour un autre"
                                  if acteur.role == OWNER else
                                  "ton claim ne porte pas d'identité de session, rien ne dit que c'est toi"))
            if acteur.role not in ROLES:
                raise Interdit(f"rôle inconnu : {acteur.role!r}")
            e = self._connue(entree_id) if entree_id is not None else None
            if e is None or not self.invitations(entree_id=e.id, session=acteur.session, caduques=True):
                raise Interdit(f"{verbe} une invitation : ta session n'est pas invitée sur cette entrée — "
                               "le pilote qui la tient t'invite d'abord, ou l'owner")
            return
        if acteur.role == OWNER:
            return
        if acteur.role not in ROLES:
            raise Interdit(f"rôle inconnu : {acteur.role!r}")
        session = acteur.role == "session"
        if geste in GESTES_DE_L_OWNER:
            if geste == "ordre" and session:
                raise Interdit(
                    "une session ne réordonne pas la file d'une machine : l'owner l'ordonne (un pilote le lui "
                    "propose) — ton travail, tu l'inscris et le prends : brain file --ajouter \"<titre>\" "
                    f"--chantier {acteur.projet or '<ton projet>'} --prendre")
            if session:
                raise Interdit(f"réservé à l'owner — une session ne touche que ses entrées ({geste} : "
                               "l'owner le fait, un pilote le lui propose)")
            raise Interdit("réservé à l'owner — une session pilote le propose : POST /file/propositions "
                           "(brain file --proposer …)")
        e = self._connue(entree_id) if entree_id is not None else None
        if geste in ("inviter", "revoquer_invitation"):
            # Qui TIENT l'entrée — un pilote, ou une session qui produit (work, brain) sur la
            # sienne — ou l'owner. Une entrée seulement confiée ne donne pas ce droit, les
            # autres types de session non plus.
            verbe = "inviter un exécutant" if geste == "inviter" else "révoquer une invitation"
            if e is None or e.etat != "prise" or e.prise_par not in acteur.siens:
                tient = f"tenue par {e.prise_par}" if e is not None and e.etat == "prise" else "pas prise"
                raise Interdit(f"{verbe} : seule la session qui TIENT l'entrée le fait, ou l'owner "
                               f"({tient}) — une entrée confiée ne donne pas ce droit")
            if acteur.role != "pilote" and acteur.type not in TYPES_QUI_INVITENT:
                raise Interdit(f"{verbe} : un pilote, ou une session {' ou '.join(TYPES_QUI_INVITENT)} sur "
                               f"l'entrée qu'elle tient — pas une session {acteur.type or 'sans type'} : "
                               "demande-le à l'owner")
            if geste == "revoquer_invitation":
                # Qui tient l'entrée — pilote compris — n'annule que SA propre invitation. Celle
                # de l'owner lui est réservée (tranché de l'owner) : on la lui signale, on ne la
                # défait pas. Et il faut dire laquelle : le droit se juge sur CETTE invitation.
                if not invitee:
                    raise Interdit("révoquer une invitation : dis laquelle (la session invitée) — on n'annule "
                                   "que sa propre invitation")
                lignes = self._invitations(e.id, invitee)
                en_attente = [i for i in lignes if i.claim is None]
                if not en_attente:
                    raise Interdit(f"révoquer une invitation : {invitee} n'a pas d'invitation en attente sur cette "
                                   "entrée" + (" — la sienne est déjà acceptée : c'est un exécutant, il se retire "
                                               "(retirer un exécutant)" if lignes else ""))
                if en_attente[0].par not in acteur.siens:
                    de_l_owner = en_attente[0].par == OWNER
                    raise Interdit(
                        f"révoquer une invitation : celle-ci a été faite par {en_attente[0].par}, pas par toi — "
                        + ("une invitation de l'owner lui est réservée : signale-lui que tu n'en veux pas, lui "
                           "seul l'annule" if de_l_owner else
                           "on n'annule que sa propre invitation ; demande-le à l'owner"))
            return
        if geste == "retirer_executant":
            # Le pilote qui TIENT l'entrée, ou l'owner (tranché de l'owner) : les deux conditions.
            # Tenir le rôle sans tenir CETTE entrée ne suffit pas ; la tenir sans être pilote non
            # plus — une session ordinaire le demande à l'owner. Un exécutant, à qui elle est
            # seulement confiée, ne retire pas un autre exécutant.
            if e is None or e.etat != "prise" or e.prise_par not in acteur.siens:
                tient = f"tenue par {e.prise_par}" if e is not None and e.etat == "prise" else "pas prise"
                raise Interdit(f"retirer un exécutant : seul le pilote qui TIENT l'entrée le fait, ou l'owner "
                               f"({tient}) — une entrée confiée ne donne pas ce droit")
            if acteur.role != "pilote":
                raise Interdit("retirer un exécutant : seul un pilote qui TIENT l'entrée le fait, ou l'owner — "
                               "ta session la tient sans être pilote : elle peut y inviter, pas en retirer ; "
                               "demande-le à l'owner")
            return
        if geste == "activite" and e is not None and e.etat == "prise" and not acteur.a_lui(e):
            raise Interdit(f"l'entrée {e.id} est tenue par {e.prise_par} : seule la session qui la tient "
                           "dit son activité")
        if not session:
            return
        if geste == "ajouter":
            if not acteur.projet:
                raise Interdit("une session inscrit son travail dans son chantier, et son claim n'a pas de "
                               "projet : rouvre-le avec --project <projet> (bsi-claim.sh), ou demande au pilote")
            if chantier and not acteur.de_son_chantier(chantier):
                raise Interdit(f"une session inscrit son travail dans son chantier : --chantier {acteur.projet} "
                               f"(le projet de son claim), pas {chantier}")
        elif geste == "suivant":
            if not acteur.projet:
                raise Interdit("une session prend le travail de son chantier, et son claim n'a pas de projet : "
                               "brain file --prendre <id> (une entrée qu'on te propose), ou --ajouter")
        elif geste == "reprendre_entree":
            if not e or not acteur.de_son_chantier(e.chantier):
                raise Interdit("une session reprend seulement une entrée de son chantier")
        elif geste == "prendre" and e is not None:
            if not (acteur.de_son_chantier(e.chantier) or e.proposee_a in acteur.siens
                    or e.creee_par in acteur.siens):
                raise Interdit(f"l'entrée {e.id} est du chantier {e.chantier}, pas du tien "
                               f"({acteur.projet or 'ton claim est sans projet'}) : une session prend le travail "
                               "de son chantier — brain file --ajouter \"<titre>\" --chantier "
                               f"{acteur.projet or '<ton projet>'} --prendre")
        elif geste in ("finir", "activite") and e is not None and not acteur.a_lui(e):
            tient = f"tenue par {e.prise_par}" if e.etat == "prise" else f"ajoutée par {e.creee_par}"
            raise Interdit(f"l'entrée {e.id} n'est pas à toi ({tient}) : une session ne touche que ses "
                           "entrées — celles qu'elle a prises, ou ajoutées et encore à venir")
        elif geste == "proposer":
            if genre != "retrait":
                raise Interdit(f"une session ne propose pas de {genre or 'geste'} : l'ordre de la file est à "
                               "l'owner (un pilote le lui propose) — elle propose seulement de retirer l'une de "
                               "ses entrées (brain file --proposer retrait --entree <id>)")
            if e is not None and not acteur.a_lui(e):
                raise Interdit(f"l'entrée {e.id} n'est pas à toi : une session ne propose de retirer que ses "
                               "entrées")

    # ── proposer une entrée à une session ──────────────────────────

    def proposer_a(self, entree_id, claim: str | None) -> Entree:
        """L'owner propose une entrée À VENIR à la session `claim` : elle seule la prend, ou la
        décline (`decliner`). `claim` `None` : la proposition se retire, l'entrée redevient à
        tous. Proposer à une autre session remplace la proposition. L'émetteur est l'owner : la
        porte le décide, et envoie le signal. Une base sans les colonnes : `TablesAbsentes`."""
        self._exige_la_file()
        e = self._connue(entree_id)
        if not self.a_la_proposition:
            raise TablesAbsentes("cette base n'a pas encore les colonnes proposee_a et proposee_le "
                                 "de file_entrees — la mettre à jour")
        if e.etat != "a_venir":
            raise EtatInterdit(f"entrée {e.id} {e.etat} : seule une entrée à venir se propose")
        if claim is None:
            self.depot.execute("UPDATE file_entrees SET proposee_a = NULL, proposee_le = NULL "
                               "WHERE id = %s", (e.id,))
            return self._connue(e.id)
        claim = _une_ligne("session", claim, 128, requis=True)
        if not CLAIM.match(claim):
            raise RefusDeFile(f"session illisible : {claim!r} — le claim d'une session (sess-…)")
        self.depot.execute("UPDATE file_entrees SET proposee_a = %s, proposee_le = %s WHERE id = %s "
                           "AND etat = 'a_venir'", (claim, _maintenant(), e.id))
        return self._connue(e.id)

    def decliner(self, entree_id, *, par: str, mot: str, claims=()) -> Entree:
        """La session à qui l'entrée est proposée la décline, avec un mot : l'entrée redevient à
        tous. Seule la session visée (`par`, ou l'un de ses `claims`) décline ; le mot est exigé —
        la porte le dit à l'owner par un signal, rien ne le garde ici."""
        self._exige_la_file()
        e = self._connue(entree_id)
        par = _une_ligne("par", par, 128, requis=True)
        mot = _une_ligne("mot", mot, 200, requis=True)
        if not e.proposee_a:
            raise EtatInterdit(f"entrée {e.id} n'est proposée à personne : rien à décliner")
        if e.proposee_a not in {par, *[c for c in claims if c]}:
            raise ProposeeAUneAutre(f"entrée {e.id} proposée à {e.proposee_a}, pas à {par} : "
                                    "seule la session visée la décline")
        self.depot.execute("UPDATE file_entrees SET proposee_a = NULL, proposee_le = NULL "
                           "WHERE id = %s", (e.id,))
        return self._connue(e.id)

    def _encore_tenue(self, tenue_par) -> tuple[str, tuple]:
        """La condition SQL « l'entrée est ENCORE tenue par l'un de ces claims » — prise par l'un
        d'eux, ou confiée à l'un d'eux — et ses paramètres ; vide si `tenue_par` est `None`.

        Elle se joue dans l'écriture même : un exécutant autorisé un instant plus tôt, puis
        retiré (`retirer_executant`), n'écrit plus. Une entrée à venir n'a pas de tenant : elle
        passe, ses droits sont ceux de qui l'a ajoutée (`autoriser`)."""
        if tenue_par is None:
            return "", ()
        siens = tuple(sorted({c for c in tenue_par if c}))
        if not siens:
            return " AND prise_par IS NULL", ()
        marques = ", ".join(["%s"] * len(siens))
        confiee = (f" OR EXISTS (SELECT 1 FROM file_executants x WHERE x.entree_id = file_entrees.id "
                   f"AND x.claim IN ({marques}))" if self.a_les_executants else "")
        return (f" AND (prise_par IS NULL OR prise_par IN ({marques}){confiee})",
                siens * (2 if confiee else 1))

    def _plus_tenue(self, e: Entree, tenue_par) -> None:
        """Après une écriture qui n'a rien écrit : `PasTenue` si l'entrée, relue, est prise sans
        être à l'un de ces claims — le cas d'une délégation retirée entre l'accord et l'écriture."""
        if tenue_par is None:
            return
        siens = {c for c in tenue_par if c}
        a = self._connue(e.id)
        if a.etat == "prise" and a.prise_par not in siens and not any(x.claim in siens for x in a.executants):
            raise PasTenue(f"entrée {a.id} : elle n'est pas, ou plus, à toi (tenue par {a.prise_par}) — si elle "
                           "t'était confiée, la délégation a été retirée ; rends ce que tu as produit au pilote")

    def finir(self, entree_id: int, *, par: str, lien: str | None = None, tenue_par=None) -> Entree:
        """Prise (ou à venir) → faite, avec sa trace : le lien de l'entrée, ou `lien` donné à la
        fin (une PR `dépôt#12`, une fiche `MON-12`, une adresse), qui devient le sien. Sans
        l'un ni l'autre : `SansTrace` — l'owner compris, une entrée ne se ferme pas sans
        trace ; `retirer` reste pour ce qui ne se fera pas.

        `tenue_par` (les claims de la session qui écrit ; `None` : l'owner, non vérifié) : la fin
        ne s'écrit que si l'entrée est ENCORE tenue par l'un d'eux à l'instant de l'écriture —
        sinon `PasTenue`. La porte le donne pour toute session."""
        self._exige_la_file()
        e = self._connue(entree_id)
        self._pas_garee(e)
        if e.etat not in ACTIVES:
            raise EtatInterdit(f"entrée {e.id} déjà {e.etat}")
        lien = _une_ligne("lien", lien, 255)
        if lien and not LIEN.match(lien):
            raise RefusDeFile(f"lien illisible : {lien!r} — une PR (dépôt#12), une fiche (MON-12) "
                              "ou une adresse (https://…)")
        trace = lien or e.lien
        if not trace:
            raise SansTrace(f"entrée {e.id} sans lien : une entrée ne se ferme pas sans trace — "
                            f"brain file --finir {e.id} --lien <dépôt#n | FICHE-n>")
        encore, siens = self._encore_tenue(tenue_par)
        n = self.depot.execute(
            "UPDATE file_entrees SET etat = 'faite', close_le = %s, lien = %s, "
            "prise_par = COALESCE(prise_par, %s) WHERE id = %s AND etat = %s "
            "AND (prise_par = %s OR (prise_par IS NULL AND %s IS NULL))" + encore,
            (_maintenant(), trace, par, e.id, e.etat, e.prise_par, e.prise_par, *siens))
        if not n:
            self._plus_tenue(e, tenue_par)
            raise EtatInterdit(f"entrée {e.id} modifiée entre-temps : relire la file")
        return self._connue(e.id)

    def dire_activite(self, entree_id: int, texte: str, *, par: str, tenue_par=None) -> Entree:
        """L'étape en cours d'une entrée PRISE (« export du décor »), dite par `par`.

        Qui a le droit (celui qui la tient, l'owner) : la porte le décide. Ici : l'entrée est
        prise, le texte tient sur une ligne. Chaque étape reste, la dernière est l'activité.

        `tenue_par` : comme pour `finir` — l'étape ne s'écrit que si l'entrée est encore tenue
        par l'un de ces claims à l'instant de l'écriture, sinon `PasTenue`."""
        e = self._connue(entree_id)
        if not self.a_les_activites:
            raise TablesAbsentes("cette base n'a pas encore la table file_activites — la mettre à jour")
        texte = _une_ligne("activité", texte, 200, requis=True)
        par = _une_ligne("par", par, 128, requis=True)
        if e.etat != "prise":
            raise EtatInterdit(f"entrée {e.id} {e.etat} : seule une entrée prise a une activité")
        encore, siens = self._encore_tenue(tenue_par)
        n = self.depot.execute(
            "INSERT INTO file_activites (entree_id, texte, par, quand) "
            "SELECT id, %s, %s, %s FROM file_entrees WHERE id = %s AND etat = 'prise'" + encore,
            (texte, par, _maintenant(), e.id, *siens))
        if not n:
            self._plus_tenue(e, tenue_par)
            raise EtatInterdit(f"entrée {e.id} modifiée entre-temps : relire la file")
        return self._connue(e.id)

    # ── les exécutants ─────────────────────────────────────────────

    def confiable(self, entree_id, *, pilote: str | None = None, claims_du_pilote=()) -> Entree:
        """L'entrée qu'on peut confier à un worker, ou le refus — SANS rien écrire : la porte
        le demande AVANT d'ouvrir le claim du worker, pour ne pas ouvrir un claim relié à rien.

        Seule une entrée PRISE se confie : le pilote la prend d'abord (`brain file --prendre`),
        puis la confie. Une à venir confiée passerait « prise » en douce, par qui ? — le refus
        dit de la prendre. Une faite ou retirée est close : rien à y faire travailler.

        `pilote` (le claim parent du worker) : il doit TENIR l'entrée — `prise_par` est son
        claim, ou l'un de `claims_du_pilote` (les claims de la même session : un pilote repris
        après un plantage en a un nouveau). Sinon `PasTenue`."""
        self._exige_la_file()
        e = self._connue(entree_id)
        if e.etat == "a_venir":
            raise EtatInterdit(f"entrée {e.id} à venir : prends-la d'abord (brain file --prendre {e.id}), "
                               "puis confie-la")
        if e.etat != "prise":
            raise EtatInterdit(f"entrée {e.id} {e.etat} : une entrée close ne se confie pas")
        if pilote and e.prise_par not in {pilote, *[c for c in claims_du_pilote if c]}:
            raise PasTenue(
                f"entrée {e.id} prise par {e.prise_par}, pas par {pilote} : un pilote ne confie que ce "
                f"qu'il tient — prends une entrée à venir (brain file --prendre <id>) et confie-la, "
                f"ou laisse {e.prise_par} la confier")
        return e

    def confier(self, entree_id, claim: str, *, pilote: str | None = None, claims_du_pilote=()) -> Executant:
        """L'entrée PRISE confiée au claim `claim` (un worker) : le lien est gardé, depuis
        maintenant. Mêmes refus que `confiable` ; une base sans la table : `TablesAbsentes`."""
        e = self.confiable(entree_id, pilote=pilote, claims_du_pilote=claims_du_pilote)
        if not self.a_les_executants:
            raise TablesAbsentes("cette base n'a pas encore la table file_executants — la mettre à jour")
        claim = _une_ligne("claim", claim, 128, requis=True)
        if self.depot.query_one("SELECT id FROM file_executants WHERE entree_id = %s AND claim = %s",
                                (e.id, claim)):
            raise RefusDeFile(f"entrée {e.id} déjà confiée à {claim}")
        quand = _maintenant()
        n = self.depot.execute(
            "INSERT INTO file_executants (entree_id, claim, depuis) "
            "SELECT id, %s, %s FROM file_entrees WHERE id = %s AND etat = 'prise' AND prise_par = %s",
            (claim, quand, e.id, e.prise_par))
        if not n:
            raise EtatInterdit(f"entrée {e.id} modifiée entre-temps : relire la file")
        return Executant(e.id, claim, quand)

    # ── l'invitation : le pilote invite, l'exécutant accepte ───────

    def _exige_les_invitations(self) -> None:
        self._exige_la_file()
        if not self.a_les_invitations:
            raise TablesAbsentes("cette base n'a pas encore la table file_invitations (avec ses colonnes "
                                 "claim et accepte_le) — la mettre à jour")

    @staticmethod
    def _invitation(r: dict) -> Invitation:
        claim = r.get("claim") or None
        return Invitation(int(r["entree_id"]), r["session"], r["tenant"], r["par"], r.get("mot"), r.get("quand"),
                          valable=(claim is None and r.get("etat") == "prise"
                                   and r.get("prise_par") == r["tenant"]),
                          claim=claim, acceptee_le=r.get("accepte_le"),
                          id=int(r["id"]) if r.get("id") is not None else None)

    def _invitations(self, entree_id=None, session: str | None = None) -> list[Invitation]:
        """Toutes les lignes — en attente, caduques, acceptées — la plus ancienne d'abord."""
        if not self.a_la_file or not self.a_les_invitations:
            return []
        ou, params = [], []
        if entree_id is not None:
            ou.append("i.entree_id = %s")
            params.append(self._connue(entree_id).id)
        if session is not None:
            ou.append("i.session = %s")
            params.append(session)
        return [self._invitation(r) for r in self.depot.query(
            "SELECT i.id, i.entree_id, i.session, i.tenant, i.par, i.mot, i.quand, i.claim, i.accepte_le, "
            "e.etat, e.prise_par FROM file_invitations i JOIN file_entrees e ON e.id = i.entree_id"
            + (" WHERE " + " AND ".join(ou) if ou else "") + " ORDER BY i.quand, i.id", tuple(params))]

    def invitations(self, *, entree_id=None, session: str | None = None,
                    caduques: bool = False) -> list[Invitation]:
        """Les invitations EN ATTENTE — d'une entrée, d'une session, ou toutes — la plus ancienne
        d'abord. Seules les valables, sauf `caduques` : une invitation ne vaut que tant que
        l'entrée est prise par le tenant qui l'a faite. Les acceptées n'y sont jamais (elles
        se lisent sur l'exécutant : `session_de`). Vide sur une base sans la table."""
        lues = [i for i in self._invitations(entree_id, session) if i.claim is None]
        return lues if caduques else [i for i in lues if i.valable]

    def session_de(self, entree_id, claim: str) -> str | None:
        """La session derrière un exécutant, s'il l'est devenu par une invitation — sinon `None`
        (confié par l'ancienne porte, ou une base sans la table)."""
        return next((i.session for i in self._invitations(entree_id) if i.claim == claim), None)

    def inviter(self, entree_id, session: str, *, par: str, mot: str | None = None) -> Invitation:
        """Invite `session` (l'identité d'une session, pas un claim) à devenir exécutant de cette
        entrée PRISE. Rien ne lui est confié : elle accepte (`accepter_invitation`) ou décline.

        `mot` : les limites de la mission, une ligne. L'invitée doit pouvoir lire ce qu'on lui
        demande avant d'accepter : une entrée sans fiche ni lien ne s'invite pas sans `mot`.

        Une ligne par session et par entrée. Refusée si la session y est déjà invitée, ou déjà
        exécutante par une invitation acceptée — on la retire d'abord (`retirer_executant`).
        Une ligne morte (caduque : l'entrée a changé de tenant ; ou acceptée par un claim qui
        n'est plus exécutant) est remplacée. Qui a le droit : `autoriser`."""
        self._exige_les_invitations()
        e = self._connue(entree_id)
        session = _une_ligne("session", session, 128, requis=True)
        if not SESSION.match(session):
            raise RefusDeFile(f"session illisible : {session!r} — l'identité d'une session, un mot sans espace")
        par = _une_ligne("par", par, 128, requis=True)
        mot = _une_ligne("mot", mot, 200)
        if e.etat != "prise" or not e.prise_par:
            raise EtatInterdit(f"entrée {e.id} {e.etat} : on n'invite que sur une entrée prise — "
                               f"prends-la d'abord (brain file --prendre {e.id})")
        if not (mot or e.fiche or e.lien):
            raise RefusDeFile(f"entrée {e.id} sans fiche ni lien : dis la mission et ses limites (un mot) — "
                              "l'invitée doit pouvoir lire ce qu'elle accepte")
        executants = {x.claim for x in e.executants}
        for i in self._invitations(e.id, session):
            if i.valable:
                raise RefusDeFile(f"entrée {e.id} : {session} y est déjà invitée")
            if i.claim and i.claim in executants:
                raise RefusDeFile(f"entrée {e.id} : {session} en est déjà exécutante ({i.claim}) — "
                                  f"retire-la d'abord (retirer un exécutant), puis réinvite")
            # Morte : caduque, ou acceptée par un claim qui n'est plus exécutant.
            self.depot.execute("DELETE FROM file_invitations WHERE entree_id = %s AND session = %s",
                               (e.id, session))
        quand = _maintenant()
        n = self.depot.execute(
            "INSERT INTO file_invitations (entree_id, session, tenant, par, mot, quand) "
            "SELECT id, %s, prise_par, %s, %s, %s FROM file_entrees WHERE id = %s AND etat = 'prise' "
            "AND prise_par = %s", (session, par, mot, quand, e.id, e.prise_par))
        if not n:
            raise EtatInterdit(f"entrée {e.id} modifiée entre-temps : relire la file")
        # Relue : elle porte son numéro. À défaut (une lecture qui ne la retrouve pas), telle qu'écrite.
        return next((i for i in self._invitations(e.id, session) if i.claim is None),
                    Invitation(e.id, session, e.prise_par, par, mot, quand))

    def _en_attente(self, entree_id, session: str | None, refus: str) -> tuple[Entree, Invitation]:
        self._exige_les_invitations()
        e = self._connue(entree_id)
        session = _une_ligne("session", session, 128, requis=True)
        lues = self.invitations(entree_id=e.id, session=session, caduques=True)
        if not lues:
            raise PasInvitee(f"entrée {e.id} : {session} n'y est pas invitée — {refus}")
        return e, lues[0]

    def revoquer_invitation(self, entree_id, session: str, acteur: Acteur) -> Invitation:
        """Retire une invitation EN ATTENTE, valable ou caduque. Une invitation acceptée ne se
        révoque pas : c'est un exécutant, il se retire (`retirer_executant`, avec son motif).

        `acteur` : qui révoque. Le geste juge LUI-MÊME le droit (`autoriser`), sur la session
        qu'il va effacer — le droit et l'effacement portent ainsi sur la même invitation, sans
        compter sur l'appelant pour passer deux fois la même valeur. L'owner annule toute
        invitation ; qui tient l'entrée, la sienne seulement."""
        if not isinstance(acteur, Acteur):
            raise Interdit("révoquer une invitation : dis qui révoque (l'acteur lu au registre)")
        self._exige_les_invitations()
        self.autoriser("revoquer_invitation", acteur, entree_id=self._connue(entree_id).id,
                       invitee=_une_ligne("session", session, 128, requis=True))
        e, i = self._en_attente(entree_id, session, "rien à révoquer")
        self.depot.execute("DELETE FROM file_invitations WHERE entree_id = %s AND session = %s "
                           "AND claim IS NULL", (e.id, i.session))
        return i

    @staticmethod
    def _l_invitee(acteur: Acteur, verbe: str) -> str:
        """L'identité de la session qui agit — prise sur l'acteur que la porte a lu au BSI,
        jamais sur une valeur déclarée par l'appelant."""
        if not isinstance(acteur, Acteur) or acteur.role == OWNER or not acteur.session:
            raise Interdit(f"{verbe} une invitation : seule la session invitée le fait, par son identité")
        return acteur.session

    def decliner_invitation(self, entree_id, acteur: Acteur, *, mot: str | None = None) -> Invitation:
        """La session invitée (`acteur`, elle seule) décline : l'invitation tombe, et le refus se
        dit dans l'activité de l'entrée (« Invitation déclinée : <mot> », dite par son claim) si
        la base la porte et que l'invitation valait encore."""
        session = self._l_invitee(acteur, "décliner")
        mot = _une_ligne("mot", mot, 160)
        e, i = self._en_attente(entree_id, session, "rien à décliner")
        self.depot.execute("DELETE FROM file_invitations WHERE entree_id = %s AND session = %s "
                           "AND claim IS NULL", (e.id, session))
        if self.a_les_activites and i.valable:
            self.depot.execute(
                "INSERT INTO file_activites (entree_id, texte, par, quand) "
                "SELECT id, %s, %s, %s FROM file_entrees WHERE id = %s AND etat = 'prise'",
                ("Invitation déclinée" + (f" : {mot}" if mot else ""), acteur.par, _maintenant(), e.id))
        return i

    def accepter_invitation(self, entree_id, acteur: Acteur) -> Executant:
        """La session invitée (`acteur`, elle seule) accepte : son claim (`acteur.par`) devient
        exécutant de l'entrée, et l'invitation est CONSOMMÉE — elle vaut une fois, et garde ce
        claim : le retrait saura quelle session est derrière. Refusée (`PasInvitee`) sans
        invitation, ou si elle est caduque : l'entrée n'est plus prise, ou plus par le tenant
        qui avait invité.

        L'invitation se consomme dans une écriture conditionnelle (deux acceptations en même
        temps : une seule passe) ; le lien s'écrit ensuite, gardé par le même tenant. Entre les
        deux, une entrée qui change de mains consomme l'invitation sans rien confier — la ligne,
        qui nomme un claim sans lien, est morte : une nouvelle invitation la remplace."""
        session = self._l_invitee(acteur, "accepter")
        if not self.a_la_file or not self.a_les_executants:
            self._exige_la_file()
            raise TablesAbsentes("cette base n'a pas encore la table file_executants — la mettre à jour")
        claim = _une_ligne("claim", acteur.par, 128, requis=True)
        e, i = self._en_attente(entree_id, session, f"le pilote qui tient l'entrée t'invite d'abord, ou l'owner")
        if not i.valable:
            raise PasInvitee(f"entrée {e.id} : l'invitation de {session} est caduque (faite par {i.tenant}, "
                             f"l'entrée est {'tenue par ' + str(e.prise_par) if e.etat == 'prise' else e.etat}) — "
                             "à refaire par qui la tient")
        if claim in {x.claim for x in e.executants}:
            raise RefusDeFile(f"entrée {e.id} déjà confiée à {claim}")
        quand = _maintenant()
        n = self.depot.execute(
            "UPDATE file_invitations SET claim = %s, accepte_le = %s WHERE entree_id = %s AND session = %s "
            "AND claim IS NULL AND tenant = %s AND EXISTS "
            "(SELECT 1 FROM file_entrees WHERE id = %s AND etat = 'prise' AND prise_par = %s)",
            (claim, quand, e.id, session, i.tenant, e.id, i.tenant))
        if not n:
            raise PasInvitee(f"entrée {e.id} : l'invitation de {session} n'est plus valable — relire la file")
        n = self.depot.execute(
            "INSERT INTO file_executants (entree_id, claim, depuis) "
            "SELECT id, %s, %s FROM file_entrees WHERE id = %s AND etat = 'prise' AND prise_par = %s",
            (claim, quand, e.id, i.tenant))
        if not n:
            raise EtatInterdit(f"entrée {e.id} modifiée entre-temps : l'invitation est consommée, rien n'est "
                               "confié — à refaire par qui la tient")
        return Executant(e.id, claim, quand)

    def retirer_executant(self, entree_id, claim: str, *, par: str, motif: str) -> Entree:
        """Retire à `claim` l'entrée qu'on lui avait confiée, SANS la reprendre : le tenant la
        garde, les autres exécutants aussi. Le claim visé n'a pas à être fini — un exécutant
        muet au claim encore ouvert se retire ainsi ; `reprendre_entree`, lui, attend la fin
        des claims et transfère l'entrée.

        `motif` : requis, une ligne. La trace est l'activité « Retrait de <claim> : <motif> »,
        datée, dite par `par` — sans la table des activités, `TablesAbsentes` : un retrait ne
        se fait pas sans trace. Qui a le droit (le tenant, l'owner) : `autoriser`.

        Ce que le retrait ne fait PAS : il n'arrête pas la session visée, ne touche ni sa
        branche ni sa PR, et ne la prévient pas — la porte le lui signale. Ce qu'il change :
        elle ne tient plus l'entrée (`Acteur.a_lui`, `tenues`), même sous un claim neuf — sauf
        si un AUTRE de ses claims en est aussi exécutant : le geste vise un claim, pas une session.

        Le droit est plus étroit que celui de `confier` : un PILOTE qui tient l'entrée, ou
        l'owner. Une session ordinaire qui tient la sienne et l'a confiée ne retire pas seule.

        L'invitation que ce claim avait acceptée est défaite avec lui, sans que l'appelant ait
        à le demander : sa session ne revient que réinvitée, APRÈS le retrait. (Elle ne peut pas
        avoir d'invitation en attente en plus : une ligne par session et par entrée.)

        Deux écritures, pas atomiques : après le retrait, une panne peut empêcher la trace. Une
        entrée finie entre les deux, elle, garde sa trace : la trace n'exige pas qu'elle soit prise."""
        self._exige_la_file()
        e = self._connue(entree_id)
        if not self.a_les_executants:
            raise TablesAbsentes("cette base n'a pas encore la table file_executants — la mettre à jour")
        if not self.a_les_activites:
            raise TablesAbsentes("cette base n'a pas encore la table file_activites : un retrait ne se fait "
                                 "pas sans trace — la mettre à jour")
        claim = _une_ligne("claim", claim, 128, requis=True)
        par = _une_ligne("par", par, 128, requis=True)
        # La trace tient en une activité (200 caractères) : le motif a ce qui reste après le claim.
        entete = f"Retrait de {claim} : "
        texte = entete + _une_ligne("motif", motif, 200 - len(entete), requis=True)
        if e.etat != "prise":
            raise EtatInterdit(f"entrée {e.id} {e.etat} : on ne retire un exécutant que d'une entrée prise")
        if claim not in {x.claim for x in e.executants}:
            raise PasTenue(f"entrée {e.id} : elle n'est pas confiée à {claim}"
                           + (f" (elle l'est à {', '.join(x.claim for x in e.executants)})"
                              if e.executants else " (elle n'a aucun exécutant)"))
        n = self.depot.execute(
            "DELETE FROM file_executants WHERE entree_id = %s AND claim = %s AND EXISTS "
            "(SELECT 1 FROM file_entrees WHERE id = %s AND etat = 'prise' AND prise_par = %s)",
            (e.id, claim, e.id, e.prise_par))
        if not n:
            raise EtatInterdit(f"entrée {e.id} modifiée entre-temps : relire la file")
        # La trace s'écrit quel que soit l'état de l'entrée à cet instant : finie par un autre
        # entre le retrait et la trace, le retrait a eu lieu, il se dit quand même.
        self.depot.execute("INSERT INTO file_activites (entree_id, texte, par, quand) VALUES (%s, %s, %s, %s)",
                           (e.id, texte, par, _maintenant()))
        # Après la trace, jamais avant : rien de ce qui suit ne doit pouvoir la faire manquer.
        if self.a_les_invitations:
            self.depot.execute("DELETE FROM file_invitations WHERE entree_id = %s AND claim = %s",
                               (e.id, claim))
        return self._connue(e.id)

    # ── la garde d'une PR et les écarts ────────────────────────────

    def prises(self) -> list[Entree]:
        """Toutes les entrées prises, toutes machines, avec activité et exécutants (vide sur
        une base sans la file)."""
        if not self.a_la_file:
            return []
        return self._completes([self._entree(r) for r in self.depot.query(
            self._colonnes + " WHERE etat = 'prise' ORDER BY id")])

    def tenues(self, claims) -> list[Entree]:
        """Les entrées PRISES que tiennent ces claims : prises par l'un d'eux, ou confiées à
        l'un d'eux (un worker tient l'entrée que son pilote lui a confiée)."""
        claims = {c for c in claims if c}
        if not claims:
            return []
        return [e for e in self.prises()
                if e.prise_par in claims or any(x.claim in claims for x in e.executants)]

    def garde_de_la_pr(self, claims: list[EtatDuClaim], *, machine: str | None = None) -> Garde:
        """La session qui ouvre une PR, par ses claims (`claims` : ceux de sa session Claude
        Code, ouverts ou non) : tient-elle une entrée prise ? Sinon le refus, avec les commandes.

        Concernée dès qu'elle a un claim OUVERT, quel que soit son type : une PR est un geste
        qui produit, et toute session écrit désormais la file (elle y inscrit son travail).
        Une session sans claim ouvert n'est pas concernée — le dire, c'est `raison`."""
        ouverts = [c for c in claims if c.statut == "open"]
        if not ouverts:
            return Garde(False, False, raison="aucun claim ouvert pour cette session : la garde de la "
                                             "file ne s'applique pas")
        tenues = self.tenues([c.sess_id for c in claims])
        if tenues:
            return Garde(True, True, tenues, raison=f"tient {', '.join(f'#{e.id}' for e in tenues)}")
        pilote = next((c for c in ouverts if c.type == "pilote"), None)
        worker = next((c for c in ouverts if c.parent), None)
        if pilote is not None:
            refus = (f"aucune entrée prise : brain file --ajouter \"<titre>\" --chantier "
                     f"{pilote.projet or '<chantier>'} --machine {machine or '<machine>'} "
                     f"puis brain file --prendre <id> — la PR se rattache à l'entrée qu'elle sert")
        elif worker is not None:
            refus = (f"aucune entrée confiée à {worker.sess_id} : le pilote {worker.parent} ouvre "
                     f"le claim du worker sur l'entrée qu'il tient — bsi-claim.sh open <sess_id> "
                     f"--parent {worker.parent} --entree <id>")
        else:
            from core.bsi import cle_d_anciennete          # tardif : `bsi` ne dépend pas de la file
            seule = sorted(ouverts, key=cle_d_anciennete)[0]
            refus = (f"aucune entrée prise par {seule.sess_id} ({seule.type or '?'}) : brain file --ajouter "
                     f"\"<titre>\" --chantier {seule.projet or '<ton projet>'} --machine {machine or '<machine>'} "
                     f"--prendre — la PR se rattache à l'entrée qu'elle sert (ou brain file --prendre <id>, une "
                     f"entrée de ton chantier)")
        return Garde(True, False, refus=refus, raison="aucune entrée prise")

    def ecarts(self, claims: dict, *, maintenant: datetime | None = None,
               seuil: timedelta = SEUIL_ETAPE) -> list[Ecart]:
        """Ce qui se signale sans se refuser, à cet instant.

        `claims` : `{sess_id: EtatDuClaim}` — les claims ouverts du réseau, et ceux qui
        tiennent une entrée prise (même fermés, même archivés). Un claim ABSENT de `claims`
        est introuvable ; présent à `None`, illisible (la base n'a pas répondu) : il n'est
        pas jugé. Une entrée orpheline ne se dit pas aussi « sans étape » : l'orpheline
        demande d'abord un tenant.

        « Hors de la file » juge toute session vivante qui produit (`EtatDuClaim.concerne`) :
        un pilote, un worker, une session work ou brain — pas explore, learning, chill."""
        maintenant = maintenant or _maintenant()
        prises = self.prises()
        ecarts: list[Ecart] = []
        connus = {k: c for k, c in claims.items() if c is not None}
        vivants = [c for c in connus.values() if c.vivant(maintenant)]
        sessions_vivantes = {c.agent_session for c in vivants if c.agent_session}

        for e in prises:
            tenant = e.prise_par
            if tenant and CLAIM.match(tenant):
                c = claims.get(tenant, ...)
                orpheline = None
                if c is ...:
                    orpheline = (f"#{e.id} « {e.titre} » : tenue par {tenant}, introuvable — à reprendre "
                                 "ou à remettre en file", _date(e.prise_le))
                elif c is None or c.vivant(maintenant):
                    pass                                    # illisible : pas jugé ; vivant : tenue
                elif c.statut != "open" and c.statut not in CLAIMS_FINIS:
                    pass                                    # en pause, attend l'humain : il vit
                elif c.agent_session and c.agent_session in sessions_vivantes:
                    pass                                    # sa session vit, sous un autre claim
                elif c.statut == "open":
                    orpheline = (f"#{e.id} « {e.titre} » : tenue par {tenant}, planté (aucun signe de "
                                 "vie dans sa durée) — à reprendre ou à remettre en file",
                                 _date(c.expire_le))
                else:
                    orpheline = (f"#{e.id} « {e.titre} » : tenue par {tenant}, {c.statut} — à reprendre "
                                 "ou à remettre en file", _date(c.ferme_le) or _date(e.prise_le))
                if orpheline:
                    ecarts.append(Ecart("entree_orpheline", f"#{e.id}", orpheline[0], orpheline[1],
                                        e.id, tenant, e.chantier))
                    continue
            etape = _date(e.activite_le) or _date(e.prise_le)
            if etape is not None and maintenant - etape > seuil:
                minutes = int((maintenant - etape).total_seconds() // 60)
                ecarts.append(Ecart(
                    "entree_sans_etape", f"#{e.id}",
                    f"#{e.id} « {e.titre} » : aucune étape écrite depuis {minutes // 60} h {minutes % 60:02d} — "
                    f"brain file --activite {e.id} \"<étape>\"", etape, e.id, tenant, e.chantier))

        closes = []
        concernes = [c for c in vivants if c.concerne]
        if concernes and self.a_la_file:
            depuis = min((_date(c.ouvert_le) for c in concernes if _date(c.ouvert_le)), default=None)
            if depuis is not None:
                closes = self._completes([self._entree(r) for r in self.depot.query(
                    self._colonnes + " WHERE etat IN ('faite', 'retiree') AND close_le >= %s",
                    (depuis,))])
        for c in concernes:
            if c.parent:
                siens = {c.sess_id}                         # un worker : ce qu'on lui confie
            else:
                # Un pilote, une session : tous les claims de sa session Claude Code (repris
                # après un plantage, ses workers).
                siens = {c.sess_id} | {o.sess_id for o in connus.values()
                                       if c.agent_session and o.agent_session == c.agent_session}

            def a_lui(e, siens=siens):
                return e.prise_par in siens or any(x.claim in siens for x in e.executants)
            if any(a_lui(e) for e in prises):
                continue
            fins = [_date(e.close_le) for e in closes if a_lui(e) and _date(e.close_le)]
            depuis = max([d for d in [_date(c.ouvert_le), *fins] if d], default=None)
            ecarts.append(Ecart(
                "session_hors_file", c.sess_id,
                f"{c.sess_id} ({c.type or '?'}) vivant, ne tient aucune entrée prise — il travaille hors "
                "de la file", depuis, None, c.sess_id, c.projet or None))
        ordre = {g: i for i, g in enumerate(GENRES_ECART)}
        return sorted(ecarts, key=lambda x: (ordre[x.genre], str(x.depuis or ""), x.cible))

    def activites(self, entree_id: int) -> list[Activite]:
        """Les étapes dites d'une entrée, la plus ancienne d'abord (vide sans la table)."""
        e = self._connue(entree_id)
        if not self.a_les_activites:
            return []
        return [Activite(int(r["id"]), int(r["entree_id"]), r["texte"], r["par"], r["quand"])
                for r in self.depot.query(
                    "SELECT id, entree_id, texte, par, quand FROM file_activites WHERE entree_id = %s "
                    "ORDER BY quand, id", (e.id,))]

    @staticmethod
    def _pas_garee(e: Entree) -> None:
        """Une entrée garée ne se retire ni ne se finit : le chantier est en pause, on le reprend
        d'abord."""
        if e.etat == "garee":
            raise EtatInterdit(f"entrée {e.id} garée avec le chantier {e.chantier} : le reprendre "
                               f"d'abord (brain file --proposer reprendre --chantier {e.chantier})")

    def garer(self, chantier: str) -> list[Entree]:
        """Garer un chantier : toutes ses entrées À VENIR quittent la file active. Elles gardent
        machine, rang, fiche et taille ; les prises et les closes ne bougent pas. Rend les entrées
        garées. Un chantier sans entrée à venir : refusé."""
        self._exige_la_file()
        chantier = _une_ligne("chantier", chantier, 64, requis=True)
        if not NOM.match(chantier):
            raise RefusDeFile(f"chantier illisible : {chantier!r} — le nom du projet, sans espace")
        ids = self._a_garer(chantier)
        if not ids:
            raise EtatInterdit(f"chantier {chantier} : aucune entrée à venir à garer")
        self.depot.execute("UPDATE file_entrees SET etat = 'garee' WHERE chantier = %s AND etat = 'a_venir'",
                           (chantier,))
        return self._garees(chantier=chantier).get(chantier, [])

    def _a_garer(self, chantier: str) -> list[int]:
        return [int(r["id"]) for r in self.depot.query(
            "SELECT id FROM file_entrees WHERE chantier = %s AND etat = 'a_venir' ORDER BY machine, rang, id",
            (chantier,))]

    def reprendre(self, chantier: str) -> list[Entree]:
        """Reprendre un chantier garé : ses entrées garées reviennent à venir, sur la même
        machine, dans le même ordre relatif. Une entrée retrouve son rang s'il est libre ; sinon
        elle va en bas de la file de sa machine, et celles qui la suivent aussi (l'ordre ne
        s'inverse jamais). Rend les entrées reprises. Rien de garé : refusé."""
        self._exige_la_file()
        chantier = _une_ligne("chantier", chantier, 64, requis=True)
        garees = self._garees(chantier=chantier).get(chantier, [])
        if not garees:
            raise EtatInterdit(f"chantier {chantier} : rien de garé à reprendre")
        par_machine: dict[str | None, list[Entree]] = {}
        for e in garees:
            par_machine.setdefault(e.machine, []).append(e)
        for machine, groupe in par_machine.items():
            pris = {e.rang for e in self._actives_de(machine)}
            en_bas = False
            for e in sorted(groupe, key=lambda x: (x.rang, x.id)):
                if en_bas or e.rang in pris:
                    en_bas = True
                    rang = self._rang_en_bas(machine)
                else:
                    rang = e.rang
                pris.add(rang)
                self.depot.execute("UPDATE file_entrees SET etat = 'a_venir', rang = %s WHERE id = %s "
                                   "AND etat = 'garee'", (rang, e.id))
        return [self._connue(e.id) for e in garees]

    def retirer(self, entree_id: int) -> Entree:
        """À venir ou prise → retirée. Elle reste en base, elle sort de la file."""
        self._exige_la_file()
        e = self._connue(entree_id)
        self._pas_garee(e)
        if e.etat not in ACTIVES:
            raise EtatInterdit(f"entrée {e.id} déjà {e.etat}")
        self.depot.execute("UPDATE file_entrees SET etat = 'retiree', close_le = %s WHERE id = %s",
                           (_maintenant(), e.id))
        return self._connue(e.id)

    def basculer(self, entree_id: int, machine: str | None) -> Entree:
        """Une entrée À VENIR passe sur une autre machine (ou sur aucune), en bas de sa file.
        Une prise ne bouge pas : quelqu'un y travaille, là où elle est."""
        self._exige_la_file()
        e = self._connue(entree_id)
        machine = machine_valide(machine)
        if e.etat != "a_venir":
            raise EtatInterdit(f"entrée {e.id} {e.etat} : seule une entrée à venir se bascule")
        if e.machine == machine:
            raise RefusDeFile(f"entrée {e.id} déjà sur {machine or 'aucune machine'}")
        self.depot.execute("UPDATE file_entrees SET machine = %s, rang = %s WHERE id = %s",
                           (machine, self._rang_en_bas(machine), e.id))
        return self._connue(e.id)

    def _controle_ordre(self, machine: str | None, ids) -> list[int]:
        ids = _ids(ids)
        a_venir = [e.id for e in self._actives_de(machine) if e.etat == "a_venir"]
        if set(ids) != set(a_venir):
            manque = sorted(set(a_venir) - set(ids))
            trop = sorted(set(ids) - set(a_venir))
            raise OrdreIncomplet(
                f"l'ordre de {machine or 'aucune machine'} doit lister exactement ses entrées à venir"
                + (f" — manquent : {manque}" if manque else "")
                + (f" — en trop (prises, closes ou d'ailleurs) : {trop}" if trop else ""))
        return ids

    def reordonner(self, machine: str | None, ids) -> list[Entree]:
        """Les entrées à venir d'une machine, dans l'ordre donné — la liste COMPLÈTE de leurs
        identifiants, ni plus ni moins. Les prises gardent leur place, devant."""
        self._exige_la_file()
        machine = machine_valide(machine)
        ids = self._controle_ordre(machine, ids)
        depart = max([e.rang for e in self._actives_de(machine) if e.etat == "prise"] or [0])
        for i, ident in enumerate(ids, start=1):
            self.depot.execute("UPDATE file_entrees SET rang = %s WHERE id = %s", (depart + i, ident))
        return self._actives_de(machine)

    # ── les propositions ────────────────────────────────────────────────────

    @staticmethod
    def _proposition(r: dict) -> Proposition:
        def ids(texte):
            return tuple(int(x) for x in (texte or "").split(",") if x.strip())
        return Proposition(int(r["id"]), r["genre"], r["par"], r["etat"], r.get("entree_id"),
                           r.get("machine"), ids(r.get("ordre")), r.get("decidee_par"),
                           r.get("creee_le"), r.get("decidee_le"), ids(r.get("ordre_applique")),
                           r.get("chantier"))

    def _colonnes_proposition(self) -> str:
        return ("SELECT id, genre, entree_id, machine, ordre, par, etat, decidee_par, creee_le, "
                "decidee_le" + (", ordre_applique" if self.a_l_ordre_applique else "")
                + (", chantier" if self.a_le_chantier else "")
                + " FROM file_propositions")

    def propositions(self, etat: str | None = "ouverte") -> list[Proposition]:
        self._exige_la_file()
        if etat is not None and etat not in ETATS_PROPOSITION:
            raise RefusDeFile(f"état de proposition inconnu : {etat!r} — attendu "
                              f"{', '.join(ETATS_PROPOSITION)}")
        sql = self._colonnes_proposition()
        if etat is None:
            return [self._proposition(r) for r in self.depot.query(sql + " ORDER BY id")]
        return [self._proposition(r) for r in self.depot.query(sql + " WHERE etat = %s ORDER BY id",
                                                                (etat,))]

    def propositions_passees(self, limite: int = 50) -> list[Proposition]:
        """Les propositions décidées (acceptées ou refusées), les plus récentes d'abord."""
        self._exige_la_file()
        try:
            limite = int(limite)
        except (TypeError, ValueError):
            raise RefusDeFile(f"limite illisible : {limite!r}") from None
        if not 1 <= limite <= 500:
            raise RefusDeFile(f"limite hors bornes : {limite} — entre 1 et 500")
        return [self._proposition(r) for r in self.depot.query(
            self._colonnes_proposition() + " WHERE etat <> 'ouverte' "
            "ORDER BY decidee_le DESC, id DESC LIMIT %s", (limite,))]

    def entrees_des(self, propositions) -> dict[int, Entree]:
        """Les entrées que des propositions nomment (l'entrée, l'ordre proposé, l'ordre appliqué),
        dans leur état d'AUJOURD'HUI — une requête pour toutes : de quoi montrer ce qui a été
        pris ou clos depuis. Une entrée effacée de la base n'y est pas."""
        self._exige_la_file()
        ids = sorted({i for p in propositions
                      for i in (*p.ordre, *p.ordre_applique, *([p.entree_id] if p.entree_id else []))})
        if not ids:
            return {}
        marques = ", ".join(["%s"] * len(ids))
        return {e.id: e for e in (self._entree(r) for r in self.depot.query(
            self._colonnes + f" WHERE id IN ({marques})", tuple(ids)))}

    def proposition(self, prop_id) -> Proposition:
        self._exige_la_file()
        try:
            ident = int(prop_id)
        except (TypeError, ValueError):
            raise Inconnue(f"proposition illisible : {prop_id!r}") from None
        r = self.depot.query_one(self._colonnes_proposition() + " WHERE id = %s", (ident,))
        if not r:
            raise Inconnue(f"proposition inconnue : {ident}")
        return self._proposition(r)

    def _controle_chantier(self, genre: str, chantier) -> tuple[str, list[int]]:
        """Garer ou reprendre : le chantier, et les entrées que le geste toucherait MAINTENANT."""
        if not self.a_le_chantier:
            raise TablesAbsentes("cette base n'a pas encore la colonne file_propositions.chantier — "
                                 "la mettre à jour pour garer ou reprendre un chantier")
        chantier = _une_ligne("chantier", chantier, 64, requis=True)
        if not NOM.match(chantier):
            raise RefusDeFile(f"chantier illisible : {chantier!r} — le nom du projet, sans espace")
        if genre == "garer":
            ids = self._a_garer(chantier)
            if not ids:
                raise EtatInterdit(f"chantier {chantier} : aucune entrée à venir à garer")
        else:
            ids = [e.id for e in self._garees(chantier=chantier).get(chantier, [])]
            if not ids:
                raise EtatInterdit(f"chantier {chantier} : rien de garé à reprendre")
        return chantier, ids

    def _controle_proposition(self, genre: str, entree_id, machine, ordre) -> tuple:
        """Ce que la proposition porterait, si elle s'appliquait MAINTENANT — sinon le refus."""
        if genre not in GENRES:
            raise RefusDeFile(f"proposition inconnue : {genre!r} — attendu {', '.join(GENRES)}")
        machine = machine_valide(machine)
        if genre == "ordre":
            return None, machine, self._controle_ordre(machine, ordre or [])
        e = self._connue(entree_id)
        if genre == "bascule":
            if e.etat != "a_venir":
                raise EtatInterdit(f"entrée {e.id} {e.etat} : seule une entrée à venir se bascule")
            if e.machine == machine:
                raise RefusDeFile(f"entrée {e.id} déjà sur {machine or 'aucune machine'}")
            return e.id, machine, []
        self._pas_garee(e)
        if e.etat not in ACTIVES:
            raise EtatInterdit(f"entrée {e.id} déjà {e.etat}")
        return e.id, None, []

    def proposer(self, genre: str, *, par: str, entree_id: int | None = None,
                 machine: str | None = None, ordre=None, chantier: str | None = None) -> Proposition:
        """Ce qu'une session pilote demande à l'owner : `ordre` (une machine, la liste complète
        de ses entrées à venir), `bascule` (une entrée à venir vers `machine`, ou aucune),
        `retrait` (une entrée), `garer` / `reprendre` (un chantier entier : `chantier`). Refusée
        tout de suite si elle ne pourrait pas s'appliquer."""
        self._exige_la_file()
        par = _une_ligne("par", par, 128, requis=True)
        if genre in GENRES_DE_CHANTIER:
            # `ordre` garde les entrées que le geste toucherait : de quoi les montrer avant/après.
            chantier, ids = self._controle_chantier(genre, chantier)
            entree_id = machine = None
            colonnes, marques, valeurs = ", chantier", ", %s", (chantier,)
        else:
            if chantier:
                raise RefusDeFile(f"une {genre} ne vise pas un chantier — seul garer ou reprendre le fait")
            entree_id, machine, ids = self._controle_proposition(genre, entree_id, machine, ordre)
            colonnes = marques = ""
            valeurs = ()
        # L'identifiant de CETTE ligne, pas « la plus récente de cet auteur ».
        return self.proposition(self.depot.insere(
            f"INSERT INTO file_propositions (genre, entree_id, machine, ordre, par, etat, creee_le{colonnes}) "
            f"VALUES (%s, %s, %s, %s, %s, 'ouverte', %s{marques})",
            (genre, entree_id, machine, ",".join(str(i) for i in ids) or None, par, _maintenant(), *valeurs)))

    def _decider(self, p: Proposition, etat: str, par: str, applique=None) -> Proposition:
        if applique is not None and self.a_l_ordre_applique:
            self.depot.execute(
                "UPDATE file_propositions SET etat = %s, decidee_par = %s, decidee_le = %s, "
                "ordre_applique = %s WHERE id = %s AND etat = 'ouverte'",
                (etat, par, _maintenant(), ",".join(str(i) for i in applique) or None, p.id))
        else:
            self.depot.execute(
                "UPDATE file_propositions SET etat = %s, decidee_par = %s, decidee_le = %s "
                "WHERE id = %s AND etat = 'ouverte'", (etat, par, _maintenant(), p.id))
        return self.proposition(p.id)

    def _a_venir_de(self, machine: str | None) -> list[int]:
        return [e.id for e in self._actives_de(machine) if e.etat == "a_venir"]

    @staticmethod
    def _seul_un_ordre(p: Proposition, ordre) -> None:
        if ordre is not None and p.genre != "ordre":
            raise RefusDeFile(f"proposition {p.id} : une {p.genre} ne se réarrange pas — seul un "
                              "ordre prend l'ordre de l'owner")

    def accepter(self, prop_id, *, par: str, ordre=None) -> Proposition:
        """L'owner accepte : la proposition s'applique, puis se ferme. Si elle ne peut plus
        s'appliquer (la file a bougé depuis), le refus le dit et elle reste ouverte —
        à refuser, ou à reproposer.

        `ordre` (un ordre seulement) : l'owner l'a réarrangé — c'est le SIEN qui s'applique, et la
        proposition se ferme « acceptée, modifiée » (`modifiee`), l'ordre appliqué gardé. Il liste
        les entrées à venir de la machine, comme un réordonnancement ; une entrée prise ou close
        depuis y tombe, comme dans l'ordre proposé."""
        p = self.proposition(prop_id)
        if p.etat != "ouverte":
            raise EtatInterdit(f"proposition {p.id} déjà {p.etat}")
        self._seul_un_ordre(p, ordre)
        applique = None
        if p.genre == "ordre":
            # Une entrée prise ou close depuis la proposition (le pilote prend souvent la première
            # aussitôt) n'a plus de rang à recevoir : elle tombe de l'ordre. Une entrée À VENIR
            # arrivée depuis, elle, manquerait : la proposition est alors périmée, et le refus le dit.
            a_venir = set(self._a_venir_de(p.machine))
            tombees = {i for i in p.ordre if i not in a_venir}
            voulu = p.ordre if ordre is None else _ids(ordre)
            # Seules tombent les entrées de la proposition qui ne sont plus à venir : une entrée
            # étrangère dans l'ordre de l'owner se refuse (`reordonner` : « en trop »).
            applique = [i for i in voulu if i not in tombees]
            propose = [i for i in p.ordre if i not in tombees]
            if applique != propose and not self.a_l_ordre_applique:
                # Refusé AVANT d'appliquer : un ordre réarrangé dont personne ne garderait la trace.
                raise TablesAbsentes("cette base n'a pas encore la colonne file_propositions."
                                     "ordre_applique — la mettre à jour pour accepter un ordre réarrangé")
            self.reordonner(p.machine, applique)
        elif p.genre == "bascule":
            self.basculer(p.entree_id, p.machine)
        elif p.genre == "garer":
            applique = [e.id for e in self.garer(p.chantier)]
        elif p.genre == "reprendre":
            applique = [e.id for e in self.reprendre(p.chantier)]
        else:
            self.retirer(p.entree_id)
        return self._decider(p, "acceptee", par, applique)

    def refuser(self, prop_id, *, par: str) -> Proposition:
        p = self.proposition(prop_id)
        if p.etat != "ouverte":
            raise EtatInterdit(f"proposition {p.id} déjà {p.etat}")
        return self._decider(p, "refusee", par)

    def rejouer(self, prop_id, *, ordre=None) -> list[Entree]:
        """L'owner rejoue une proposition PASSÉE : un geste neuf, qui s'applique maintenant ; la
        proposition d'origine ne change pas (ni son état, ni qui l'a décidée, ni quand).

        Un ordre : celui de la proposition, ou `ordre` si l'owner l'a réarrangé. Les entrées prises
        ou closes depuis tombent. Sans `ordre`, celles arrivées depuis gardent leur rang relatif, à
        la suite ; avec, l'ordre de l'owner les liste toutes (comme un réordonnancement) — une
        oubliée tomberait au hasard. Une bascule, un retrait : refaits, s'ils peuvent l'être.
        Rend les entrées touchées (la machine réordonnée, ou l'entrée)."""
        p = self.proposition(prop_id)
        if p.etat == "ouverte":
            raise EtatInterdit(f"proposition {p.id} ouverte : elle s'accepte ou se refuse, elle ne "
                               "se rejoue pas")
        self._seul_un_ordre(p, ordre)
        if p.genre == "ordre":
            a_venir = self._a_venir_de(p.machine)
            present = set(a_venir)
            if ordre is None:
                ids = [i for i in p.ordre if i in present]
                ids += [i for i in a_venir if i not in set(ids)]
            else:
                tombees = {i for i in p.ordre if i not in present}
                ids = [i for i in _ids(ordre) if i not in tombees]
            return self.reordonner(p.machine, ids)
        if p.genre == "bascule":
            return [self.basculer(p.entree_id, p.machine)]
        if p.genre == "garer":
            return self.garer(p.chantier)
        if p.genre == "reprendre":
            return self.reprendre(p.chantier)
        return [self.retirer(p.entree_id)]

    # ── les épingles ────────────────────────────────────────────────────────

    @staticmethod
    def _epingle(r: dict) -> Epingle:
        return Epingle(int(r["id"]), r["fiche"], r["cible"], int(r["rang"] or 0), r.get("par"),
                       r.get("quand"))

    def epingles(self, cible: str | None = None) -> list[Epingle]:
        """Les épingles, par cible puis dans leur ordre. Une base sans la table : liste vide —
        `a_les_epingles` dit pourquoi."""
        if not self.a_les_epingles:
            return []
        sql = "SELECT id, fiche, cible, rang, par, quand FROM epingles"
        if cible is None:
            return [self._epingle(r) for r in self.depot.query(sql + " ORDER BY cible, rang, id")]
        return [self._epingle(r) for r in self.depot.query(
            sql + " WHERE cible = %s ORDER BY rang, id", (self._cible(cible),))]

    @staticmethod
    def _cible(cible: str) -> str:
        if not cible or not NOM.match(str(cible)):
            raise RefusDeFile(f"cible illisible : {cible!r} — « {BORD} » ou le nom d'un chantier")
        return str(cible)

    def epingler(self, fiche: str, cible: str, *, par: str | None = None) -> Epingle:
        """Une fiche sur une cible, en dernier. Déjà épinglée là : refusé, en clair."""
        self._exige_les_epingles()
        fiche = (fiche or "").strip()
        if not FICHE.match(fiche):
            raise RefusDeFile(f"fiche illisible : {fiche!r} — attendu PREFIXE-<numéro>")
        cible = self._cible(cible)
        if self.depot.query_one("SELECT id FROM epingles WHERE fiche = %s AND cible = %s",
                                (fiche, cible)):
            raise RefusDeFile(f"{fiche} est déjà épinglée sur {cible}")
        r = self.depot.query_one("SELECT MAX(rang) AS m FROM epingles WHERE cible = %s", (cible,))
        self.depot.execute(
            "INSERT INTO epingles (fiche, cible, rang, par, quand) VALUES (%s, %s, %s, %s, %s)",
            (fiche, cible, int((r or {}).get("m") or 0) + 1, par, _maintenant()))
        r = self.depot.query_one("SELECT id, fiche, cible, rang, par, quand FROM epingles "
                                 "WHERE fiche = %s AND cible = %s", (fiche, cible))
        return self._epingle(r)

    def desepingler(self, epingle_id) -> Epingle:
        self._exige_les_epingles()
        try:
            ident = int(epingle_id)
        except (TypeError, ValueError):
            raise Inconnue(f"épingle illisible : {epingle_id!r}") from None
        r = self.depot.query_one("SELECT id, fiche, cible, rang, par, quand FROM epingles WHERE id = %s",
                                 (ident,))
        if not r:
            raise Inconnue(f"épingle inconnue : {ident}")
        self.depot.execute("DELETE FROM epingles WHERE id = %s", (ident,))
        return self._epingle(r)

    def ordonner_epingles(self, cible: str, ids) -> list[Epingle]:
        """Les épingles d'une cible dans l'ordre donné — toutes, ni plus ni moins."""
        self._exige_les_epingles()
        cible = self._cible(cible)
        ids = _ids(ids)
        presentes = [e.id for e in self.epingles(cible)]
        if set(ids) != set(presentes):
            raise OrdreIncomplet(f"l'ordre de {cible} doit lister exactement ses épingles : "
                                 f"{sorted(presentes)}")
        for i, ident in enumerate(ids, start=1):
            self.depot.execute("UPDATE epingles SET rang = %s WHERE id = %s", (i, ident))
        return self.epingles(cible)
