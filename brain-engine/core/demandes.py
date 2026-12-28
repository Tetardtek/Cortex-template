"""Les demandes à l'owner — ce qu'une session lui demande de lancer.

Une session qui avait besoin d'un geste de l'owner (une fusion, un commit de la
zone noyau, une signature) lui écrivait une commande à recopier dans son
terminal. La demande vit maintenant dans la base : l'owner la relit en entier
dans son interface, la lance d'un clic, et la session apprend le résultat.

── Ce qu'une demande porte ─────────────────────────────────────────────────

La commande, le dossier où la lancer, pourquoi (une ligne) — et, facultatifs, de
quoi la lire sans aller sur la forge : la PR (`pr`, « dépôt#n »), la fiche (`fiche`,
« PREFIXE-n ») et un texte complet en markdown (`detail`). Et si la session veut la
**surveiller** (une commande longue, un service lancé : l'interface le montre).
Elle passe par ces états :

    ouverte  →  lancee  →  reussie | echouee
       ↘  refusee  (par l'owner)
       ↘  retiree  (par la session qui l'a posée)

À la fin : le code de sortie, et le texte de la sortie si l'owner choisit de le
renvoyer (ou si la session surveille) — sa fin seulement, `SORTIE_MAX`.

── Ce que ce module ne fait pas ────────────────────────────────────────────

Il ne **lance rien** : la commande est une donnée. Seule l'interface de
l'owner, sur son poste et sur son clic, la lance. Il ne sait **pas qui a le
droit** (la porte le décide) et n'envoie aucun signal (la porte le fait, avec
ce que `finir` et `refuser` rendent). Comme `file`, il reçoit un `Depot`.

Une base sans la table se lit sans erreur (`presente=False`) ; toute écriture
lève `TablesAbsentes`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from core.persistance import Depot

# Ce que cette brique possède.
TABLES = frozenset({"demandes"})

ETATS = ("ouverte", "lancee", "reussie", "echouee", "refusee", "retiree")
ACTIVES = ("ouverte", "lancee")
COMMANDE_MAX = 4000
DOSSIER_MAX = 512
POURQUOI_MAX = 500
# Le détail en markdown : une colonne `text` (65 535 octets) tient 12 000 caractères de 4 octets.
DETAIL_MAX = 12000
PR_FORME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}#[1-9][0-9]{0,6}$")
# Le numéro 0 est une fiche : celle qui porte le mandat d'un projet. Pas de zéro en tête.
FICHE_FORME = re.compile(r"^[A-Z][A-Z0-9]{1,9}-(0|[1-9][0-9]{0,5})$")
# La fin de la sortie gardée : ce qu'un terminal montre d'une commande qui a mal fini.
SORTIE_MAX = 16000


class RefusDeDemande(ValueError):
    """Une demande mal formée, ou un geste que son état ne permet pas."""


class Inconnue(RefusDeDemande):
    """Aucune demande ne porte cet identifiant."""


class EtatInterdit(RefusDeDemande):
    """Le geste ne va pas avec l'état de la demande."""


class TablesAbsentes(RefusDeDemande):
    """La base n'a pas encore la table `demandes`."""


def _maintenant() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


@dataclass
class Demande:
    id: int
    commande: str
    dossier: str
    pourquoi: str
    par: str
    etat: str
    surveiller: bool = False
    code: int | None = None
    sortie: str | None = None
    lancee_par: str | None = None
    decidee_par: str | None = None
    mot: str | None = None
    creee_le: datetime | None = None
    lancee_le: datetime | None = None
    finie_le: datetime | None = None
    pr: str | None = None
    fiche: str | None = None
    detail: str | None = None


def _facultatif(nom: str, valeur, forme: re.Pattern, exemple: str) -> str | None:
    """Une référence facultative : absente → `None` ; présente → de la forme, ou refusée."""
    if valeur is None or not str(valeur).strip():
        return None
    valeur = str(valeur).strip()
    if not forme.fullmatch(valeur):
        raise RefusDeDemande(f"{nom} : de la forme {exemple}, pas {valeur[:60]!r}")
    return valeur


def _detail(valeur) -> str | None:
    """Le texte complet (markdown) : facultatif, sur plusieurs lignes, `DETAIL_MAX` caractères au plus."""
    if valeur is None or not str(valeur).strip():
        return None
    valeur = str(valeur).strip()
    if len(valeur) > DETAIL_MAX:
        raise RefusDeDemande(f"detail : {DETAIL_MAX} caractères au plus")
    if "\0" in valeur:
        raise RefusDeDemande("detail : sans caractère nul")
    return valeur


def _texte(nom: str, valeur, maxi: int, *, une_ligne: bool) -> str:
    if valeur is None or not str(valeur).strip():
        raise RefusDeDemande(f"{nom} : requis")
    valeur = str(valeur).strip()
    if len(valeur) > maxi:
        raise RefusDeDemande(f"{nom} : {maxi} caractères au plus")
    if "\0" in valeur or (une_ligne and any(c in valeur for c in "\n\r")):
        raise RefusDeDemande(f"{nom} : " + ("une ligne" if une_ligne else "sans caractère nul"))
    return valeur


def _dossier(valeur) -> str:
    dossier = _texte("dossier", valeur, DOSSIER_MAX, une_ligne=True)
    if not (dossier.startswith("/") or dossier.startswith("~")):
        raise RefusDeDemande(f"dossier : un chemin absolu (ou depuis ~), pas {dossier!r}")
    return dossier


def fin_de_sortie(sortie: str | None) -> str | None:
    """La fin d'une sortie, `SORTIE_MAX` caractères au plus — ce qui dit comment elle a fini."""
    if sortie is None:
        return None
    sortie = str(sortie).replace("\0", "")
    return sortie if len(sortie) <= SORTIE_MAX else "…\n" + sortie[-SORTIE_MAX:]


class Demandes:
    """Les demandes à l'owner, posées sur un dépôt."""

    _COLONNES = ("SELECT id, commande, dossier, pourquoi, par, etat, surveiller, code, sortie, lancee_par, "
                 "decidee_par, mot, creee_le, lancee_le, finie_le, pr, fiche, detail FROM demandes")

    def __init__(self, depot: Depot) -> None:
        self.depot = depot
        self._presente: bool | None = None

    @property
    def presente(self) -> bool:
        if self._presente is None:
            self._presente = self.depot.table_existe("demandes")
        return self._presente

    def _exige(self) -> None:
        if not self.presente:
            raise TablesAbsentes("cette base n'a pas encore la table demandes — la mettre à jour")

    @staticmethod
    def _demande(r: dict) -> Demande:
        return Demande(int(r["id"]), r["commande"], r["dossier"], r["pourquoi"], r["par"], r["etat"],
                       bool(r.get("surveiller")), None if r.get("code") is None else int(r["code"]),
                       r.get("sortie"), r.get("lancee_par"), r.get("decidee_par"), r.get("mot"),
                       r.get("creee_le"), r.get("lancee_le"), r.get("finie_le"),
                       r.get("pr"), r.get("fiche"), r.get("detail"))

    # ── lire ────────────────────────────────────────────────────────────────

    def demande(self, demande_id) -> Demande:
        self._exige()
        try:
            ident = int(demande_id)
        except (TypeError, ValueError):
            raise Inconnue(f"demande illisible : {demande_id!r}") from None
        r = self.depot.query_one(self._COLONNES + " WHERE id = %s", (ident,))
        if not r:
            raise Inconnue(f"demande inconnue : {ident}")
        return self._demande(r)

    def lister(self, *, closes: int = 0, par: str | None = None) -> list[Demande]:
        """Les actives (ouvertes puis lancées, les plus anciennes d'abord), puis les `closes`
        dernières closes ; `par` : celles d'une session. Sans la table : vide."""
        if not self.presente:
            return []
        filtre, params = "", ()
        if par:
            filtre, params = " AND par = %s", (par,)
        actives = [self._demande(r) for r in self.depot.query(
            self._COLONNES + f" WHERE etat IN ('ouverte', 'lancee'){filtre} ORDER BY creee_le, id", params)]
        if closes:
            actives += [self._demande(r) for r in self.depot.query(
                self._COLONNES + f" WHERE etat NOT IN ('ouverte', 'lancee'){filtre} "
                "ORDER BY finie_le DESC, id DESC LIMIT %s", params + (int(closes),))]
        return actives

    # ── écrire ──────────────────────────────────────────────────────────────

    def poser(self, *, commande: str, dossier: str, pourquoi: str, par: str,
              surveiller: bool = False, pr: str | None = None, fiche: str | None = None,
              detail: str | None = None) -> Demande:
        """Une demande ouverte, de la session `par`. `pr`, `fiche`, `detail` : facultatifs."""
        self._exige()
        commande = _texte("commande", commande, COMMANDE_MAX, une_ligne=False)
        dossier = _dossier(dossier)
        pourquoi = _texte("pourquoi", pourquoi, POURQUOI_MAX, une_ligne=True)
        par = _texte("par", par, 128, une_ligne=True)
        pr = _facultatif("pr", pr, PR_FORME, "dépôt#n (brain#5)")
        fiche = _facultatif("fiche", fiche, FICHE_FORME, "PREFIXE-n")
        detail = _detail(detail)
        # L'identifiant de CETTE ligne, pas « la plus récente de cet auteur pour ce texte ».
        return self.demande(self.depot.insere(
            "INSERT INTO demandes (commande, dossier, pourquoi, par, etat, surveiller, creee_le, pr, fiche, detail) "
            "VALUES (%s, %s, %s, %s, 'ouverte', %s, %s, %s, %s, %s)",
            (commande, dossier, pourquoi, par, 1 if surveiller else 0, _maintenant(), pr, fiche, detail)))

    def _passer(self, d: Demande, depuis: tuple, sql: str, params: tuple) -> Demande:
        if d.etat not in depuis:
            raise EtatInterdit(f"demande {d.id} {d.etat} : ce geste va avec {' ou '.join(depuis)}")
        n = self.depot.execute(sql + " WHERE id = %s AND etat IN (" + ", ".join(["%s"] * len(depuis)) + ")",
                               params + (d.id,) + depuis)
        if not n:
            actuelle = self.demande(d.id)
            raise EtatInterdit(f"demande {d.id} passée {actuelle.etat} entre-temps")
        return self.demande(d.id)

    def lancer(self, demande_id, *, par: str) -> Demande:
        """Ouverte → lancée (l'interface vient de la lancer). Deux clics : un seul passe."""
        d = self.demande(demande_id)
        return self._passer(d, ("ouverte",), "UPDATE demandes SET etat = 'lancee', lancee_par = %s, lancee_le = %s",
                            (par, _maintenant()))

    def finir(self, demande_id, *, code: int, sortie: str | None = None) -> Demande:
        """Lancée → réussie (code 0) ou échouée ; la fin de la sortie, si on la renvoie."""
        d = self.demande(demande_id)
        try:
            code = int(code)
        except (TypeError, ValueError):
            raise RefusDeDemande(f"code de sortie illisible : {code!r}") from None
        etat = "reussie" if code == 0 else "echouee"
        return self._passer(d, ("lancee",), "UPDATE demandes SET etat = %s, code = %s, sortie = %s, finie_le = %s",
                            (etat, code, fin_de_sortie(sortie), _maintenant()))

    def refuser(self, demande_id, *, par: str, mot: str | None = None) -> Demande:
        """Ouverte → refusée, avec un mot pour la session."""
        d = self.demande(demande_id)
        mot = None if not (mot or "").strip() else _texte("mot", mot, POURQUOI_MAX, une_ligne=True)
        return self._passer(d, ("ouverte",),
                            "UPDATE demandes SET etat = 'refusee', decidee_par = %s, mot = %s, finie_le = %s",
                            (par, mot, _maintenant()))

    def retirer(self, demande_id, *, par: str) -> Demande:
        """Ouverte → retirée, par la session qui l'a posée (la porte le vérifie)."""
        d = self.demande(demande_id)
        return self._passer(d, ("ouverte",),
                            "UPDATE demandes SET etat = 'retiree', decidee_par = %s, finie_le = %s",
                            (par, _maintenant()))
