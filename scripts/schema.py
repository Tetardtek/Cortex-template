#!/usr/bin/env python3
# brain-distribuable: oui
"""brain schema — la base suit-elle le schéma ? Retirer ce qu'une version a retiré.

    brain schema               à blanc : la base visée, ce qui partirait, ce qui manque — rien ne bouge
    brain schema --appliquer   les retirer ; refusé tout entier si une seule porte des lignes
    brain schema --creer <table>               à blanc : ce qui serait créé, son empreinte — rien ne bouge
    brain schema --creer <table> --appliquer --empreinte <e>   créer cette table, telle qu'elle a été montrée
    brain schema --completer                              à blanc : tout ce qui manque, UNE empreinte
    brain schema --completer --appliquer --empreinte <e>  le donner à la base

Le schéma sait ajouter une table chez une instance, jamais en retirer une : `schema.sql` est
rejoué sans `DROP`. Une façade : le verbe parle français, `schema-retraits.sh` fait le
travail et garde son nom ; son code de sortie traverse tel quel. Son `--check` est le contrat du
doctor, pas une option du verbe.

`--creer` est l'autre sens : une table que le schéma déclare et que la base n'a pas encore. Une
seule, nommée ; `schema-creer.py` fait le travail, avec le Python du moteur (il passe par son
accès à la base).

`--completer` donne d'un geste TOUT ce qui manque, tables et colonnes : ce qu'une mise à jour laisse
derrière elle (`schema-completer.py`). `brain schema` seul le dit aussi, et sort en 1 tant qu'il
manque quelque chose.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent


def analyseur() -> argparse.ArgumentParser:
    """Les options du verbe — lues aussi par le test qui juge les instructions des agents."""
    p = argparse.ArgumentParser(prog="brain schema",
                                description="La base suit-elle le schéma ? Retirer ce qu'une version a retiré.")
    p.add_argument("--appliquer", action="store_true",
                   help="retirer les tables ; refusé tout entier si une seule porte des lignes — "
                        "avec --creer : créer la table")
    p.add_argument("--creer", metavar="TABLE",
                   help="créer dans la base UNE table que le schéma déclare (à blanc sans --appliquer)")
    p.add_argument("--completer", action="store_true",
                   help="donner à la base toutes les tables et colonnes qui lui manquent (à blanc sans --appliquer)")
    p.add_argument("--empreinte", metavar="E",
                   help="avec --creer ou --completer, et --appliquer : l'empreinte montrée par l'à-blanc")
    return p


def python_du_moteur() -> str:
    """L'outil passe par brain-engine/db.py, qui a ses dépendances."""
    venv = ICI.parent / "brain-engine" / ".venv" / "bin" / "python"
    return str(venv) if venv.exists() else sys.executable


def main() -> int:
    a = analyseur().parse_args()
    cmd = ["--appliquer"] if a.appliquer else []
    if a.creer is not None and a.completer:
        print("❌ --creer (une table) ou --completer (tout ce qui manque), pas les deux")
        return 2
    if a.empreinte is not None:
        if a.creer is None and not a.completer:
            print("❌ --empreinte ne va qu'avec --creer ou --completer")
            return 2
        cmd += ["--empreinte", a.empreinte]
    if a.creer is not None:
        # `is not None` : un nom VIDE (une variable vide dans une demande) reste une création, que
        # l'outil refuse — il ne doit jamais retomber dans les retraits ci-dessous.
        return subprocess.run([python_du_moteur(), str(ICI / "schema-creer.py"), a.creer, *cmd]).returncode
    completer = ICI / "schema-completer.py"
    if a.completer:
        return subprocess.run([python_du_moteur(), str(completer), *cmd]).returncode
    code = subprocess.run(["bash", str(ICI / "schema-retraits.sh"), *cmd]).returncode
    if code or a.appliquer or not completer.is_file():
        return code
    sys.stdout.flush()
    return subprocess.run([python_du_moteur(), str(completer), "--etat"]).returncode


if __name__ == "__main__":
    sys.exit(main())
