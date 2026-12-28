#!/usr/bin/env python3
# brain-distribuable: oui
"""brain charge — la charge de la machine, en une ligne, avant une tâche lourde.

    brain charge              cette machine, lue directement (sans le moteur)
    brain charge --reseau     toutes les machines, par le moteur (`/machine/charge?include_peers=true`)
    brain charge --json       la lecture complète, en JSON
    brain charge --relever    ajoute un relevé à l'historique (le minuteur `brain-charge.timer`)

Les pilotes jugeaient la charge à l'œil (`pgrep rustc`, `free`). La ligne donne
ce qu'oomd regarde avant de tuer : la pression mémoire (PSI). Elle ne décide
rien à leur place : aucun seuil n'est inventé ici, l'historique servira à le
mesurer.

Seul `--relever` écrit, et seulement dans le fichier d'historique
(`~/.local/state/brain/charge.jsonl`) : la lecture ne crée rien.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ICI = Path(__file__).resolve().parent


def module_charge():
    """`brain-engine/charge.py`, à côté de ce script — le programme, pas les données."""
    src = ICI.parent / 'brain-engine' / 'charge.py'
    spec = importlib.util.spec_from_file_location('_brain_charge', src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def nombre(x, chiffres=1) -> str:
    return f'{x:.{chiffres}f}'.replace('.', ',')


def ligne(etat: dict, nom: str) -> str:
    """Une machine en une ligne : la mémoire, la pression mémoire, le CPU, les compilations, oomd."""
    m, c, p = etat['memoire'], etat['charge'], etat.get('pression')
    morceaux = [f"mémoire {nombre(m['disponible_mo'] / 1024)} Go dispo sur {nombre(m['totale_mo'] / 1024, 0)}"]
    if m['swap_utilise_mo']:
        morceaux.append(f"swap {nombre(m['swap_utilise_mo'] / 1024)} Go")
    if p is None:
        morceaux.append('pression : non exposée par ce noyau')
    else:
        some = p['memoire']['some']
        morceaux.append(f"pression mémoire {nombre(some['avg10'], 2)} % (10 s) · "
                        f"{nombre(some['avg300'], 2)} % (5 min)")
    morceaux.append(f"CPU {nombre(c['par_coeur'], 2)} par cœur ({c['coeurs']} cœurs)")
    n, k = etat['compilations'], etat.get('constructions', 0)
    morceaux.append('aucune compilation' if n == 0 else
                    f"{k} construction{'s' if k > 1 else ''} ({n} processus de compilation)")
    kills = etat.get('kills_oomd_24h')
    if kills is None:
        morceaux.append('oomd : journal illisible')
    elif kills:
        morceaux.append(f"⚠️ oomd a tué {len(kills)} fois en 24 h (dernier : {kills[-1]['quand']})")
    else:
        morceaux.append('aucun kill oomd en 24 h')
    return f"{nom} : " + ' · '.join(morceaux)


def par_le_moteur() -> dict:
    port = os.environ.get('BRAIN_PORT', '7700')
    url = f'http://127.0.0.1:{port}/machine/charge?include_peers=true'
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise SystemExit('❌ ce moteur ne sert pas encore /machine/charge (un moteur plus ancien, ou pas redémarré ?)')
        raise SystemExit(f'❌ moteur : HTTP {exc.code}')
    except OSError as exc:
        raise SystemExit(f'❌ moteur injoignable sur le port {port} ({exc}) — `brain charge` seul lit cette machine')


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='brain charge', description=__doc__.split('\n')[0])
    groupe = ap.add_mutually_exclusive_group()
    groupe.add_argument('--reseau', action='store_true', help='toutes les machines, par le moteur')
    groupe.add_argument('--json', action='store_true', help='la lecture complète, en JSON')
    groupe.add_argument('--relever', action='store_true', help="ajoute un relevé à l'historique")
    args = ap.parse_args(argv)

    charge = module_charge()
    if args.relever:
        # Le relevé n'interroge pas le journal d'oomd : toutes les 30 s, ce serait du bruit.
        etat = charge.instantane(avec_oomd=False)
        charge.ecrire_releve(charge.releve(etat), charge.fichier_historique())
        return 0
    if args.reseau:
        reponse = par_le_moteur()
        for etat in reponse['machines']:
            print(ligne(etat, etat.get('_source', '?')))
        for nom in reponse['peers_injoignables']:
            print(f'{nom} : injoignable — sa charge est inconnue')
        for nom in reponse['peers_sans_route']:
            print(f'{nom} : joignable, mais son moteur ne mesure pas encore sa charge')
        return 0
    etat = charge.instantane()
    if args.json:
        print(json.dumps(etat, ensure_ascii=False, indent=2))
        return 0
    print(ligne(etat, 'ici'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
