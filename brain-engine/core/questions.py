"""Les questions à l'owner — ce qu'une session lui fait trancher, sans se bloquer.

Une session qui avait une question pour l'owner l'attendait (le formulaire bloque
jusqu'à sa réponse), ou l'empilait en prose dans une fiche, chère à relire. Elle
la POSE maintenant dans la base et continue son travail ; l'owner y répond quand
il veut, dans son interface ; la réponse revient à la session, citée telle quelle.

── Ce qu'un formulaire porte ───────────────────────────────────────────────

Un formulaire groupe 1 à `QUESTIONS_MAX` questions (par fiche ou par thème).
Chacune : la fiche (`PREFIXE-n`) et le point qu'elle tranche, un en-tête court,
la question, 2 à 4 options (un libellé, une description ; la recommandée en
premier, marquée « (recommandé) »), choix unique ou multiple, trois lignes de
contexte (ce qui est codé, ce que disent les données, ce qu'un tranché antérieur
dit déjà), si la prémisse est vérifiée, et une image facultative. La réponse
libre est toujours ouverte : rien à déclarer.

Chaque question passe par ces états :

    ouverte  →  repondue  (→ reportée : la session a écrit le tranché dans la fiche)
       ↘  retiree  (par la session qui l'a posée)

L'owner peut ne répondre qu'à une partie d'un formulaire : les autres restent
ouvertes.

── L'image ─────────────────────────────────────────────────────────────────

À la pose, la brique **copie** l'image (png, jpg, webp ; `IMAGE_MAX` octets au
plus) dans le dossier qu'on lui donne, sous `<formulaire>/<question>.<ext>` :
elle vit autant que la question, survit au nettoyage d'un worktree, et la base
ne garde que ce nom — jamais le chemin d'origine. Un chemin qui passe par
`brain-secrets/` est refusé, même par un lien.

── La pose : d'un bloc ─────────────────────────────────────────────────────

`poser` écrit sur une session dédiée et valide tout d'un coup : le formulaire,
ses questions et leurs noms d'image. Ce qu'il rend est lu dans la transaction :
après la validation, plus rien n'est relu — une relecture qui échouait là
laissait un formulaire écrit derrière une exception, et un rejeu en posait un
second.

Les fichiers image ne suivent pas l'annulation SQL, la brique s'en charge :
refus certain, elle retire ceux qu'elle vient d'écrire ; issue inconnue
(`IssueInconnue`), elle n'en retire aucun. Un fichier déjà là n'est jamais
écrasé ni retiré : l'image prend un nom voisin (`<question>-2.png`…), et la base
garde le nom réellement écrit. Un fichier orphelin peut rester après une coupure
au mauvais moment (SQLite redonne un numéro annulé) : il ne bloque plus rien.

── La co-écriture : les brouillons ─────────────────────────────────────────

Avant de poser, un auteur peut déposer un **brouillon**, inviter une autre
session à le relire, et le poser depuis le brouillon (`Brouillons`) :

    brouillon → versions → invitations → notes (+ une question de remplacement)
                                                   ↘ pose → formulaire

Chaque MUTATION d'un brouillon existant passe par un seul passage
(`Brouillons._geste`) : une session dédiée ; sur Dolt, le verrou nommé du
brouillon pris avant la première lecture ; une transaction (`BEGIN IMMEDIATE`
sur SQLite) ; le marqueur `geste` écrit ET comparé. La création, qui n'a pas
encore de numéro à verrouiller, est une transaction à part.

Un brouillon qui **pèse** (`pese` non vide) ne se pose qu'avec la note, sur sa
version courante, d'une invitée non retirée et indépendante de l'auteur : ni le
même claim, ni la même identité de session, ni une filiation déclarée. Quand
l'indépendance ne peut pas s'établir, la note ne compte pas. La pose directe
(`Questions.poser`) accepte la déclaration sans l'exiger.

Ce qui appartient au BSI (les claims, les signaux) n'est ni importé ni lu en
SQL ici : la brique le **reçoit** (`Contrat`). Elle écrit les signaux dans la
transaction du geste et rend ce qu'il faut réveiller ; elle ne réveille personne.

── Ce que ce module ne fait pas ────────────────────────────────────────────

Pour les formulaires posés, il ne sait **pas qui a le droit** (la porte le
décide : l'owner seul répond) et n'envoie aucun signal (la porte le fait, avec ce
que `repondre` rend et `citation`). Pour les brouillons, il tient les règles de
la relecture, mais ne sait pas si l'appelant est bien le claim qu'il dit être.
Il ne devine aucun chemin : le dossier des images lui est donné. Un brouillon ne
porte pas d'image.

Une base sans les tables se lit sans erreur (`presente=False`) ; toute écriture
lève `TablesAbsentes`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from core.persistance import DOLT, Depot, SessionDediee, ValidationRefusee

log = logging.getLogger("myeline.questions")

# Ce que cette brique possède.
TABLES = frozenset({"questions", "questions_formulaires",
                    "questions_brouillons", "questions_brouillons_versions",
                    "questions_brouillons_invitations", "questions_brouillons_notes",
                    "questions_brouillons_remplacements", "questions_poses"})

ETATS = ("ouverte", "repondue", "retiree")
QUESTIONS_MAX = 6
OPTIONS_MIN, OPTIONS_MAX = 2, 4
ENTETE_MAX = 12
QUESTION_MAX = 2000
LIBELLE_MAX = 200
DESCRIPTION_MAX = 1000
CONTEXTE_MAX = 2000
POINT_MAX = 64
LIBRE_MAX = 8000
IMAGE_MAX = 5 * 1024 * 1024
RECOMMANDE = "(recommandé)"
FICHE = re.compile(r"^[A-Z][A-Z0-9]*-\d+$")
CONTEXTE = ("code", "donnees", "tranche")
CHAMPS = {"fiche", "point", "entete", "question", "multiple", "options", "contexte",
          "premisse_verifiee", "image"}
# Ce que la brique accepte d'une image, reconnu à son contenu ET à son nom.
SIGNATURES = (("png", "image/png"), ("jpg", "image/jpeg"), ("webp", "image/webp"))
EXTENSIONS = {".png": "png", ".jpg": "jpg", ".jpeg": "jpg", ".webp": "webp"}
TYPES_IMAGE = dict(SIGNATURES)
SECRETS = "brain-secrets"
# Combien de noms voisins on essaie quand le fichier d'une image est déjà là.
NOMS_D_IMAGE_MAX = 20
# Ce qui fait qu'un formulaire PÈSE (`[]` : ordinaire, dit expressément).
PESE = ("droits", "irreversible", "auteur")
GENRES = ("avis", "rien")
NOTE_MAX = 8000
# Une PIÈCE : un brouillon dont la version porte un texte libre, pas des questions. Elle reçoit des
# verdicts, liés à la version lue, et se clôt — rien n'est posé chez l'owner.
VERDICTS = ("valide", "reserve", "attente")
CLOTURE = "cloture"                 # la note de l'auteur à la clôture : hors de tout compte
SANS_INVITATION = 0                 # l'auteur n'a pas d'invitation ; les vraies commencent à 1
PIECE_MAX = 40_000                  # octets, mesurés sur le contenu tel qu'il est stocké
MOTIF_MAX = 500
# Le nom d'instance entre dans l'identifiant d'un signal (128 caractères en base).
INSTANCE = re.compile(r"[A-Za-z0-9._-]{1,83}")
# Jusqu'où on remonte une filiation déclarée ; au-delà, l'indépendance ne s'établit pas.
FILIATION_MAX = 32
# Essais d'un geste (hors pose) dont la validation est refusée à coup sûr (conflit).
ESSAIS_D_UN_GESTE = 3


class RefusDeQuestion(ValueError):
    """Une question mal formée, ou un geste que son état ne permet pas."""


class Inconnue(RefusDeQuestion):
    """Aucun formulaire (ou aucune question de ce formulaire) ne porte cet identifiant."""


class EtatInterdit(RefusDeQuestion):
    """Le geste ne va pas avec l'état de la question."""


class TablesAbsentes(RefusDeQuestion):
    """La base n'a pas encore les tables des questions."""


def _maintenant() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


@dataclass
class Option:
    libelle: str
    description: str


@dataclass
class Question:
    id: int
    formulaire: int
    rang: int
    fiche: str
    point: str | None
    entete: str
    question: str
    multiple: bool
    options: list[Option]
    contexte: dict
    premisse_verifiee: bool
    image: str | None
    etat: str
    choix: list[int] = field(default_factory=list)
    libre: str | None = None
    repondue_par: str | None = None
    repondue_le: datetime | None = None
    reportee_le: datetime | None = None
    retiree_le: datetime | None = None

    @property
    def a_reporter(self) -> bool:
        """Répondue, et la session n'a pas encore écrit le tranché dans la fiche."""
        return self.etat == "repondue" and self.reportee_le is None


@dataclass
class Formulaire:
    id: int
    par: str
    projet: str | None
    creee_le: datetime | None
    questions: list[Question] = field(default_factory=list)

    @property
    def etat(self) -> str:
        """`ouvert` (une question attend), `a_reporter`, `clos`."""
        if any(q.etat == "ouverte" for q in self.questions):
            return "ouvert"
        if any(q.a_reporter for q in self.questions):
            return "a_reporter"
        return "clos"


# ── la forme ────────────────────────────────────────────────────────────────

def _texte(nom: str, valeur, maxi: int, *, une_ligne: bool) -> str:
    if valeur is None or not isinstance(valeur, (str, int, float)) or not str(valeur).strip():
        raise RefusDeQuestion(f"{nom} : requis")
    valeur = str(valeur).strip()
    if len(valeur) > maxi:
        raise RefusDeQuestion(f"{nom} : {maxi} caractères au plus ({len(valeur)})")
    if "\0" in valeur or (une_ligne and any(c in valeur for c in "\n\r")):
        raise RefusDeQuestion(f"{nom} : " + ("une ligne" if une_ligne else "sans caractère nul"))
    return valeur


def _booleen(nom: str, valeur, *, defaut: bool | None = None) -> bool:
    if valeur is None and defaut is not None:
        return defaut
    if not isinstance(valeur, bool):
        raise RefusDeQuestion(f"{nom} : true ou false" + ("" if defaut is not None else " — requis"))
    return valeur


def _options(n: str, valeur) -> list[Option]:
    if not isinstance(valeur, list) or not OPTIONS_MIN <= len(valeur) <= OPTIONS_MAX:
        compte = len(valeur) if isinstance(valeur, list) else "aucune"
        raise RefusDeQuestion(f"{n} options : de {OPTIONS_MIN} à {OPTIONS_MAX} ({compte})")
    options = []
    for i, o in enumerate(valeur, 1):
        if not isinstance(o, dict):
            raise RefusDeQuestion(f"{n} option {i} : un libellé et une description")
        de_trop = set(o) - {"libelle", "description"}
        if de_trop:
            raise RefusDeQuestion(f"{n} option {i} : champ inconnu {', '.join(sorted(de_trop))}")
        options.append(Option(_texte(f"{n} option {i} libelle", o.get("libelle"), LIBELLE_MAX, une_ligne=True),
                              _texte(f"{n} option {i} description", o.get("description"), DESCRIPTION_MAX,
                                     une_ligne=False)))
    marquees = [i for i, o in enumerate(options, 1) if RECOMMANDE in o.libelle]
    if len(marquees) > 1:
        raise RefusDeQuestion(f"{n} : une seule option {RECOMMANDE} (les options {marquees})")
    if marquees and marquees[0] != 1:
        raise RefusDeQuestion(f"{n} : l'option {RECOMMANDE} vient en premier (elle est la {marquees[0]}e)")
    libelles = [o.libelle for o in options]
    if len(set(libelles)) != len(libelles):
        raise RefusDeQuestion(f"{n} : deux options portent le même libellé")
    return options


def _contexte(n: str, valeur) -> dict:
    if not isinstance(valeur, dict):
        raise RefusDeQuestion(f"{n} contexte : les trois lignes {', '.join(CONTEXTE)}")
    de_trop = set(valeur) - set(CONTEXTE)
    if de_trop:
        raise RefusDeQuestion(f"{n} contexte : champ inconnu {', '.join(sorted(de_trop))}")
    return {c: _texte(f"{n} contexte.{c}", valeur.get(c), CONTEXTE_MAX, une_ligne=False) for c in CONTEXTE}


def lire_image(chemin) -> tuple[bytes, str]:
    """Le contenu d'une image à joindre et son extension (`png`, `jpg`, `webp`), ou le refus.

    Un chemin absolu ; un fichier ordinaire, lisible ; hors de `brain-secrets/` (le chemin
    donné ET ce qu'il désigne vraiment, un lien suivi) ; `IMAGE_MAX` octets au plus ; une
    image reconnue à son contenu, dont le nom dit le même type."""
    texte = _texte("image", chemin, 4096, une_ligne=True)
    p = Path(texte)
    if not p.is_absolute():
        raise RefusDeQuestion(f"image : un chemin absolu, pas {texte!r}")
    try:
        vrai = p.resolve(strict=True)
    except (OSError, RuntimeError):
        raise RefusDeQuestion(f"image introuvable : {texte}") from None
    if SECRETS in p.parts or SECRETS in vrai.parts:
        raise RefusDeQuestion(f"image : jamais sous {SECRETS}/ ({texte})")
    if not vrai.is_file():
        raise RefusDeQuestion(f"image : pas un fichier ({texte})")
    if not os.access(vrai, os.R_OK):
        raise RefusDeQuestion(f"image illisible pour cet utilisateur : {texte}")
    ext = EXTENSIONS.get(vrai.suffix.lower()) or EXTENSIONS.get(p.suffix.lower())
    if ext is None:
        raise RefusDeQuestion(f"image : png, jpg ou webp — pas {p.suffix or 'sans extension'} ({texte})")
    taille = vrai.stat().st_size
    if taille > IMAGE_MAX:
        raise RefusDeQuestion(f"image : {IMAGE_MAX // (1024 * 1024)} Mo au plus ({taille} octets, {texte})")
    with open(vrai, "rb") as f:
        contenu = f.read(IMAGE_MAX + 1)
    if len(contenu) > IMAGE_MAX:
        raise RefusDeQuestion(f"image : {IMAGE_MAX // (1024 * 1024)} Mo au plus ({texte})")
    if contenu.startswith(b"\x89PNG\r\n\x1a\n"):
        reel = "png"
    elif contenu.startswith(b"\xff\xd8\xff"):
        reel = "jpg"
    elif contenu[:4] == b"RIFF" and contenu[8:12] == b"WEBP":
        reel = "webp"
    else:
        raise RefusDeQuestion(f"image : le contenu n'est ni png, ni jpg, ni webp ({texte})")
    if reel != ext:
        raise RefusDeQuestion(f"image : le nom dit {ext}, le contenu {reel} ({texte})")
    return contenu, reel


def valider(questions) -> list[dict]:
    """Un formulaire bien formé, normalisé — ou le refus, qui dit ce qui manque ou dépasse.

    Pur, sauf l'image : elle est lue ici (le refus vient avant toute écriture)."""
    if not isinstance(questions, list) or not questions:
        raise RefusDeQuestion(f"un formulaire est une liste de 1 à {QUESTIONS_MAX} questions")
    if len(questions) > QUESTIONS_MAX:
        raise RefusDeQuestion(f"un formulaire : {QUESTIONS_MAX} questions au plus ({len(questions)})")
    propres = []
    for i, q in enumerate(questions, 1):
        n = f"question {i} :"
        if not isinstance(q, dict):
            raise RefusDeQuestion(f"{n} une fiche, un en-tête, la question, ses options, son contexte")
        de_trop = set(q) - CHAMPS
        if de_trop:
            raise RefusDeQuestion(f"{n} champ inconnu {', '.join(sorted(de_trop))} "
                                  f"— attendus : {', '.join(sorted(CHAMPS))}")
        fiche = _texte(f"{n} fiche", q.get("fiche"), 32, une_ligne=True)
        if not FICHE.match(fiche):
            raise RefusDeQuestion(f"{n} fiche : PREFIXE-n (JEU-51), pas {fiche!r}")
        point = q.get("point")
        point = None if point is None or not str(point).strip() else _texte(f"{n} point", point, POINT_MAX,
                                                                              une_ligne=True)
        propre = {
            "fiche": fiche, "point": point,
            "entete": _texte(f"{n} entete", q.get("entete"), ENTETE_MAX, une_ligne=True),
            "question": _texte(f"{n} question", q.get("question"), QUESTION_MAX, une_ligne=False),
            "multiple": _booleen(f"{n} multiple", q.get("multiple"), defaut=False),
            "options": _options(n, q.get("options")),
            "contexte": _contexte(n, q.get("contexte")),
            "premisse_verifiee": _booleen(f"{n} premisse_verifiee", q.get("premisse_verifiee")),
            "image": None,
        }
        if q.get("image") is not None:
            try:
                propre["image"] = lire_image(q.get("image"))
            except RefusDeQuestion as exc:
                raise RefusDeQuestion(f"{n} {exc}") from None
        propres.append(propre)
    return propres


def _creer_l_image(dossier: Path, question: int, ext: str):
    """Crée le fichier d'une image SANS jamais écrire par-dessus un fichier déjà là : le nom
    attendu, sinon un nom voisin. Rend (le nom écrit, le fichier ouvert). Le refus, s'il vient,
    ne nomme que le fichier — jamais son chemin sur la machine."""
    for n in range(1, NOMS_D_IMAGE_MAX + 1):
        nom = f"{question}.{ext}" if n == 1 else f"{question}-{n}.{ext}"
        try:
            return nom, open(dossier / nom, "xb")
        except FileExistsError:
            continue
    raise RefusDeQuestion(f"image : {NOMS_D_IMAGE_MAX} fichiers portent déjà le nom de la question "
                          f"{question} — un ménage du dossier des images est à faire")


def _retirer_les_fichiers(fichiers: list[Path]) -> None:
    """Les images d'une pose refusée, et elles seules. Ne lève pas : l'erreur d'origine remonte."""
    for fichier in fichiers:
        try:
            fichier.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("image d'une pose refusée restée sur le disque : %s — %s", fichier, exc)


def _reponse(q: Question, r: dict) -> tuple[list[int], str | None]:
    """Le choix (des indices, à partir de 0) et le texte libre — l'un, l'autre ou les deux."""
    choix = r.get("choix")
    if choix is None:
        choix = []
    if isinstance(choix, int) and not isinstance(choix, bool):
        choix = [choix]
    if not isinstance(choix, list) or not all(isinstance(c, int) and not isinstance(c, bool) for c in choix):
        raise RefusDeQuestion(f"question {q.id} : choix — les indices des options (0 à {len(q.options) - 1})")
    if len(set(choix)) != len(choix):
        raise RefusDeQuestion(f"question {q.id} : une option choisie deux fois")
    hors = [c for c in choix if not 0 <= c < len(q.options)]
    if hors:
        raise RefusDeQuestion(f"question {q.id} : pas d'option {hors} (0 à {len(q.options) - 1})")
    if len(choix) > 1 and not q.multiple:
        raise RefusDeQuestion(f"question {q.id} : une seule option (choix unique)")
    libre = r.get("libre")
    if libre is not None and not isinstance(libre, str):
        raise RefusDeQuestion(f"question {q.id} : libre — un texte")
    # Le texte libre se garde TEL QUEL : il sera cité, jamais réécrit.
    if libre is not None and not libre.strip():
        libre = None
    if libre is not None:
        if len(libre) > LIBRE_MAX:
            raise RefusDeQuestion(f"question {q.id} : la réponse libre, {LIBRE_MAX} caractères au plus")
        if "\0" in libre:
            raise RefusDeQuestion(f"question {q.id} : la réponse libre, sans caractère nul")
    if not choix and libre is None:
        raise RefusDeQuestion(f"question {q.id} : une option choisie, ou une réponse libre")
    return sorted(choix), libre


def citation(q: Question) -> str:
    """La réponse d'une question, CITÉE TELLE QUELLE : les libellés choisis, le texte libre.

    Ce que la session reçoit et recopie dans la fiche — jamais une paraphrase."""
    lignes = [f"Q{q.id} [{q.entete}] {q.fiche}" + (f" · {q.point}" if q.point else ""),
              f"  ? {q.question}"]
    for c in q.choix:
        lignes.append(f"  → choisi : « {q.options[c].libelle} »")
    if q.libre is not None:
        lignes.append("  → réponse libre :")
        lignes.extend(f"    > {ligne}" for ligne in q.libre.split("\n"))
    return "\n".join(lignes)


class Questions:
    """Les questions à l'owner, posées sur un dépôt ; `images` : où copier les images jointes."""

    _FORMULAIRES = "SELECT id, par, projet, creee_le FROM questions_formulaires"
    _QUESTIONS = ("SELECT id, formulaire, rang, fiche, point, entete, question, multiple, options, "
                  "contexte_code, contexte_donnees, contexte_tranche, premisse_verifiee, image, etat, choix, "
                  "libre, repondue_par, repondue_le, reportee_le, retiree_le FROM questions")

    def __init__(self, depot: Depot, *, images: Path | None = None) -> None:
        self.depot = depot
        self.images = Path(images) if images is not None else None
        self._presente: bool | None = None

    @property
    def presente(self) -> bool:
        if self._presente is None:
            self._presente = (self.depot.table_existe("questions")
                              and self.depot.table_existe("questions_formulaires"))
        return self._presente

    def _exige(self) -> None:
        if not self.presente:
            raise TablesAbsentes("cette base n'a pas encore les tables questions et questions_formulaires "
                                 "— la mettre à jour")

    @staticmethod
    def _question(r: dict) -> Question:
        options = [Option(o["libelle"], o["description"]) for o in json.loads(r["options"] or "[]")]
        return Question(
            int(r["id"]), int(r["formulaire"]), int(r["rang"]), r["fiche"], r.get("point"), r["entete"],
            r["question"], bool(r.get("multiple")), options,
            {"code": r["contexte_code"], "donnees": r["contexte_donnees"], "tranche": r["contexte_tranche"]},
            bool(r.get("premisse_verifiee")), r.get("image"), r["etat"],
            json.loads(r["choix"]) if r.get("choix") else [], r.get("libre"), r.get("repondue_par"),
            r.get("repondue_le"), r.get("reportee_le"), r.get("retiree_le"))

    def _avec_questions(self, rangees: list[dict]) -> list[Formulaire]:
        if not rangees:
            return []
        ids = [int(r["id"]) for r in rangees]
        par_formulaire: dict[int, list[Question]] = {i: [] for i in ids}
        for r in self.depot.query(self._QUESTIONS + f" WHERE formulaire IN ({', '.join(['%s'] * len(ids))}) "
                                  "ORDER BY formulaire, rang", tuple(ids)):
            q = self._question(r)
            par_formulaire[q.formulaire].append(q)
        return [Formulaire(int(r["id"]), r["par"], r.get("projet"), r.get("creee_le"), par_formulaire[int(r["id"])])
                for r in rangees]

    # ── lire ────────────────────────────────────────────────────────────────

    def formulaire(self, formulaire_id) -> Formulaire:
        self._exige()
        try:
            ident = int(formulaire_id)
        except (TypeError, ValueError):
            raise Inconnue(f"formulaire illisible : {formulaire_id!r}") from None
        r = self.depot.query_one(self._FORMULAIRES + " WHERE id = %s", (ident,))
        if not r:
            raise Inconnue(f"formulaire inconnu : {ident}")
        return self._avec_questions([r])[0]

    def lister(self, *, recents: int = 0, par: str | None = None, projet: str | None = None) -> list[Formulaire]:
        """Ceux qui attendent l'owner (une question ouverte), les plus anciens d'abord ; puis
        ceux qui attendent d'être reportés ; puis les `recents` derniers clos. `par`, `projet` :
        ceux d'une session, d'un projet. Sans les tables : vide."""
        if not self.presente:
            return []
        filtre, params = [], []
        if par:
            filtre.append("par = %s")
            params.append(par)
        if projet:
            filtre.append("projet = %s")
            params.append(projet)
        ou = (" WHERE " + " AND ".join(filtre)) if filtre else ""
        tous = self._avec_questions(self.depot.query(self._FORMULAIRES + ou + " ORDER BY creee_le, id",
                                                     tuple(params)))
        ouverts = [f for f in tous if f.etat == "ouvert"]
        a_reporter = [f for f in tous if f.etat == "a_reporter"]
        clos = [f for f in reversed(tous) if f.etat == "clos"][:max(0, int(recents))]
        return ouverts + a_reporter + clos

    def image(self, formulaire_id, question_id) -> tuple[Path, str]:
        """Le fichier copié de l'image d'une question, et son type — ou `Inconnue`."""
        f = self.formulaire(formulaire_id)
        q = self._de(f, question_id)
        if not q.image or self.images is None:
            raise Inconnue(f"question {q.id} : pas d'image")
        fichier = self.images / str(f.id) / q.image
        if not fichier.is_file():
            raise Inconnue(f"question {q.id} : l'image n'est plus là ({q.image})")
        return fichier, TYPES_IMAGE[q.image.rsplit(".", 1)[1]]

    @staticmethod
    def _de(f: Formulaire, question_id) -> Question:
        try:
            ident = int(question_id)
        except (TypeError, ValueError):
            raise Inconnue(f"question illisible : {question_id!r}") from None
        for q in f.questions:
            if q.id == ident:
                return q
        raise Inconnue(f"la question {ident} n'est pas dans le formulaire {f.id}")

    # ── écrire ──────────────────────────────────────────────────────────────

    def poser(self, questions, *, par: str, projet: str | None = None, pese=None) -> Formulaire:
        """Un formulaire de questions ouvertes, de la session `par`, validé d'un bloc. Tout est
        vérifié — l'image lue — avant la première écriture.

        `ValidationRefusee` ou une erreur levée dans le bloc : rien n'est écrit. `IssueInconnue` :
        écrit ou non, relire avant de rejouer — une pose rejouée crée un second formulaire.

        `pese` (facultatif) : la déclaration, consignée dans `questions_poses` quand la base
        porte la table — `null` quand elle n'est pas dite, jamais un `[]` fabriqué."""
        self._exige()
        par = _texte("par", par, 128, une_ligne=True)
        projet = None if not (projet or "").strip() else _texte("projet", projet, 128, une_ligne=True)
        propres = valider(questions)
        if any(p["image"] for p in propres) and self.images is None:
            raise RefusDeQuestion("image : ce moteur n'a pas de dossier où la garder")
        declare = _json(None if pese is None else _pese(pese))
        if pese is not None and json.loads(declare):
            # Le garde de ce qui pèse vit ICI, pas dans la commande : aucune voie ne le contourne.
            raise RefusDeQuestion("ce formulaire pèse : il passe par un brouillon relu par une autre "
                                  "session, pas par la pose directe")
        # Demandé à chaque pose, indépendamment des tables des brouillons.
        consigne = self.depot.table_existe("questions_poses")
        ecrites: list[Path] = []
        envoyee = False                    # le bloc est passé : la validation a pu partir
        try:
            with self.depot.session_dediee() as session:
                with session.transaction():
                    fid = self._inserer(
                        session, propres, par=par, projet=projet, ecrites=ecrites,
                        apres_le_numero=(lambda n: _consigner(session, n, None, None, declare, par))
                        if consigne else None)
                    # Lu DANS le bloc : après la validation, plus aucun accès ne peut échouer.
                    pose = Questions(session, images=self.images).formulaire(fid)
                    envoyee = True
        except ValidationRefusee:
            _retirer_les_fichiers(ecrites)
            raise
        except BaseException:
            if not envoyee:
                _retirer_les_fichiers(ecrites)
            raise
        return pose

    def _inserer(self, session: SessionDediee, propres: list[dict], *, par: str, projet: str | None,
                 ecrites: list[Path], apres_le_numero: Callable[[int], None] | None = None) -> int:
        """Insère un formulaire déjà vérifié et ses questions sur `session`, dans la transaction
        de l'appelant : elle n'en ouvre ni n'en valide aucune. Rend le numéro du formulaire.

        Chaque fichier image créé est ajouté à `ecrites` : l'appelant seul sait l'issue de la
        transaction, c'est lui qui les retire (ou non). `apres_le_numero` : appelé avec le
        numéro, avant les questions (la ligne de `questions_poses`)."""
        maintenant = _maintenant()
        session.execute("INSERT INTO questions_formulaires (par, projet, creee_le) VALUES (%s, %s, %s)",
                        (par, projet, maintenant))
        # Le numéro que CETTE connexion vient d'insérer — jamais le plus grand de l'auteur.
        dernier = "LAST_INSERT_ID()" if session.config.backend == DOLT else "last_insert_rowid()"
        fid = int(session.query_one(f"SELECT {dernier} AS id")["id"])
        if apres_le_numero is not None:
            apres_le_numero(fid)
        for rang, p in enumerate(propres, 1):
            session.execute(
                "INSERT INTO questions (formulaire, rang, fiche, point, entete, question, multiple, options, "
                "contexte_code, contexte_donnees, contexte_tranche, premisse_verifiee, etat) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'ouverte')",
                (fid, rang, p["fiche"], p["point"], p["entete"], p["question"], 1 if p["multiple"] else 0,
                 json.dumps([o.__dict__ for o in p["options"]], ensure_ascii=False),
                 p["contexte"]["code"], p["contexte"]["donnees"], p["contexte"]["tranche"],
                 1 if p["premisse_verifiee"] else 0))
            if p["image"]:
                contenu, ext = p["image"]
                qid = int(session.query_one("SELECT id FROM questions WHERE formulaire = %s AND rang = %s",
                                            (fid, rang))["id"])
                dossier = self.images / str(fid)
                dossier.mkdir(parents=True, exist_ok=True)
                nom, fichier = _creer_l_image(dossier, qid, ext)
                ecrites.append(dossier / nom)                    # suivi dès sa création
                with fichier:
                    fichier.write(contenu)
                # La base garde le nom de la copie, jamais le chemin d'origine.
                session.execute("UPDATE questions SET image = %s WHERE id = %s", (nom, qid))
        return fid

    def repondre(self, formulaire_id, reponses, *, par: str) -> list[Question]:
        """L'owner répond à une partie (ou à tout) d'un formulaire : `reponses`, une liste de
        `{question, choix, libre}`. Rend les questions répondues par CE geste. Toutes vérifiées
        avant la première écriture ; une question déjà répondue ou retirée : `EtatInterdit`."""
        f = self.formulaire(formulaire_id)
        par = _texte("par", par, 128, une_ligne=True)
        if not isinstance(reponses, list) or not reponses:
            raise RefusDeQuestion("reponses : une liste de {question, choix, libre}, une au moins")
        prets = []
        for r in reponses:
            if not isinstance(r, dict):
                raise RefusDeQuestion("reponses : une liste de {question, choix, libre}")
            de_trop = set(r) - {"question", "choix", "libre"}
            if de_trop:
                raise RefusDeQuestion(f"réponse : champ inconnu {', '.join(sorted(de_trop))}")
            q = self._de(f, r.get("question"))
            if q.etat != "ouverte":
                raise EtatInterdit(f"question {q.id} {q.etat} : seule une ouverte se répond")
            if any(q.id == x.id for x, _, _ in prets):
                raise RefusDeQuestion(f"question {q.id} : deux réponses dans le même geste")
            choix, libre = _reponse(q, r)
            prets.append((q, choix, libre))
        maintenant = _maintenant()
        faites = []
        for q, choix, libre in prets:
            n = self.depot.execute(
                "UPDATE questions SET etat = 'repondue', choix = %s, libre = %s, repondue_par = %s, "
                "repondue_le = %s WHERE id = %s AND etat = 'ouverte'",
                (json.dumps(choix), libre, par, maintenant, q.id))
            if not n:
                raise EtatInterdit(f"question {q.id} répondue ou retirée entre-temps")
            faites.append(q.id)
        f = self.formulaire(f.id)
        return [q for q in f.questions if q.id in faites]

    def _cibles(self, f: Formulaire, questions) -> list[Question]:
        if questions is None:
            return list(f.questions)
        if not isinstance(questions, list) or not questions:
            raise RefusDeQuestion("questions : une liste d'identifiants, ou rien pour tout le formulaire")
        return [self._de(f, q) for q in questions]

    def retirer(self, formulaire_id, *, questions=None) -> Formulaire:
        """Les questions ouvertes (toutes, ou celles nommées) → retirées, par la session qui les a
        posées (la porte le vérifie). Une répondue reste répondue ; nommée, c'est un refus."""
        f = self.formulaire(formulaire_id)
        cibles = self._cibles(f, questions)
        if questions is not None:
            pas_ouvertes = [q.id for q in cibles if q.etat != "ouverte"]
            if pas_ouvertes:
                raise EtatInterdit(f"questions {pas_ouvertes} : seule une ouverte se retire")
        ouvertes = [q.id for q in cibles if q.etat == "ouverte"]
        if not ouvertes:
            raise EtatInterdit(f"formulaire {f.id} : plus aucune question ouverte à retirer")
        maintenant = _maintenant()
        for qid in ouvertes:
            self.depot.execute("UPDATE questions SET etat = 'retiree', retiree_le = %s "
                               "WHERE id = %s AND etat = 'ouverte'", (maintenant, qid))
        return self.formulaire(f.id)

    def reporter(self, formulaire_id, *, questions=None) -> Formulaire:
        """« Répondue, reportée » : la session a écrit le tranché dans la fiche. Une question
        ouverte ne se tient JAMAIS pour tranchée : nommée, c'est un refus ; sans nom, seules les
        répondues sont marquées."""
        f = self.formulaire(formulaire_id)
        cibles = self._cibles(f, questions)
        if questions is not None:
            pas_repondues = [q.id for q in cibles if q.etat != "repondue"]
            if pas_repondues:
                raise EtatInterdit(f"questions {pas_repondues} : seule une répondue se reporte "
                                   "— une ouverte n'est pas tranchée")
        a_marquer = [q.id for q in cibles if q.a_reporter]
        if not a_marquer:
            raise EtatInterdit(f"formulaire {f.id} : aucune réponse à reporter")
        maintenant = _maintenant()
        for qid in a_marquer:
            self.depot.execute("UPDATE questions SET reportee_le = %s WHERE id = %s AND etat = 'repondue' "
                               "AND reportee_le IS NULL", (maintenant, qid))
        return self.formulaire(f.id)


# ═══ La co-écriture : les brouillons ═══════════════════════════════

class Interdit(RefusDeQuestion):
    """Le geste n'est pas à celui qui le demande."""


class BrouillonOccupe(RefusDeQuestion):
    """Un autre geste tient ce brouillon : rien n'a été lu ni écrit."""


class GestePerime(RefusDeQuestion):
    """Le brouillon a bougé sous ce geste : rien n'est écrit."""


class GesteImbrique(RefusDeQuestion):
    """Un geste de brouillon demandé à l'intérieur d'un autre."""


class SansRelecture(EtatInterdit):
    """Un brouillon qui pèse attend la note d'une autre session."""


class VerificationImpossible(RefusDeQuestion):
    """Le registre des claims ne répond pas, ou ne sait pas. **Le contrat reçu lève
    celle-ci** quand il ne peut pas répondre ; rien n'est invalidé pour autant, une
    nouvelle vérification reste permise."""


class ClaimAgissantRefuse(Interdit):
    """Le claim qui agit n'est pas, dans la vue de CE geste, un claim ouvert de l'identité
    au nom de laquelle la porte l'a choisi. Rien n'est fait ; la porte redétermine qui
    agit, elle ne bascule pas d'elle-même sur un autre claim."""


class _DejaFait(Exception):
    """Un verdict déjà déposé, une pièce déjà close : rien n'est écrit, le numéro est rendu."""

    def __init__(self, numero: int, version: int):
        super().__init__(numero)
        self.numero, self.version = numero, version


class _DejaPose(Exception):
    """Interne : la pose trouve le brouillon déjà posé — tout annuler, relire."""


@dataclass(frozen=True)
class ClaimResolu:
    """Un claim tel que le registre le lit — ouvert, fermé ou ARCHIVÉ.

    `identite` : la session d'agent qui le porte (`None` : inconnue). `parent` : le
    claim dont il déclare descendre. `parent_connu=False` : l'information n'est pas
    disponible — à ne jamais confondre avec « sans parent » (`parent=None`)."""
    sess_id: str
    identite: str | None
    ouvert: bool
    parent: str | None = None
    parent_connu: bool = True


@dataclass(frozen=True)
class SignalConnu:
    """Un signal retrouvé par son identifiant exact : son destinataire et son événement."""
    pour: str
    type_: str
    payload: str


@dataclass(frozen=True)
class Contrat:
    """Ce que la brique reçoit du BSI. Tout se joue sur la **session du geste** qu'on
    passe en premier argument — jamais sur un dépôt partagé.

    - `claim(session, sess_id)` → `ClaimResolu`, ou `None` s'il n'existe pas ; lève
      `VerificationImpossible` quand le registre ne répond pas ;
    - `emetteur(session)` → un objet portant
      `emettre(sig_id, *, de, pour, type_, payload, projet)` et `accuser(sig_id, *, par)`
      (sans effet sur un signal absent ou déjà accusé) ;
    - `signal(session, sig_id)` → `SignalConnu`, actif OU archivé, ou `None` ;
    - `instance` : le nom de l'instance, normalisé (`prod-desktop`, jamais de `@`)."""
    claim: Callable
    emetteur: Callable
    signal: Callable
    instance: str


@dataclass(frozen=True)
class Reveil:
    """Un signal ÉCRIT ET VALIDÉ, à la porte de réveiller son destinataire."""
    pour: str
    sig_id: str
    type_: str


@dataclass
class Geste:
    """Ce qu'un geste validé rend. `numero` : ce qu'il a créé (brouillon, invitation,
    note, version, formulaire), ou ce sur quoi il porte. `deja` : la pose existait."""
    brouillon: int
    version: int
    numero: int
    reveils: list[Reveil] = field(default_factory=list)
    deja: bool = False


@dataclass
class Invitation:
    id: int
    claim: str
    par: str
    quand: datetime | None
    retiree_le: datetime | None = None

    @property
    def active(self) -> bool:
        return self.retiree_le is None


@dataclass
class Remplacement:
    id: int
    note: int
    version: int
    rang: int
    question: dict
    sort: str
    motif: str | None = None


@dataclass
class Note:
    id: int
    version: int
    claim: str
    invitation: int
    genre: str
    texte: str | None
    quand: datetime | None
    remplacement: Remplacement | None = None


@dataclass
class Brouillon:
    """Un brouillon et sa version courante. `questions` : la forme stockée (des dicts)."""
    id: int
    par: str
    projet: str | None
    version: int
    etat: str
    questions: list[dict]
    pese: list[str]
    empreinte: str
    invitations: list[Invitation] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    formulaire: int | None = None
    # Posé : `{v, exigee, a_pese: [versions], notes: [{note, claim, etat}]}` — les relectures telles qu'elles
    # valaient à la pose (`admissible`, `liee`, `inverifiable`). Attester une relecture
    # n'est pas approuver : une objection compte autant qu'un « rien à ajouter ».
    relectures: dict | None = None
    # Une pièce : `sorte == "piece"`, `texte` son texte, `questions` vide. `verdicts` : pour chaque
    # invitée non retirée, son dernier verdict sur la version courante (`courant`), celui resté sur
    # une version d'avant (`depasse`), ou rien (`absent`) — calculé ici, pour que chaque appelant ne
    # refasse pas sa lecture. `cloture` : `{note, par, quand, actions}` une fois close.
    sorte: str = "formulaire"
    texte: str | None = None
    verdicts: list[dict] | None = None
    cloture: dict | None = None
    # Pour la session invitée qui lit, et elle seule : l'invitation sous laquelle elle jugerait, et
    # le numéro de son dernier verdict sur la version courante. Ce qu'elle redira en jugeant.
    mon_invitation: int | None = None
    mon_verdict: int | None = None


@dataclass
class _EnCours:
    """L'état d'un geste : la ligne lue, ce qu'il en change, ce qu'il faudra réveiller."""
    session: SessionDediee
    id: int
    par: str
    projet: str | None
    version: int
    etat: str
    marqueur: str
    reveils: list[Reveil] = field(default_factory=list)


_FIL = threading.local()


def _pese(valeur) -> list[str]:
    """La déclaration, normalisée (dans l'ordre de `PESE`, sans doublon)."""
    if not isinstance(valeur, (list, tuple)) or not all(isinstance(v, str) and v in PESE for v in valeur):
        raise RefusDeQuestion(f"pese : une liste parmi {', '.join(PESE)} — vide pour « ordinaire »")
    dites = set(valeur)
    return [p for p in PESE if p in dites]


def _entier(nom: str, valeur) -> int:
    try:
        if isinstance(valeur, (bool, float)):
            raise ValueError
        return int(valeur)
    except (TypeError, ValueError):
        raise Inconnue(f"{nom} illisible : {str(valeur)[:40]!r}") from None


def _qui_agit(par, identite) -> tuple[str, str]:
    """Le claim qui agit et l'identité attendue : les deux sont exigés."""
    return (_texte("par", par, 128, une_ligne=True), _texte("identite", identite, 128, une_ligne=True))


def _qui_lit(par, identite) -> tuple[str | None, str | None]:
    """Une lecture : les deux à `None` (l'owner), ou les deux dits — jamais l'un sans l'autre."""
    if par is None and identite is None:
        return None, None
    return _qui_agit(par, identite)


def _valider_sans_image(questions) -> list[dict]:
    """`valider`, pour un brouillon : une image est refusée AVANT toute lecture de fichier."""
    if isinstance(questions, list) and any(isinstance(q, dict) and q.get("image") is not None
                                           for q in questions):
        raise RefusDeQuestion("image : un brouillon n'en porte pas")
    return valider(questions)


def _vers_stockage(propres: list[dict]) -> list[dict]:
    """La forme vérifiée (des `Option`, `image` à `None`) → la forme JSON d'un brouillon."""
    return [{**{c: v for c, v in p.items() if c != "image"},
             "options": [{"libelle": o.libelle, "description": o.description} for o in p["options"]]}
            for p in propres]


def _depuis_stockage(contenu: str) -> list[dict]:
    """La forme JSON d'un brouillon → ce qu'attend `_inserer` (des `Option`), revérifiée."""
    return _valider_sans_image(json.loads(contenu))


def _json(valeur) -> str:
    return json.dumps(valeur, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _piece(texte) -> str:
    """Le contenu versionné d'une pièce. La borne se mesure sur ce qui est stocké, en octets :
    des guillemets ou des sauts de ligne pèsent plus une fois sérialisés."""
    if not isinstance(texte, str) or not texte.strip():
        raise RefusDeQuestion("texte : le texte de la pièce, non vide")
    if "\x00" in texte:
        raise RefusDeQuestion("texte : un caractère nul")
    contenu = _json({"sorte": "piece", "texte": texte})
    try:
        poids = len(contenu.encode("utf-8"))
    except UnicodeEncodeError:
        raise RefusDeQuestion("texte : un caractère illisible (UTF-8)") from None
    if poids > PIECE_MAX:
        raise RefusDeQuestion(f"texte : {poids} octets une fois stocké, {PIECE_MAX} au plus")
    return contenu


def _sorte(contenu: str) -> str:
    """`piece` ou `formulaire`, lu dans le contenu versionné : la sorte ne change jamais."""
    return "piece" if isinstance(json.loads(contenu), dict) else "formulaire"


def _empreinte(contenu: str, pese: str) -> str:
    try:
        return hashlib.sha256((contenu + pese).encode("utf-8")).hexdigest()
    except UnicodeEncodeError:
        raise RefusDeQuestion("contenu : un caractère illisible (UTF-8)") from None


def _consigner(session: SessionDediee, formulaire: int, brouillon: int | None, version: int | None,
               pese: str, par: str, relectures: str | None = None) -> None:
    """La ligne d'une pose, directe ou depuis un brouillon, dans la transaction de l'appelant.
    `relectures` : l'instantané des relectures à la pose (un brouillon seulement)."""
    session.execute("INSERT INTO questions_poses (formulaire, brouillon, version, pese, par, quand, "
                    "relectures) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (formulaire, brouillon, version, pese, par, _maintenant(), relectures))


def _numero_insere(session: SessionDediee) -> int:
    dernier = "LAST_INSERT_ID()" if session.config.backend == DOLT else "last_insert_rowid()"
    return int(session.query_one(f"SELECT {dernier} AS id")["id"])


@contextmanager
def _un_seul_geste():
    """La réentrée est refusée AVANT toute instruction SQL."""
    if getattr(_FIL, "geste", False):
        raise GesteImbrique("un geste de brouillon est déjà en cours dans ce fil")
    _FIL.geste = True
    try:
        yield
    finally:
        _FIL.geste = False


class Brouillons:
    """La co-écriture des formulaires. `contrat` : ce qui vient du BSI ; `delai` : les
    secondes d'attente du verrou d'un brouillon (Dolt).

    Chaque geste prend `par`, le claim qui agit, et `identite`, la session d'agent au
    nom de laquelle la porte l'a choisi : les deux sont revérifiés ENSEMBLE dans chaque
    transaction, reprises et lectures comprises (`_exige_agissant`). Un geste de l'auteur
    vaut pour tous les claims de sa session ; une invitation aussi, tant que le claim
    invité est ouvert, et la note est signée de lui."""

    def __init__(self, depot: Depot, contrat: Contrat, *, delai: int = 10) -> None:
        if not isinstance(contrat.instance, str) or not INSTANCE.fullmatch(contrat.instance):
            raise ValueError("instance : un nom normalisé (lettres, chiffres, . _ -, 83 au plus)")
        self.depot = depot
        self.contrat = contrat
        self.delai = delai
        self._presente = False

    @property
    def presente(self) -> bool:
        """Les six tables ET leurs deux prérequis. Un schéma partiel compte comme absent ;
        seule la présence se retient (les tables peuvent arriver moteur en marche)."""
        if not self._presente:
            d = self.depot
            self._presente = all((
                d.table_existe("questions"), d.table_existe("questions_formulaires"),
                d.table_existe("questions_brouillons"), d.table_existe("questions_brouillons_versions"),
                d.table_existe("questions_brouillons_invitations"),
                d.table_existe("questions_brouillons_notes"),
                d.table_existe("questions_brouillons_remplacements"), d.table_existe("questions_poses")))
        return self._presente

    def _exige(self) -> None:
        if not self.presente:
            raise TablesAbsentes("cette base n'a pas encore les tables des brouillons — la mettre à jour")

    # ── le passage obligé ───────────────────────────────────────────────────

    def _exige_agissant(self, session: SessionDediee, par: str, identite: str) -> None:
        """`par` est, dans CETTE transaction, un claim ouvert de `identite`. Un registre qui
        ne répond pas lève `VerificationImpossible` (par le contrat) ; fermé, inconnu, ou le
        même identifiant passé à une autre identité : `ClaimAgissantRefuse`."""
        claim = self._claim(session, par)
        if claim is None or not claim.ouvert or claim.identite != identite:
            raise ClaimAgissantRefuse(
                f"{par} : pas un claim ouvert de cette session (fermé, inconnu ou passé à une "
                "autre) — rien n'est fait, recommencer")

    def _geste(self, brouillon, action: Callable[[_EnCours], int], *, par: str, identite: str,
               essais: int = ESSAIS_D_UN_GESTE) -> Geste:
        """TOUTE mutation d'un brouillon existant passe ici. Une validation refusée à coup
        sûr (conflit) se rejoue, conditions relues, `essais` fois au plus — jamais une
        issue inconnue."""
        with _un_seul_geste():                              # avant tout SQL, présence comprise
            self._exige()
            bid = _entier("brouillon", brouillon)
            for reste in reversed(range(essais)):
                try:
                    return self._un_essai(bid, action, par, identite)
                except ValidationRefusee:
                    if not reste:
                        raise

    def _un_essai(self, bid: int, action: Callable[[_EnCours], int], par: str, identite: str) -> Geste:
        with self.depot.session_dediee() as session:
            verrou = None
            if session.config.backend == DOLT:
                # AVANT la première lecture, et une seule fois : le verrou est compté.
                verrou = f"myeline:brouillon:{session.config.base}:{bid}"
                pris = session.query_one("SELECT GET_LOCK(%s, %s) AS pris", (verrou, self.delai))
                if not pris or pris["pris"] != 1:           # non obtenu : 0, sans erreur
                    raise BrouillonOccupe(f"brouillon {bid} : un autre geste le tient — recommencer")
            try:
                with session.transaction():
                    # AVANT toute lecture du brouillon : un claim qui ne vaut plus n'apprend rien.
                    self._exige_agissant(session, par, identite)
                    g = self._lire_la_ligne(session, bid)
                    numero = action(g)
                    # Le marqueur : écrit ET comparé. Zéro ligne : le brouillon a bougé.
                    n = session.execute(
                        "UPDATE questions_brouillons SET geste = %s, version = %s, etat = %s, change_le = %s "
                        "WHERE id = %s AND geste = %s",
                        (uuid.uuid4().hex, g.version, g.etat, _maintenant(), bid, g.marqueur))
                    if n != 1:
                        raise GestePerime(f"brouillon {bid} : il a bougé sous ce geste, rien n'est écrit")
            finally:
                if verrou is not None:
                    # Ne lève pas : après une validation, le geste reste fait.
                    rendu = session.nettoie("SELECT RELEASE_LOCK(%s) AS rendu", (verrou,))
                    if not rendu or rendu.get("rendu") != 1:
                        log.warning("verrou %s non rendu (%s) : la fermeture le libère", verrou, rendu)
        return Geste(bid, g.version, numero, g.reveils)

    def _lire_la_ligne(self, session: SessionDediee, bid: int) -> _EnCours:
        r = session.query_one("SELECT par, projet, version, etat, geste FROM questions_brouillons "
                              "WHERE id = %s", (bid,))
        if not r:
            raise Inconnue(f"brouillon inconnu : {bid}")
        return _EnCours(session, bid, r["par"], r.get("projet"), int(r["version"]), r["etat"], r["geste"])

    # ── qui est qui ─────────────────────────────────────────────────────────

    def _claim(self, session: SessionDediee, sess_id: str) -> ClaimResolu | None:
        return self.contrat.claim(session, sess_id)

    def _meme_session(self, session: SessionDediee, par: str, autre: str) -> bool:
        if par == autre:
            return True
        a, b = self._claim(session, par), self._claim(session, autre)
        return bool(a and b and a.identite and a.identite == b.identite)

    def _ferme(self, session: SessionDediee, sess_id: str) -> bool:
        """Fermé, ÉTABLI : un claim illisible ou inconnu n'est pas tenu pour fermé."""
        try:
            claim = self._claim(session, sess_id)
        except VerificationImpossible:
            return False
        return claim is not None and not claim.ouvert

    def _session_connue(self, session: SessionDediee, par: str, autre: str) -> bool:
        """`_meme_session`, sans qu'un AUTRE claim illisible arrête le geste : dans le doute,
        ce n'est pas la même session (l'égalité exacte reste vue)."""
        try:
            return self._meme_session(session, par, autre)
        except VerificationImpossible:
            return False

    def _remonte(self, session: SessionDediee, depart: ClaimResolu, nom: str, cible: str,
                 identite_cible: str | None) -> bool | None:
        """La filiation déclarée de `nom`, remontée : `False` s'il descend de `cible` (ou d'un
        claim de son identité), `True` si la chaîne finit sans la croiser, `None` si elle ne
        se lit pas jusqu'au bout (parent inconnu, boucle, trop longue)."""
        courant, vus = depart, {nom}
        while True:
            if not courant.parent_connu:
                return None
            parent = courant.parent
            if not parent:
                return True
            if parent == cible:
                return False
            if parent in vus or len(vus) >= FILIATION_MAX:
                return None
            vus.add(parent)
            courant = self._claim(session, parent)
            if courant is None:
                return None
            if identite_cible and courant.identite == identite_cible:
                return False

    def _independance(self, session: SessionDediee, auteur: str, relecteur: str) -> bool | None:
        """`True` : indépendant, établi ; `False` : lié à l'auteur, établi ; `None` :
        impossible à établir — la note ne compte pas.

        Parent et enfant sont liés DANS LES DEUX SENS (tranché de l'owner) :
        ni le descendant de l'auteur ni son ascendant ne débloquent sa pose. Deux enfants
        d'un même parent ne sont pas liés entre eux."""
        if relecteur == auteur:
            return False
        try:
            a, r = self._claim(session, auteur), self._claim(session, relecteur)
            if a is None or r is None:
                return None
            doute = not a.identite or not r.identite
            if not doute and a.identite == r.identite:
                return False
            descend = self._remonte(session, r, relecteur, auteur, a.identite)
            if descend is False:
                return False
            ascendant = self._remonte(session, a, auteur, relecteur, r.identite)
            if ascendant is False:
                return False
            return None if doute or descend is None or ascendant is None else True
        except VerificationImpossible:
            return None

    def _exige_auteur(self, g: _EnCours, par: str) -> None:
        if self._meme_session(g.session, par, g.par):
            return
        if any(self._session_connue(g.session, par, i.claim) for i in self._invitations(g.session, g.id)
               if i.active):
            raise Interdit(f"brouillon {g.id} : seul son auteur ({g.par}) fait ce geste")
        raise Inconnue(f"brouillon inconnu : {g.id}")

    def _exige_lu(self, g: _EnCours, version, notes) -> None:
        """Ce que l'appelant dit avoir LU, comparé à ce qui est en place — dans la transaction du
        geste, sous son verrou : entre sa lecture et son geste, une version ou une note a pu
        arriver. `version` : celle qu'il a lue. `notes` : les numéros des notes qu'il a lues,
        l'ensemble exact, l'ordre n'importe pas ; une liste vide dit « aucune », `None` dit
        « je ne le dis pas » (un appelant d'avant : rien n'est comparé). Différent : `GestePerime`,
        rien n'est écrit, personne n'est réveillé. Une note ne se modifie pas en place : son
        numéro suffit."""
        if version is not None:
            lue = _entier("version", version)
            if lue != g.version:
                raise GestePerime(f"brouillon {g.id} : il est en version {g.version}, tu as lu la {lue} "
                                  "— relis-le, rien n'est écrit")
        if notes is not None:
            if not isinstance(notes, (list, tuple)):
                raise RefusDeQuestion("notes : la liste des numéros des notes lues")
            lues = {_entier("note", n) for n in notes}
            en_place = {n.id for n in self._notes(g.session, g.id)}
            if lues != en_place:
                arrivees, inconnues = sorted(en_place - lues), sorted(lues - en_place)
                quoi = "; ".join(x for x in (
                    f"{len(arrivees)} note(s) que tu n'as pas lue(s)" if arrivees else "",
                    f"{len(inconnues)} numéro(s) qui ne sont pas de ce brouillon" if inconnues else "") if x)
                raise GestePerime(f"brouillon {g.id} : {quoi} — relis-le, rien n'est écrit")

    @staticmethod
    def _exige_ouvert(g: _EnCours) -> None:
        if g.etat != "ouvert":
            raise EtatInterdit(f"brouillon {g.id} {'posé' if g.etat == 'pose' else g.etat} : plus rien n'y bouge")

    def _exige_sorte(self, g: _EnCours, sorte: str, geste: str) -> None:
        """Ce que chaque sorte autorise, refusé explicitement — jamais par une erreur de forme."""
        if _sorte(self._version(g.session, g.id, g.version)["contenu"]) != sorte:
            raise EtatInterdit(
                f"brouillon {g.id} : {geste} — " + (
                    "c'est une pièce (un texte, des verdicts, une clôture)" if sorte == "formulaire"
                    else "c'est un formulaire (des questions, des notes, une pose)"))

    # ── les lignes ──────────────────────────────────────────────────────────

    @staticmethod
    def _version(session: Depot, bid: int, version: int) -> dict:
        r = session.query_one("SELECT contenu, pese, empreinte, par FROM questions_brouillons_versions "
                              "WHERE brouillon = %s AND version = %s", (bid, version))
        if not r:
            raise Inconnue(f"brouillon {bid} : la version {version} manque")
        return r

    @staticmethod
    def _invitations(session: Depot, bid: int) -> list[Invitation]:
        return [Invitation(int(r["id"]), r["claim"], r["par"], r.get("quand"),
                           None if r.get("claim_actif") else (r.get("retiree_le") or r.get("quand")))
                for r in session.query("SELECT id, claim, claim_actif, par, quand, retiree_le "
                                       "FROM questions_brouillons_invitations WHERE brouillon = %s "
                                       "ORDER BY id", (bid,))]

    @staticmethod
    def _notes(session: Depot, bid: int) -> list[Note]:
        remplacements = {
            int(r["note"]): Remplacement(int(r["id"]), int(r["note"]), int(r["version"]), int(r["rang"]),
                                         json.loads(r["contenu"]), r["sort"], r.get("motif"))
            for r in session.query("SELECT id, note, version, rang, contenu, sort, motif "
                                   "FROM questions_brouillons_remplacements WHERE brouillon = %s", (bid,))}
        return [Note(int(r["id"]), int(r["version"]), r["claim"], int(r["invitation"]), r["genre"],
                     r.get("texte"), r.get("quand"), remplacements.get(int(r["id"])))
                for r in session.query("SELECT id, version, claim, invitation, genre, texte, quand "
                                       "FROM questions_brouillons_notes WHERE brouillon = %s ORDER BY id",
                                       (bid,))]

    @staticmethod
    def _inserer_la_version(session: SessionDediee, bid: int, version: int, contenu: str, pese: str,
                            par: str) -> None:
        """`par` : le claim qui a RÉDIGÉ cette version — la pose jugera l'indépendance des
        relectrices contre lui aussi."""
        session.execute("INSERT INTO questions_brouillons_versions (brouillon, version, contenu, pese, "
                        "empreinte, par, quand) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                        (bid, version, contenu, pese, _empreinte(contenu, pese), par, _maintenant()))

    # ── les signaux ─────────────────────────────────────────────────────────

    def _sig_demande(self, invitation: int, version: int) -> str:
        return f"sig-brouillon-v1-{self.contrat.instance}-inv{invitation}-ver{version}"

    def _sig_note(self, note: int) -> str:
        return f"sig-brouillon-v1-{self.contrat.instance}-note{note}"

    def _emettre(self, g: _EnCours, sig_id: str, *, de: str, pour: str, type_: str, payload: str) -> None:
        """Écrit le signal dans la transaction du geste. Un identifiant déjà porté (actif ou
        archivé) n'est JAMAIS réémis : même destinataire et même événement, rien à faire ;
        sinon le geste est refusé."""
        deja = self.contrat.signal(g.session, sig_id)
        if deja is not None:
            if (deja.pour, deja.type_, deja.payload) != (pour, type_, payload):
                raise RefusDeQuestion(f"signal {sig_id} : il existe déjà pour un autre destinataire ou "
                                      "un autre événement — rien n'est écrit")
            return
        self.contrat.emetteur(g.session).emettre(sig_id, de=de, pour=pour, type_=type_, payload=payload,
                                                 projet=g.projet)
        g.reveils.append(Reveil(pour, sig_id, type_))

    def _demander(self, g: _EnCours, invitation: int, claim: str, version: int) -> None:
        # Une pièce attend un VERDICT, pas une note : le dire dès l'invitation. La sorte ne change
        # jamais, la version en place la dit (la suivante, à peine insérée, a la même).
        piece = _sorte(self._version(g.session, g.id, g.version)["contenu"]) == "piece"
        self._emettre(g, self._sig_demande(invitation, version), de=g.par, pour=claim,
                      type_="READY_FOR_REVIEW",
                      payload=(f"Pièce {g.id}, version {version} : ton verdict est demandé." if piece else
                               f"Brouillon {g.id}, version {version} : ta note est demandée."))

    def _accuser_les_notes(self, g: _EnCours, par: str) -> None:
        """La version suivante ou la pose répondent aux notes de la version courante."""
        emetteur = self.contrat.emetteur(g.session)
        for r in g.session.query("SELECT id FROM questions_brouillons_notes "
                                 "WHERE brouillon = %s AND version = %s", (g.id, g.version)):
            emetteur.accuser(self._sig_note(int(r["id"])), par=par)

    # ── créer ───────────────────────────────────────────────────────────────

    def creer(self, questions, *, par: str, identite: str, pese, projet: str | None = None) -> Geste:
        """Le brouillon et sa version 1, d'un bloc. `pese` est à dire (`[]` : ordinaire).

        `IssueInconnue` : écrit ou non, relire avant de rejouer (un rejeu en crée un second)."""
        par, identite = _qui_agit(par, identite)
        projet = None if not (projet or "").strip() else _texte("projet", projet, 128, une_ligne=True)
        contenu = _json(_vers_stockage(_valider_sans_image(questions)))
        declare = _json(_pese(pese))
        if getattr(_FIL, "geste", False):
            raise GesteImbrique("un geste de brouillon est déjà en cours dans ce fil")
        self._exige()
        with _un_seul_geste(), self.depot.session_dediee() as session, session.transaction():
            self._exige_agissant(session, par, identite)
            maintenant = _maintenant()
            session.execute("INSERT INTO questions_brouillons (par, projet, version, etat, geste, cree_le, "
                            "change_le) VALUES (%s, %s, 1, 'ouvert', %s, %s, %s)",
                            (par, projet, uuid.uuid4().hex, maintenant, maintenant))
            bid = _numero_insere(session)
            self._inserer_la_version(session, bid, 1, contenu, declare, par)
        return Geste(bid, 1, bid)

    def creer_piece(self, texte, *, par: str, identite: str, projet: str | None = None) -> Geste:
        """Une pièce et sa version 1 : un texte libre à relire entre sessions. Rien ne pèse — rien
        n'en sera posé chez l'owner. `IssueInconnue` : relire avant de rejouer."""
        par, identite = _qui_agit(par, identite)
        projet = None if not (projet or "").strip() else _texte("projet", projet, 128, une_ligne=True)
        contenu = _piece(texte)
        if getattr(_FIL, "geste", False):
            raise GesteImbrique("un geste de brouillon est déjà en cours dans ce fil")
        self._exige()
        with _un_seul_geste(), self.depot.session_dediee() as session, session.transaction():
            self._exige_agissant(session, par, identite)
            maintenant = _maintenant()
            session.execute("INSERT INTO questions_brouillons (par, projet, version, etat, geste, cree_le, "
                            "change_le) VALUES (%s, %s, 1, 'ouvert', %s, %s, %s)",
                            (par, projet, uuid.uuid4().hex, maintenant, maintenant))
            bid = _numero_insere(session)
            self._inserer_la_version(session, bid, 1, contenu, _json([]), par)
        return Geste(bid, 1, bid)

    def corriger_piece(self, brouillon, texte, *, par: str, identite: str) -> Geste:
        """L'auteur dépose une version corrigée de sa pièce. La sorte ne change pas."""
        par, identite = _qui_agit(par, identite)
        contenu = _piece(texte)

        def action(g: _EnCours) -> int:
            self._exige_auteur(g, par)
            self._exige_ouvert(g)
            self._exige_sorte(g, "piece", "on n'y dépose pas un texte")
            avant = self._version(g.session, g.id, g.version)
            if _empreinte(contenu, avant["pese"]) == avant["empreinte"]:
                raise EtatInterdit(f"brouillon {g.id} : identique à la version {g.version}, rien à publier")
            return self._publier(g, contenu, avant["pese"], par)
        return self._geste(brouillon, action, par=par, identite=identite)

    # ── inviter, retirer ────────────────────────────────────────────────────

    def inviter(self, brouillon, claim: str, *, par: str, identite: str) -> Geste:
        par, identite = _qui_agit(par, identite)
        claim = _texte("claim", claim, 128, une_ligne=True)

        def action(g: _EnCours) -> int:
            self._exige_auteur(g, par)
            self._exige_ouvert(g)
            vise = self._claim(g.session, claim)
            if vise is None or not vise.ouvert:
                raise Interdit(f"{claim} : pas un claim ouvert")
            if self._independance(g.session, g.par, claim) is False:
                raise Interdit(f"{claim} : lié à l'auteur ({g.par}) — même session ou filiation déclarée, "
                               "sa relecture ne compterait pas")
            for i in self._invitations(g.session, g.id):
                if i.active and self._session_connue(g.session, claim, i.claim):
                    # Le claim invité s'est fermé et sa session reprend sous un autre : un geste,
                    # l'ancienne invitation reste (ses notes gardent leur valeur).
                    if i.claim != claim and self._ferme(g.session, i.claim):
                        continue
                    raise EtatInterdit(f"brouillon {g.id} : {i.claim} est déjà invité, pour la même session")
            g.session.execute("INSERT INTO questions_brouillons_invitations (brouillon, claim, claim_actif, "
                              "par, quand) VALUES (%s, %s, %s, %s, %s)",
                              (g.id, claim, claim, par, _maintenant()))
            numero = _numero_insere(g.session)
            self._demander(g, numero, claim, g.version)
            return numero
        return self._geste(brouillon, action, par=par, identite=identite)

    def retirer_invitation(self, brouillon, invitation, *, par: str, identite: str) -> Geste:
        """Retirée, l'invitation ne revient pas : réinviter crée une ligne neuve, et les
        notes déposées au titre de l'ancienne ne comptent plus."""
        par, identite = _qui_agit(par, identite)
        numero = _entier("invitation", invitation)

        def action(g: _EnCours) -> int:
            self._exige_auteur(g, par)
            self._exige_ouvert(g)
            actives = [i for i in self._invitations(g.session, g.id) if i.active]
            visee = next((i for i in actives if i.id == numero), None)
            if visee is None:
                raise EtatInterdit(f"brouillon {g.id} : pas d'invitation {numero} à retirer")
            # C'est la SESSION qui sort : une invitation plus ancienne de la même session (son
            # claim d'avant, fermé) part avec elle — sinon elle lirait encore par elle.
            # Si le registre ne dit pas de quelle session est une autre invitation, le retrait
            # est REFUSÉ en entier (`VerificationImpossible`) : sortir à moitié laisserait la
            # session lire, et sa note d'avant compter. À rejouer quand le registre répond.
            emetteur = self.contrat.emetteur(g.session)
            try:
                sortent = [i for i in actives
                           if i.id == numero or self._meme_session(g.session, visee.claim, i.claim)]
            except VerificationImpossible as exc:
                raise VerificationImpossible(
                    f"brouillon {g.id} : impossible d'établir quelles invitations sont de la même session "
                    f"que {visee.claim} — rien n'est retiré, recommencer quand le registre des claims "
                    f"répond ({exc})") from None
            for i in sortent:
                g.session.execute("UPDATE questions_brouillons_invitations SET claim_actif = NULL, "
                                  "retiree_le = %s WHERE id = %s AND brouillon = %s "
                                  "AND claim_actif IS NOT NULL", (_maintenant(), i.id, g.id))
                # Sa demande n'attend plus rien : close seule, sans traitement attribué.
                emetteur.accuser(self._sig_demande(i.id, g.version), par=None)
            return numero
        return self._geste(brouillon, action, par=par, identite=identite)

    # ── une version ─────────────────────────────────────────────────────────

    def _publier(self, g: _EnCours, contenu: str, pese: str, par: str) -> int:
        """La version suivante, dans le geste en cours : les notes de la précédente sont
        traitées, sa demande dépassée est close seule, une nouvelle est faite."""
        ancienne, neuve = g.version, g.version + 1
        self._inserer_la_version(g.session, g.id, neuve, contenu, pese, par)
        self._accuser_les_notes(g, par)
        emetteur = self.contrat.emetteur(g.session)
        for i in self._invitations(g.session, g.id):
            if not i.active:
                continue
            emetteur.accuser(self._sig_demande(i.id, ancienne), par=None)
            try:
                claim = self._claim(g.session, i.claim)
            except VerificationImpossible:
                claim = None
            if claim is None or claim.ouvert:                # un claim fermé ne notera plus
                self._demander(g, i.id, i.claim, neuve)
        g.version = neuve
        return neuve

    def nouvelle_version(self, brouillon, questions, *, par: str, identite: str, pese=None) -> Geste:
        """L'auteur dépose une version corrigée. `pese=None` : la déclaration ne change pas."""
        par, identite = _qui_agit(par, identite)
        contenu = _json(_vers_stockage(_valider_sans_image(questions)))
        declare = None if pese is None else _json(_pese(pese))

        def action(g: _EnCours) -> int:
            self._exige_auteur(g, par)
            self._exige_ouvert(g)
            self._exige_sorte(g, "formulaire", "on n'y dépose pas des questions")
            avant = self._version(g.session, g.id, g.version)
            nouveau = declare if declare is not None else avant["pese"]
            if _empreinte(contenu, nouveau) == avant["empreinte"]:
                raise EtatInterdit(f"brouillon {g.id} : identique à la version {g.version}, rien à publier")
            return self._publier(g, contenu, nouveau, par)
        return self._geste(brouillon, action, par=par, identite=identite)

    # ── la note ─────────────────────────────────────────────────────────────

    def _celle_qui_vaut(self, session: Depot, siennes: list[Invitation]) -> Invitation:
        """Parmi les invitations actives d'UNE session : celle dont le claim invité est encore
        ouvert (une plus ancienne peut rester, fermée, quand la session a repris sous un autre)."""
        return next((i for i in siennes if not self._ferme(session, i.claim)), siennes[0])

    def _invitation_qui_note(self, g: _EnCours, par: str) -> tuple[Invitation, list[Invitation]]:
        """L'invitation sous laquelle `par` note ou juge, et toutes les siennes encore actives.
        Tout est contrôlé ici : invitée, ouverte, claims ouverts, indépendance de l'auteur."""
        moi = self._claim(g.session, par)
        siennes = [i for i in self._invitations(g.session, g.id)
                   if i.active and self._session_connue(g.session, par, i.claim)]
        # Son invitation à elle d'abord, quand la session en porte plusieurs.
        siennes.sort(key=lambda i: i.claim != par)
        if not siennes:
            if self._meme_session(g.session, par, g.par):
                raise Interdit(f"brouillon {g.id} : l'auteur ne note pas le sien")
            raise Inconnue(f"brouillon inconnu : {g.id}")
        self._exige_ouvert(g)
        invitation = self._celle_qui_vaut(g.session, siennes)
        invite = self._claim(g.session, invitation.claim)
        if moi is None or not moi.ouvert or invite is None or not invite.ouvert:
            raise Interdit(f"{invitation.claim} : le claim invité est fermé — à réinviter")
        if self._independance(g.session, g.par, invitation.claim) is False:
            raise Interdit(f"{invitation.claim} : lié à l'auteur ({g.par}), sa note ne compterait pas")
        if par != invitation.claim:
            # La note sera signée du claim invité : celui qui la dépose réellement doit être
            # indépendant de l'auteur, ÉTABLI — rien ne le redira à la pose.
            independant = self._independance(g.session, g.par, par)
            if independant is False:
                raise Interdit(f"{par} : lié à l'auteur ({g.par}), il ne note pas pour "
                               f"{invitation.claim}")
            if independant is None:
                raise VerificationImpossible(
                    f"{par} : impossible de vérifier qu'il est indépendant de l'auteur ({g.par}) — "
                    f"noter depuis {invitation.claim}, ou recommencer quand le registre répond")
        return invitation, siennes

    def noter(self, brouillon, *, par: str, identite: str, version, genre: str, texte: str | None = None,
              remplacement: dict | None = None) -> Geste:
        """La note d'une invitée sur la version qu'elle a LUE (`version`). `avis` (un texte)
        ou `rien` (« rien à ajouter »). `remplacement` : `{rang, question}`, une question
        entière proposée à la place de la question `rang` (à partir de 1)."""
        par, identite = _qui_agit(par, identite)
        lue = _entier("version", version)
        if genre not in GENRES:
            raise RefusDeQuestion(f"genre : {' ou '.join(GENRES)}")
        if genre == "avis":
            texte = _texte("texte", texte, NOTE_MAX, une_ligne=False)
        elif texte is not None or remplacement is not None:
            raise RefusDeQuestion("« rien à ajouter » ne porte ni texte ni remplacement")
        propose = None
        if remplacement is not None:
            if not isinstance(remplacement, dict) or set(remplacement) != {"rang", "question"}:
                raise RefusDeQuestion("remplacement : {rang, question}")
            rang = _entier("rang", remplacement["rang"])
            propose = (rang, _json(_vers_stockage(_valider_sans_image([remplacement["question"]]))[0]))

        def action(g: _EnCours) -> int:
            invitation, _ = self._invitation_qui_note(g, par)
            self._exige_sorte(g, "formulaire", "une pièce reçoit un verdict, pas une note")
            if lue != g.version:
                raise EtatInterdit(f"brouillon {g.id} : le texte a changé, relis (version {g.version})")
            if propose is not None:
                nombre = len(json.loads(self._version(g.session, g.id, g.version)["contenu"]))
                if not 1 <= propose[0] <= nombre:
                    raise RefusDeQuestion(f"remplacement : pas de question {propose[0]} (1 à {nombre})")
            g.session.execute("INSERT INTO questions_brouillons_notes (brouillon, version, claim, invitation, "
                              "genre, texte, quand) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                              (g.id, g.version, invitation.claim, invitation.id, genre, texte, _maintenant()))
            numero = _numero_insere(g.session)
            if propose is not None:
                g.session.execute("INSERT INTO questions_brouillons_remplacements (note, brouillon, version, "
                                  "rang, contenu, sort, quand) VALUES (%s, %s, %s, %s, %s, 'ouverte', %s)",
                                  (numero, g.id, g.version, propose[0], propose[1], _maintenant()))
            # La note répond à la demande, et prévient l'auteur.
            self.contrat.emetteur(g.session).accuser(self._sig_demande(invitation.id, g.version),
                                                     par=invitation.claim)
            self._emettre(g, self._sig_note(numero), de=invitation.claim, pour=g.par, type_="REVIEWED",
                          payload=f"Brouillon {g.id}, version {g.version} : note {numero} déposée "
                                  f"par {invitation.claim}.")
            return numero
        return self._geste(brouillon, action, par=par, identite=identite)

    # ── le verdict, la clôture (une pièce) ──────────────────────────────────

    def _sig_cloture(self, brouillon: int, invitation: int) -> str:
        return f"sig-brouillon-v1-{self.contrat.instance}-clos{brouillon}-inv{invitation}"

    def juger(self, brouillon, *, par: str, identite: str, version, invitation, verdict: str,
              texte: str | None = None, remplace=None) -> Geste:
        """Le verdict d'une invitée sur la version qu'elle a LUE (`version`) d'une pièce :
        `valide`, `reserve` ou `attente` — un texte, obligatoire pour les deux derniers.

        `invitation` : l'invitation sous laquelle elle a LU (`mon_invitation`). Retirée puis
        réinvitée, ou son claim repris sous un autre : ce n'est plus la même, et une demande partie
        avant ne s'écrit pas sous la nouvelle — `GestePerime`, relire. Jamais rafraîchie à la relance.
        `remplace` : le numéro de SON dernier verdict sur cette version, celui qu'elle a lu — `None`
        si elle n'en a pas. Comparé sous le verrou, après les droits, l'invitation et la version :
        - aucun verdict d'elle, et elle ne dit rien remplacer : écrit ;
        - elle dit remplacer son dernier : même genre et même texte, rien n'est écrit, son numéro
          est rendu (`deja`) ; sinon c'est un changement voulu, écrit ;
        - elle dit remplacer l'avant-dernier et porte le genre et le texte du dernier : c'est le
          rejeu de la demande qui l'a écrit (un reçu perdu) — `deja`, rien n'est écrit ;
        - tout autre cas : `GestePerime`, relire. Un vieux verdict rejoué n'en détrône pas un neuf.
        Sans clé de dépôt, ceci reconnaît un ÉTAT identique, pas l'identité d'un appel."""
        par, identite = _qui_agit(par, identite)
        lue = _entier("version", version)
        if verdict not in VERDICTS:
            raise RefusDeQuestion(f"verdict : {', '.join(VERDICTS[:-1])} ou {VERDICTS[-1]}")
        if texte is not None or verdict != "valide":
            texte = _texte("texte", texte, NOTE_MAX, une_ligne=False)
        annonce = None if remplace is None else _entier("remplace", remplace)
        invitee = _entier("invitation", invitation)

        def action(g: _EnCours) -> int:
            invitation, siennes = self._invitation_qui_note(g, par)
            self._exige_sorte(g, "piece", "un formulaire reçoit une note, pas un verdict")
            if invitee != invitation.id:
                raise GestePerime(f"brouillon {g.id} : ton invitation n'est plus celle sous laquelle tu "
                                  "l'as lu — relis-le, rien n'est écrit")
            if lue != g.version:
                # Une lecture PÉRIMÉE, pas un refus d'état : le même fait que l'invitation changée
                # ou le dernier verdict dépassé. Le moteur doit pouvoir le dire dans un champ
                # (`issue: perime`, contrat/formes.yml) sans lire la phrase — tant que c'était un
                # `EtatInterdit`, il se confondait avec « la pièce est close ».
                raise GestePerime(f"brouillon {g.id} : il est en version {g.version}, tu as lu la {lue} "
                                  "— relis-le, rien n'est écrit")
            miennes = {i.id for i in siennes}
            miens = [n for n in self._notes(g.session, g.id)
                     if n.version == g.version and n.genre in VERDICTS and n.invitation in miennes]
            dernier = miens[-1] if miens else None
            precedent = miens[-2].id if len(miens) > 1 else None
            if dernier is not None:
                meme = (dernier.genre, dernier.texte) == (verdict, texte)
                if annonce == dernier.id:
                    if meme:
                        raise _DejaFait(dernier.id, g.version)
                elif meme and annonce == precedent:
                    raise _DejaFait(dernier.id, g.version)
                else:
                    raise GestePerime(f"brouillon {g.id} : ton dernier verdict sur la version {g.version} "
                                      "n'est pas celui que tu dis remplacer — relis-le, rien n'est écrit")
            elif annonce is not None:
                raise GestePerime(f"brouillon {g.id} : tu n'as aucun verdict sur la version {g.version} "
                                  "à remplacer — relis-le, rien n'est écrit")
            g.session.execute("INSERT INTO questions_brouillons_notes (brouillon, version, claim, invitation, "
                              "genre, texte, quand) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                              (g.id, g.version, invitation.claim, invitation.id, verdict, texte, _maintenant()))
            numero = _numero_insere(g.session)
            self.contrat.emetteur(g.session).accuser(self._sig_demande(invitation.id, g.version),
                                                     par=invitation.claim)
            # Le réveil de l'auteur ne dit ni le verdict ni son texte : des numéros, et qui.
            self._emettre(g, self._sig_note(numero), de=invitation.claim, pour=g.par, type_="REVIEWED",
                          payload=f"Brouillon {g.id}, version {g.version} : note {numero} déposée "
                                  f"par {invitation.claim}.")
            return numero
        try:
            return self._geste(brouillon, action, par=par, identite=identite)
        except _DejaFait as fait:
            return Geste(_entier("brouillon", brouillon), fait.version, fait.numero, deja=True)

    def clore(self, brouillon, *, par: str, identite: str, version=None, notes=None,
              actions: str | None = None) -> Geste:
        """L'auteur clôt sa pièce, et la gèle. Un FAIT, pas un consensus : une réserve ouverte,
        une attente ou une invitée qui n'a rien dit n'empêchent pas de clore — la lecture les
        montre. `actions` : ce qui est remis à plus tard, écrit là où tous le retrouveront.
        `version`, `notes` : ce que l'auteur a lu (`_exige_lu`) — une note arrivée depuis, refus.
        Déjà close : le même numéro, `deja=True`, rien n'est refait — même avec un autre texte.
        La version, son contenu et son empreinte ne changent pas : c'est la pièce jugée."""
        par, identite = _qui_agit(par, identite)
        if actions is not None:
            actions = _texte("actions", actions, NOTE_MAX, une_ligne=False)

        def action(g: _EnCours) -> int:
            self._exige_auteur(g, par)
            if g.etat == "clos":
                fait = g.session.query_one("SELECT id FROM questions_brouillons_notes WHERE brouillon = %s "
                                           "AND genre = %s ORDER BY id", (g.id, CLOTURE))
                raise _DejaFait(int(fait["id"]) if fait else 0, g.version)
            self._exige_ouvert(g)
            self._exige_sorte(g, "piece", "un formulaire se pose, il ne se clôt pas")
            self._exige_lu(g, version, notes)
            self._accuser_les_notes(g, par)
            emetteur = self.contrat.emetteur(g.session)
            actives = [i for i in self._invitations(g.session, g.id) if i.active]
            for i in actives:                                # plus rien n'est attendu d'elles
                emetteur.accuser(self._sig_demande(i.id, g.version), par=None)
            g.session.execute("INSERT INTO questions_brouillons_notes (brouillon, version, claim, invitation, "
                              "genre, texte, quand) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                              (g.id, g.version, par, SANS_INVITATION, CLOTURE, actions, _maintenant()))
            numero = _numero_insere(g.session)
            for i in actives:                                # un réveil chacune, sans rien d'un avis
                try:
                    claim = self._claim(g.session, i.claim)
                except VerificationImpossible:
                    claim = None
                if claim is None or claim.ouvert:
                    self._emettre(g, self._sig_cloture(g.id, i.id), de=g.par, pour=i.claim, type_="INFO",
                                  payload=f"Pièce {g.id} close.")
            g.etat = "clos"                                  # le gel, écrit avec le marqueur
            return numero
        try:
            return self._geste(brouillon, action, par=par, identite=identite, essais=1)
        except _DejaFait as fait:
            return Geste(_entier("brouillon", brouillon), fait.version, fait.numero, deja=True)

    # ── les remplacements ───────────────────────────────────────────────────

    def _remplacement_ouvert(self, g: _EnCours, numero: int) -> Remplacement:
        """Celui qu'on peut encore prendre ou refuser : ouvert, sur la version courante,
        porté par la DERNIÈRE note de son invitée, dont l'invitation tient toujours."""
        notes = self._notes(g.session, g.id)
        note = next((n for n in notes if n.remplacement and n.remplacement.id == numero), None)
        if note is None:
            raise Inconnue(f"brouillon {g.id} : pas de remplacement {numero}")
        r = note.remplacement
        if r.sort != "ouverte":
            raise EtatInterdit(f"remplacement {numero} déjà {'pris' if r.sort == 'prise' else 'refusé'}")
        if r.version != g.version:
            raise EtatInterdit(f"remplacement {numero} : sans objet, le texte a changé")
        # `_meme_session`, pas `_session_connue` : dans le doute sur qui a noté ensuite, on ne
        # prend pas (`VerificationImpossible`) — un remplacement périmé ne doit pas passer.
        if any(n.id > note.id and self._meme_session(g.session, n.claim, note.claim) for n in notes):
            raise EtatInterdit(f"remplacement {numero} : périmé, {note.claim} a révisé sa note")
        if not any(i.id == note.invitation and i.active for i in self._invitations(g.session, g.id)):
            raise EtatInterdit(f"remplacement {numero} : l'invitation de {note.claim} est retirée")
        return r

    def _trancher(self, g: _EnCours, numero: int, sort: str, motif: str | None) -> None:
        g.session.execute("UPDATE questions_brouillons_remplacements SET sort = %s, motif = %s, "
                          "tranchee_le = %s WHERE id = %s", (sort, motif, _maintenant(), numero))

    def prendre(self, brouillon, remplacement, *, par: str, identite: str, version=None,
                notes=None) -> Geste:
        """L'auteur prend la question proposée : la version suivante, identique sauf elle.
        `version`, `notes` : ce qu'il a lu (`_exige_lu`)."""
        par, identite = _qui_agit(par, identite)
        numero = _entier("remplacement", remplacement)

        def action(g: _EnCours) -> int:
            self._exige_auteur(g, par)
            self._exige_ouvert(g)
            self._exige_sorte(g, "formulaire", "rien ne s'y prend")
            self._exige_lu(g, version, notes)
            r = self._remplacement_ouvert(g, numero)
            avant = self._version(g.session, g.id, g.version)
            questions = json.loads(avant["contenu"])
            questions[r.rang - 1] = r.question
            contenu = _json(questions)
            if _empreinte(contenu, avant["pese"]) == avant["empreinte"]:
                raise EtatInterdit(f"remplacement {numero} : identique à la question en place, rien à publier")
            self._trancher(g, numero, "prise", None)
            return self._publier(g, contenu, avant["pese"], par)
        return self._geste(brouillon, action, par=par, identite=identite)

    def refuser(self, brouillon, remplacement, *, par: str, identite: str, motif: str, version=None,
                notes=None) -> Geste:
        """L'auteur refuse la question proposée. `version`, `notes` : ce qu'il a lu (`_exige_lu`)."""
        par, identite = _qui_agit(par, identite)
        numero = _entier("remplacement", remplacement)
        motif = _texte("motif", motif, MOTIF_MAX, une_ligne=False)

        def action(g: _EnCours) -> int:
            self._exige_auteur(g, par)
            self._exige_ouvert(g)
            self._exige_sorte(g, "formulaire", "rien ne s'y refuse")
            self._exige_lu(g, version, notes)
            self._remplacement_ouvert(g, numero)
            self._trancher(g, numero, "refusee", motif)
            return numero
        return self._geste(brouillon, action, par=par, identite=identite)

    # ── la pose ─────────────────────────────────────────────────────────────

    def _independance_de_tous(self, session: SessionDediee, auteurs, relecteurs) -> bool | None:
        """Chaque relecteur contre chaque auteur, fermé par défaut : un seul lien établi suffit
        à lier (`False`) ; sinon un seul doute suffit à douter (`None`)."""
        avis = [self._independance(session, a, r) for a in dict.fromkeys(auteurs)
                for r in dict.fromkeys(relecteurs)]
        return False if False in avis else None if None in avis else True

    def _relectures(self, g: _EnCours, cote_auteur: tuple) -> list[dict]:
        """Les notes de la version courante dont l'invitation tient, chacune avec ce que vaut
        sa relecture À CET INSTANT : `admissible` (indépendante de l'auteur, établi), `liee`
        (établi), `inverifiable`. L'indépendance est évaluée une fois par claim. Des
        références, jamais les textes."""
        avis: dict[str, str] = {}
        relectures = []
        for r in g.session.query(
                "SELECT n.id AS id, n.claim AS claim FROM questions_brouillons_notes n "
                "JOIN questions_brouillons_invitations i ON i.id = n.invitation "
                "WHERE n.brouillon = %s AND n.version = %s AND i.brouillon = %s AND i.claim_actif = n.claim "
                "ORDER BY n.id", (g.id, g.version, g.id)):
            claim = r["claim"]
            if claim not in avis:
                # Contre TOUS ceux qui ont agi côté auteur : celui qui a créé, celui qui a rédigé
                # la version posée, celui qui pose. Un autre claim de la session de l'auteur peut
                # avoir une autre filiation (objection M1 du juge, contre-essai de Codex).
                independant = self._independance_de_tous(g.session, cote_auteur, (claim,))
                avis[claim] = ("admissible" if independant
                               else "inverifiable" if independant is None else "liee")
            relectures.append({"note": int(r["id"]), "claim": claim, "etat": avis[claim]})
        return relectures

    def _exige_relecture(self, g: _EnCours, relectures: list[dict], a_pese: list[int]) -> None:
        """Une note d'une invitée non retirée et indépendante, sur la version courante. Une
        relecture invérifiable n'annule pas celle, établie, d'une autre."""
        etats = {r["etat"] for r in relectures}
        if "admissible" in etats:
            return
        if "inverifiable" in etats:
            raise VerificationImpossible(
                f"brouillon {g.id} : impossible de vérifier que sa relecture est indépendante de "
                f"l'auteur ({g.par}) — recommencer quand le registre des claims répond")
        quand = ("ce formulaire pèse" if g.version in a_pese else
                 f"ce brouillon a pesé (version {', '.join(map(str, a_pese))}), le déclarer ordinaire "
                 "ensuite ne dispense pas de la relecture")
        raise SansRelecture(f"brouillon {g.id} : {quand} — il attend la note d'une autre session "
                            f"sur la version {g.version} ; invite-la, ou dis-le à l'owner")

    def poser(self, brouillon, *, par: str, identite: str, version=None, notes=None) -> Geste:
        """Pose le formulaire depuis le brouillon, et le gèle : d'un bloc. `numero` est le
        formulaire. Déjà posé (ou issue inconnue retrouvée par la clé) : le même numéro,
        `deja=True`. `IssueInconnue` sans pose retrouvée : elle remonte, ne pas rejouer à
        l'aveugle. `version`, `notes` : ce que l'auteur a lu (`_exige_lu`) — comparé APRÈS le
        contrôle de l'auteur et le « déjà posé » : un reçu perdu rend toujours le même numéro."""
        par, identite = _qui_agit(par, identite)
        autorise: list[bool] = []

        def action(g: _EnCours) -> int:
            self._exige_auteur(g, par)
            autorise.append(True)
            if g.etat == "pose":
                raise _DejaPose
            self._exige_ouvert(g)
            self._exige_sorte(g, "formulaire", "une pièce ne se pose pas, elle se clôt")
            self._exige_lu(g, version, notes)
            en_place = self._version(g.session, g.id, g.version)
            # Dès qu'UNE version a pesé, ce brouillon exige une relecture jusqu'à sa pose
            # (tranché de l'owner) : corriger la déclaration reste permis,
            # elle ne dispense plus de la note. Repartir d'un brouillon neuf reste possible.
            a_pese = [int(v["version"]) for v in g.session.query(
                "SELECT version, pese FROM questions_brouillons_versions WHERE brouillon = %s "
                "ORDER BY version", (g.id,)) if json.loads(v["pese"])]
            exigee = bool(a_pese)
            relectures = self._relectures(g, (g.par, en_place["par"], par))
            if exigee:
                self._exige_relecture(g, relectures, a_pese)
            # Ce qui valait À LA POSE, figé : l'owner le lira tel quel, sans recalcul.
            instantane = _json({"v": 1, "exigee": exigee, "a_pese": a_pese, "notes": relectures})
            fid = Questions(g.session)._inserer(
                g.session, _depuis_stockage(en_place["contenu"]), par=par, projet=g.projet, ecrites=[],
                apres_le_numero=lambda n: _consigner(g.session, n, g.id, g.version, en_place["pese"], par,
                                                     instantane))
            self._accuser_les_notes(g, par)
            # Plus rien n'est attendu : les demandes restées sans réponse sont closes seules.
            emetteur = self.contrat.emetteur(g.session)
            for i in self._invitations(g.session, g.id):
                if i.active:
                    emetteur.accuser(self._sig_demande(i.id, g.version), par=None)
            g.etat = "pose"                                  # le gel, écrit avec le marqueur
            return fid

        try:
            return self._geste(brouillon, action, par=par, identite=identite, essais=1)
        except Exception as exc:                             # sur TOUTE erreur : relire la gagnante
            gagnante = (self._pose_de_brouillon(_entier("brouillon", brouillon), par, identite)
                        if autorise else None)
            if gagnante is None:
                if isinstance(exc, _DejaPose):
                    raise EtatInterdit(f"brouillon {brouillon} posé, mais sa pose ne se relit pas "
                                       "— relire avant de rejouer") from None
                raise
            return gagnante

    def _pose_de_brouillon(self, bid: int, par: str, identite: str) -> Geste | None:
        """La pose d'un brouillon, relue par la clé dans une transaction fraîche. Ne lève pas."""
        try:
            with self.depot.session_dediee() as session, session.transaction():
                self._exige_agissant(session, par, identite)
                r = session.query_one("SELECT formulaire, version FROM questions_poses WHERE brouillon = %s",
                                      (bid,))
        except Exception as exc:                             # noqa: BLE001
            log.warning("brouillon %s : relecture de sa pose impossible — %s", bid, exc)
            return None
        return Geste(bid, int(r["version"]), int(r["formulaire"]), deja=True) if r else None

    # ── lire (aucune lecture n'écrit) ───────────────────────────────────────

    def _lire(self, session: SessionDediee, bid: int, par: str | None) -> Brouillon | None:
        r = session.query_one("SELECT par, projet, version, etat FROM questions_brouillons WHERE id = %s", (bid,))
        if not r:
            return None
        invitations = self._invitations(session, bid)
        if par is not None and not (
                self._session_connue(session, par, r["par"])
                or any(i.active and self._session_connue(session, par, i.claim) for i in invitations)):
            return None
        courante = int(r["version"])
        version = self._version(session, bid, courante)
        contenu = json.loads(version["contenu"])
        toutes = self._notes(session, bid)
        if isinstance(contenu, dict):                        # une pièce
            fin = next((n for n in toutes if n.genre == CLOTURE), None)
            notes = [n for n in toutes if n.genre != CLOTURE]
            # Une invitée, UNE ligne : sa session peut porter deux invitations actives (son claim
            # s'est fermé, elle a repris sous un autre). Ses verdicts se lisent sur toutes — comme
            # `juger` les compare — et se disent sous celle qui vaut.
            groupes: list[list[Invitation]] = []
            for i in invitations:
                if not i.active:
                    continue
                groupe = next((x for x in groupes if self._session_connue(session, i.claim, x[0].claim)), None)
                if groupe is None:
                    groupes.append([i])
                else:
                    groupe.append(i)

            def verdicts_de(groupe: list[Invitation]) -> list[Note]:
                siennes = {i.id for i in groupe}
                return [n for n in notes if n.invitation in siennes and n.genre in VERDICTS]
            verdicts = []
            for groupe in groupes:
                vaut, siens = self._celle_qui_vaut(session, groupe), verdicts_de(groupe)
                ici = [n for n in siens if n.version == courante]
                n = (ici or siens or [None])[-1]
                verdicts.append({"invitation": vaut.id, "claim": vaut.claim,
                                 "etat": "courant" if ici else "depasse" if siens else "absent",
                                 "genre": n.genre if n else None, "note": n.id if n else None,
                                 "version": n.version if n else None})
            mienne = mien = None
            if par is not None:
                miennes = [i for i in invitations if i.active and self._session_connue(session, par, i.claim)]
                miennes.sort(key=lambda i: i.claim != par)   # le même ordre que `_invitation_qui_note`
                if miennes:
                    mienne = self._celle_qui_vaut(session, miennes).id
                    ici = [n for n in verdicts_de(miennes) if n.version == courante]
                    mien = ici[-1].id if ici else None
            return Brouillon(bid, r["par"], r.get("projet"), courante, r["etat"], [],
                             json.loads(version["pese"]), version["empreinte"], invitations, notes,
                             sorte="piece", texte=contenu["texte"], verdicts=verdicts,
                             cloture=None if fin is None else {"note": fin.id, "par": fin.claim,
                                                               "quand": fin.quand, "actions": fin.texte},
                             mon_invitation=mienne, mon_verdict=mien)
        pose = session.query_one("SELECT formulaire, relectures FROM questions_poses WHERE brouillon = %s",
                                 (bid,))
        return Brouillon(bid, r["par"], r.get("projet"), courante, r["etat"],
                         contenu, json.loads(version["pese"]), version["empreinte"],
                         invitations, toutes, int(pose["formulaire"]) if pose else None,
                         json.loads(pose["relectures"]) if pose and pose.get("relectures") else None)

    def brouillon(self, brouillon, *, par: str | None = None, identite: str | None = None) -> Brouillon:
        """Le brouillon entier. `par` (avec `identite`) : la session qui lit — ni auteur ni
        invitée non retirée, il n'existe pas pour elle. Les deux à `None` : l'owner."""
        par, identite = _qui_lit(par, identite)
        self._exige()
        bid = _entier("brouillon", brouillon)
        # UNE transaction : droits, texte, invitations, notes et pose sont du même instant.
        with self.depot.session_dediee() as session, session.transaction():
            if par is not None:
                self._exige_agissant(session, par, identite)
            b = self._lire(session, bid, par)
        if b is None:
            raise Inconnue(f"brouillon inconnu : {bid}")
        return b

    def version_de_piece(self, brouillon, version, *, par: str | None = None,
                         identite: str | None = None) -> dict:
        """Le TEXTE d'une version d'une pièce, la courante ou une passée : `{brouillon, version,
        courante, empreinte, texte}`. Rien d'autre — ni notes, ni verdicts, ni invitations : ce qui
        se lit autour d'une version se lit par `brouillon`. Les droits sont ceux de la lecture, relus
        ICI, à chaque appel : auteur, ou invitée non retirée À L'INSTANT — avoir lu cette version
        hier ne donne rien aujourd'hui. Pour toute autre session la pièce n'existe pas ; une version
        qui n'existe pas, pas davantage. Un formulaire : refusé, il n'a pas de texte."""
        par, identite = _qui_lit(par, identite)
        self._exige()
        bid, v = _entier("brouillon", brouillon), _entier("version", version)
        with self.depot.session_dediee() as session, session.transaction():
            if par is not None:
                self._exige_agissant(session, par, identite)
            r = session.query_one("SELECT par, version FROM questions_brouillons WHERE id = %s", (bid,))
            if not r or (par is not None and not (
                    self._session_connue(session, par, r["par"])
                    or any(i.active and self._session_connue(session, par, i.claim)
                           for i in self._invitations(session, bid)))):
                raise Inconnue(f"brouillon inconnu : {bid}")
            courante = int(r["version"])
            if _sorte(self._version(session, bid, courante)["contenu"]) != "piece":
                raise EtatInterdit(f"brouillon {bid} : lire le texte d'une version — c'est un formulaire "
                                   "(des questions, des notes, une pose)")
            if not 1 <= v <= courante:
                raise Inconnue(f"brouillon {bid} : pas de version {v}")
            ligne = self._version(session, bid, v)
        return {"brouillon": bid, "version": v, "courante": courante, "empreinte": ligne["empreinte"],
                "texte": json.loads(ligne["contenu"])["texte"]}

    def lister(self, *, par: str | None = None, identite: str | None = None) -> list[Brouillon]:
        """Ceux que `par` voit (tous pour l'owner), les plus anciens d'abord. Sans les tables : vide."""
        par, identite = _qui_lit(par, identite)
        if not self.presente:
            return []
        with self.depot.session_dediee() as session, session.transaction():
            if par is not None:
                self._exige_agissant(session, par, identite)
            ids = [int(r["id"]) for r in session.query("SELECT id FROM questions_brouillons ORDER BY id")]
            return [b for b in (self._lire(session, i, par) for i in ids) if b is not None]
