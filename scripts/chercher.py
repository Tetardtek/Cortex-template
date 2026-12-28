#!/usr/bin/env python3
# brain-distribuable: oui
"""brain chercher — la recherche sémantique dans le brain : des fichiers, des passages, le contexte du boot.

    brain chercher "question"              les résultats, lisibles
    brain chercher --chemins "question"    les fichiers seulement, par pertinence
    brain chercher --extraits "question"   les passages, compacts
    brain chercher --complet "question"    les passages, entiers
    brain chercher --boot                  les requêtes du boot (helloWorld les lance)

Une façade : le verbe parle français, le moteur fait le travail — `search.py` pour les
résultats et les chemins, `rag.py` pour les passages et le boot. Leur code de sortie traverse
tel quel : 3 quand la recherche n'a pas pu avoir lieu (modèle injoignable, index vide), avec
une ligne sur la sortie d'erreur — la sortie standard, elle, peut être injectée dans un contexte.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

MOTEUR = Path(__file__).resolve().parent.parent / "brain-engine"


def analyseur() -> argparse.ArgumentParser:
    """Les options du verbe — lues aussi par le test qui juge les instructions des agents."""
    p = argparse.ArgumentParser(prog="brain chercher",
                                description="La recherche sémantique dans le brain.")
    p.add_argument("question", nargs="?", help="en langage naturel")
    forme = p.add_mutually_exclusive_group()
    forme.add_argument("--chemins", action="store_true", help="les fichiers seulement, par pertinence")
    forme.add_argument("--extraits", action="store_true", help="les passages, compacts")
    forme.add_argument("--complet", action="store_true", help="les passages, entiers")
    forme.add_argument("--boot", action="store_true", help="les requêtes du boot, sans question")
    p.add_argument("--json", action="store_true", help="la sortie brute, en JSON")
    p.add_argument("--top", type=int, metavar="N", help="combien de résultats (défaut : 5)")
    p.add_argument("--score-min", type=float, metavar="X",
                   help="le score minimum, entre 0 et 1 — les résultats et les chemins seulement")
    return p


def commande(a: argparse.Namespace, p: argparse.ArgumentParser) -> list[str]:
    if a.boot and (a.question or a.top is not None):
        p.error("--boot ne prend ni question ni --top : ses requêtes sont celles du boot")
    if not a.boot and not a.question:
        p.error("une question, ou --boot")
    if a.json and (a.chemins or a.complet):
        p.error("--json ne va ni avec --chemins ni avec --complet")
    passages = a.extraits or a.complet or a.boot
    if passages and a.score_min is not None:
        p.error("--score-min ne vaut que pour les résultats et les chemins")

    top = ["--top", str(a.top)] if a.top is not None else []
    if passages:
        return [str(MOTEUR / "rag.py"),
                *([a.question] if a.question else []),
                *(["--full"] if a.complet else []), *(["--json"] if a.json else []), *top]
    mode = "file" if a.chemins else "json" if a.json else "human"
    return [str(MOTEUR / "search.py"), a.question, "--mode", mode, *top,
            *(["--min-score", str(a.score_min)] if a.score_min is not None else [])]


def main() -> int:
    p = analyseur()
    a = p.parse_args()
    return subprocess.run([sys.executable, *commande(a, p)]).returncode


if __name__ == "__main__":
    sys.exit(main())
