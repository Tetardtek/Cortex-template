"""Réservations de réveil d'un moteur, en mémoire, par destinataire et par fil.

Le dépôt, son éventuelle relance différée et la vérification de la tenue juste
avant cette relance sont à la charge de l'appelant.
La réservation ne contient ni signal ni émetteur. Elle n'expire pas d'elle-même.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from secrets import token_urlsafe
from threading import Lock


FAMILLES = ('publique', 'privee')
ATTENTE_MS = 1_000


@dataclass
class _Reservation:
    generation: str
    etat: str = 'prise'
    tentative_attendue: str | None = 'initiale'
    relance_partie: bool = False


@dataclass
class _Paire:
    cases: dict[str, _Reservation] = field(default_factory=dict)
    # Conserver aussi les valeurs sorties des cases : distinguer un rejeu d'une
    # valeur inconnue et ne jamais réattribuer une ancienne génération de cette clé.
    connues: set[str] = field(default_factory=set)


def _generation(famille: str) -> str:
    return token_urlsafe(24)


class Reservations:
    """Une instance par moteur. La source est appelée sous le verrou, uniquement à la prise."""

    def __init__(self, source: Callable[[str], str] = _generation, *, attente_ms: int = ATTENTE_MS):
        if type(attente_ms) is not int or attente_ms <= 0:
            raise ValueError("l'attente se déclare en millisecondes entières strictement positives")
        self._attente_ms = attente_ms
        self._source = source
        self._verrou = Lock()
        self._paires: dict[tuple[str, str], _Paire] = {}
        self._traces: list[dict[str, str]] = []

    @property
    def attente_ms(self) -> int:
        """Délai avant relance, compté depuis l'issue de la tentative initiale."""
        return self._attente_ms

    def prendre(self, destinataire: str, fil: str, famille: str) -> tuple[str, str]:
        """Joindre la génération tenue ou en prendre une neuve, d'un seul geste.

        Une source doit rendre un texte non blanc, inédit pour cette clé, toutes
        familles confondues. Sinon, ValueError sans nouveau tirage ni mutation.
        L'appelant devra traiter cette exception comme un échec avant la prise.
        Rien n'est pris et rien ne doit être déposé.
        """
        if not all(isinstance(nom, str) and nom.strip() for nom in (destinataire, fil)):
            raise ValueError("destinataire et fil doivent être des textes non blancs")
        if famille not in FAMILLES:
            raise ValueError("famille de réveil inconnue")
        cle = (destinataire, fil)
        with self._verrou:
            paire = self._paires.get(cle)
            if paire is None:
                paire = _Paire()
            case = paire.cases.get(famille)
            if case is not None and case.etat == 'prise':
                return 'regroupe', case.generation

            generation = self._source(famille)
            if not isinstance(generation, str) or not generation.strip() or generation in paire.connues:
                raise ValueError("la source doit fournir un texte non blanc et inédit pour cette clé")
            paire.connues.add(generation)
            paire.cases[famille] = _Reservation(generation)
            self._paires[cle] = paire
            return 'prise', generation

    def _prise(self, destinataire: str, fil: str, famille: str) -> _Reservation | None:
        """Sous le verrou, la case prise à cet instant, jamais une épuisée."""
        if famille not in FAMILLES:
            raise ValueError("famille de réveil inconnue")
        paire = self._paires.get((destinataire, fil))
        case = paire.cases.get(famille) if paire else None
        return case if case is not None and case.etat == 'prise' else None

    def generation_tenue(self, destinataire: str, fil: str, famille: str) -> str | None:
        """Pour regrouper avant de chercher le moyen de réveil. Sinon, seule
        prendre décidera si une nouvelle génération peut être attribuée.
        """
        with self._verrou:
            case = self._prise(destinataire, fil, famille)
            return case.generation if case else None

    def _tenue(self, destinataire: str, fil: str, famille: str, generation: str) -> _Reservation | None:
        """Sous le verrou, retrouver la réservation précise, même lors d'un retour tardif."""
        case = self._prise(destinataire, fil, famille)
        return case if case is not None and case.generation == generation else None

    def encore_tenue(self, destinataire: str, fil: str, famille: str, generation: str) -> bool:
        with self._verrou:
            return self._tenue(destinataire, fil, famille, generation) is not None

    def relancer_si_encore_tenue(self, destinataire: str, fil: str, famille: str,
                                generation: str, lancer: Callable[[], None]) -> bool:
        """Engager au plus une relance, sans laisser une libération passer entre
        la vérification et le départ. Sous le verrou, lancer ne fait que démarrer
        le travail, sans attente ni rappel dans le module. Son issue sera donnée
        séparément à fin_de_tentative.
        """
        with self._verrou:
            case = self._tenue(destinataire, fil, famille, generation)
            if case is None or case.tentative_attendue != 'relance' or case.relance_partie:
                return False
            case.relance_partie = True
            lancer()
            return True

    def fin_de_tentative(self, destinataire: str, fil: str, famille: str, generation: str,
                         tentative: str, aboutie: bool) -> str:
        """Seul le premier retour de la tentative attendue peut armer une relance ou épuiser."""
        if tentative not in ('initiale', 'relance') or type(aboutie) is not bool:
            raise ValueError("tentative ou issue de dépôt invalide")
        with self._verrou:
            case = self._tenue(destinataire, fil, famille, generation)
            if case is None or case.tentative_attendue != tentative:
                return 'rien'
            if aboutie:
                case.tentative_attendue = None
                return 'rien'
            if tentative == 'initiale':
                case.tentative_attendue = 'relance'
                return 'relancer'
            case.tentative_attendue = None
            case.etat = 'epuisee'
            self._traces.append(dict(destinataire=destinataire, fil=fil, famille=famille, generation=generation))
            return 'epuisee'

    def liberer(self, destinataire: str, fil: str, generations: list[str] | tuple[str, ...]) -> tuple[str, list[str]]:
        """Vérifier tous les noms avant de libérer la moindre case, épuisée comprise."""
        if not isinstance(generations, (list, tuple)):
            return 'refusee', []
        noms = tuple(generations)
        if len(noms) not in (1, 2) or any(not isinstance(g, str) for g in noms) or len(set(noms)) != len(noms):
            return 'refusee', []
        with self._verrou:
            paire = self._paires.get((destinataire, fil))
            if paire is None or any(g not in paire.connues for g in noms):
                return 'refusee', []
            courantes = {case.generation: famille for famille, case in paire.cases.items()}
            liberees = []
            for generation in noms:
                famille = courantes.pop(generation, None)
                if famille is not None:
                    del paire.cases[famille]
                    liberees.append(generation)
            return ('liberee' if liberees else 'deja_liberee'), liberees

    def lire(self) -> dict[tuple[str, str], dict[str, dict[str, str | None]]]:
        """Les deux cases de chaque clé connue. Une clé absente n'a encore rien réservé."""
        with self._verrou:
            return {
                cle: {famille: dict(etat=case.etat, generation=case.generation)
                      if (case := paire.cases.get(famille)) else dict(etat='libre', generation=None)
                      for famille in FAMILLES}
                for cle, paire in self._paires.items()
            }

    def traces_epuisees(self) -> list[dict[str, str]]:
        """Les épuisements du moteur, y compris après libération ou nouvelle prise."""
        with self._verrou:
            return [trace.copy() for trace in self._traces]
