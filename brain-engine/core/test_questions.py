#!/usr/bin/env python3
"""Ce que les questions à l'owner garantissent.

    python3 core/test_questions.py
    python3 core/test_questions.py --brain ~/Dev/Brain   # les tables lues dans SON schéma

Tout sur une base jetable et un dossier d'images jetable : poser un formulaire,
répondre à une partie, retirer, reporter, l'image copiée, la forme et ses refus,
et une base sans les tables. La pose : d'un bloc, son numéro, son retour, ses images,
et deux poses du même auteur entrelacées sur un serveur Dolt jetable (sans
`dolt` : SAUTÉ, sortie 3). Les droits (qui fait quoi) et les signaux ne sont
pas ici : c'est la porte qui les tient, et la suite du moteur qui les éprouve.

La co-écriture : les brouillons (versions, invitations, notes, remplacements, pose),
les règles de la relecture et le passage obligé, sur SQLite ET sur Dolt. Le BSI y
est le vrai, enrobé par un adaptateur d'essai. Sans `--brain`, les tables viennent
de la copie portée ici ; avec, elles sont LUES dans `brain-engine/schema*.sql` et
comparées à la copie.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.questions import (                                # noqa: E402
    IMAGE_MAX, PIECE_MAX, BrouillonOccupe, Brouillons, ClaimAgissantRefuse, ClaimResolu, Contrat, EtatInterdit, GesteImbrique, GestePerime,
    Inconnue, Interdit, Questions, RefusDeQuestion, Reveil, SansRelecture, SignalConnu, TablesAbsentes,
    VerificationImpossible, citation,
)
from core.bsi import BSI                                     # noqa: E402 — l'essai seul, jamais la brique
from core.persistance import (                             # noqa: E402
    DOLT, SQLITE, Config, Depot, InstructionInterdite, IssueInconnue, SessionDediee, ValidationRefusee,
)
from core.tests import pourquoi_abstenue                    # noqa: E402

_ok = _ko = 0
_abstenu = False

SCHEMA = (
    """CREATE TABLE questions_formulaires (
    id INTEGER PRIMARY KEY AUTOINCREMENT, par TEXT NOT NULL, projet TEXT, creee_le TEXT NOT NULL)""",
    """CREATE TABLE questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, formulaire INTEGER NOT NULL, rang INTEGER NOT NULL,
    fiche TEXT NOT NULL, point TEXT, entete TEXT NOT NULL, question TEXT NOT NULL,
    multiple INTEGER NOT NULL DEFAULT 0, options TEXT NOT NULL, contexte_code TEXT NOT NULL,
    contexte_donnees TEXT NOT NULL, contexte_tranche TEXT NOT NULL,
    premisse_verifiee INTEGER NOT NULL DEFAULT 0, image TEXT, etat TEXT NOT NULL DEFAULT 'ouverte',
    choix TEXT, libre TEXT, repondue_par TEXT, repondue_le TEXT, reportee_le TEXT, retiree_le TEXT)""",
)
SESSION = "sess-20261030-1000-pilote-mon-jeu"
OWNER = "owner@desktop"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


def verifie(nom: str, obtenu, attendu) -> None:
    global _ok, _ko
    if obtenu == attendu:
        _ok += 1
        print(f"  ✅ {nom}")
    else:
        _ko += 1
        print(f"  ❌ {nom}\n       obtenu  : {obtenu!r}\n       attendu : {attendu!r}")


def refuse(nom: str, fn, exception, contient: str | None = None) -> None:
    global _ok, _ko
    try:
        fn()
    except exception as exc:
        if contient and contient not in str(exc):
            _ko += 1
            print(f"  ❌ {nom} — refusé, mais sans dire « {contient} » : {exc}")
            return
        _ok += 1
        print(f"  ✅ {nom}")
    except Exception as exc:                                # noqa: BLE001
        _ko += 1
        print(f"  ❌ {nom} — refusé, mais par {type(exc).__name__} : {exc}")
    else:
        _ko += 1
        print(f"  ❌ {nom} — rien n'a été refusé")


def base(tmp: str, tables: bool = True) -> Questions:
    depot = Depot(Config(backend=SQLITE, chemin=Path(tmp) / "q.db"))
    if tables:
        for sql in SCHEMA:
            depot.execute(sql)
    return Questions(depot, images=Path(tmp) / "etat" / "questions")


def une(**plus) -> dict:
    q = {"fiche": "JEU-51", "point": "JEU-109#12", "entete": "Élaboration",
         "question": "L'Élaboration double se cumule-t-elle ?", "multiple": False,
         "options": [{"libelle": "Non, une seule (recommandé)", "description": "comme le client"},
                     {"libelle": "Oui, jusqu'à trois", "description": "comme le wiki"}],
         "contexte": {"code": "une seule pile", "donnees": "max_stack: 1", "tranche": "aucun"},
         "premisse_verifiee": True}
    q.update(plus)
    return q


def le_cycle() -> None:
    print("\nPOSER UN FORMULAIRE, RÉPONDRE À UNE PARTIE, REPORTER\n")
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)
        f = qs.poser([une(), une(entete="Métier", multiple=True, options=[
            {"libelle": "A (recommandé)", "description": "a"}, {"libelle": "B", "description": "b"},
            {"libelle": "C", "description": "c"}])], par=SESSION, projet="mon-jeu")
        verifie("un formulaire naît ouvert, deux questions ouvertes, de qui l'a posé",
                (f.etat, [q.etat for q in f.questions], f.par, f.projet),
                ("ouvert", ["ouverte", "ouverte"], SESSION, "mon-jeu"))
        q1, q2 = f.questions
        verifie("la question garde sa forme", (q1.fiche, q1.point, q1.entete, q1.options[0].libelle,
                                                q1.contexte["donnees"], q1.premisse_verifiee),
                ("JEU-51", "JEU-109#12", "Élaboration", "Non, une seule (recommandé)", "max_stack: 1", True))
        libre = "Non.\n  Seule Entourloupe se cumule — vu en jeu le 30/10 !"
        faites = qs.repondre(f.id, [{"question": q2.id, "choix": [0, 2], "libre": libre}], par=OWNER)
        verifie("répondre à une partie : celle-là répondue, l'autre ouverte",
                ([q.id for q in faites], [q.etat for q in qs.formulaire(f.id).questions], qs.formulaire(f.id).etat),
                ([q2.id], ["ouverte", "repondue"], "ouvert"))
        r = faites[0]
        verifie("la réponse gardée telle quelle (le texte libre, sans retouche)",
                (r.choix, r.libre, r.repondue_par), ([0, 2], libre, OWNER))
        c = citation(r)
        verifie("la citation : les libellés choisis, mot pour mot",
                ("« A (recommandé) »" in c, "« C »" in c, "« B »" in c), (True, True, False))
        verifie("la citation : le texte libre, ligne à ligne, tel quel",
                c.endswith("    > Non.\n    >   Seule Entourloupe se cumule — vu en jeu le 30/10 !"), True)
        refuse("répondre deux fois : refusé", lambda: qs.repondre(f.id, [{"question": q2.id, "choix": 1}],
                                                                  par=OWNER), EtatInterdit)
        refuse("reporter une ouverte, nommée : jamais tenue pour tranchée",
               lambda: qs.reporter(f.id, questions=[q1.id]), EtatInterdit, "ouverte")
        qs.repondre(f.id, [{"question": q1.id, "libre": "à voir avec l'éditeur"}], par=OWNER)
        verifie("tout répondu : à reporter", qs.formulaire(f.id).etat, "a_reporter")
        g = qs.reporter(f.id, questions=[q1.id])
        verifie("reporter une question : elle seule", [q.a_reporter for q in g.questions], [False, True])
        verifie("tout reporté : clos", qs.reporter(f.id).etat, "clos")
        refuse("reporter encore : rien à reporter", lambda: qs.reporter(f.id), EtatInterdit)
        verifie("clos : hors des ouverts, lisible si on demande les récents",
                ([x.id for x in qs.lister()], [x.id for x in qs.lister(recents=3)]), ([], [f.id]))


def retirer_et_lister() -> None:
    print("\nRETIRER (LA SESSION), LISTER : LES OUVERTS, PUIS À REPORTER, PUIS LES RÉCENTS\n")
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)
        a = qs.poser([une(), une()], par=SESSION, projet="mon-jeu")
        b = qs.poser([une()], par="sess-20261030-1100-work-autre", projet="autre")
        qs.repondre(a.id, [{"question": a.questions[0].id, "choix": 0}], par=OWNER)
        r = qs.retirer(a.id)
        verifie("retirer : l'ouverte retirée, la répondue reste répondue",
                [q.etat for q in r.questions], ["repondue", "retiree"])
        refuse("répondre à une retirée : refusé",
               lambda: qs.repondre(a.id, [{"question": a.questions[1].id, "choix": 0}], par=OWNER), EtatInterdit)
        refuse("retirer encore : plus rien d'ouvert", lambda: qs.retirer(a.id), EtatInterdit)
        verifie("la liste : l'ouvert d'abord, puis l'à reporter", [x.id for x in qs.lister()], [b.id, a.id])
        verifie("par projet", [x.id for x in qs.lister(projet="mon-jeu")], [a.id])
        verifie("par session", [x.id for x in qs.lister(par=SESSION)], [a.id])
        refuse("un formulaire inconnu : Inconnue", lambda: qs.formulaire(999), Inconnue)
        refuse("une question d'un autre formulaire : Inconnue",
               lambda: qs.repondre(b.id, [{"question": a.questions[0].id, "choix": 0}], par=OWNER), Inconnue)


def les_reponses() -> None:
    print("\nUNE RÉPONSE : UNE OPTION (OU PLUSIEURS SI MULTIPLE), ET/OU LE TEXTE LIBRE\n")
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)
        f = qs.poser([une(), une()], par=SESSION)
        q = f.questions[0]

        def rep(**r):
            return lambda: qs.repondre(f.id, [{"question": q.id, **r}], par=OWNER)
        refuse("ni option ni texte", rep(), RefusDeQuestion, "une option choisie, ou une réponse libre")
        refuse("un texte blanc ne compte pas", rep(libre="   "), RefusDeQuestion)
        refuse("deux options d'une question à choix unique", rep(choix=[0, 1]), RefusDeQuestion, "une seule")
        refuse("une option qui n'existe pas", rep(choix=[5]), RefusDeQuestion, "pas d'option")
        refuse("un champ inconnu", rep(choix=0, commentaire="x"), RefusDeQuestion, "commentaire")
        refuse("une réponse fausse refuse tout le geste",
               lambda: qs.repondre(f.id, [{"question": f.questions[1].id, "choix": 0},
                                          {"question": q.id, "choix": 9}], par=OWNER), RefusDeQuestion)
        verifie("… et rien n'a été écrit", [x.etat for x in qs.formulaire(f.id).questions], ["ouverte", "ouverte"])


def la_forme() -> None:
    print("\nLA FORME : CE QUI MANQUE, CE QUI DÉPASSE, DIT EN CLAIR\n")
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)

        def pose(*questions):
            return lambda: qs.poser(list(questions), par=SESSION)
        refuse("un formulaire vide", pose(), RefusDeQuestion, "1 à 6")
        refuse("sept questions", pose(*[une()] * 7), RefusDeQuestion, "6 questions au plus")
        sans_fiche = une()
        del sans_fiche["fiche"]
        refuse("sans fiche", pose(sans_fiche), RefusDeQuestion, "fiche : requis")
        refuse("une fiche mal formée", pose(une(fiche="jeu51")), RefusDeQuestion, "PREFIXE-n")
        refuse("un en-tête de 13 caractères", pose(une(entete="Élaborations!")), RefusDeQuestion,
               "12 caractères au plus")
        refuse("une seule option", pose(une(options=[{"libelle": "a", "description": "a"}])), RefusDeQuestion,
               "de 2 à 4")
        refuse("cinq options", pose(une(options=[{"libelle": str(i), "description": "d"} for i in range(5)])),
               RefusDeQuestion, "de 2 à 4")
        refuse("une option sans description", pose(une(options=[{"libelle": "a"}, {"libelle": "b",
                                                                                   "description": "b"}])),
               RefusDeQuestion, "description : requis")
        refuse("la recommandée pas en premier", pose(une(options=[
            {"libelle": "a", "description": "a"}, {"libelle": "b (recommandé)", "description": "b"}])),
            RefusDeQuestion, "en premier")
        refuse("une ligne de contexte manquante", pose(une(contexte={"code": "x", "donnees": "y"})),
               RefusDeQuestion, "contexte.tranche : requis")
        refuse("la prémisse non dite", pose(une(premisse_verifiee=None)), RefusDeQuestion, "premisse_verifiee")
        refuse("la prémisse en texte", pose(une(premisse_verifiee="oui")), RefusDeQuestion, "true ou false")
        refuse("un champ inconnu (une faute de frappe)", pose(une(enetete="x")), RefusDeQuestion, "enetete")
        refuse("la deuxième question dit son rang", pose(une(), une(entete="")), RefusDeQuestion,
               "question 2 :")
        verifie("rien n'a été écrit par ces refus", qs.lister(recents=10), [])
        f = qs.poser([une(point=None, options=[{"libelle": "a", "description": "a"},
                                               {"libelle": "b", "description": "b"}])], par=SESSION)
        verifie("sans point ni recommandation : passe", (f.questions[0].point, len(f.questions[0].options)),
                (None, 2))


def l_image() -> None:
    print("\nL'IMAGE : COPIÉE À LA POSE, JAMAIS SON CHEMIN\n")
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)
        src = Path(tmp) / "worktree" / "capture.png"
        src.parent.mkdir()
        src.write_bytes(PNG)
        f = qs.poser([une(), une(image=str(src))], par=SESSION)
        q = f.questions[1]
        verifie("la base garde le nom de la copie, pas le chemin d'origine",
                (q.image, str(src) in str(q.image), f.questions[0].image), (f"{q.id}.png", False, None))
        copie, type_ = qs.image(f.id, q.id)
        verifie("la copie vit dans le dossier d'état, sous le formulaire",
                (copie, type_, copie.read_bytes() == PNG),
                (Path(tmp) / "etat" / "questions" / str(f.id) / f"{q.id}.png", "image/png", True))
        src.unlink()
        verifie("l'original effacé (un worktree nettoyé) : la copie reste", qs.image(f.id, q.id)[0].is_file(), True)
        refuse("une question sans image : Inconnue", lambda: qs.image(f.id, f.questions[0].id), Inconnue)

        def pose(chemin):
            return lambda: qs.poser([une(image=str(chemin))], par=SESSION)
        refuse("un chemin relatif", pose("capture.png"), RefusDeQuestion, "absolu")
        refuse("un fichier absent", pose(Path(tmp) / "absent.png"), RefusDeQuestion, "introuvable")
        secrets = Path(tmp) / "brain-secrets"
        secrets.mkdir()
        (secrets / "x.png").write_bytes(PNG)
        refuse("sous brain-secrets/", pose(secrets / "x.png"), RefusDeQuestion, "brain-secrets")
        lien = Path(tmp) / "innocent.png"
        lien.symlink_to(secrets / "x.png")
        refuse("un lien vers brain-secrets/", pose(lien), RefusDeQuestion, "brain-secrets")
        gif = Path(tmp) / "a.gif"
        gif.write_bytes(b"GIF89a" + b"\0" * 10)
        refuse("un gif", pose(gif), RefusDeQuestion, "png, jpg ou webp")
        faux = Path(tmp) / "faux.png"
        faux.write_bytes(b"pas une image")
        refuse("un .png qui n'en est pas un", pose(faux), RefusDeQuestion, "le contenu")
        jpg_nomme_png = Path(tmp) / "j.png"
        jpg_nomme_png.write_bytes(b"\xff\xd8\xff\xe0" + b"\0" * 10)
        refuse("un jpg nommé .png", pose(jpg_nomme_png), RefusDeQuestion, "le nom dit png")
        gros = Path(tmp) / "gros.png"
        gros.write_bytes(PNG + b"\0" * IMAGE_MAX)
        refuse("plus de 5 Mo", pose(gros), RefusDeQuestion, "5 Mo au plus")
        if os.geteuid() != 0:
            ferme = Path(tmp) / "ferme.png"
            ferme.write_bytes(PNG)
            ferme.chmod(0)
            refuse("illisible pour l'utilisateur", pose(ferme), RefusDeQuestion, "illisible")
        webp = Path(tmp) / "c.webp"
        webp.write_bytes(b"RIFF\0\0\0\0WEBPVP8 " + b"\0" * 8)
        verifie("un webp passe", qs.poser([une(image=str(webp))], par=SESSION).questions[0].image.endswith(".webp"),
                True)
        verifie("un refus d'image ne laisse aucun formulaire derrière lui", len(qs.lister(recents=20)), 2)


def base_pas_a_jour() -> None:
    print("\nUNE BASE SANS LES TABLES : DIT, JAMAIS PERDU\n")
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp, tables=False)
        verifie("la lecture passe, vide, et dit les tables absentes", (qs.lister(), qs.presente), ([], False))
        refuse("poser : TablesAbsentes", lambda: qs.poser([une()], par=SESSION), TablesAbsentes)


# ── La pose d'un bloc ──────────────────────────────────────────────

def leve(fn) -> str | None:
    """Le nom de l'exception que `fn` lève, `None` si rien."""
    try:
        fn()
    except Exception as exc:                                # noqa: BLE001
        return type(exc).__name__
    return None


def comptes(qs: Questions) -> tuple:
    """Formulaires, questions — vus par une autre connexion."""
    return tuple(qs.depot.count(t) for t in ("questions_formulaires", "questions"))


def fichiers(qs: Questions) -> list[str]:
    if not qs.images.is_dir():
        return []
    return sorted(str(p.relative_to(qs.images)) for p in qs.images.rglob("*") if p.is_file())


def capture(tmp: str) -> str:
    src = Path(tmp) / "capture.png"
    src.write_bytes(PNG)
    return str(src)


@contextmanager
def panne_a(motif: str, exc: BaseException, avant: bool = True):
    """Sur la session dédiée : `exc` à la première instruction qui porte `motif`."""
    vraies = {n: getattr(SessionDediee, n) for n in ("execute", "query", "query_one")}

    def enveloppe(nom):
        def fausse(self, sql, params=()):
            if motif in sql and avant:
                raise exc
            rendu = vraies[nom](self, sql, params)
            if motif in sql:
                raise exc
            return rendu
        return fausse
    with patch.object(SessionDediee, "execute", enveloppe("execute")), \
         patch.object(SessionDediee, "query", enveloppe("query")), \
         patch.object(SessionDediee, "query_one", enveloppe("query_one")):
        yield


def le_numero() -> None:
    print("\nLE NUMÉRO : CELUI QUE CETTE CONNEXION VIENT D'INSÉRER\n")
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)
        # Un formulaire du même auteur au numéro plus grand que le prochain attribué.
        vraie = SessionDediee.execute

        def avec_un_plus_recent(self, sql, params=()):
            n = vraie(self, sql, params)
            if sql.startswith("INSERT INTO questions_formulaires"):
                mien = self.query_one("SELECT last_insert_rowid() AS id")["id"]
                vraie(self, "INSERT INTO questions_formulaires (id, par, creee_le) VALUES (%s, %s, 'x')",
                      (mien + 100, params[0]))
                # L'insertion témoin ne doit pas devenir « la dernière » : on refait la vraie.
                vraie(self, "DELETE FROM questions_formulaires WHERE id = %s", (mien,))
                vraie(self, "INSERT INTO questions_formulaires (id, par, projet, creee_le) "
                            "VALUES (%s, %s, %s, %s)", (mien, *params))
            return n
        with patch.object(SessionDediee, "execute", avec_un_plus_recent):
            f = qs.poser([une(entete="La mienne")], par=SESSION)
        verifie("un formulaire plus récent du même auteur existe : on rend quand même le sien",
                (f.id, [q.entete for q in f.questions]), (1, ["La mienne"]))


def le_retour_et_les_pannes() -> None:
    print("\nUNE PANNE DANS LE BLOC : NI LIGNE, NI IMAGE ; APRÈS LA VALIDATION : PLUS RIEN NE LÈVE\n")
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)
        src = capture(tmp)
        voisin = qs.images / "1" / "voisin.png"
        voisin.parent.mkdir(parents=True)
        voisin.write_bytes(b"voisin")

        def pose():
            return qs.poser([une(image=src), une(image=src)], par=SESSION)
        rien = ((0, 0), ["1/voisin.png"])
        # Le témoin du numéro : sur SQLite un numéro annulé est redonné, le voisin est dans le bon dossier.
        for nom, motif, avant in (
                ("après le formulaire", "last_insert_rowid", True),
                ("entre deux questions (une image écrite)", "UPDATE questions SET image", False),
                ("pendant la construction du retour", "FROM questions_formulaires WHERE id", True),
                ("à la relecture des questions du retour", "FROM questions WHERE formulaire IN", False)):
            with panne_a(motif, OSError("panne simulée")):
                verifie(f"panne {nom} : l'erreur remonte", leve(pose), "OSError")
            verifie(f"… ni formulaire, ni question, ni image ; le voisin est là ({nom})",
                    (comptes(qs), fichiers(qs)), rien)
        vraie = SessionDediee.execute

        def interdite(self, sql, params=()):
            if sql.startswith("UPDATE questions SET image"):
                vraie(self, "COMMIT")
            return vraie(self, sql, params)
        with patch.object(SessionDediee, "execute", interdite):
            verifie("une instruction refusée au milieu", leve(pose), InstructionInterdite.__name__)
        verifie("… rien ne reste", (comptes(qs), fichiers(qs)), rien)

        def avalee(self, sql, params=()):
            if sql.startswith("UPDATE questions SET image"):
                leve(lambda: vraie(self, "UPDATE nulle_part SET a = 1"))
                return 0
            return vraie(self, sql, params)
        with patch.object(SessionDediee, "execute", avalee):
            refuse("une erreur avalée : le bloc est condamné", pose, Exception)
        verifie("… rien ne reste", (comptes(qs), fichiers(qs)), rien)

        def validation_refusee(self):
            self._annule()
            raise ValidationRefusee("simulée")
        with patch.object(SessionDediee, "_valide", validation_refusee):
            verifie("validation refusée", leve(pose), "ValidationRefusee")
        verifie("… les images écrites sont retirées", (comptes(qs), fichiers(qs)), rien)

        # La relecture sur le dépôt partagé après l'écriture : le défaut d'avant.
        with patch.object(qs, "formulaire", side_effect=OSError("relecture simulée")), \
             patch.object(qs.depot, "query_one", wraps=qs.depot.query_one) as partage:
            f = qs.poser([une()], par=SESSION)
            apres = [c.args[0] for c in partage.call_args_list if "questions_formulaires WHERE" in c.args[0]]
        verifie("le retour ne relit pas le dépôt partagé : la pose réussit, un seul formulaire",
                (f.etat, apres, comptes(qs)[0]), ("ouvert", [], 1))


def l_image_deja_la() -> None:
    print("\nUN FICHIER DÉJÀ LÀ : NI ÉCRASÉ NI RETIRÉ, L'IMAGE PREND UN NOM VOISIN\n")
    from core.questions import NOMS_D_IMAGE_MAX, _creer_l_image
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)
        src = capture(tmp)
        deja = qs.images / "1" / "2.png"               # le chemin de la 2e question
        deja.parent.mkdir(parents=True)
        deja.write_bytes(b"deja la")
        f = qs.poser([une(image=src), une(image=src)], par=SESSION)
        verifie("un fichier déjà au chemin exact : ni écrasé ni retiré, l'image prend un nom voisin",
                (deja.read_bytes(), fichiers(qs), [q.image for q in f.questions]),
                (b"deja la", ["1/1.png", "1/2-2.png", "1/2.png"], ["1.png", "2-2.png"]))
        chemin, _ = qs.image(f.id, f.questions[1].id)
        verifie("… et c'est la sienne qu'on relit, pas celle qui était là",
                (chemin.name, chemin.read_bytes() != b"deja la"), ("2-2.png", True))
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)
        src = capture(tmp)
        lien = qs.images / "1" / "1.png"
        lien.parent.mkdir(parents=True)
        lien.symlink_to(qs.images / "ailleurs.png")
        f = qs.poser([une(image=src)], par=SESSION)
        verifie("un lien mort au chemin exact : il reste, sa cible n'est pas créée, l'image est à côté",
                (lien.is_symlink(), (qs.images / "ailleurs.png").exists(), f.questions[0].image),
                (True, False, "1-2.png"))
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        # Un orphelin (SQLite redonne un numéro annulé) ne bloque plus les poses suivantes.
        qs = base(tmp)
        src = capture(tmp)
        orphelin = qs.images / "1" / "1.png"
        orphelin.parent.mkdir(parents=True)
        orphelin.write_bytes(b"orphelin")
        f = qs.poser([une(image=src)], par=SESSION)
        g = qs.poser([une(image=src)], par=SESSION)
        verifie("derrière un fichier orphelin, deux poses de suite passent, l'orphelin intact",
                (f.questions[0].image, g.questions[0].image, orphelin.read_bytes()),
                ("1-2.png", "2.png", b"orphelin"))
        dossier = Path(tmp) / "plein"
        dossier.mkdir()
        for n in range(1, NOMS_D_IMAGE_MAX + 1):
            (dossier / ("9.png" if n == 1 else f"9-{n}.png")).write_bytes(b"x")
        message = []
        try:
            _creer_l_image(dossier, 9, "png")
        except RefusDeQuestion as exc:
            message.append(str(exc))
        verifie("tous les noms voisins pris : un refus, qui ne donne ni dossier ni chemin",
                (len(message), any(str(tmp) in m or "plein" in m for m in message),
                 len(list(dossier.iterdir()))), (1, False, NOMS_D_IMAGE_MAX))


def les_images_et_l_issue() -> None:
    print("\nL'IMAGE : JAMAIS PAR-DESSUS, RETIRÉE SUR REFUS CERTAIN, GARDÉE SUR ISSUE INCONNUE\n")
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)
        src = capture(tmp)
        class Partielle:
            def __init__(self, f):
                self.f = f

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.f.close()

            def write(self, contenu):
                self.f.write(contenu[:3])
                raise OSError(28, "disque plein (simulé)")
        with patch("core.questions.open", lambda c, m: Partielle(open(c, m)) if m == "xb" else open(c, m),
                   create=True):
            verifie("écriture partielle : l'erreur remonte",
                    leve(lambda: qs.poser([une(image=src)], par=SESSION)), "OSError")
        verifie("… le fichier partiel est retiré, rien en base", (fichiers(qs), comptes(qs)), ([], (0, 0)))

        def inconnue(self):
            self._conn.commit()
            self.ferme()
            raise IssueInconnue("réponse perdue (simulée)")
        with patch.object(SessionDediee, "_valide", inconnue):
            verifie("validation à l'issue inconnue : elle remonte comme « inconnue »",
                    leve(lambda: qs.poser([une(image=src)], par=SESSION)), "IssueInconnue")
        f = qs.lister()[0]
        verifie("… l'image n'est PAS retirée (ici la pose a été écrite, on la sert)",
                (len(fichiers(qs)), qs.image(f.id, f.questions[0].id)[0].is_file()), (1, True))

        def interrompue(self):
            self._conn.commit()
            raise KeyboardInterrupt
        with patch.object(SessionDediee, "_valide", interrompue):
            try:
                qs.poser([une(image=src)], par=SESSION)
            except KeyboardInterrupt:
                pass
        verifie("interrompue pendant la validation : l'image n'est pas retirée non plus",
                (len(fichiers(qs)), comptes(qs)[0]), (2, 2))


# ── Deux poses du même auteur, serveur Dolt jetable ─────────────────────────

SCHEMA_DOLT = tuple(
    s.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "INT PRIMARY KEY AUTO_INCREMENT")
     .replace("par TEXT", "par VARCHAR(128)").replace("fiche TEXT", "fiche VARCHAR(32)")
     .replace("creee_le TEXT", "creee_le DATETIME").replace("etat TEXT NOT NULL DEFAULT 'ouverte'",
                                                            "etat VARCHAR(16) NOT NULL DEFAULT 'ouverte'")
    for s in SCHEMA)


def saute(motif: str) -> None:
    global _abstenu
    _abstenu = True
    print(f"  ⏭  ABSTENTION — SAUTÉ, {motif} — rien mesuré.")


@contextmanager
def serveur_dolt(tmp: str):
    """Un `dolt sql-server` jetable sur un port libre, arrêté par SON pid. Rend son port."""
    racine = Path(tmp)
    (racine / "essai").mkdir()
    (racine / "racine").mkdir()
    env = dict(os.environ, DOLT_ROOT_PATH=str(racine / "racine"))
    for args in (["config", "--global", "--add", "user.name", "essai"],
                 ["config", "--global", "--add", "user.email", "essai@example.invalid"],
                 ["config", "--global", "--add", "versioncheck.disabled", "true"],
                 ["init"]):
        subprocess.run(["dolt", *args], cwd=racine / "essai", env=env, check=True,
                       capture_output=True, timeout=60)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with open(racine / "serveur.log", "w") as journal:
        serveur = subprocess.Popen(
            ["dolt", "sql-server", "-H", "127.0.0.1", "-P", str(port), "--socket", str(racine / "s.sock")],
            cwd=racine / "essai", env=env, stdout=journal, stderr=subprocess.STDOUT)
        try:
            depot = Depot(Config(backend=DOLT, port=port, base="essai"))
            for _ in range(150):
                if serveur.poll() is not None or leve(lambda: depot.query("SELECT 1")) is None:
                    break
                time.sleep(0.2)
            depot.ferme()
            yield port if serveur.poll() is None else None
        finally:
            serveur.terminate()
            try:
                serveur.wait(20)
            except subprocess.TimeoutExpired:
                serveur.kill()
                serveur.wait()


def entrelacees() -> None:
    print("\nDEUX POSES DU MÊME AUTEUR ENTRELACÉES — SERVEUR DOLT JETABLE\n")
    if not shutil.which("dolt"):
        saute("« dolt » introuvable dans le PATH")
        return
    try:
        import pymysql                                     # noqa: F401
    except ImportError as exc:
        saute(pourquoi_abstenue(exc))
        return
    with tempfile.TemporaryDirectory(prefix="core-questions-dolt-") as tmp, serveur_dolt(tmp) as port:
        verifie("le serveur jetable répond", port is not None, True)
        if port is None:
            return

        def neuves():
            return Questions(Depot(Config(backend=DOLT, port=port, base="essai")),
                             images=Path(tmp) / "images")
        qs = neuves()
        for sql in SCHEMA_DOLT:
            qs.depot.execute(sql)
        sources = {}
        for nom in ("A", "B"):
            sources[nom] = Path(tmp) / f"{nom}.png"
            sources[nom].write_bytes(PNG + nom.encode())

        # Les deux insèrent leur formulaire AVANT que l'une ou l'autre lise son numéro.
        barriere = threading.Barrier(2, timeout=30)
        vraie = SessionDediee.execute

        def attend(self, sql, params=()):
            n = vraie(self, sql, params)
            if sql.startswith("INSERT INTO questions_formulaires"):
                barriere.wait()
            return n
        rendus, erreurs = {}, []

        def pose(nom):
            q = neuves()
            try:
                rendus[nom] = q.poser([une(entete=f"{nom}1", image=str(sources[nom])),
                                       une(entete=f"{nom}2")], par=SESSION)
            except BaseException as exc:                   # noqa: BLE001
                erreurs.append(f"{nom} : {type(exc).__name__} : {exc}")
            finally:
                q.depot.ferme()
        for tour in range(5):
            rendus.clear()
            with patch.object(SessionDediee, "execute", attend):
                fils = [threading.Thread(target=pose, args=(n,)) for n in ("A", "B")]
                for t in fils:
                    t.start()
                for t in fils:
                    t.join(60)
            verifie(f"tour {tour + 1} : les deux poses passent", (erreurs, sorted(rendus)), ([], ["A", "B"]))
            if erreurs or len(rendus) != 2:
                return
            obtenu = {}
            for nom, f in rendus.items():
                relu = qs.formulaire(f.id)
                obtenu[nom] = (relu == f, [q.entete for q in f.questions],
                               qs.image(f.id, f.questions[0].id)[0].read_bytes() == PNG + nom.encode())
            verifie(f"tour {tour + 1} : chacune son numéro, ses questions, son image",
                    (rendus["A"].id != rendus["B"].id, obtenu),
                    (True, {n: (True, [f"{n}1", f"{n}2"], True) for n in ("A", "B")}))
        verifie("dix formulaires, vingt questions", comptes(qs), (10, 20))

        # Le contrat en direct : un numéro plus grand du même auteur, visible de la session
        # (posé sur elle juste après l'insertion — un numéro explicite ne change pas LAST_INSERT_ID).
        def avec_un_plus_grand(self, sql, params=()):
            n = vraie(self, sql, params)
            if sql.startswith("INSERT INTO questions_formulaires"):
                vraie(self, "INSERT INTO questions_formulaires (id, par, creee_le) VALUES (%s, %s, NOW())",
                      (5000, params[0]))
            return n
        with patch.object(SessionDediee, "execute", avec_un_plus_grand):
            f = qs.poser([une(entete="La mienne")], par=SESSION)
        verifie("dolt : un numéro plus grand du même auteur existe : on rend quand même le sien",
                (f.id < 5000, [q.entete for q in f.questions]), (True, ["La mienne"]))
        avant_bloc = qs.depot.count("questions_formulaires")
        with qs.depot.session_dediee() as session, session.transaction():
            fid = qs._inserer(session, [], par=SESSION, projet=None, ecrites=[])
            verifie("dolt : la primitive ne valide rien elle-même",
                    (qs.depot.count("questions_formulaires"), qs.depot.count("questions_formulaires", f"id = {fid}")),
                    (avant_bloc, 0))

        # La validation refusée ou perdue sur Dolt, et le retour arrière d'une panne.
        avant = comptes(qs)
        deja = sorted(Path(tmp).joinpath("images").rglob("*.png"))
        with panne_a("FROM questions WHERE formulaire IN", OSError("panne")):
            verifie("dolt : panne au retour → l'erreur remonte",
                    leve(lambda: qs.poser([une(image=str(sources["A"]))], par=SESSION)), "OSError")
        verifie("dolt : … ni ligne ni image",
                (comptes(qs), sorted(Path(tmp).joinpath("images").rglob("*.png"))), (avant, deja))
        qs.depot.ferme()


# ═══ La co-écriture : les brouillons ═══════════════════════════════

COPIE_DOLT = (
    """CREATE TABLE `questions_brouillons` (
  `id` int NOT NULL AUTO_INCREMENT,
  `par` varchar(128) NOT NULL,
  `projet` varchar(128),
  `version` int NOT NULL,
  `etat` varchar(16) NOT NULL,
  `geste` char(32) NOT NULL,
  `cree_le` datetime NOT NULL,
  `change_le` datetime NOT NULL,
  PRIMARY KEY (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin""",
    """CREATE TABLE `questions_brouillons_versions` (
  `id` int NOT NULL AUTO_INCREMENT,
  `brouillon` int NOT NULL,
  `version` int NOT NULL,
  `contenu` longtext NOT NULL,
  `pese` varchar(255) NOT NULL,
  `empreinte` char(64) NOT NULL,
  `par` varchar(128) NOT NULL,
  `quand` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `brouillon_version` (`brouillon`,`version`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin""",
    """CREATE TABLE `questions_brouillons_invitations` (
  `id` int NOT NULL AUTO_INCREMENT,
  `brouillon` int NOT NULL,
  `claim` varchar(128) NOT NULL,
  `claim_actif` varchar(128),
  `par` varchar(128) NOT NULL,
  `quand` datetime NOT NULL,
  `retiree_le` datetime,
  PRIMARY KEY (`id`),
  UNIQUE KEY `brouillon_claim_actif` (`brouillon`,`claim_actif`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin""",
    """CREATE TABLE `questions_brouillons_notes` (
  `id` int NOT NULL AUTO_INCREMENT,
  `brouillon` int NOT NULL,
  `version` int NOT NULL,
  `claim` varchar(128) NOT NULL,
  `invitation` int NOT NULL,
  `genre` varchar(16) NOT NULL,
  `texte` text,
  `quand` datetime NOT NULL,
  PRIMARY KEY (`id`),
  KEY `brouillon_version` (`brouillon`,`version`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin""",
    """CREATE TABLE `questions_brouillons_remplacements` (
  `id` int NOT NULL AUTO_INCREMENT,
  `note` int NOT NULL,
  `brouillon` int NOT NULL,
  `version` int NOT NULL,
  `rang` int NOT NULL,
  `contenu` longtext NOT NULL,
  `sort` varchar(16) NOT NULL,
  `motif` varchar(500),
  `quand` datetime NOT NULL,
  `tranchee_le` datetime,
  PRIMARY KEY (`id`),
  UNIQUE KEY `note` (`note`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin""",
    """CREATE TABLE `questions_poses` (
  `id` int NOT NULL AUTO_INCREMENT,
  `formulaire` int NOT NULL,
  `brouillon` int,
  `version` int,
  `pese` varchar(255) NOT NULL,
  `par` varchar(128) NOT NULL,
  `quand` datetime NOT NULL,
  `relectures` text,
  PRIMARY KEY (`id`),
  UNIQUE KEY `brouillon` (`brouillon`),
  UNIQUE KEY `formulaire` (`formulaire`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin""",
)
COPIE_SQLITE = (
    """CREATE TABLE IF NOT EXISTS questions_brouillons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    par TEXT NOT NULL,
    projet TEXT,
    version INTEGER NOT NULL,
    etat TEXT NOT NULL,
    geste char(32) NOT NULL,
    cree_le TEXT NOT NULL,
    change_le TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS questions_brouillons_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brouillon INTEGER NOT NULL,
    version INTEGER NOT NULL,
    contenu TEXT NOT NULL,
    pese TEXT NOT NULL,
    empreinte char(64) NOT NULL,
    par TEXT NOT NULL,
    quand TEXT NOT NULL,
    UNIQUE (brouillon,version)
)""",
    """CREATE TABLE IF NOT EXISTS questions_brouillons_invitations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brouillon INTEGER NOT NULL,
    claim TEXT NOT NULL,
    claim_actif TEXT,
    par TEXT NOT NULL,
    quand TEXT NOT NULL,
    retiree_le TEXT,
    UNIQUE (brouillon,claim_actif)
)""",
    """CREATE TABLE IF NOT EXISTS questions_brouillons_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brouillon INTEGER NOT NULL,
    version INTEGER NOT NULL,
    claim TEXT NOT NULL,
    invitation INTEGER NOT NULL,
    genre TEXT NOT NULL,
    texte TEXT,
    quand TEXT NOT NULL
)""",
    """CREATE INDEX IF NOT EXISTS questions_brouillons_notes_brouillon_version ON questions_brouillons_notes (brouillon,version)""",
    """CREATE TABLE IF NOT EXISTS questions_brouillons_remplacements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    note INTEGER NOT NULL,
    brouillon INTEGER NOT NULL,
    version INTEGER NOT NULL,
    rang INTEGER NOT NULL,
    contenu TEXT NOT NULL,
    sort TEXT NOT NULL,
    motif TEXT,
    quand TEXT NOT NULL,
    tranchee_le TEXT,
    UNIQUE (note)
)""",
    """CREATE TABLE IF NOT EXISTS questions_poses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    formulaire INTEGER NOT NULL,
    brouillon INTEGER,
    version INTEGER,
    pese TEXT NOT NULL,
    par TEXT NOT NULL,
    quand TEXT NOT NULL,
    relectures TEXT,
    UNIQUE (brouillon),
    UNIQUE (formulaire)
)""",
)
SIX = ("questions_brouillons", "questions_brouillons_versions", "questions_brouillons_invitations",
       "questions_brouillons_notes", "questions_brouillons_remplacements", "questions_poses")

# Les tables du BSI, au plus court (mode autonome ; avec `--brain`, celles du brain).
_CLAIMS = """(sess_id VARCHAR(128) PRIMARY KEY, type VARCHAR(32), scope VARCHAR(128), status VARCHAR(16),
    opened_at VARCHAR(32), expires_at VARCHAR(32), zone VARCHAR(32), project VARCHAR(128),
    agent_session VARCHAR(128), client VARCHAR(64), parent_sess VARCHAR(128))"""
_SIGNALS = """(sig_id VARCHAR(128) PRIMARY KEY, from_sess VARCHAR(128), to_sess VARCHAR(128), type VARCHAR(32),
    projet VARCHAR(128), payload TEXT, state VARCHAR(16), created_at VARCHAR(32), delivered_at VARCHAR(32)"""


def _autour(dolt: bool) -> list[str]:
    """Ce dont les brouillons ont besoin sans le posséder, pour le mode autonome."""
    auto = "INT PRIMARY KEY AUTO_INCREMENT" if dolt else "INTEGER PRIMARY KEY AUTOINCREMENT"
    return [*(SCHEMA_DOLT if dolt else SCHEMA),
            "CREATE TABLE claims " + _CLAIMS, "CREATE TABLE claims_archive " + _CLAIMS[:-1] + ", archived_at VARCHAR(32))",
            "CREATE TABLE signals " + _SIGNALS + ")",
            "CREATE TABLE signals_archive " + _SIGNALS + ", archived_at VARCHAR(32))",
            f"""CREATE TABLE signal_etats (id {auto}, sig_id VARCHAR(128), etat VARCHAR(16), par VARCHAR(128),
                lien VARCHAR(255), quand VARCHAR(32))"""]


# Les instructions dont les bases jetables se font : la copie, ou ce que le brain déclare.
_DDL = {DOLT: list(COPIE_DOLT), SQLITE: list(COPIE_SQLITE)}
_DDL_AUTOUR = {DOLT: _autour(True), SQLITE: _autour(False)}


def _au_premier_niveau(corps: str) -> list[str]:
    """Les éléments d'un corps de `CREATE TABLE`, coupés aux virgules hors parenthèses et chaînes."""
    elements, debut, profondeur, chaine = [], 0, 0, False
    for i, c in enumerate(corps):
        if c == "'":
            chaine = not chaine
        elif not chaine and c == "(":
            profondeur += 1
        elif not chaine and c == ")":
            profondeur -= 1
        elif not chaine and c == "," and not profondeur:
            elements.append(corps[debut:i])
            debut = i + 1
    elements.append(corps[debut:])
    return [" ".join(e.replace("`", "").split()) for e in elements]


def instructions(texte: str) -> dict[str, dict]:
    """Les tables d'un schéma : {table: {sql, elements (dans l'ordre), options, index}}."""
    sans = "\n".join(ligne for ligne in texte.splitlines() if not ligne.lstrip().startswith("--"))
    tables, index = {}, []
    for instr in sans.split(";\n"):
        instr = instr.strip().rstrip(";")
        m = re.match(r"CREATE TABLE (?:IF NOT EXISTS )?`?(\w+)`?\s*\(", instr)
        if m:
            fin = instr.rfind(")")
            tables[m.group(1)] = {"sql": instr, "elements": _au_premier_niveau(instr[m.end():fin]),
                                  "options": " ".join(instr[fin + 1:].split()), "index": []}
            continue
        m = re.match(r"CREATE (UNIQUE )?INDEX (?:IF NOT EXISTS )?`?(\w+)`? ON `?(\w+)`?", instr)
        if m:
            index.append((m.group(3), " ".join(instr.replace("`", "").split()), instr))
    for table, forme, sql in index:
        if table in tables:
            tables[table]["index"].append((forme, sql))
    return tables


def ecarts(copie: dict, lu: dict) -> list[str]:
    """Ce qui diffère entre la copie et le schéma lu, pour les six tables."""
    dits = []
    for table in SIX:
        a, b = copie.get(table), lu.get(table)
        if a is None or b is None:
            dits.append(f"{table} : absente " + ("de la copie" if a is None else "du schéma"))
            continue
        if a["elements"] != b["elements"]:
            dits.append(f"{table} : colonnes ou contraintes — copie seule "
                        f"{[e for e in a['elements'] if e not in b['elements']]}, schéma seul "
                        f"{[e for e in b['elements'] if e not in a['elements']]}"
                        + ("" if sorted(a["elements"]) != sorted(b["elements"]) else " (ordre différent)"))
        if a["options"] != b["options"]:
            dits.append(f"{table} : options — {a['options']!r} / {b['options']!r}")
        if sorted(f for f, _ in a["index"]) != sorted(f for f, _ in b["index"]):
            dits.append(f"{table} : index — {[f for f, _ in a['index']]} / {[f for f, _ in b['index']]}")
    return dits


def les_ddl_du_brain(brain: Path | None) -> bool:
    print("\nLE SCHÉMA DU BRAIN DONNÉ, COMPARÉ À LA COPIE DE L'ESSAI\n")
    autres = ("questions_formulaires", "questions", "claims", "claims_archive", "signals",
              "signals_archive", "signal_etats")
    bon = True
    for dialecte, fichier, copie in ((DOLT, "schema-dolt.sql", COPIE_DOLT), (SQLITE, "schema.sql", COPIE_SQLITE)):
        chemin = brain / "brain-engine" / fichier if brain else None
        lu = instructions(chemin.read_text(encoding="utf-8")) if chemin and chemin.is_file() else {}
        dits = ecarts(instructions(";\n".join(copie) + ";\n"), lu)
        dits += [f"{t} : absente du schéma" for t in autres if t not in lu]
        verifie(f"{fichier} : les six tables comme la copie (colonnes, ordre, contraintes, index)", dits, [])
        if dits:
            bon = False
            continue
        _DDL[dialecte] = [sql for t in SIX for sql in (lu[t]["sql"], *(s for _, s in lu[t]["index"]))]
        _DDL_AUTOUR[dialecte] = [sql for t in autres for sql in (lu[t]["sql"], *(s for _, s in lu[t]["index"]))]
    if bon:
        print(f"  DDL : LUES dans {brain}/brain-engine (schema-dolt.sql, schema.sql), identiques à la copie")
    return bon


# ── le monde d'un essai : une base, le vrai BSI, la brique ──────────────────

AUTEUR, INVITE, TIERS = "sess-20261223-auteur", "sess-20261223-relecteur", "sess-20261223-tiers"
INSTANCE = "prod-desktop"


class _Emetteur:
    """L'adaptateur d'essai : le VRAI `BSI` du CORE, posé sur la session du geste."""

    def __init__(self, session, journal) -> None:
        self.bsi, self.journal = BSI(session), journal

    def emettre(self, sig_id, *, de, pour, type_, payload, projet):
        rendu = self.bsi.emettre(de=de, pour=pour, type_=type_, payload=payload, projet=projet, sig_id=sig_id)
        self.journal.append(rendu)

    def accuser(self, sig_id, *, par):
        self.bsi.accuser(sig_id, par)


class Monde:
    """`panne_du_registre` : les claims dont la lecture ne répond pas."""

    def __init__(self, config: Config, tmp: str, *, tables: bool = True) -> None:
        self.tmp = tmp
        self.depot = Depot(config)
        self.dolt = config.backend == DOLT
        if tables:
            for sql in _DDL_AUTOUR[config.backend] + _DDL[config.backend]:
                self.depot.execute(sql)
        self.emis: list = []
        self.sessions: list = []
        self.panne_du_registre: set[str] = set()
        self.parent_indisponible: set[str] = set()
        self.sur_claim = None
        self.images = Path(tmp) / "images"

    def contrat(self) -> Contrat:
        def claim(session, sess_id):
            self.sessions.append(type(session).__name__)
            if self.sur_claim:
                self.sur_claim()
            if sess_id in self.panne_du_registre:
                raise VerificationImpossible("le registre ne répond pas (simulé)")
            r = None
            for table in ("claims", "claims_archive"):
                r = r or session.query_one(f"SELECT status, agent_session, parent_sess FROM {table} "
                                           "WHERE sess_id = %s", (sess_id,))
            if not r:
                return None
            return ClaimResolu(sess_id, r["agent_session"], r["status"] == "open", r["parent_sess"],
                               sess_id not in self.parent_indisponible)

        def signal(session, sig_id):
            self.sessions.append(type(session).__name__)
            s = BSI(session).signal(sig_id)
            if s:
                return SignalConnu(s.pour, s.type, s.message)
            r = session.query_one("SELECT to_sess, type, payload FROM signals_archive WHERE sig_id = %s",
                                  (sig_id,))
            return SignalConnu(r["to_sess"], r["type"], r["payload"]) if r else None

        return Contrat(claim, lambda session: _Emetteur(session, self.emis), signal, INSTANCE)

    def brouillons(self, **k) -> Brouillons:
        """La brique, l'identité de chaque claim lue au registre quand l'appel ne la dit pas :
        les scénarios des règles disent qui agit par son claim. Le garde du claim agissant
        s'éprouve à part (`le_claim_agissant`), identité dite à la main."""
        depot = Depot(self.depot.config)
        return _PorteDEssai(self, depot, self.contrat(), **k)

    def identite(self, sess_id) -> str:
        for table in ("claims", "claims_archive"):
            try:
                r = self.depot.query_one(f"SELECT agent_session FROM {table} WHERE sess_id = %s", (sess_id,))
            except Exception:                             # noqa: BLE001 — une base sans claims
                return "agent-absent"
            if r:
                return r["agent_session"] or "agent-absent"
        return "agent-absent"

    def claim(self, sess_id, agent=None, *, parent=None, statut="open"):
        self.depot.execute(
            "INSERT INTO claims (sess_id, type, scope, status, opened_at, project, agent_session, parent_sess) "
            "VALUES (%s, 'work', %s, %s, '2026-12-23 00:00:00', 'essai', %s, %s)",
            (sess_id, "essai/" + sess_id, statut, agent, parent))
        return sess_id

    def archive(self, sess_id, agent):
        """Le claim passe à l'archive, fermé — comme la conciergerie le fait."""
        self.depot.execute("DELETE FROM claims WHERE sess_id = %s", (sess_id,))
        self.depot.execute(
            "INSERT INTO claims_archive (sess_id, type, scope, status, opened_at, agent_session, archived_at) "
            "VALUES (%s, 'work', 'essai', 'closed', '2026-12-23 00:00:00', %s, '2026-12-23 00:00:00')",
            (sess_id, agent))

    def statut(self, sess_id, statut):
        self.depot.execute("UPDATE claims SET status = %s WHERE sess_id = %s", (statut, sess_id))

    def les_trois(self):
        self.claim(AUTEUR, "agent-a")
        self.claim(INVITE, "agent-b")
        self.claim(TIERS, "agent-c")
        return self

    def etats(self) -> dict[str, str]:
        """Les signaux : {identifiant sans le préfixe : état}."""
        prefixe = f"sig-brouillon-v1-{INSTANCE}-"
        return {r["sig_id"].replace(prefixe, ""): r["state"]
                for r in self.depot.query("SELECT sig_id, state FROM signals")}

    def comptes(self) -> tuple:
        return tuple(self.depot.count(t) for t in ("questions_formulaires", "questions", "questions_poses"))

    def photo(self) -> tuple:
        """Tout ce qu'un geste peut écrire."""
        return tuple(sorted(str(sorted(r.items())) for t in (*SIX, "signals", "questions", "questions_formulaires")
                            for r in self.depot.query(f"SELECT * FROM {t}")))


class _PorteDEssai(Brouillons):
    def __init__(self, monde_, *a, **k):
        super().__init__(*a, **k)
        self.monde = monde_

    def _dit(self, k):
        if k.get("par") is not None:
            k.setdefault("identite", self.monde.identite(k["par"]))
        return k

    def creer(self, *a, **k):
        return super().creer(*a, **self._dit(k))

    def inviter(self, *a, **k):
        return super().inviter(*a, **self._dit(k))

    def retirer_invitation(self, *a, **k):
        return super().retirer_invitation(*a, **self._dit(k))

    def nouvelle_version(self, *a, **k):
        return super().nouvelle_version(*a, **self._dit(k))

    def noter(self, *a, **k):
        return super().noter(*a, **self._dit(k))

    def prendre(self, *a, **k):
        return super().prendre(*a, **self._dit(k))

    def refuser(self, *a, **k):
        return super().refuser(*a, **self._dit(k))

    def poser(self, *a, **k):
        return super().poser(*a, **self._dit(k))

    def creer_piece(self, *a, **k):
        return super().creer_piece(*a, **self._dit(k))

    def corriger_piece(self, *a, **k):
        return super().corriger_piece(*a, **self._dit(k))

    def juger(self, *a, **k):
        return super().juger(*a, **self._dit(k))

    def clore(self, *a, **k):
        return super().clore(*a, **self._dit(k))

    def brouillon(self, *a, **k):
        return super().brouillon(*a, **self._dit(k))

    def lister(self, **k):
        return super().lister(**self._dit(k))

    def version_de_piece(self, *a, **k):
        return super().version_de_piece(*a, **self._dit(k))


_FABRIQUE = None          # tmp → la configuration d'une base neuve
_JETTE = None             # la configuration → la base jetée (Dolt : sinon `information_schema` traîne)


@contextmanager
def monde(*, trois: bool = True, tables: bool = True):
    with tempfile.TemporaryDirectory(prefix="core-brouillons-") as tmp:
        m = Monde(_FABRIQUE(tmp), tmp, tables=tables)
        if trois:
            m.les_trois()
        try:
            yield m
        finally:
            m.depot.ferme()
            if _JETTE:
                _JETTE(m.depot.config)


def pose_d_un_brouillon(m: Monde, pese=("droits",), questions=None):
    """Un brouillon de `AUTEUR`, `INVITE` invitée. Rend (la brique, le numéro, l'invitation)."""
    b = m.brouillons()
    bid = b.creer(questions or [une()], par=AUTEUR, pese=list(pese), projet="essai").numero
    inv = b.inviter(bid, INVITE, par=AUTEUR).numero
    return b, bid, inv


def avis(b, bid, *, par=INVITE, version=1, texte="une objection", **k):
    return b.noter(bid, par=par, version=version, genre="avis", texte=texte, **k)


def propose(rang=1, **plus):
    return {"rang": rang, "question": une(entete="Proposée", **plus)}


# ── les scénarios ───────────────────────────────────────────────────────────

def la_version_relue() -> None:
    """Posé après une correction que la relecture n'avait pas vue."""
    with monde() as m:
        b = m.brouillons()
        gestes = []
        v1 = b.creer([une()], par=AUTEUR, pese=["droits"], projet="essai")
        bid = v1.numero
        inv = b.inviter(bid, INVITE, par=AUTEUR)
        gestes += ["dépôt", "invitation"]
        verifie("la création et l'invitation réveillent l'invitée, d'un signal au nom versionné",
                (v1.reveils, inv.reveils),
                ([], [Reveil(INVITE, f"sig-brouillon-v1-{INSTANCE}-inv{inv.numero}-ver1", "READY_FOR_REVIEW")]))
        n1 = avis(b, bid)
        gestes.append("note")
        verifie("la note réveille l'auteur et accuse la demande",
                (n1.reveils[0].pour, m.etats()[f"inv{inv.numero}-ver1"]), (AUTEUR, "delivered"))
        v2 = b.nouvelle_version(bid, [une(question="Corrigée : cumulable ?")], par=AUTEUR)
        gestes.append("version")
        verifie("la correction réveille l'invitée et traite sa note",
                (v2.version, [r.pour for r in v2.reveils], m.etats()[f"note{n1.numero}"]),
                (2, [INVITE], "delivered"))
        avant = m.photo()
        refuse("LE défaut — poser la version corrigée, que personne n'a relue, est refusé",
               lambda: b.poser(bid, par=AUTEUR), SansRelecture, "version 2")
        verifie("… et rien n'a été écrit", m.photo() == avant, True)
        refuse("noter la version qu'on avait lue, qui n'est plus la courante : refusé",
               lambda: b.noter(bid, par=INVITE, version=1, genre="rien"), EtatInterdit, "a changé")
        n2 = b.noter(bid, par=INVITE, version=2, genre="rien")
        gestes.append("note")
        pose = b.poser(bid, par=AUTEUR)
        gestes.append("pose")
        relu = b.brouillon(bid)
        verifie("posé, c'est la version relue ; les deux notes restent, avec leur version",
                (Questions(m.depot).formulaire(pose.numero).questions[0].question, relu.etat, relu.formulaire,
                 [(n.version, n.genre) for n in relu.notes]),
                ("Corrigée : cumulable ?", "pose", pose.numero, [(1, "avis"), (2, "rien")]))
        verifie("six gestes (auteur 4, invitée 2), aucun chemin ni empreinte ni accusé à transmettre ; "
                "aucun signal ne reste en attente", (len(gestes), pose.reveils, set(m.etats().values())),
                (6, [], {"delivered"}))
        verifie("la note révisée ne se paie pas : la note n° 2 est bien sur la version 2",
                n2.version, 2)


def trois_tours_sans_recopie() -> None:
    """Cinq questions, relues plusieurs fois, sans recopie."""
    cinq = [une(entete=f"Q{i}", multiple=i == 3, question=f"Arbitrage n° {i} — qui écrit ?") for i in range(1, 6)]
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m, questions=cinq)
        gestes = 2
        for tour, rang in ((1, 2), (2, 4), (3, 5)):
            note = avis(b, bid, version=tour, texte=f"tour {tour}",
                        remplacement={"rang": rang, "question": une(entete=f"R{rang}", question="Reformulée é à ?")})
            r = b.brouillon(bid, par=AUTEUR).notes[-1].remplacement
            pris = b.prendre(bid, r.id, par=AUTEUR)
            gestes += 2
            verifie(f"tour {tour} : le remplacement pris fait la version suivante, sans recopie",
                    (pris.version, [q["entete"] for q in b.brouillon(bid).questions][rang - 1],
                     [x.pour for x in pris.reveils], m.etats()[f"note{note.numero}"]),
                    (tour + 1, f"R{rang}", [INVITE], "delivered"))
        refuse("pris par l'auteur, le texte redemande une note (gel entier)",
               lambda: b.poser(bid, par=AUTEUR), SansRelecture)
        b.noter(bid, par=INVITE, version=4, genre="rien")
        pose = b.poser(bid, par=AUTEUR)
        gestes += 2
        f = Questions(m.depot).formulaire(pose.numero)
        verifie("posé avec les trois reformulations, à leur place",
                [q.entete for q in f.questions], ["Q1", "R2", "Q3", "R4", "R5"])
        verifie("dix gestes pour trois tours et un dernier avis ; aucun signal en attente",
                (gestes, set(m.etats().values())), (10, {"delivered"}))


def qui_relit() -> None:
    with monde() as m:
        b = m.brouillons()
        bid = b.creer([une()], par=AUTEUR, pese=["droits"]).numero
        jumeau = m.claim("sess-jumeau", "agent-a")
        enfant = m.claim("sess-enfant", "agent-e", parent=AUTEUR)
        petit = m.claim("sess-petit-enfant", "agent-f", parent=enfant)
        ferme = m.claim("sess-ferme", "agent-g", statut="closed")
        refuse("l'auteur lui-même : refusé", lambda: b.inviter(bid, AUTEUR, par=AUTEUR), Interdit, "lié")
        refuse("un claim de la même identité de session : refusé", lambda: b.inviter(bid, jumeau, par=AUTEUR),
               Interdit, "lié")
        refuse("un claim ENFANT de l'auteur : refusé", lambda: b.inviter(bid, enfant, par=AUTEUR),
               Interdit, "lié")
        refuse("un petit-enfant : refusé aussi", lambda: b.inviter(bid, petit, par=AUTEUR), Interdit, "lié")
        refuse("un claim fermé ne s'invite pas", lambda: b.inviter(bid, ferme, par=AUTEUR), Interdit, "ouvert")
        refuse("un claim inconnu ne s'invite pas", lambda: b.inviter(bid, "sess-nulle", par=AUTEUR), Interdit,
               "ouvert")
        refuse("la session de la brique exige un claim d'auteur connu et ouvert",
               lambda: b.creer([une()], par=ferme, pese=[]), Interdit)

    # Parent et enfant sont liés DANS LES DEUX SENS : l'ascendance de l'auteur aussi.
    with monde(trois=False) as m:
        grand = m.claim("sess-grand-pilote", "agent-g")
        pilote = m.claim("sess-pilote", "agent-p", parent=grand)
        m.claim(AUTEUR, "agent-a", parent=pilote)
        frere = m.claim("sess-frere", "agent-f", parent=pilote)
        jumeau = m.claim("sess-jumeau-du-pilote", "agent-p")
        b = m.brouillons()
        bid = b.creer([une()], par=AUTEUR, pese=["droits"]).numero
        refuse("le PARENT de l'auteur (son pilote) : refusé", lambda: b.inviter(bid, pilote, par=AUTEUR),
               Interdit, "lié")
        refuse("son grand-parent : refusé aussi", lambda: b.inviter(bid, grand, par=AUTEUR), Interdit, "lié")
        refuse("un claim de la même identité que son parent : refusé", lambda: b.inviter(bid, jumeau, par=AUTEUR),
               Interdit, "lié")
        b.inviter(bid, frere, par=AUTEUR)
        b.noter(bid, par=frere, version=1, genre="rien")
        verifie("un autre enfant du même parent n'est PAS lié : sa note fait poser",
                b.poser(bid, par=AUTEUR).numero, 1)

    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid)
        m.depot.execute("UPDATE claims SET parent_sess = %s WHERE sess_id = %s", (INVITE, AUTEUR))
        refuse("devenue PARENT de l'auteur après sa note : elle ne compte pas", lambda: b.poser(bid, par=AUTEUR),
               SansRelecture)

    with monde() as m:
        m.parent_indisponible.add(AUTEUR)
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid)
        refuse("le parent de L'AUTEUR indisponible : la note ne compte pas non plus, « impossible de vérifier »",
               lambda: b.poser(bid, par=AUTEUR), VerificationImpossible, "impossible de vérifier")
        m.parent_indisponible.clear()
        verifie("… rien d'invalidé : la même note fait poser une fois l'ascendance lisible",
                b.poser(bid, par=AUTEUR).numero, 1)

    # L'indépendance se juge contre le claim qui AGIT, pas contre le seul enregistré (objection M1
    # du juge) : un autre claim de la même session peut avoir une autre filiation.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid)
        a2 = m.claim("sess-auteur-2", "agent-a", parent=INVITE)
        avant = m.photo()
        refuse("un second claim de l'auteur, ENFANT de la relectrice, ne pose pas ce qui pèse",
               lambda: b.poser(bid, par=a2), SansRelecture)
        verifie("… rien n'a été écrit", m.photo(), avant)
        verifie("… le claim auteur d'origine, lui, pose", b.poser(bid, par=AUTEUR).numero, 1)
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid)
        a2 = m.claim("sess-auteur-2", "agent-a")
        m.parent_indisponible.add(a2)
        refuse("un second claim de l'auteur dont la filiation ne se lit pas : « impossible de vérifier »",
               lambda: b.poser(bid, par=a2), VerificationImpossible, "impossible de vérifier")
    # … et contre celui qui a RÉDIGÉ la version posée (contre-essai de Codex) : le créateur et
    # le poseur peuvent être libres pendant qu'un autre claim de leur session, lié, a écrit le texte.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        a2 = m.claim("sess-auteur-2", "agent-a", parent=INVITE)
        b.nouvelle_version(bid, [une(entete="Par A2")], par=a2)
        b.noter(bid, par=INVITE, version=2, genre="rien")
        avant = m.photo()
        refuse("la version rédigée par un claim de l'auteur ENFANT de la relectrice : sa note ne fait pas poser",
               lambda: b.poser(bid, par=AUTEUR), SansRelecture)
        verifie("… rien n'a été écrit", m.photo(), avant)
        b.nouvelle_version(bid, [une(entete="Par A1")], par=AUTEUR)
        b.noter(bid, par=INVITE, version=3, genre="rien")
        verifie("… réécrite par le claim libre et relue : elle se pose",
                b.poser(bid, par=AUTEUR).numero, 1)
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        a2 = m.claim("sess-auteur-2", "agent-a")
        b.nouvelle_version(bid, [une(entete="Par A2")], par=a2)
        b.noter(bid, par=INVITE, version=2, genre="rien")
        verifie("témoin : rédigée par un autre claim de l'auteur, sans lien — la note fait poser",
                b.poser(bid, par=AUTEUR).numero, 1)
        verifie("… et la base garde qui a rédigé chaque version",
                [r["par"] for r in m.depot.query("SELECT par FROM questions_brouillons_versions "
                                                 "WHERE brouillon = %s ORDER BY version", (bid,))],
                [AUTEUR, a2])
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        n = avis(b, bid, remplacement=propose()).numero
        rid = next(x.remplacement.id for x in b.brouillon(bid).notes if x.id == n)
        a2 = m.claim("sess-auteur-2", "agent-a", parent=INVITE)
        b.prendre(bid, rid, par=a2)
        b.noter(bid, par=INVITE, version=2, genre="rien")
        refuse("un remplacement PRIS par un claim lié à la relectrice : la version qui en naît ne se pose pas sur sa note",
               lambda: b.poser(bid, par=AUTEUR), SansRelecture)

    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        r2 = m.claim("sess-relecteur-2", "agent-b", parent=AUTEUR)
        avant = m.photo()
        refuse("un second claim de la session invitée, ENFANT de l'auteur, ne note pas sous la signature du premier",
               lambda: b.noter(bid, par=r2, version=1, genre="rien"), Interdit, "lié à l'auteur")
        verifie("… rien n'a été écrit", m.photo(), avant)
        refuse("… et rien ne fait donc poser", lambda: b.poser(bid, par=AUTEUR), SansRelecture)
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        r2 = m.claim("sess-relecteur-2", "agent-b")
        m.parent_indisponible.add(r2)
        refuse("un second claim invité dont la filiation ne se lit pas : refusé, il noterait sans être rejugé",
               lambda: b.noter(bid, par=r2, version=1, genre="rien"), VerificationImpossible)
        m.parent_indisponible.clear()
        b.noter(bid, par=r2, version=1, genre="rien")
        verifie("… filiation lisible et libre : il note, signé du claim invité",
                [x.claim for x in b.brouillon(bid).notes], [INVITE])

    # « parent indisponible » ≠ « sans parent ».
    with monde() as m:
        m.parent_indisponible.add(INVITE)
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid)
        refuse("parent INDISPONIBLE : la note ne compte pas, et le refus dit « impossible de vérifier »",
               lambda: b.poser(bid, par=AUTEUR), VerificationImpossible, "impossible de vérifier")
        m.parent_indisponible.clear()
        verifie("… rien d'invalidé : la même note, une fois le parent lisible (aucun), fait poser",
                b.poser(bid, par=AUTEUR).numero, 1)

    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid)
        m.panne_du_registre.add(INVITE)
        refuse("le registre ne répond pas : refus « impossible de vérifier »",
               lambda: b.poser(bid, par=AUTEUR), VerificationImpossible, "recommencer")
        m.claim("sess-d", "agent-d")
        b.inviter(bid, "sess-d", par=AUTEUR)
        b.noter(bid, par="sess-d", version=1, genre="rien")
        verifie("une invitée invérifiable n'annule pas la note valable d'une autre",
                b.poser(bid, par=AUTEUR).numero, 1)

    with monde() as m:
        b = m.brouillons()
        bid = b.creer([une()], par=AUTEUR, pese=[]).numero
        m.panne_du_registre.add(AUTEUR)
        refuse("registre muet sur le claim qui AGIT : la pose, même ordinaire, est refusée",
               lambda: b.poser(bid, par=AUTEUR), VerificationImpossible)
        m.panne_du_registre.clear()
        m.panne_du_registre.update((INVITE, TIERS))
        verifie("la pose ORDINAIRE ne dépend pas du registre des AUTRES claims",
                b.poser(bid, par=AUTEUR).numero, 1)

    with monde() as m:
        m.claim("sess-sans-identite", None)
        b = m.brouillons()
        bid = b.creer([une()], par=AUTEUR, pese=["auteur"]).numero
        b.inviter(bid, "sess-sans-identite", par=AUTEUR)
        refuse("un claim sans identité de session n'agit pas : rien à vérifier avec lui",
               lambda: b.noter(bid, par="sess-sans-identite", version=1, genre="rien"), ClaimAgissantRefuse)
        m.depot.execute("UPDATE claims SET agent_session = 'agent-h' WHERE sess_id = 'sess-sans-identite'")
        b.noter(bid, par="sess-sans-identite", version=1, genre="rien")
        m.depot.execute("UPDATE claims SET agent_session = NULL WHERE sess_id = 'sess-sans-identite'")
        refuse("identité de session inconnue : dans le doute, la note ne compte pas",
               lambda: b.poser(bid, par=AUTEUR), VerificationImpossible)

    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid)
        m.statut(INVITE, "closed")
        refuse("le claim invité fermé ne peut plus déposer", lambda: avis(b, bid), Interdit, "fermé")
        m.depot.execute("DELETE FROM claims WHERE sess_id = %s", (INVITE,))
        m.archive(INVITE, "agent-b")
        verifie("un claim ARCHIVÉ mais lisible : la note déjà donnée reste valable",
                b.poser(bid, par=AUTEUR).numero, 1)

    with monde() as m:
        m.claim("sess-b-repris", "agent-b")
        b, bid, inv = pose_d_un_brouillon(m)
        n = b.noter(bid, par="sess-b-repris", version=1, genre="rien")
        verifie("l'invitation vaut pour tous les claims de la même session ; la note est signée du claim invité",
                [x.claim for x in b.brouillon(bid).notes], [INVITE])
        refuse("une seconde invitation de la même session : refusée",
               lambda: b.inviter(bid, "sess-b-repris", par=AUTEUR), EtatInterdit, "déjà invité")
        refuse("la double invitation : refusée", lambda: b.inviter(bid, INVITE, par=AUTEUR), EtatInterdit)
        b.retirer_invitation(bid, inv, par=AUTEUR)
        refuse("la note d'une invitée RETIRÉE ne compte pas", lambda: b.poser(bid, par=AUTEUR), SansRelecture)
        refuse("retirée, elle ne voit plus le brouillon", lambda: b.brouillon(bid, par=INVITE), Inconnue)
        refuse("… et ne note plus", lambda: avis(b, bid), Inconnue)
        refuse("retirer deux fois : refusé", lambda: b.retirer_invitation(bid, inv, par=AUTEUR), EtatInterdit)
        neuve = b.inviter(bid, INVITE, par=AUTEUR)
        verifie("réinviter : une ligne neuve, un identifiant de signal neuf",
                (neuve.numero != inv, [r.sig_id.endswith(f"inv{neuve.numero}-ver1") for r in neuve.reveils]),
                (True, [True]))
        refuse("réinviter NE revalide PAS l'ancienne note", lambda: b.poser(bid, par=AUTEUR), SansRelecture)
        b.noter(bid, par=INVITE, version=1, genre="rien")
        verifie("une note déposée au titre de la neuve fait poser", b.poser(bid, par=AUTEUR).numero, 1)
        verifie("la note d'avant est restée", [x.id for x in b.brouillon(bid).notes][0], n.numero)

    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid)
        m.depot.execute("UPDATE claims SET parent_sess = %s WHERE sess_id = %s", (AUTEUR, INVITE))
        refuse("devenue enfant de l'auteur après sa note : elle ne compte pas", lambda: b.poser(bid, par=AUTEUR),
               SansRelecture)
        refuse("… et une nouvelle note d'elle est refusée dès le dépôt", lambda: avis(b, bid),
               Interdit, "lié à l'auteur")

    # Le registre muet sur UNE invitée : les autres gestes passent, l'égalité exacte reste vue.
    with monde() as m:
        m.claim("sess-b-repris", "agent-b")
        b, bid, _ = pose_d_un_brouillon(m)
        m.panne_du_registre.add(INVITE)
        b.inviter(bid, "sess-b-repris", par=AUTEUR)
        b.noter(bid, par="sess-b-repris", version=1, genre="rien")
        verifie("invitée invérifiable : un autre claim s'invite et note ; chacune signe de SON claim",
                [x.claim for x in b.brouillon(bid).notes], ["sess-b-repris"])
        refuse("… et l'invitée dont le claim ne se lit pas ne lit pas par lui : rien ne dit qu'il est ouvert",
               lambda: b.brouillon(bid, par=INVITE), VerificationImpossible)

    # Une filiation longue ou en boucle : bornée, jamais tenue pour indépendante.
    with monde() as m:
        b = m.brouillons()
        precedent = None
        for i in range(60):
            precedent = m.claim(f"sess-chaine-{i}", f"agent-c{i}", parent=precedent)
        bid = b.creer([une()], par=AUTEUR, pese=["droits"]).numero
        debut = time.monotonic()
        b.inviter(bid, precedent, par=AUTEUR)
        b.noter(bid, par=precedent, version=1, genre="rien")
        refuse("une filiation de 60 claims : au-delà de la borne, l'indépendance ne s'établit pas",
               lambda: b.poser(bid, par=AUTEUR), VerificationImpossible)
        m.claim("sess-boucle-1", "agent-x", parent="sess-boucle-2")
        m.claim("sess-boucle-2", "agent-y", parent="sess-boucle-1")
        b.inviter(bid, "sess-boucle-1", par=AUTEUR)
        b.noter(bid, par="sess-boucle-1", version=1, genre="rien")
        refuse("une filiation en boucle : pas de tour sans fin, pas de pose",
               lambda: b.poser(bid, par=AUTEUR), VerificationImpossible)
        verifie("… en moins de 10 s", time.monotonic() - debut < 10, True)


def les_refus() -> None:
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m, pese=())
        refuse("un tiers ne voit pas le brouillon : « inconnu »", lambda: b.brouillon(bid, par=TIERS), Inconnue)
        verifie("la liste : l'auteur et l'invitée le voient, le tiers non, l'owner tout",
                [[x.id for x in b.lister(par=p)] for p in (AUTEUR, INVITE, TIERS, None)],
                [[bid], [bid], [], [bid]])
        refuse("un tiers ne note pas", lambda: avis(b, bid, par=TIERS), Inconnue)
        refuse("un tiers ne fait pas de version", lambda: b.nouvelle_version(bid, [une(entete="x")], par=TIERS),
               Inconnue)
        refuse("un tiers ne pose pas", lambda: b.poser(bid, par=TIERS), Inconnue)
        refuse("l'auteur ne note pas le sien", lambda: avis(b, bid, par=AUTEUR), Interdit)
        for nom, geste in (("de version", lambda: b.nouvelle_version(bid, [une(entete="x")], par=INVITE)),
                           ("d'invitation", lambda: b.inviter(bid, TIERS, par=INVITE)),
                           ("de retrait", lambda: b.retirer_invitation(bid, inv, par=INVITE)),
                           ("de pose", lambda: b.poser(bid, par=INVITE))):
            refuse(f"une invitée ne fait pas {nom} : l'auteur seul écrit", geste, Interdit)
        refuse("un brouillon inconnu", lambda: b.poser(999, par=AUTEUR), Inconnue)
        refuse("un numéro illisible", lambda: b.poser("9" * 100000, par=AUTEUR), Inconnue, "illisible")
        refuse("pese non dit à la création", lambda: b.creer([une()], par=AUTEUR, pese=None), RefusDeQuestion, "pese")
        refuse("pese inconnu", lambda: b.creer([une()], par=AUTEUR, pese=["secrets"]), RefusDeQuestion)
        refuse("pese : une liste de cent mille entrées fausses, refusée sans traîner",
               lambda: b.creer([une()], par=AUTEUR, pese=[{}] * 100000), RefusDeQuestion)
        refuse("une version identique : rien à publier", lambda: b.nouvelle_version(bid, [une()], par=AUTEUR),
               EtatInterdit, "identique")
        v = b.nouvelle_version(bid, [une()], par=AUTEUR, pese=["irreversible", "droits", "droits"])
        verifie("changer la déclaration change la version (normalisée)",
                (v.version, b.brouillon(bid).pese), (2, ["droits", "irreversible"]))
        verifie("`pese` omis : la déclaration reste",
                (b.nouvelle_version(bid, [une(entete="x")], par=AUTEUR).version, b.brouillon(bid).pese),
                (3, ["droits", "irreversible"]))
        refuse("un genre inconnu", lambda: b.noter(bid, par=INVITE, version=3, genre="ok"), RefusDeQuestion)
        refuse("un avis sans texte", lambda: b.noter(bid, par=INVITE, version=3, genre="avis"), RefusDeQuestion)
        refuse("« rien » avec un texte", lambda: b.noter(bid, par=INVITE, version=3, genre="rien", texte="x"),
               RefusDeQuestion)
        refuse("8 001 caractères", lambda: avis(b, bid, version=3, texte="é" * 8001), RefusDeQuestion, "8000")
        verifie("8 000 caractères accentués passent (des caractères, pas des octets)",
                avis(b, bid, version=3, texte="é" * 8000).version, 3)
        refuse("un remplacement d'une question qui n'existe pas",
               lambda: avis(b, bid, version=3, remplacement=propose(2)), RefusDeQuestion, "pas de question 2")
        refuse("un remplacement mal formé", lambda: avis(b, bid, version=3, remplacement={"rang": 1}),
               RefusDeQuestion)

        b.noter(bid, par=INVITE, version=3, genre="rien")
        b.poser(bid, par=AUTEUR)
        avant = m.photo()
        for nom, geste in (("version", lambda: b.nouvelle_version(bid, [une(entete="z")], par=AUTEUR)),
                           ("note", lambda: avis(b, bid, version=3)),
                           ("invitation", lambda: b.inviter(bid, TIERS, par=AUTEUR)),
                           ("retrait", lambda: b.retirer_invitation(bid, inv, par=AUTEUR)),
                           ("prise", lambda: b.prendre(bid, 1, par=AUTEUR)),
                           ("refus", lambda: b.refuser(bid, 1, par=AUTEUR, motif="non"))):
            refuse(f"après la pose, plus rien ne bouge : {nom}", geste, EtatInterdit, "posé")
        verifie("… et rien n'a été écrit", m.photo() == avant, True)


def les_remplacements() -> None:
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m, questions=[une(), une(entete="Deux")])
        avis(b, bid, remplacement=propose(2))
        r1 = b.brouillon(bid).notes[-1].remplacement
        refuse("une invitée ne prend pas le sien", lambda: b.prendre(bid, r1.id, par=INVITE), Interdit)
        avis(b, bid, texte="révisée")
        refuse("note révisée sur une version inchangée : l'ancien remplacement est périmé",
               lambda: b.prendre(bid, r1.id, par=AUTEUR), EtatInterdit, "périmé")
        avis(b, bid, remplacement=propose(2))
        r2 = b.brouillon(bid).notes[-1].remplacement
        refuse("un motif est exigé pour refuser", lambda: b.refuser(bid, r2.id, par=AUTEUR, motif=" "),
               RefusDeQuestion)
        b.refuser(bid, r2.id, par=AUTEUR, motif="pas le même sens")
        verifie("refusé : son sort et son motif restent visibles",
                [(x.sort, x.motif) for x in [b.brouillon(bid).notes[-1].remplacement]],
                [("refusee", "pas le même sens")])
        refuse("un remplacement refusé ne se prend plus", lambda: b.prendre(bid, r2.id, par=AUTEUR),
               EtatInterdit, "refusé")
        avis(b, bid, remplacement=propose(1))
        r3 = b.brouillon(bid).notes[-1].remplacement
        b.nouvelle_version(bid, [une(entete="autre"), une(entete="Deux")], par=AUTEUR)
        refuse("sur une version qui a bougé : refus, rien ne change",
               lambda: b.prendre(bid, r3.id, par=AUTEUR), EtatInterdit, "a changé")
        verifie("… il reste « ouverte » en base : « sans objet » se déduit, ne s'écrit pas",
                b.brouillon(bid).notes[-1].remplacement.sort, "ouverte")
        refuse("un remplacement inconnu", lambda: b.prendre(bid, 999, par=AUTEUR), Inconnue)
        avis(b, bid, version=2, remplacement=propose(1))
        r4 = b.brouillon(bid).notes[-1].remplacement
        b.retirer_invitation(bid, inv, par=AUTEUR)
        refuse("l'invitation retirée : son remplacement ne se prend plus",
               lambda: b.prendre(bid, r4.id, par=AUTEUR), EtatInterdit, "retirée")

    # Deux remplacements pris EN MÊME TEMPS, de deux invitées.
    with monde() as m:
        m.claim("sess-d", "agent-d")
        b, bid, _ = pose_d_un_brouillon(m, questions=[une(), une(entete="Deux")])
        b.inviter(bid, "sess-d", par=AUTEUR)
        avis(b, bid, remplacement=propose(1))
        avis(b, bid, par="sess-d", remplacement=propose(2))
        ids = [n.remplacement.id for n in b.brouillon(bid).notes]
        rendus = []

        def prend(rid):
            try:
                rendus.append(m.brouillons().prendre(bid, rid, par=AUTEUR).version)
            except Exception as exc:                       # noqa: BLE001
                rendus.append(type(exc).__name__)
        fils = [threading.Thread(target=prend, args=(i,)) for i in ids]
        for t in fils:
            t.start()
        for t in fils:
            t.join(60)
        verifie("deux remplacements pris en même temps : un seul, l'autre refusé « le texte a changé »",
                (sorted(map(str, rendus)), b.brouillon(bid).version, m.depot.count("questions_brouillons_versions")),
                (["2", "EtatInterdit"], 2, 2))


def les_signaux() -> None:
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m)
        rendu = m.emis[-1]
        verifie("le vrai BSI écrit sur la session du geste : son retour est le signal entier",
                (rendu.sig_id, rendu.pour, rendu.de, rendu.type, rendu.etat, rendu.projet),
                (f"sig-brouillon-v1-{INSTANCE}-inv{inv}-ver1", INVITE, AUTEUR, "READY_FOR_REVIEW", "pending",
                 "essai"))
        verifie("toutes les lectures du contrat passent par la session du geste", set(m.sessions), {"SessionDediee"})
        v2 = b.nouvelle_version(bid, [une(entete="v2")], par=AUTEUR)
        suivis = m.depot.query("SELECT sig_id FROM signal_etats")
        verifie("la demande dépassée est close seule : accusée sans traitement attribué, sans note",
                (m.etats(), suivis, m.depot.count("questions_brouillons_notes"), v2.reveils[0].sig_id[-4:]),
                ({f"inv{inv}-ver1": "delivered", f"inv{inv}-ver2": "pending"}, [], 0, "ver2"))
        n = avis(b, bid, version=2)
        verifie("la note accuse la demande, « traité » par l'invitée",
                [(r["sig_id"][-9:], r["par"]) for r in m.depot.query("SELECT sig_id, par FROM signal_etats")],
                [(f"inv{inv}-ver2"[-9:], INVITE)])
        verifie("l'identifiant du retour : le numéro de la note", n.reveils[0].sig_id,
                f"sig-brouillon-v1-{INSTANCE}-note{n.numero}")

    # Un identifiant déjà porté, archivé : jamais réémis.
    with monde() as m:
        b = m.brouillons()
        bid = b.creer([une()], par=AUTEUR, pese=[], projet="essai").numero
        m.depot.execute("INSERT INTO signals_archive (sig_id, from_sess, to_sess, type, payload, state, "
                        "created_at, archived_at) VALUES (%s, %s, %s, 'READY_FOR_REVIEW', %s, 'archived', "
                        "'2026-12-23 00:00:00', '2026-12-23 00:00:00')",
                        (f"sig-brouillon-v1-{INSTANCE}-inv1-ver1", AUTEUR, INVITE,
                         f"Brouillon {bid}, version 1 : ta note est demandée."))
        g = b.inviter(bid, INVITE, par=AUTEUR)
        verifie("un signal ARCHIVÉ n'est pas réémis : le geste passe, rien à réveiller",
                (g.numero, g.reveils, m.depot.count("signals")), (1, [], 0))
    with monde() as m:
        b = m.brouillons()
        bid = b.creer([une()], par=AUTEUR, pese=[]).numero
        m.depot.execute("INSERT INTO signals (sig_id, from_sess, to_sess, type, payload, state, created_at) "
                        "VALUES (%s, 'x', %s, 'INFO', 'autre chose', 'pending', '2026-12-23 00:00:00')",
                        (f"sig-brouillon-v1-{INSTANCE}-inv1-ver1", TIERS))
        refuse("le même identifiant pour un autre destinataire ou événement : refusé",
               lambda: b.inviter(bid, INVITE, par=AUTEUR), RefusDeQuestion, "existe déjà")
        verifie("… l'invitation n'est pas écrite", m.depot.count("questions_brouillons_invitations"), 0)

    # Le signal est DANS la transaction du geste.
    with monde() as m:
        b = m.brouillons()
        bid = b.creer([une()], par=AUTEUR, pese=[]).numero
        avant = m.photo()
        with panne_a("UPDATE questions_brouillons SET geste", OSError("panne")):
            verifie("panne après le signal : l'erreur remonte", leve(lambda: b.inviter(bid, INVITE, par=AUTEUR)),
                    "OSError")
        verifie("… ni invitation ni signal : rien à réveiller sur un état annulé", m.photo() == avant, True)

    for faux in ("prod@desktop", "", "x" * 84, None):
        refuse(f"un nom d'instance non normalisé : {str(faux)[:14]!r}",
               lambda: Brouillons(None, Contrat(None, None, None, faux)), ValueError, "normalisé")


def le_passage_oblige() -> None:
    """Le contrat du passage, à part des défenses qui se recouvrent."""
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m)
        trace: list[str] = []
        vraies = {n: getattr(SessionDediee, n) for n in ("execute", "query", "query_one", "transaction")}

        def note(nom):
            def fausse(self, sql, params=()):
                trace.append(sql)
                return vraies[nom](self, sql, params)
            return fausse

        @contextmanager
        def bloc(self):
            with vraies["transaction"](self):
                trace.append("DEBUT")
                yield self
            trace.append("FIN")
        with patch.object(SessionDediee, "execute", note("execute")), \
             patch.object(SessionDediee, "query", note("query")), \
             patch.object(SessionDediee, "query_one", note("query_one")), \
             patch.object(SessionDediee, "transaction", bloc):
            gestes = {"note": lambda: avis(b, bid, remplacement=propose()),
                      "refus": lambda: b.refuser(bid, 1, par=AUTEUR, motif="non"),
                      "invitation": lambda: b.inviter(bid, TIERS, par=AUTEUR),
                      "retrait": lambda: b.retirer_invitation(bid, inv + 1, par=AUTEUR),
                      "version": lambda: b.nouvelle_version(bid, [une(entete="v2")], par=AUTEUR),
                      "note2": lambda: avis(b, bid, version=2, remplacement=propose()),
                      "prise": lambda: b.prendre(bid, 2, par=AUTEUR),
                      "note3": lambda: avis(b, bid, version=3),
                      "pose": lambda: b.poser(bid, par=AUTEUR)}
            traces = {}
            for nom, geste in gestes.items():
                trace.clear()
                geste()
                traces[nom] = list(trace)

        def conforme(t):
            marqueurs = [i for i, s in enumerate(t) if s.startswith("UPDATE questions_brouillons SET geste")]
            attendu = (len(marqueurs) == 1 and t.count("DEBUT") == 1 and t.count("FIN") == 1
                       and marqueurs[0] == t.index("FIN") - 1)
            if m.dolt:
                return (attendu and t[0].startswith("SELECT GET_LOCK") and t[1] == "DEBUT"
                        and t[-1].startswith("SELECT RELEASE_LOCK") and t[-2] == "FIN"
                        and sum("GET_LOCK" in s for s in t) == 1)
            return attendu and t[0] == "DEBUT" and t[-1] == "FIN"
        verifie("chaque geste : verrou (Dolt) puis transaction AVANT la première lecture, marqueur en "
                "dernier, verrou rendu après la validation",
                [n for n, t in traces.items() if not conforme(t)], [])

    # Un geste périmé : la ligne lue n'est plus celle qui est là.
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m, pese=())
        avis(b, bid, remplacement=propose())
        vraie = Brouillons._lire_la_ligne

        def perime(self, session, n):
            g = vraie(self, session, n)
            g.marqueur = "0" * 32
            return g
        avant = m.photo()
        for nom, geste in (("version", lambda: b.nouvelle_version(bid, [une(entete="v2")], par=AUTEUR)),
                           ("note", lambda: avis(b, bid)),
                           ("invitation", lambda: b.inviter(bid, TIERS, par=AUTEUR)),
                           ("retrait", lambda: b.retirer_invitation(bid, inv, par=AUTEUR)),
                           ("prise", lambda: b.prendre(bid, 1, par=AUTEUR)),
                           ("refus", lambda: b.refuser(bid, 1, par=AUTEUR, motif="non")),
                           ("pose", lambda: b.poser(bid, par=AUTEUR))):
            with patch.object(Brouillons, "_lire_la_ligne", perime):
                refuse(f"geste périmé ({nom}) : zéro ligne au marqueur, refusé", geste, GestePerime)
        verifie("… et TOUT est annulé, signaux compris", m.photo() == avant, True)

    # La réentrée : refusée avant toute instruction SQL.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        dedans: list = []
        vraies = {n: getattr(SessionDediee, n) for n in ("query", "query_one")}
        sql: list[str] = []

        def note(nom):
            def fausse(self, s, params=()):
                sql.append(s)
                return vraies[nom](self, s, params)
            return fausse

        def reentre():
            if dedans:
                return
            dedans.append(None)
            neuf = m.brouillons()                          # présence jamais demandée : aucun cache
            with patch.object(SessionDediee, "query", note("query")), \
                 patch.object(SessionDediee, "query_one", note("query_one")), \
                 patch.object(Depot, "table_existe", lambda self, t: sql.append(t) or True):
                for geste in (lambda: avis(b, bid), lambda: b.creer([une()], par=AUTEUR, pese=[]),
                              lambda: neuf.poser(bid, par=AUTEUR)):
                    dedans.append(leve(geste))
        m.sur_claim = reentre
        avis(b, bid)
        m.sur_claim = None
        verifie("un geste demandé DANS un geste (même autre objet) : refusé, sans une instruction SQL",
                (dedans[1:], sql), ([GesteImbrique.__name__] * 3, []))
        verifie("… et le fil peut refaire un geste ensuite", avis(b, bid).version, 1)

    # Une validation refusée à coup sûr se rejoue, bornée ; la pose non ; une issue inconnue jamais.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, pese=())
        vraie = SessionDediee._valide
        essais: list[int] = []

        lire = Brouillons._lire_la_ligne

        def compte(self, session, bid):
            essais.append(1)                               # un essai = une ligne relue
            return lire(self, session, bid)
        compteur = patch.object(Brouillons, "_lire_la_ligne", compte)
        compteur.start()

        def refusee(n):
            def fausse(self):
                if len(essais) <= n and essais:
                    self._annule()
                    raise ValidationRefusee("conflit simulé")
                return vraie(self)
            return fausse
        with patch.object(SessionDediee, "_valide", refusee(1)):
            g = avis(b, bid)
        verifie("un conflit : le geste est rejoué, une seule note, un seul réveil",
                (len(essais), m.depot.count("questions_brouillons_notes"), len(g.reveils)), (2, 1, 1))
        essais.clear()
        with patch.object(SessionDediee, "_valide", refusee(99)):
            verifie("un conflit qui persiste : trois essais, puis l'erreur",
                    (leve(lambda: avis(b, bid)), len(essais)), ("ValidationRefusee", 3))
            essais.clear()
            verifie("la pose ne se rejoue pas d'elle-même",
                    (leve(lambda: b.poser(bid, par=AUTEUR)), len(essais)), ("ValidationRefusee", 1))

        def inconnue(self):
            vraie(self)
            raise IssueInconnue("réponse perdue (simulée)")
        essais.clear()
        with patch.object(SessionDediee, "_valide", inconnue):
            verifie("issue inconnue d'une note : elle remonte, jamais rejouée, la note est là",
                    (leve(lambda: avis(b, bid)), len(essais), m.depot.count("questions_brouillons_notes")),
                    ("IssueInconnue", 1, 2))
        compteur.stop()

    # Le verrou.
    with monde() as m:
        if m.dolt:
            b = m.brouillons(delai=1)
            bid = b.creer([une()], par=AUTEUR, pese=[]).numero
            with m.depot.session_dediee() as autre:
                autre.query_one("SELECT GET_LOCK(%s, 1) AS p", (f"myeline:brouillon:{m.depot.config.base}:{bid}",))
                avant = m.photo()
                refuse("dolt : le brouillon tenu par un autre : « occupé » après le délai, rien n'est écrit",
                       lambda: b.inviter(bid, INVITE, par=AUTEUR), BrouillonOccupe)
                verifie("… rien", m.photo() == avant, True)
            verifie("dolt : la connexion fermée libère le verrou", b.inviter(bid, INVITE, par=AUTEUR).numero, 1)
            vraie = SessionDediee.nettoie
            for nom, fausse in (("ne répond pas", lambda self, *a: None),
                                ("rend NULL", lambda self, *a: {"rendu": None})):
                with patch.object(SessionDediee, "nettoie", fausse):
                    verifie(f"dolt : la libération du verrou {nom} après la validation : le geste reste réussi",
                            avis(b, bid).version, 1)
            verifie("… et les deux notes sont là", m.depot.count("questions_brouillons_notes"), 2)
            assert vraie


# ── la pose ─────────────────────────────────────────────────────────────────

def _forme(f) -> list:
    return [(q.fiche, q.point, q.entete, q.question, q.multiple, [(o.libelle, o.description) for o in q.options],
             q.contexte, q.premisse_verifiee, q.image, q.etat, q.rang) for q in f.questions]


def la_pose() -> None:
    contenu = [une(point=None, question="Élaboration : « cumulée » — où ça ?\n  deux lignes", multiple=True,
                   options=[{"libelle": "Ça dépend (recommandé)", "description": "à l'œil\nnu"},
                            {"libelle": "Non", "description": "ñ € 漢"}]),
               une(entete="Deux", premisse_verifiee=False)]
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, questions=contenu)
        avis(b, bid)
        pose = b.poser(bid, par=AUTEUR)
        directe = Questions(m.depot).poser(contenu, par=AUTEUR, projet="essai")
        depuis = Questions(m.depot).formulaire(pose.numero)
        verifie("l'aller-retour par le brouillon rend le même formulaire que la pose directe (options, accents)",
                (_forme(depuis), depuis.par, depuis.projet), (_forme(directe), AUTEUR, "essai"))
        ligne = m.depot.query_one("SELECT formulaire, brouillon, version, pese, par FROM questions_poses "
                                  "WHERE brouillon = %s", (bid,))
        verifie("la ligne de pose : le formulaire, le brouillon, la version, la déclaration, qui pose",
                (ligne["formulaire"], ligne["brouillon"], ligne["version"], json.loads(ligne["pese"]), ligne["par"]),
                (pose.numero, bid, 1, ["droits"], AUTEUR))
        rejeu = b.poser(bid, par=AUTEUR)
        verifie("rejouer une pose réussie : le même numéro, rien de plus, rien à réveiller",
                (rejeu.numero, rejeu.deja, rejeu.reveils, m.comptes()), (pose.numero, True, [], (2, 4, 2)))
        refuse("un tiers n'apprend pas le numéro d'un brouillon posé", lambda: b.poser(bid, par=TIERS), Inconnue)
        refuse("une invitée non plus par la pose", lambda: b.poser(bid, par=INVITE), Interdit)

    # Une panne à CHAQUE pas, puis la reprise.
    for nom, motif, avant, rang in (
            ("avant le formulaire", "INSERT INTO questions_formulaires", True, 1),
            ("après le formulaire", "INSERT INTO questions_formulaires", False, 1),
            ("après la ligne de pose", "INSERT INTO questions_poses", False, 1),
            ("entre deux questions", "INSERT INTO questions (", False, 1),
            ("avant le gel", "UPDATE questions_brouillons SET geste", True, 1),
            ("après le gel, avant la validation", "UPDATE questions_brouillons SET geste", False, 1)):
        with monde() as m:
            b, bid, _ = pose_d_un_brouillon(m, questions=contenu)
            avis(b, bid)
            avant_pose = m.photo()
            with panne_a(motif, OSError("panne"), avant):
                recu = leve(lambda: b.poser(bid, par=AUTEUR))
            intact = m.photo() == avant_pose
            reprise = b.poser(bid, par=AUTEUR)
            verifie(f"panne {nom} : rien ne reste, la reprise pose UNE fois",
                    (recu, intact, reprise.deja, m.comptes()), ("OSError", True, False, (1, 2, 1)))

    def apres(commit: bool, exc):
        vraie = SessionDediee._valide
        fait: list = []

        def fausse(self):
            if fait:                                       # la relecture de la gagnante : intacte
                return vraie(self)
            fait.append(1)
            if commit:
                vraie(self)
            else:
                self._annule()
            raise exc
        return fausse

    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, pese=())
        with patch.object(SessionDediee, "_valide", apres(True, IssueInconnue("réponse perdue"))):
            g = b.poser(bid, par=AUTEUR)
        verifie("issue inconnue, mais la pose est écrite : retrouvée par la clé, son numéro",
                (g.numero, g.deja, m.comptes()), (1, True, (1, 1, 1)))
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, pese=())
        with patch.object(SessionDediee, "_valide", apres(False, IssueInconnue("réponse perdue"))):
            verifie("issue inconnue et rien à la clé : elle remonte « inconnue », pas un refus, pas de rejeu",
                    (leve(lambda: b.poser(bid, par=AUTEUR)), m.comptes()), ("IssueInconnue", (0, 0, 0)))
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, pese=())
        with patch.object(SessionDediee, "_valide", apres(True, OSError("perdu après le succès"))):
            verifie("panne après le succès, avant la réponse : le numéro est rendu",
                    b.poser(bid, par=AUTEUR).numero, 1)

    # La seconde pose, sans que le verrou ni l'état l'aient arrêtée : l'unicité, puis la gagnante.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, pese=())
        premier = b.poser(bid, par=AUTEUR).numero
        m.depot.execute("UPDATE questions_brouillons SET etat = 'ouvert' WHERE id = %s", (bid,))
        g = b.poser(bid, par=AUTEUR)
        verifie("unicité sur `brouillon` : la seconde annule TOUT et rend le numéro de la gagnante",
                (g.numero, g.deja, m.comptes()), (premier, True, (1, 1, 1)))

    for tour in range(3):
        with monde() as m:
            b, bid, _ = pose_d_un_brouillon(m, questions=contenu)
            avis(b, bid)
            depart = threading.Barrier(2, timeout=30)
            rendus: list = []

            def lance():
                poseur = m.brouillons()
                poseur.presente
                depart.wait()
                try:
                    g = poseur.poser(bid, par=AUTEUR)
                    rendus.append((g.numero, g.deja))
                except Exception as exc:                   # noqa: BLE001
                    rendus.append((type(exc).__name__, str(exc)[:80]))
            fils = [threading.Thread(target=lance) for _ in range(2)]
            for t in fils:
                t.start()
            for t in fils:
                t.join(60)
            verifie(f"deux poses simultanées du même brouillon (tour {tour + 1}) : un formulaire, le même numéro",
                    (sorted(rendus), m.comptes()), ([(1, False), (1, True)], (1, 2, 1)))


# ── les six gestes contre la pose, dans les deux ordres ─────────────────────

def les_duels() -> None:
    def prepare(m):
        b, bid, inv = pose_d_un_brouillon(m)
        avis(b, bid, remplacement=propose())
        return b, bid, inv

    gestes = {
        "version": lambda b, bid, inv: b.nouvelle_version(bid, [une(entete="v2")], par=AUTEUR),
        "note": lambda b, bid, inv: avis(b, bid, texte="seconde"),
        "invitation": lambda b, bid, inv: b.inviter(bid, TIERS, par=AUTEUR),
        "retrait": lambda b, bid, inv: b.retirer_invitation(bid, inv, par=AUTEUR),
        "prise": lambda b, bid, inv: b.prendre(bid, 1, par=AUTEUR),
        "refus": lambda b, bid, inv: b.refuser(bid, 1, par=AUTEUR, motif="non"),
    }
    pose_refusee = {"version", "retrait", "prise"}          # le geste passé, la pose doit le VOIR

    def duel(premier, second):
        """`premier` s'arrête à sa première écriture ; `second` part ; on relâche."""
        arret, relache = threading.Event(), threading.Event()
        moi = threading.local()
        vraie = SessionDediee.execute

        def attend(self, sql, params=()):
            if getattr(moi, "premier", False) and not arret.is_set():
                arret.set()
                relache.wait(10)
            return vraie(self, sql, params)
        rendus = {}

        def joue(nom, fn):
            moi.premier = nom == "premier"
            try:
                fn()
                rendus[nom] = "ok"
            except Exception as exc:                       # noqa: BLE001
                rendus[nom] = type(exc).__name__
        with patch.object(SessionDediee, "execute", attend):
            a = threading.Thread(target=joue, args=("premier", premier))
            a.start()
            arret.wait(10)
            z = threading.Thread(target=joue, args=("second", second))
            z.start()
            z.join(0.4)
            attendait = z.is_alive()
            relache.set()
            a.join(60)
            z.join(60)
        return rendus.get("premier"), rendus.get("second"), attendait

    for nom, geste in gestes.items():
        with monde() as m:
            b, bid, inv = prepare(m)
            autre = m.brouillons()
            obtenu = duel(lambda: geste(b, bid, inv), lambda: autre.poser(bid, par=AUTEUR))
            verifie(f"{nom} contre pose, le geste lit d'abord : la pose ATTEND, puis décide sur du neuf",
                    obtenu, ("ok", "SansRelecture" if nom in pose_refusee else "ok", True))
        with monde() as m:
            b, bid, inv = prepare(m)
            autre = m.brouillons()
            obtenu = duel(lambda: b.poser(bid, par=AUTEUR), lambda: geste(autre, bid, inv))
            relu = b.brouillon(bid)
            verifie(f"pose contre {nom}, la pose lit d'abord : le geste ATTEND, puis « posé »",
                    (obtenu, relu.version, relu.etat,
                     Questions(m.depot).formulaire(relu.formulaire).questions[0].entete),
                    (("ok", "EtatInterdit", True), 1, "pose", "Élaboration"))


# ── les images, la pose directe, le schéma ──────────────────────────────────

def pas_d_image() -> None:
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, pese=())
        src = capture(m.tmp)
        import core.questions as brique
        with patch.object(brique, "lire_image", wraps=brique.lire_image) as espion:
            refuse("un brouillon ne porte pas d'image : la création",
                   lambda: b.creer([une(), une(image=src)], par=AUTEUR, pese=[]), RefusDeQuestion, "n'en porte pas")
            refuse("… une nouvelle version", lambda: b.nouvelle_version(bid, [une(image=src)], par=AUTEUR),
                   RefusDeQuestion, "n'en porte pas")
            refuse("… un remplacement", lambda: avis(b, bid, remplacement=propose(image=src)), RefusDeQuestion,
                   "n'en porte pas")
            verifie("l'image n'a JAMAIS été lue", espion.call_count, 0)


def la_pose_directe() -> None:
    def lignes(m):
        return [(r["formulaire"], r["brouillon"], r["version"], r["pese"], r["par"])
                for r in m.depot.query("SELECT formulaire, brouillon, version, pese, par FROM questions_poses "
                                       "ORDER BY formulaire")]
    with monde() as m:
        qs = Questions(m.depot)
        a = qs.poser([une()], par=SESSION)
        qs.poser([une()], par=SESSION, pese=[])
        verifie("pose directe consignée : non déclaré = `null` (jamais un `[]` fabriqué), ordinaire = `[]`",
                lignes(m), [(1, None, None, "null", SESSION), (2, None, None, "[]", SESSION)])
        refuse("une déclaration inconnue : refusée", lambda: qs.poser([une()], par=SESSION, pese="droits"),
               RefusDeQuestion, "pese")
        # Le garde de ce qui pèse vit dans le CORE : la pose directe n'est pas une voie.
        for declare in (["droits"], ["auteur", "droits"], ["irreversible"]):
            refuse(f"pose directe de ce qui pèse ({', '.join(declare)}) : refusée, renvoyée au brouillon",
                   lambda: qs.poser([une()], par=SESSION, pese=declare), RefusDeQuestion, "brouillon relu")
        verifie("… rien de posé, rien de consigné", m.comptes(), (2, 2, 2))
        avant = m.comptes()
        with panne_a("INSERT INTO questions_poses", OSError("panne"), False):
            verifie("panne à la consigne : l'erreur remonte, ni formulaire ni ligne",
                    (leve(lambda: qs.poser([une()], par=SESSION)), m.comptes()), ("OSError", avant))
        verifie("le formulaire rendu n'a rien de plus qu'avant",
                sorted(a.__dict__), ["creee_le", "id", "par", "projet", "questions"])

    # Les tables absentes, partielles.
    def cree(m, noms):
        ddl = instructions(";\n".join(_DDL_AUTOUR[m.depot.config.backend] + _DDL[m.depot.config.backend]) + ";\n")
        for nom in noms:
            m.depot.execute(ddl[nom]["sql"])
    base_q = ("questions_formulaires", "questions")
    autres = ("claims", "claims_archive", "signals", "signals_archive", "signal_etats")
    for nom, tables, consigne in (
            ("aucune des six", (), None),
            ("`questions_poses` seule", ("questions_poses",), 1),
            ("les cinq autres sans `questions_poses`", SIX[:-1], None)):
        with monde(trois=False, tables=False) as m:
            cree(m, base_q + autres + tables)
            m.les_trois()
            b = m.brouillons()
            verifie(f"{nom} : brouillons absents, lecture sans erreur", (b.presente, b.lister()), (False, []))
            for geste, fn in (("creer", lambda: b.creer([une()], par=AUTEUR, pese=[])),
                              ("poser", lambda: b.poser(1, par=AUTEUR)),
                              ("inviter", lambda: b.inviter(1, INVITE, par=AUTEUR)),
                              ("noter", lambda: avis(b, 1))):
                refuse(f"{nom} : {geste} → TablesAbsentes", fn, TablesAbsentes)
            refuse(f"{nom} : lire un brouillon → TablesAbsentes", lambda: b.brouillon(1), TablesAbsentes)
            refuse(f"{nom} : la pose directe de ce qui pèse est refusée, tables ou non",
                   lambda: Questions(m.depot).poser([une()], par=SESSION, pese=["droits"]), RefusDeQuestion,
                   "brouillon relu")
            f = Questions(m.depot).poser([une()], par=SESSION, pese=[])
            verifie(f"{nom} : la pose directe marche, consignée si et seulement si `questions_poses` est là",
                    (f.id, m.depot.count("questions_poses") if consigne else
                     m.depot.table_existe("questions_poses")), (1, consigne or False))
    with monde(trois=False, tables=False) as m:
        cree(m, base_q + autres)
        m.les_trois()
        b = m.brouillons()
        vu = b.presente
        cree(m, SIX)
        verifie("les tables créées moteur en marche : la brique les voit (seule la présence se retient)",
                (vu, b.presente), (False, True))


# ── le ménage différé (régression de Codex) ──────────────────────

def le_menage_differe() -> None:
    print("\nLE MÉNAGE DIFFÉRÉ D'UNE POSE REFUSÉE NE RETIRE QUE SES FICHIERS\n")
    import core.questions as brique
    with tempfile.TemporaryDirectory(prefix="core-questions-") as tmp:
        qs = base(tmp)
        autre = Questions(Depot(qs.depot.config), images=qs.images)
        src, src2 = Path(tmp) / "a.png", Path(tmp) / "b.png"
        src.write_bytes(PNG + b"A")
        src2.write_bytes(PNG + b"B")
        arret, reprise = threading.Event(), threading.Event()
        retire, insere = brique._retirer_les_fichiers, Questions._inserer
        erreurs: list = []

        def echoue(self, *a, **k):
            fid = insere(self, *a, **k)
            if self is qs:
                raise RuntimeError("refus injecté")
            return fid

        def pause(f):
            arret.set()
            reprise.wait(5)
            retire(f)

        def premiere():
            erreurs.append(leve(lambda: qs.poser([une(image=str(src))], par=SESSION)))
        with patch.object(Questions, "_inserer", echoue), patch.object(brique, "_retirer_les_fichiers", pause):
            t = threading.Thread(target=premiere)
            t.start()
            arret.wait(5)
            f = autre.poser([une(image=str(src2))], par=SESSION)
            reprise.set()
            t.join(30)
        verifie("le même numéro redonné, l'image de la seconde à côté, intacte après le ménage de la première",
                (erreurs, f.id, f.questions[0].image, autre.image(f.id, f.questions[0].id)[0].read_bytes() == PNG + b"B",
                 fichiers(autre)), (["RuntimeError"], 1, "1-2.png", True, ["1/1-2.png"]))


def les_entrees_longues() -> None:
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        inv = m.depot.query_one("SELECT id FROM questions_brouillons_invitations")["id"]
        for i in range(200):                               # semées : c'est le geste suivant qu'on mesure
            m.depot.execute("INSERT INTO questions_brouillons_notes (brouillon, version, claim, invitation, "
                            "genre, quand) VALUES (%s, 1, %s, %s, 'rien', '2026-12-23 00:00:00')",
                            (bid, INVITE, inv))
            nid = m.depot.query_one("SELECT MAX(id) AS n FROM questions_brouillons_notes")["n"]
            m.depot.execute("INSERT INTO signals (sig_id, from_sess, to_sess, type, payload, state, created_at) "
                            "VALUES (%s, %s, %s, 'REVIEWED', 'x', 'pending', '2026-12-23 00:00:00')",
                            (f"sig-brouillon-v1-{INSTANCE}-note{nid}", INVITE, AUTEUR))
        debut = time.monotonic()
        b.nouvelle_version(bid, [une(entete="v2")], par=AUTEUR)
        b.noter(bid, par=INVITE, version=2, genre="rien")
        b.poser(bid, par=AUTEUR)
        verifie("200 notes à traiter : version puis pose en moins de 20 s, rien en attente",
                (time.monotonic() - debut < 20, "pending" in m.etats().values()), (True, False))


def le_parseur() -> None:
    debut = time.monotonic()
    long = "CREATE TABLE t (\n" + ",\n".join(f"  c{i} varchar(9) DEFAULT 'a,)'" for i in range(20000)) + "\n);\n"
    lu = instructions("-- " + "x" * 100000 + "\n" + " " * 100000 + long)
    verifie("le lecteur de schéma : 20 000 colonnes et 100 000 espaces en moins de 5 s",
            (len(lu["t"]["elements"]), time.monotonic() - debut < 5), (20000, True))
    copie = instructions(";\n".join(COPIE_SQLITE) + ";\n")
    for nom, avant, apres in (
            ("une unicité retirée", ",\n    UNIQUE (note)", ""),
            ("une colonne renommée", "claim_actif TEXT", "claim_vif TEXT"),
            ("deux colonnes échangées", "    claim TEXT NOT NULL,\n    claim_actif TEXT,",
             "    claim_actif TEXT,\n    claim TEXT NOT NULL,"),
            ("l'index retiré", "CREATE INDEX", "-- CREATE INDEX")):
        faux = (";\n".join(COPIE_SQLITE) + ";\n").replace(avant, apres, 1)
        verifie(f"le comparateur voit {nom}", bool(ecarts(copie, instructions(faux))), True)


# ── Dolt seul ───────────────────────────────────────────────────────────────

def dolt_accuse_concurrent() -> None:
    """Un accusé de la demande précédente, validé pendant qu'on publie la version suivante."""
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m)
        sig = f"sig-brouillon-v1-{INSTANCE}-inv{inv}-ver1"
        vraie = SessionDediee._valide
        essais: list = []

        def concurrent(self):
            if not essais:
                m.depot.execute("UPDATE signals SET state = 'delivered', delivered_at = '2001-01-01 00:00:00' "
                                "WHERE sig_id = %s", (sig,))
            try:
                vraie(self)
                essais.append("validé")
            except ValidationRefusee:
                essais.append("refusé")
                raise
        with patch.object(SessionDediee, "_valide", concurrent):
            g = b.nouvelle_version(bid, [une(entete="v2")], par=AUTEUR)
        print(f"     mesuré : validations = {essais}")
        verifie("dolt : un accusé concurrent peut faire refuser la version : rejouée, une seule version 2",
                (g.version, essais[-1], m.depot.count("questions_brouillons_versions"), len(g.reveils)),
                (2, "validé", 2, 1))


def dolt_commit_pendant_un_geste() -> None:
    """Remarque 1 du juge : la session dédiée ne passe pas sous le verrou du moteur."""
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)

        def commite(message):
            m.depot.query("CALL DOLT_ADD('-A')")
            m.depot.query(f"CALL DOLT_COMMIT('--allow-empty', '-m', '{message}')")
        commite("base")
        vraie = SessionDediee._valide

        def pendant(self):
            m.depot.execute("INSERT INTO questions_brouillons (par, version, etat, geste, cree_le, change_le) "
                            "VALUES ('x', 1, 'ouvert', 'x', NOW(), NOW())")
            commite("pendant le geste")
            vraie(self)
        with patch.object(SessionDediee, "_valide", pendant):
            g = avis(b, bid)

        def compte(table, ou=""):
            return m.depot.query_one(f"SELECT COUNT(*) AS n FROM {table} {ou}")["n"]
        mesure = (g.numero, compte("questions_brouillons_notes"), compte("questions_brouillons_notes", "AS OF 'HEAD'"),
                  compte("questions_brouillons", "AS OF 'HEAD'"))
        print(f"     mesuré : note {mesure[0]} validée ; notes en base {mesure[1]}, dans le commit fait pendant "
              f"le geste {mesure[2]} ; brouillons dans ce commit {mesure[3]}")
        verifie("dolt : une écriture et un commit Dolt pendant un geste ouvert : le geste valide, le commit "
                "porte l'écriture du dépôt partagé et RIEN du geste", mesure, (1, 1, 0, 2))
        sales = sorted(r["table_name"] for r in m.depot.query("SELECT table_name FROM dolt_status"))
        verifie("dolt : … le geste reste dans l'ensemble de travail, pour le commit suivant",
                "questions_brouillons_notes" in sales, True)


def dolt_cout_d_un_tour(racine: Path) -> None:
    with monde() as m:
        cinq = [une(entete=f"Q{i}", question="Une question de longueur ordinaire ? " * 8,
                    contexte={"code": "c" * 300, "donnees": "d" * 300, "tranche": "t" * 300}) for i in range(5)]
        b, bid, _ = pose_d_un_brouillon(m, questions=cinq)

        def journal():
            total = 0
            for f in (racine / "essai" / m.depot.config.base / ".dolt").rglob("v" * 32):
                total += len(f.read_bytes().rstrip(b"\0"))
            return total
        avant, debut = journal(), time.monotonic()
        tours = 20
        for v in range(1, tours + 1):
            b.noter(bid, par=INVITE, version=v, genre="avis", texte="n" * 2000)
            b.nouvelle_version(bid, [dict(cinq[0], question=f"tour {v} ?"), *cinq[1:]], par=AUTEUR)
        duree, octets = (time.monotonic() - debut) / tours, (journal() - avant) // tours
        contenu = len(m.depot.query_one("SELECT contenu FROM questions_brouillons_versions LIMIT 1")["contenu"])
        print(f"     mesuré, {tours} tours (5 questions, {contenu} caractères ; note de 2 000) : "
              f"{octets} octets de journal et {duree * 1000:.0f} ms par tour")
        verifie("dolt : un tour (note + version) coûte moins de 200 Ko de journal et 2 s",
                (0 < octets < 200_000, duree < 2), (True, True))


def les_lectures_et_la_reprise() -> None:
    """Une lecture est d'UN instant ; un claim invité qui se ferme se reprend en un geste ;
    plus rien n'attend après la pose ou un retrait."""
    # Un autre geste se glisse PENDANT la lecture, juste après qu'elle a lu ses invitations.
    # Sur SQLite il attend la fin de la lecture ; sur Dolt il passe, et la lecture ne le voit pas.
    def pendant_la_lecture(lire, ecrire):
        d_origine, fils = Brouillons._invitations, []

        def coupe(session, bid):
            lues = d_origine(session, bid)
            if not fils:
                fils.append(threading.Thread(target=ecrire, daemon=True))
                fils[0].start()
                fils[0].join(1.5)                           # Dolt : fini ; SQLite : il attend
            return lues
        with patch.object(Brouillons, "_invitations", staticmethod(coupe)):
            vu = lire()
        fils[0].join(30)
        verifie("… l'autre geste a fini, sans interblocage", fils[0].is_alive(), False)
        return vu

    for nom, lire in (("le détail", lambda b, bid: b.brouillon(bid, par=INVITE)),
                      ("la liste", lambda b, bid: b.lister(par=INVITE)[0])):
        with monde() as m:
            b, bid, inv = pose_d_un_brouillon(m)
            w, faits = m.brouillons(), []

            def ecrire():
                w.retirer_invitation(bid, inv, par=AUTEUR)
                w.inviter(bid, TIERS, par=AUTEUR)
                avis(w, bid, par=TIERS, texte="après le retrait")
                faits.append(True)
            vu = pendant_la_lecture(lambda: lire(b, bid), ecrire)
            verifie(f"{nom} : un retrait puis une note pendant la lecture — elle rend l'état d'avant, entier",
                    ([n.texte for n in vu.notes], [i.claim for i in vu.invitations if i.active]),
                    ([], [INVITE]))
            verifie("… les trois gestes ont bien eu lieu", faits, [True])
            refuse("… et la lecture suivante est refusée", lambda: b.brouillon(bid, par=INVITE), Inconnue)

        with monde() as m:
            b, bid, _ = pose_d_un_brouillon(m)
            w = m.brouillons()
            vu = pendant_la_lecture(lambda: lire(b, bid),
                                    lambda: w.nouvelle_version(bid, [une(entete="Corrigée")], par=AUTEUR))
            verifie(f"{nom} : une version pendant la lecture — numéro et texte sont de la même version",
                    (vu.version, vu.questions[0]["entete"]), (1, une()["entete"]))
            verifie("… la suivante rend la nouvelle", b.brouillon(bid, par=INVITE).version, 2)

    # Le claim invité se ferme, sa session reprend sous un autre : UN geste, les notes restent.
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m)
        n1 = avis(b, bid, remplacement=propose()).numero
        m.statut(INVITE, "closed")
        m.claim("sess-b-reprise", "agent-b")
        neuve = b.inviter(bid, "sess-b-reprise", par=AUTEUR).numero
        verifie("claim invité fermé : sa session reprise s'invite en UN geste, l'ancienne invitation reste",
                [(i.claim, i.active) for i in b.brouillon(bid).invitations],
                [(INVITE, True), ("sess-b-reprise", True)])
        refuse("… une seconde invitation du claim repris : refusée",
               lambda: b.inviter(bid, "sess-b-reprise", par=AUTEUR), EtatInterdit, "déjà invité")
        n2 = b.noter(bid, par="sess-b-reprise", version=1, genre="rien").numero
        verifie("… sa note est signée du claim repris, au titre de la nouvelle invitation",
                [(x.claim, x.invitation) for x in b.brouillon(bid).notes if x.id == n2],
                [("sess-b-reprise", neuve)])
        rid = next(x.remplacement.id for x in b.brouillon(bid).notes if x.id == n1)
        refuse("… le remplacement de sa note d'avant est périmé : la session a révisé sa note",
               lambda: b.prendre(bid, rid, par=AUTEUR), EtatInterdit, "périmé")
        b.retirer_invitation(bid, neuve, par=AUTEUR)
        verifie("retirer la nouvelle : c'est la SESSION qui sort, l'ancienne invitation part avec elle",
                [i.active for i in b.brouillon(bid).invitations], [False, False])
        refuse("… l'ancien claim, fermé, ne lit plus", lambda: b.brouillon(bid, par=INVITE), ClaimAgissantRefuse)
        refuse("… le claim repris non plus", lambda: b.brouillon(bid, par="sess-b-reprise"), Inconnue)
        refuse("… et plus aucune note ne compte", lambda: b.poser(bid, par=AUTEUR), SansRelecture)

    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid)
        m.statut(INVITE, "closed")
        m.claim("sess-b-reprise", "agent-b")
        b.inviter(bid, "sess-b-reprise", par=AUTEUR)
        verifie("la note déjà donnée par le claim fermé fait toujours poser, reprise ou non",
                b.poser(bid, par=AUTEUR).numero, 1)

    # Le registre muet sur l'ANCIEN claim pendant le retrait de la nouvelle invitation (contre-essai
    # de Codex) : sortir à moitié laisserait la session lire et sa note d'avant faire poser.
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m)
        avis(b, bid)
        m.statut(INVITE, "closed")
        m.claim("sess-b-reprise", "agent-b")
        neuve = b.inviter(bid, "sess-b-reprise", par=AUTEUR).numero
        m.panne_du_registre.add(INVITE)
        avant = m.photo()
        refuse("retirer pendant que le registre se tait sur l'ancien claim : refusé EN ENTIER",
               lambda: b.retirer_invitation(bid, neuve, par=AUTEUR), VerificationImpossible, "rien n'est retiré")
        verifie("… rien n'a été écrit", m.photo(), avant)
        m.panne_du_registre.clear()
        b.retirer_invitation(bid, neuve, par=AUTEUR)
        verifie("… rejoué une fois le registre revenu : les deux invitations sortent",
                [i.active for i in b.brouillon(bid).invitations], [False, False])
        refuse("… la session reprise ne lit plus", lambda: b.brouillon(bid, par="sess-b-reprise"), Inconnue)
        refuse("… et son ancienne note ne fait plus poser", lambda: b.poser(bid, par=AUTEUR), SansRelecture)
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m)
        m.panne_du_registre.add(INVITE)
        b.retirer_invitation(bid, inv, par=AUTEUR)
        verifie("une invitation seule se retire même si son claim ne se lit pas",
                [i.active for i in b.brouillon(bid).invitations], [False])

    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        n1 = avis(b, bid, remplacement=propose()).numero
        m.statut(INVITE, "closed")
        m.claim("sess-b-reprise", "agent-b")
        b.inviter(bid, "sess-b-reprise", par=AUTEUR)
        b.noter(bid, par="sess-b-reprise", version=1, genre="rien")
        rid = next(x.remplacement.id for x in b.brouillon(bid).notes if x.id == n1)
        m.panne_du_registre.add(INVITE)
        avant = m.photo()
        refuse("prendre un remplacement quand le registre ne dit pas si sa session a révisé sa note : refusé",
               lambda: b.prendre(bid, rid, par=AUTEUR), VerificationImpossible)
        verifie("… rien n'a été écrit", m.photo(), avant)
        m.panne_du_registre.clear()
        refuse("… registre revenu : il est bien périmé", lambda: b.prendre(bid, rid, par=AUTEUR),
               EtatInterdit, "périmé")

    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        n = avis(b, bid, remplacement={"rang": 1, "question": une()}).numero
        rid = next(x.remplacement.id for x in b.brouillon(bid).notes if x.id == n)
        avant = m.photo()
        refuse("prendre un remplacement identique à la question en place : refusé, pas de version vide",
               lambda: b.prendre(bid, rid, par=AUTEUR), EtatInterdit, "identique")
        verifie("… rien n'a été écrit, la note reste sur la version courante", m.photo(), avant)

    # Plus rien n'attend : après la pose, après un retrait.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid)
        b.inviter(bid, TIERS, par=AUTEUR)
        b.poser(bid, par=AUTEUR)
        verifie("posé alors qu'une invitée n'a pas répondu : aucun signal ne reste en attente",
                sorted(set(m.etats().values())), ["delivered"])
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m)
        b.retirer_invitation(bid, inv, par=AUTEUR)
        verifie("retirée sans avoir répondu : sa demande est close seule",
                m.etats(), {f"inv{inv}-ver1": "delivered"})
        verifie("… sans traitement attribué à personne, sans note",
                (m.depot.query("SELECT sig_id FROM signal_etats"), b.brouillon(bid).notes), ([], []))

    # Un état que le code ne produit pas (écrit à la main) : l'exception interne ne remonte pas.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, pese=())
        m.depot.execute("UPDATE questions_brouillons SET etat = 'pose' WHERE id = %s", (bid,))
        refuse("« posé » sans ligne de pose : un refus lisible, pas une exception interne",
               lambda: b.poser(bid, par=AUTEUR), EtatInterdit, "ne se relit pas")


def le_claim_agissant() -> None:
    """`par` ET `identite`, vérifiés ensemble dans la transaction de chaque geste et lecture."""
    def prepare(m):
        b, bid, inv = pose_d_un_brouillon(m)
        avis(b, bid, remplacement=propose())
        return b, bid, inv

    def gestes(bid, inv):
        nue = Brouillons(Depot(m.depot.config), m.contrat())
        au = {"par": AUTEUR, "identite": "agent-a"}
        iv = {"par": INVITE, "identite": "agent-b"}
        return nue, {
            "créer": (AUTEUR, lambda: nue.creer([une()], pese=[], **au)),
            "inviter": (AUTEUR, lambda: nue.inviter(bid, TIERS, **au)),
            "retirer": (AUTEUR, lambda: nue.retirer_invitation(bid, inv, **au)),
            "une version": (AUTEUR, lambda: nue.nouvelle_version(bid, [une(entete="v2")], **au)),
            "noter": (INVITE, lambda: nue.noter(bid, version=1, genre="rien", **iv)),
            "prendre": (AUTEUR, lambda: nue.prendre(bid, 1, **au)),
            "refuser": (AUTEUR, lambda: nue.refuser(bid, 1, motif="non", **au)),
            "poser": (AUTEUR, lambda: nue.poser(bid, **au)),
            "lire": (AUTEUR, lambda: nue.brouillon(bid, **au)),
            "lister": (AUTEUR, lambda: nue.lister(**au))}

    identites = {AUTEUR: "agent-a", INVITE: "agent-b"}
    changements = (
        ("fermé", ClaimAgissantRefuse, lambda m, c: m.statut(c, "closed")),
        ("inconnu", ClaimAgissantRefuse, lambda m, c: m.depot.execute("DELETE FROM claims WHERE sess_id = %s", (c,))),
        ("archivé", ClaimAgissantRefuse, lambda m, c: m.archive(c, identites[c])),
        ("illisible", VerificationImpossible, lambda m, c: m.panne_du_registre.add(c)),
        ("passé à une autre identité, ouvert", ClaimAgissantRefuse, lambda m, c: m.depot.execute(
            "UPDATE claims SET agent_session = 'agent-autre' WHERE sess_id = %s", (c,))))
    for nom in ("créer", "inviter", "retirer", "une version", "noter", "prendre", "refuser", "poser",
                "lire", "lister"):
        with monde() as m:
            b, bid, inv = prepare(m)
            _, tous = gestes(bid, inv)
            claim, geste = tous[nom]
            for etat, exc, change in changements:
                sauve = [dict(r) for r in m.depot.query("SELECT * FROM claims WHERE sess_id = %s", (claim,))]
                change(m, claim)
                avant = m.photo()
                refuse(f"{nom} : claim agissant {etat} → refusé", geste, exc)
                verifie(f"{nom} : claim agissant {etat} → rien d'écrit", m.photo() == avant, True)
                m.panne_du_registre.clear()
                m.depot.execute("DELETE FROM claims WHERE sess_id = %s", (claim,))
                m.depot.execute("DELETE FROM claims_archive WHERE sess_id = %s", (claim,))
                colonnes = list(sauve[0])
                m.depot.execute(f"INSERT INTO claims ({', '.join(colonnes)}) VALUES "
                                f"({', '.join(['%s'] * len(colonnes))})", tuple(sauve[0][c] for c in colonnes))
            geste()
            verifie(f"{nom} : témoin — claim et identité rendus, le geste passe", True, True)

    with monde() as m:
        b, bid, inv = prepare(m)
        nue, _ = gestes(bid, inv)
        for nom, identite in (("absente", None), ("vide", " ")):
            refuse(f"identité {nom} à la lecture : jamais l'un sans l'autre",
                   lambda: nue.brouillon(bid, par=AUTEUR, identite=identite), RefusDeQuestion, "identite")
            refuse(f"identité {nom} à un geste", lambda: nue.poser(bid, par=AUTEUR, identite=identite),
                   RefusDeQuestion, "identite")
        refuse("une identité sans claim ne fait pas l'owner", lambda: nue.lister(identite="agent-a"),
               RefusDeQuestion, "par")
        avant = m.photo()
        refuse("un claim qui n'est pas de l'identité dite, sur un brouillon inconnu : rien n'est appris",
               lambda: nue.poser(999, par=AUTEUR, identite="agent-b"), ClaimAgissantRefuse)

    # La reprise d'un geste refusé à la validation revérifie le claim qui agit.
    with monde() as m:
        b, bid, inv = prepare(m)
        nue, _ = gestes(bid, inv)
        vraie, essais = SessionDediee._valide, []

        def refusee_une_fois(self):
            essais.append(None)
            if len(essais) == 1:
                self._annule()
                m.statut(INVITE, "closed")
                raise ValidationRefusee("conflit simulé")
            return vraie(self)

        with patch.object(SessionDediee, "_valide", refusee_une_fois):
            refuse("reprise après un conflit : le claim fermé entre-temps ne rejoue pas le geste",
                   lambda: nue.noter(bid, par=INVITE, identite="agent-b", version=1, genre="rien"),
                   ClaimAgissantRefuse)


def ce_qu_on_a_lu() -> None:
    """Prendre, refuser, poser : l'auteur dit la version et les notes qu'il a LUES, et le geste les
    compare sous son verrou. Une version ou une note arrivée entre sa lecture et son geste : refus,
    rien n'est écrit, personne n'est réveillé. Sans rien dire (un appelant d'avant) : comme avant."""
    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m)
        n1 = avis(b, bid, remplacement=propose()).numero
        r1 = b.brouillon(bid, par=AUTEUR).notes[-1].remplacement.id
        lu = {"version": 1, "notes": [n1]}
        # L'objection d'une AUTRE invitée arrive après la lecture de l'auteur : même version, une note
        # de plus. (La même invitée qui renote révise sa note, et périme son remplacement : autre cas.)
        b.inviter(bid, TIERS, par=AUTEUR)
        n2 = avis(b, bid, par=TIERS, texte="arrivée après ta lecture").numero
        avant = (b.brouillon(bid, par=AUTEUR).version, len(m.emis), dict(m.etats()))
        ouvert = b.brouillon(bid, par=AUTEUR).notes[0].remplacement.sort
        for nom, geste in (("prendre", lambda: b.prendre(bid, r1, par=AUTEUR, **lu)),
                           ("refuser", lambda: b.refuser(bid, r1, par=AUTEUR, motif="non", **lu)),
                           ("poser", lambda: b.poser(bid, par=AUTEUR, **lu))):
            refuse(f"{nom} sans avoir lu une note arrivée après : refusé, et il le dit",
                   geste, GestePerime, "1 note(s) que tu n'as pas lue(s)")
        verifie("… et rien n'a bougé : ni version, ni signal, ni état d'un signal",
                (b.brouillon(bid, par=AUTEUR).version, len(m.emis), dict(m.etats())), avant)
        verifie("… le remplacement est toujours ouvert",
                b.brouillon(bid, par=AUTEUR).notes[0].remplacement.sort, ouvert)
        lu = {"version": 1, "notes": [n2, n1]}
        refuse("une version qui n'est pas celle en place : refusé",
               lambda: b.refuser(bid, r1, par=AUTEUR, motif="non", **{**lu, "version": 2}), GestePerime,
               "il est en version 1, tu as lu la 2")
        refuse("un numéro de note qui n'est pas de ce brouillon : refusé",
               lambda: b.refuser(bid, r1, par=AUTEUR, motif="non", version=1, notes=[n1, n2, 999]),
               GestePerime, "1 numéro(s) qui ne sont pas de ce brouillon")
        refuse("aucune note lue quand il y en a : une liste vide n'est pas « je ne le dis pas »",
               lambda: b.refuser(bid, r1, par=AUTEUR, motif="non", version=1, notes=[]), GestePerime,
               "2 note(s) que tu n'as pas lue(s)")
        refuse("des notes qui ne sont pas une liste : refusé avant tout",
               lambda: b.refuser(bid, r1, par=AUTEUR, motif="non", notes="1,2"), RefusDeQuestion, "notes")
        refuse("une invitée ne passe pas par la précondition : c'est l'auteur qui est exigé d'abord",
               lambda: b.prendre(bid, r1, par=INVITE, **lu), Interdit)
        pris = b.prendre(bid, r1, par=AUTEUR, **lu)
        verifie("tout lu, dans n'importe quel ordre : le geste passe", pris.version, 2)
        refuse("la version a changé sous une lecture d'avant : poser est refusé",
               lambda: b.poser(bid, par=AUTEUR, **lu), GestePerime, "il est en version 2, tu as lu la 1")
        n3 = b.noter(bid, par=INVITE, version=2, genre="rien").numero
        lu = {"version": 2, "notes": [n1, n2, n3]}
        pose = b.poser(bid, par=AUTEUR, **lu)
        verifie("posé en disant ce qu'on a lu", (pose.deja, pose.numero > 0), (False, True))
        # Le reçu perdu : rejouer la pose rend le MÊME numéro, même avec une lecture devenue fausse.
        rejoue = b.poser(bid, par=AUTEUR, version=1, notes=[])
        verifie("déjà posé : le même numéro, avant toute comparaison de lecture",
                (rejoue.deja, rejoue.numero), (True, pose.numero))
        refuse("… mais pas pour une invitée : l'auteur est contrôlé d'abord",
               lambda: b.poser(bid, par=INVITE, **lu), (Interdit, EtatInterdit))
    with monde() as m:                                      # sans rien dire : le comportement d'avant
        b, bid, inv = pose_d_un_brouillon(m)
        avis(b, bid, remplacement=propose())
        r = b.brouillon(bid, par=AUTEUR).notes[-1].remplacement.id
        b.inviter(bid, TIERS, par=AUTEUR)
        avis(b, bid, par=TIERS, texte="une de plus")
        verifie("un appelant qui ne dit ni version ni notes : rien n'est comparé",
                b.prendre(bid, r, par=AUTEUR).version, 2)


def la_piece() -> None:
    """Une PIÈCE : un texte libre à relire entre sessions, des verdicts liés à la version lue, une
    clôture avec ses actions reportées. Ce que chaque sorte autorise ; le rejeu d'un verdict (un
    reçu perdu ne détrône rien) ; la clôture, un fait et non un consensus, qui ne touche pas à la
    pièce jugée."""
    def photo(m, b, bid):
        return (b.brouillon(bid, par=AUTEUR).version, len(m.emis), dict(m.etats()),
                len(m.depot.query("SELECT id FROM questions_brouillons_notes")))

    def juge(b, bid, *, par, **k):
        """Un verdict qui dit l'invitation sous laquelle on vient de LIRE — sauf si l'essai la dit."""
        k.setdefault("invitation", b.brouillon(bid, par=par).mon_invitation)
        return b.juger(bid, par=par, **k)

    def verdicts(b, bid, par=AUTEUR):
        return [(v["claim"], v["etat"], v["genre"], v["note"]) for v in b.brouillon(bid, par=par).verdicts]

    with monde() as m:
        b = m.brouillons()
        # ── la pièce ──
        refuse("une pièce vide : refusée", lambda: b.creer_piece("  ", par=AUTEUR), RefusDeQuestion, "texte")
        refuse("une pièce qui n'est pas un texte : refusée", lambda: b.creer_piece(["x"], par=AUTEUR),
               RefusDeQuestion, "texte")
        refuse("une pièce trop lourde UNE FOIS STOCKÉE (des guillemets doublent) : refusée, en octets",
               lambda: b.creer_piece('"' * (PIECE_MAX // 2), par=AUTEUR), RefusDeQuestion, "octets")
        bid = b.creer_piece("# Le plan\n\nUn « texte » libre, é.", par=AUTEUR, projet="essai").numero
        inv = b.inviter(bid, INVITE, par=AUTEUR).numero
        b.inviter(bid, TIERS, par=AUTEUR)
        verifie("l'invitation d'une pièce demande un VERDICT, pas une note",
                sorted((e.pour, e.type, e.message) for e in m.emis),
                [(INVITE, "READY_FOR_REVIEW", f"Pièce {bid}, version 1 : ton verdict est demandé."),
                 (TIERS, "READY_FOR_REVIEW", f"Pièce {bid}, version 1 : ton verdict est demandé.")])
        lu = b.brouillon(bid, par=INVITE)
        verifie("la pièce se lit en entier, sa sorte dite, sans questions",
                (lu.sorte, lu.texte, lu.questions, lu.pese, lu.version, lu.etat),
                ("piece", "# Le plan\n\nUn « texte » libre, é.", [], [], 1, "ouvert"))
        verifie("un formulaire garde sa sorte, et ne porte ni texte ni verdicts",
                [(x.sorte, x.texte, x.verdicts) for x in [b.brouillon(pose_d_un_brouillon(m)[1], par=AUTEUR)]],
                [("formulaire", None, None)])
        verifie("personne n'a jugé : chaque invitée est dite absente",
                verdicts(b, bid), [(INVITE, "absent", None, None), (TIERS, "absent", None, None)])
        # ── ce que chaque sorte autorise ──
        avant = photo(m, b, bid)
        for nom, geste in (
                ("déposer des questions", lambda: b.nouvelle_version(bid, [une()], par=AUTEUR)),
                ("noter un avis", lambda: b.noter(bid, par=INVITE, version=1, genre="avis", texte="x")),
                ("noter « rien »", lambda: b.noter(bid, par=INVITE, version=1, genre="rien")),
                ("proposer un remplacement", lambda: avis(b, bid, remplacement=propose())),
                ("prendre", lambda: b.prendre(bid, 1, par=AUTEUR)),
                ("refuser", lambda: b.refuser(bid, 1, par=AUTEUR, motif="non")),
                ("poser", lambda: b.poser(bid, par=AUTEUR))):
            refuse(f"sur une pièce, {nom} : refusé, et il dit pourquoi", geste, EtatInterdit, "c'est une pièce")
        verifie("… et aucun de ces refus n'a rien écrit", photo(m, b, bid), avant)
        b2, fid, _ = pose_d_un_brouillon(m)
        for nom, geste in (
                ("déposer un texte", lambda: b2.corriger_piece(fid, "un texte", par=AUTEUR)),
                ("lire le texte d'une version", lambda: b2.version_de_piece(fid, 1, par=AUTEUR)),
                ("juger", lambda: b2.juger(fid, par=INVITE, version=1, invitation=1, verdict="valide")),
                ("clore", lambda: b2.clore(fid, par=AUTEUR))):
            refuse(f"sur un formulaire, {nom} : refusé", geste, EtatInterdit, "c'est un formulaire")
        # ── le verdict ──
        refuse("un verdict inconnu : refusé", lambda: juge(b, bid, par=INVITE, version=1, verdict="avis"),
               RefusDeQuestion, "verdict")
        for genre in ("reserve", "attente"):
            refuse(f"« {genre} » sans texte : refusé",
                   lambda genre=genre: juge(b, bid, par=INVITE, version=1, verdict=genre), RefusDeQuestion, "texte")
        refuse("l'auteur ne juge pas sa pièce", lambda: b.juger(bid, par=AUTEUR, version=1, invitation=inv, verdict="valide"),
               Interdit)
        refuse("juger une version qu'on n'a pas lue : refusé",
               lambda: juge(b, bid, par=INVITE, version=2, verdict="valide"), GestePerime, "relis")
        refuse("dire remplacer un verdict alors qu'on n'en a aucun : refusé",
               lambda: juge(b, bid, par=INVITE, version=1, verdict="valide", remplace=7), GestePerime,
               "aucun verdict")
        emis = len(m.emis)
        a = juge(b, bid, par=INVITE, version=1, verdict="reserve", texte="il manque la borne")
        verifie("le premier verdict : écrit, l'auteur réveillé une fois", (a.deja, len(m.emis) - emis), (False, 1))
        recu = m.emis[-1]
        verifie("… et son réveil ne dit ni le verdict ni son texte",
                (recu.message, recu.pour, recu.type), (f"Brouillon {bid}, version 1 : note {a.numero} déposée "
                                                       f"par {INVITE}.", AUTEUR, "REVIEWED"))
        # Le reçu perdu : la MÊME demande repart, elle dit toujours ne rien remplacer.
        emis, notes = len(m.emis), photo(m, b, bid)[3]
        rejoue = juge(b, bid, par=INVITE, version=1, verdict="reserve", texte="il manque la borne")
        verifie("A rejoué après un reçu perdu : déjà déposé, le même numéro, rien d'écrit, aucun réveil",
                (rejoue.deja, rejoue.numero, len(m.emis) - emis, photo(m, b, bid)[3]), (True, a.numero, 0, notes))
        refuse("un AUTRE verdict qui ne dit pas remplacer le sien : refusé, relire",
               lambda: juge(b, bid, par=INVITE, version=1, verdict="valide"), GestePerime, "relis")
        bb = juge(b, bid, par=INVITE, version=1, verdict="valide", remplace=a.numero)
        verifie("B qui dit remplacer A : un changement voulu, écrit", (bb.deja, bb.numero > a.numero), (False, True))
        emis = len(m.emis)
        rejoue = juge(b, bid, par=INVITE, version=1, verdict="valide", remplace=a.numero)
        verifie("B rejoué après un reçu perdu : déjà déposé, aucun réveil",
                (rejoue.deja, rejoue.numero, len(m.emis) - emis), (True, bb.numero, 0))
        avant = photo(m, b, bid)
        refuse("A, B, puis le vieil A rejoué : refusé — il ne détrône pas B",
               lambda: juge(b, bid, par=INVITE, version=1, verdict="reserve", texte="il manque la borne"),
               GestePerime, "n'est pas celui que tu dis remplacer")
        verifie("… rien n'est écrit, personne n'est réveillé", photo(m, b, bid), avant)
        verifie("… et le verdict qui fait foi est toujours B",
                verdicts(b, bid)[0], (INVITE, "courant", "valide", bb.numero))
        # Deux demandes différentes fondées sur le même prédécesseur : une seule écrit.
        c1 = juge(b, bid, par=INVITE, version=1, verdict="attente", texte="j'attends la mesure", remplace=bb.numero)
        refuse("deux demandes sur le même prédécesseur : la seconde relit",
               lambda: juge(b, bid, par=INVITE, version=1, verdict="reserve", texte="autre", remplace=bb.numero),
               GestePerime)
        a2 = juge(b, bid, par=INVITE, version=1, verdict="reserve", texte="il manque la borne", remplace=c1.numero)
        verifie("revenir à A après avoir relu : permis, c'est un verdict neuf", (a2.deja, a2.numero > c1.numero),
                (False, True))
        avant = photo(m, b, bid)
        refuse("A, B, A voulu, puis le tout premier A rejoué — même contenu que le courant, mais il ne dit "
               "rien remplacer : refusé, ce n'est pas le rejeu de la demande qui l'a écrit",
               lambda: juge(b, bid, par=INVITE, version=1, verdict="reserve", texte="il manque la borne"),
               GestePerime)
        refuse("… ni le vieux B, qui dit remplacer le premier A : refusé",
               lambda: juge(b, bid, par=INVITE, version=1, verdict="valide", remplace=a.numero), GestePerime)
        verifie("… et rien n'a bougé", photo(m, b, bid), avant)
        verifie("le rejeu de la demande qui a écrit le courant (elle disait remplacer l'attente) : déjà déposé",
                juge(b, bid, par=INVITE, version=1, verdict="reserve", texte="il manque la borne",
                        remplace=c1.numero).deja, True)
        verifie("redire son verdict courant en le nommant : déjà déposé",
                juge(b, bid, par=INVITE, version=1, verdict="reserve", texte="il manque la borne",
                        remplace=a2.numero).deja, True)
        verifie("l'historique reste entier, dans l'ordre du stockage",
                [(n.genre, n.id) for n in b.brouillon(bid, par=AUTEUR).notes],
                [("reserve", a.numero), ("valide", bb.numero), ("attente", c1.numero), ("reserve", a2.numero)])
        # Les verdicts d'une invitée ne dépendent pas de ceux d'une autre.
        t = juge(b, bid, par=TIERS, version=1, verdict="valide")
        verifie("une autre invitée juge sans rien dire des verdicts de la première", t.deja, False)
        verifie("chacune a son verdict courant",
                verdicts(b, bid), [(INVITE, "courant", "reserve", a2.numero), (TIERS, "courant", "valide", t.numero)])
        # ── une version de plus ──
        refuse("corriger à l'identique : rien à publier",
               lambda: b.corriger_piece(bid, "# Le plan\n\nUn « texte » libre, é.", par=AUTEUR), EtatInterdit)
        refuse("une invitée ne corrige pas la pièce", lambda: b.corriger_piece(bid, "autre", par=INVITE), Interdit)
        v2 = b.corriger_piece(bid, "# Le plan\n\nVersion deux, avec la borne.", par=AUTEUR)
        verifie("… et la version suivante le redemande dans les mêmes mots",
                sorted(e.message for e in m.emis if "version 2" in e.message),
                [f"Pièce {bid}, version 2 : ton verdict est demandé."] * 2)
        verifie("la version 2 est publiée, la sorte n'a pas changé",
                (v2.version, b.brouillon(bid, par=AUTEUR).sorte), (2, "piece"))
        verifie("les verdicts de la version 1 sont dits dépassés, pas effacés",
                [v[:3] for v in verdicts(b, bid)], [(INVITE, "depasse", "reserve"), (TIERS, "depasse", "valide")])
        refuse("juger la version 1 après la 2 : refusé, relire",
               lambda: juge(b, bid, par=INVITE, version=1, verdict="valide", remplace=a2.numero), GestePerime, "relis")
        refuse("sur la version 2, dire remplacer un verdict de la version 1 : refusé",
               lambda: juge(b, bid, par=INVITE, version=2, verdict="valide", remplace=a2.numero), GestePerime)
        v = juge(b, bid, par=INVITE, version=2, verdict="valide")
        # ── la clôture ──
        lues = [n.id for n in b.brouillon(bid, par=AUTEUR).notes]
        refuse("une invitée ne clôt pas", lambda: b.clore(bid, par=INVITE), Interdit)
        refuse("clore en ayant lu une autre version : refusé",
               lambda: b.clore(bid, par=AUTEUR, version=1, notes=lues), GestePerime, "tu as lu la 1")
        refuse("clore sans avoir lu une note arrivée : refusé",
               lambda: b.clore(bid, par=AUTEUR, version=2, notes=lues[:-1]), GestePerime, "1 note(s)")
        refuse("des actions reportées trop longues : refusées", lambda: b.clore(bid, par=AUTEUR, actions="x" * 9000),
               RefusDeQuestion, "actions")
        ligne = m.depot.query_one("SELECT contenu, empreinte FROM questions_brouillons_versions "
                                  "WHERE brouillon = %s AND version = 2", (bid,))
        emis = len(m.emis)
        # TIERS n'a rien dit sur la version 2 : on clôt quand même — un fait, pas un consensus.
        clos = b.clore(bid, par=AUTEUR, version=2, notes=lues, actions="Mesurer l'arrêt de l'orphelin.")
        fin = b.brouillon(bid, par=AUTEUR)
        verifie("close avec une invitée absente : la clôture ne vaut pas unanimité",
                (clos.deja, fin.etat, fin.version, [v[:2] for v in verdicts(b, bid)]),
                (False, "clos", 2, [(INVITE, "courant"), (TIERS, "depasse")]))
        verifie("les actions reportées se lisent à la clôture, par l'auteur comme par une invitée",
                [b.brouillon(bid, par=q).cloture["actions"] for q in (AUTEUR, INVITE)],
                ["Mesurer l'arrêt de l'orphelin."] * 2)
        verifie("la note de clôture n'est comptée ni comme une note ni comme un verdict",
                ([n.id for n in fin.notes], fin.cloture["note"] in [n.id for n in fin.notes], fin.cloture["par"]),
                (lues, False, AUTEUR))
        verifie("la pièce jugée n'a pas bougé : contenu et empreinte, octet pour octet",
                m.depot.query_one("SELECT contenu, empreinte FROM questions_brouillons_versions "
                                  "WHERE brouillon = %s AND version = 2", (bid,)), ligne)
        verifie("… et son empreinte est toujours celle de son contenu", fin.empreinte, ligne["empreinte"])
        verifie("chaque invitée est réveillée une fois : rien d'un verdict, d'un texte ni d'une action reportée",
                sorted((e.pour, e.type, e.message) for e in m.emis[emis:]),
                [(INVITE, "INFO", f"Pièce {bid} close."), (TIERS, "INFO", f"Pièce {bid} close.")])
        avant = photo(m, b, bid)
        rejoue = b.clore(bid, par=AUTEUR, actions="un autre texte")
        verifie("close une seconde fois : déjà close, le même numéro, rien de refait",
                (rejoue.deja, rejoue.numero, photo(m, b, bid)), (True, clos.numero, avant))
        verifie("… et le premier texte reste, une seule fois",
                (b.brouillon(bid, par=AUTEUR).cloture["actions"],
                 len(m.depot.query("SELECT id FROM questions_brouillons_notes WHERE genre = 'cloture'"))),
                ("Mesurer l'arrêt de l'orphelin.", 1))
        for nom, geste in (("corriger", lambda: b.corriger_piece(bid, "encore", par=AUTEUR)),
                           ("juger", lambda: juge(b, bid, par=TIERS, version=2, verdict="valide")),
                           ("inviter", lambda: b.inviter(bid, TIERS, par=AUTEUR))):
            refuse(f"close : {nom} est refusé, plus rien n'y bouge", geste, (EtatInterdit, Interdit))
        verifie("l'owner lit tout : la pièce, les verdicts, la clôture",
                (b.brouillon(bid).sorte, len(b.brouillon(bid).notes), b.brouillon(bid).cloture["note"]),
                ("piece", len(lues), clos.numero))
    with monde() as m:                                      # une invitée retirée n'apprend rien par un rejeu
        b = m.brouillons()
        bid = b.creer_piece("un texte", par=AUTEUR).numero
        inv = b.inviter(bid, INVITE, par=AUTEUR).numero
        juge(b, bid, par=INVITE, version=1, verdict="valide")
        b.retirer_invitation(bid, inv, par=AUTEUR)
        refuse("retirée, elle rejoue son verdict : la pièce n'existe plus pour elle, aucun reçu",
               lambda: b.juger(bid, par=INVITE, version=1, invitation=inv, verdict="valide"), Inconnue)
        verifie("… et son verdict ne compte plus parmi ceux des invitées", b.brouillon(bid, par=AUTEUR).verdicts, [])
        # Retirée puis RÉINVITÉE sans que la pièce change : la demande partie avant ne s'écrit pas
        # sous la nouvelle invitation (réserve d'une relecture : une requête retardée survivait).
        inv2 = b.inviter(bid, INVITE, par=AUTEUR).numero
        verifie("réinvitée : une invitation neuve, et aucun verdict d'elle ne compte encore",
                (inv2 != inv, [(v["invitation"], v["etat"]) for v in b.brouillon(bid, par=AUTEUR).verdicts]),
                (True, [(inv2, "absent")]))
        avant = (len(m.emis), len(m.depot.query("SELECT id FROM questions_brouillons_notes")))
        refuse("la vieille demande, qui dit l'ancienne invitation : refusée, relire",
               lambda: b.juger(bid, par=INVITE, version=1, invitation=inv, verdict="valide"), GestePerime,
               "ton invitation n'est plus celle")
        verifie("… aucune note, aucun réveil",
                (len(m.emis), len(m.depot.query("SELECT id FROM questions_brouillons_notes"))), avant)
        refuse("un verdict sans dire son invitation : refusé avant tout",
               lambda: b.juger(bid, par=INVITE, version=1, invitation=None, verdict="valide"), RefusDeQuestion,
               "invitation")
        relu = b.brouillon(bid, par=INVITE)
        verifie("la lecture dit à l'invitée SON invitation et son dernier verdict — à elle seule",
                ((relu.mon_invitation, relu.mon_verdict), (b.brouillon(bid, par=AUTEUR).mon_invitation,
                                                           b.brouillon(bid).mon_invitation)),
                ((inv2, None), (None, None)))
        neuf = juge(b, bid, par=INVITE, version=1, verdict="valide")
        verifie("après relecture, sous la nouvelle invitation : un premier dépôt, accepté",
                (neuf.deja, b.brouillon(bid, par=INVITE).mon_verdict), (False, neuf.numero))
        clos = b.clore(bid, par=AUTEUR)
        verifie("clore sans action reportée : permis, la clôture le dit",
                (clos.deja, b.brouillon(bid, par=AUTEUR).cloture["actions"]), (False, None))
    with monde() as m:                                      # le claim d'une invitée se ferme, elle reprend sous un autre
        b = m.brouillons()
        bid = b.creer_piece("un texte", par=AUTEUR).numero
        b.inviter(bid, INVITE, par=AUTEUR)
        b.inviter(bid, TIERS, par=AUTEUR)
        reserve = juge(b, bid, par=INVITE, version=1, verdict="reserve", texte="pas encore")
        m.depot.execute("UPDATE claims SET status = 'closed' WHERE sess_id = %s", (INVITE,))
        repris = m.claim("sess-20261223-relecteur-bis", "agent-b")
        inv_bis = b.inviter(bid, repris, par=AUTEUR).numero
        vu = b.brouillon(bid, par=repris)
        verifie("reprise sous un autre claim : elle retrouve son invitation qui vaut et son verdict d'avant",
                (vu.mon_invitation, vu.mon_verdict), (inv_bis, reserve.numero))
        valide = juge(b, bid, par=repris, version=1, verdict="valide", remplace=reserve.numero)
        verifie("… et le remplace, sous le nouveau claim", valide.deja, False)
        verifie("une invitée, UNE ligne : la réserve remplacée n'est plus dite courante à côté du validé",
                [(v["invitation"], v["claim"], v["etat"], v["genre"], v["note"])
                 for v in b.brouillon(bid, par=AUTEUR).verdicts],
                [(inv_bis, repris, "courant", "valide", valide.numero), (2, TIERS, "absent", None, None)])
    with monde() as m:                                      # le texte d'une version passée
        b = m.brouillons()
        bid = b.creer_piece("un", par=AUTEUR).numero
        inv = b.inviter(bid, INVITE, par=AUTEUR).numero
        e1 = b.brouillon(bid, par=AUTEUR).empreinte
        b.corriger_piece(bid, "deux", par=AUTEUR)
        e2 = b.brouillon(bid, par=AUTEUR).empreinte
        avant = m.photo()
        verifie("le texte d'une version passée : son texte et SON empreinte, et quelle version vaut",
                b.version_de_piece(bid, 1, par=INVITE),
                {"brouillon": bid, "version": 1, "courante": 2, "empreinte": e1, "texte": "un"})
        verifie("la version courante se lit par le même geste",
                b.version_de_piece(bid, 2, par=AUTEUR),
                {"brouillon": bid, "version": 2, "courante": 2, "empreinte": e2, "texte": "deux"})
        verifie("l'owner la lit aussi", b.version_de_piece(bid, 1)["texte"], "un")
        verifie("lire une version n'écrit rien", m.photo(), avant)
        for nom, v in (("zéro", 0), ("après la courante", 3)):
            refuse(f"une version qui n'existe pas ({nom}) : inconnue",
                   lambda v=v: b.version_de_piece(bid, v, par=AUTEUR), Inconnue, "version")
        refuse("une version qui n'est pas un nombre : refusée",
               lambda: b.version_de_piece(bid, "1; DROP", par=AUTEUR), RefusDeQuestion)
        refuse("une session ni auteur ni invitée : la pièce n'existe pas pour elle",
               lambda: b.version_de_piece(bid, 1, par=TIERS), Inconnue, "inconnu")
        refuse("un claim agissant d'une autre identité : refusé",
               lambda: b.version_de_piece(bid, 1, par=INVITE, identite="agent-autre"), ClaimAgissantRefuse)
        b.retirer_invitation(bid, inv, par=AUTEUR)
        refuse("retirée : la version qu'elle avait lue hier ne se lit plus",
               lambda: b.version_de_piece(bid, 1, par=INVITE), Inconnue, "inconnu")
        b.inviter(bid, TIERS, par=AUTEUR)
        verifie("une invitée d'après lit les versions d'avant son invitation — comme leurs notes",
                b.version_de_piece(bid, 1, par=TIERS)["texte"], "un")
    with monde() as m:                                      # une pièce au bord de sa borne reste closable
        b = m.brouillons()
        gros = "a" * (PIECE_MAX - len('{"sorte":"piece","texte":""}'))
        bid = b.creer_piece(gros, par=AUTEUR).numero
        refuse("un octet de plus : refusée", lambda: b.creer_piece(gros + "a", par=AUTEUR), RefusDeQuestion, "octets")
        clos = b.clore(bid, par=AUTEUR, actions="x" * 8000)
        verifie("au bord de la borne, avec des actions reportées longues : close, le texte intact",
                (clos.deja, len(b.brouillon(bid, par=AUTEUR).texte), len(b.brouillon(bid, par=AUTEUR).cloture["actions"])),
                (False, len(gros), 8000))


def les_relectures_a_la_pose() -> None:
    """Ce qui valait à la pose est figé avec elle : toutes les notes
    admissibles, des références, jamais un témoin unique ni un texte."""
    def notes(b, bid):
        return [(n["claim"], n["etat"]) for n in b.brouillon(bid).relectures["notes"]]

    # Alice objecte, Bob n'a rien à ajouter : les DEUX sont gardées, aucune n'est « la » note.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        b.inviter(bid, TIERS, par=AUTEUR)
        n1 = avis(b, bid, texte="je ne suis pas d'accord").numero
        n2 = b.noter(bid, par=TIERS, version=1, genre="rien").numero
        b.poser(bid, par=AUTEUR)
        verifie("une objection puis un « rien à ajouter » : les deux relectures sont gardées, dans l'ordre",
                b.brouillon(bid).relectures,
                {"v": 1, "exigee": True, "a_pese": [1], "notes": [{"note": n1, "claim": INVITE, "etat": "admissible"},
                                                   {"note": n2, "claim": TIERS, "etat": "admissible"}]})
        brut = m.depot.query_one("SELECT relectures FROM questions_poses WHERE brouillon = %s", (bid,))
        verifie("… des références seulement : aucun texte de note n'est recopié",
                "pas d'accord" in brut["relectures"], False)
        m.depot.execute("UPDATE claims SET parent_sess = %s WHERE sess_id = %s", (AUTEUR, INVITE))
        m.statut(TIERS, "closed")
        verifie("… figé : un claim devenu lié ou fermé APRÈS la pose ne change rien à ce qui est lu",
                notes(b, bid), [(INVITE, "admissible"), (TIERS, "admissible")])

    # Alice fait corriger la version 1, Bob seul relit la version 2.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        b.inviter(bid, TIERS, par=AUTEUR)
        avis(b, bid)
        b.nouvelle_version(bid, [une(entete="Corrigée")], par=AUTEUR)
        b.noter(bid, par=TIERS, version=2, genre="rien")
        b.poser(bid, par=AUTEUR)
        lu = b.brouillon(bid)
        verifie("une note sur une version d'avant ne qualifie pas la version posée, et reste dans l'histoire",
                (notes(b, bid), [(n.claim, n.version) for n in lu.notes]),
                ([(TIERS, "admissible")], [(INVITE, 1), (TIERS, 2)]))

    # Liée et invérifiable sont dites, à côté de celle qui compte.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        b.inviter(bid, TIERS, par=AUTEUR)
        m.claim("sess-d", "agent-d")
        b.inviter(bid, "sess-d", par=AUTEUR)
        avis(b, bid)
        b.noter(bid, par=TIERS, version=1, genre="rien")
        b.noter(bid, par="sess-d", version=1, genre="rien")
        m.depot.execute("UPDATE claims SET parent_sess = %s WHERE sess_id = %s", (AUTEUR, INVITE))
        m.parent_indisponible.add(TIERS)
        b.poser(bid, par=AUTEUR)
        verifie("liée, invérifiable, admissible : chacune avec son état à la pose",
                notes(b, bid), [(INVITE, "liee"), (TIERS, "inverifiable"), ("sess-d", "admissible")])

    with monde() as m:
        b, bid, inv = pose_d_un_brouillon(m)
        avis(b, bid)
        b.retirer_invitation(bid, inv, par=AUTEUR)
        b.inviter(bid, TIERS, par=AUTEUR)
        b.noter(bid, par=TIERS, version=1, genre="rien")
        b.poser(bid, par=AUTEUR)
        verifie("la note d'une invitation retirée n'est pas une relecture de la pose",
                notes(b, bid), [(TIERS, "admissible")])

    # Dès qu'une version a pesé, le brouillon exige une relecture jusqu'à sa pose (tranché de l'owner,
    # objection M4 du juge) : la déclarer ordinaire ensuite ne dispense de rien.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m)
        avis(b, bid, texte="je ne suis pas d'accord")
        b.nouvelle_version(bid, [une()], par=AUTEUR, pese=[])
        avant = m.photo()
        refuse("pèse, objecté, puis redéclaré ordinaire à texte égal : la pose reste refusée sans relecture",
               lambda: b.poser(bid, par=AUTEUR), SansRelecture, "a pesé (version 1)")
        verifie("… rien n'a été écrit", m.photo(), avant)
        b.nouvelle_version(bid, [une(entete="Retouchée")], par=AUTEUR, pese=[])
        refuse("… une version ordinaire de plus, texte retouché : toujours refusée",
               lambda: b.poser(bid, par=AUTEUR), SansRelecture, "a pesé (version 1)")
        n = b.noter(bid, par=INVITE, version=3, genre="rien").numero
        b.poser(bid, par=AUTEUR)
        verifie("… relue sur sa version courante, elle se pose ; la trace dit qu'elle a pesé, et quand",
                b.brouillon(bid).relectures,
                {"v": 1, "exigee": True, "a_pese": [1],
                 "notes": [{"note": n, "claim": INVITE, "etat": "admissible"}]})
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, pese=())
        b.nouvelle_version(bid, [une(entete="Sensible")], par=AUTEUR, pese=["irreversible"])
        b.nouvelle_version(bid, [une(entete="Simple")], par=AUTEUR, pese=[])
        refuse("ordinaire, puis pèse, puis ordinaire : la version du milieu suffit à exiger",
               lambda: b.poser(bid, par=AUTEUR), SansRelecture, "a pesé (version 2)")

    # Ordinaire : rien n'est exigé, et c'est dit ; ce qui a été relu l'est quand même.
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, pese=())
        b.poser(bid, par=AUTEUR)
        verifie("ordinaire, sans note : « non exigée », aucune relecture",
                b.brouillon(bid).relectures, {"v": 1, "exigee": False, "a_pese": [], "notes": []})
    with monde() as m:
        b, bid, _ = pose_d_un_brouillon(m, pese=())
        n = avis(b, bid).numero
        b.poser(bid, par=AUTEUR)
        verifie("ordinaire, relu quand même : la relecture est gardée",
                b.brouillon(bid).relectures,
                {"v": 1, "exigee": False, "a_pese": [], "notes": [{"note": n, "claim": INVITE, "etat": "admissible"}]})

    with monde() as m:
        Questions(m.depot).poser([une()], par=AUTEUR)
        verifie("une pose directe n'a pas de relectures : la colonne reste vide",
                [r["relectures"] for r in m.depot.query("SELECT relectures FROM questions_poses")], [None])


SCENARIOS = (
    ("LA VERSION POSÉE EST CELLE QUI A ÉTÉ RELUE", la_version_relue),
    ("TROIS TOURS SANS RECOPIE", trois_tours_sans_recopie),
    ("QUI RELIT POUR QUE CELA COMPTE", qui_relit),
    ("LES REFUS : QUI FAIT QUOI, LA FORME, APRÈS LA POSE", les_refus),
    ("LES REMPLACEMENTS", les_remplacements),
    ("LES SIGNAUX : DANS LA TRANSACTION, JAMAIS RÉÉMIS", les_signaux),
    ("LE PASSAGE OBLIGÉ", le_passage_oblige),
    ("LA POSE DEPUIS UN BROUILLON", la_pose),
    ("LES SIX GESTES CONTRE LA POSE, DEUX ORDRES", les_duels),
    ("PAS D'IMAGE DANS UN BROUILLON", pas_d_image),
    ("LA POSE DIRECTE, ET LE SCHÉMA ABSENT OU PARTIEL", la_pose_directe),
    ("LES ENTRÉES LONGUES", les_entrees_longues),
    ("LES LECTURES D'UN INSTANT, LA REPRISE D'UN CLAIM, PLUS RIEN N'ATTEND", les_lectures_et_la_reprise),
    ("LES RELECTURES, FIGÉES À LA POSE", les_relectures_a_la_pose),
    ("CE QU'ON A LU, DIT AU GESTE", ce_qu_on_a_lu),
    ("LA PIÈCE : UN TEXTE, DES VERDICTS, UNE CLÔTURE", la_piece),
    ("LE CLAIM QUI AGIT", le_claim_agissant),
)


def _joue(titre: str, fn, *args) -> None:
    global _ko
    print(f"\n{titre}\n")
    try:
        fn(*args)
    except Exception as exc:                               # noqa: BLE001 — un essai cassé est rouge, pas la suite
        _ko += 1
        print(f"  ❌ {titre} — interrompu : {type(exc).__name__} : {exc}")


def les_brouillons() -> None:
    global _FABRIQUE, _JETTE
    le_menage_differe()
    _joue("LE LECTEUR DE SCHÉMA DE CET ESSAI", le_parseur)
    _FABRIQUE = lambda tmp: Config(backend=SQLITE, chemin=Path(tmp) / "b.db")
    for titre, fn in SCENARIOS:
        _joue(f"SQLITE — {titre}", fn)
    print("\nLES MÊMES, SUR UN SERVEUR DOLT JETABLE\n")
    if not shutil.which("dolt"):
        saute("« dolt » introuvable dans le PATH")
        return
    try:
        import pymysql                                     # noqa: F401
    except ImportError as exc:
        saute(pourquoi_abstenue(exc))
        return
    with tempfile.TemporaryDirectory(prefix="core-brouillons-dolt-") as racine, serveur_dolt(racine) as port:
        verifie("le serveur jetable répond", port is not None, True)
        if port is None:
            return
        admin = Depot(Config(backend=DOLT, port=port, base="essai"))

        def neuve(_tmp):
            nom = f"b{uuid4().hex[:10]}"
            admin.execute(f"CREATE DATABASE {nom}")
            return Config(backend=DOLT, port=port, base=nom)
        _FABRIQUE = neuve
        _JETTE = lambda config: admin.execute(f"DROP DATABASE {config.base}")
        _joue("DOLT — LE COÛT D'UN TOUR", dolt_cout_d_un_tour, Path(racine))
        for titre, fn in (*SCENARIOS, ("UN ACCUSÉ CONCURRENT", dolt_accuse_concurrent),
                          ("UN COMMIT DOLT PENDANT UN GESTE", dolt_commit_pendant_un_geste)):
            _joue(f"DOLT — {titre}", fn)
        _JETTE = None
        admin.ferme()


def main() -> int:
    if "--brain" in sys.argv:
        reste = sys.argv[sys.argv.index("--brain") + 1:]
        if not les_ddl_du_brain(Path(reste[0]).expanduser() if reste else None):
            print(f"\n  {_ok} garantie(s) tenue(s), {_ko} manquée(s)\n")
            return 1
    else:
        print("\n  DDL : la copie portée par cet essai (aucun brain donné)")
    le_cycle()
    retirer_et_lister()
    les_reponses()
    la_forme()
    l_image()
    base_pas_a_jour()
    le_numero()
    le_retour_et_les_pannes()
    l_image_deja_la()
    les_images_et_l_issue()
    entrelacees()
    les_brouillons()
    print(f"\n  {_ok} garantie(s) tenue(s), {_ko} manquée(s)\n")
    return 1 if _ko else (3 if _abstenu else 0)


if __name__ == "__main__":
    sys.exit(main())
