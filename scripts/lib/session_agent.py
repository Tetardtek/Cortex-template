#!/usr/bin/env python3
# brain-distribuable: oui  # tous les verbes qui signent au nom d'une session s'en servent
"""Quelle session d'agent lance cette commande, et depuis quel outil.

Chaque outil donne à sa session un identifiant, dans l'environnement des commandes qu'elle
lance. Le brain le lisait à vingt endroits, sous le seul nom que Claude Code lui donne : une
session lancée depuis un autre outil n'avait pas d'identité, et passait pour l'humain — le
17/12, une session Codex a fermé un claim sans que rien ne puisse le lui refuser.

    CLAUDE_CODE_SESSION_ID   Claude Code   client `claude-code`
    CODEX_THREAD_ID          Codex         client `codex`   (mesuré le 18/12, 0.179.0 : égal au
                                                             `session_id` que reçoivent ses hooks)
    ANTIGRAVITY_CONVERSATION_ID   Antigravity   client `antigravity`   (20/12, CLI 1.6.1 : lu dans sa
                                  doc — « the calling conversation's own ID » —, et dit stable d'une
                                  commande à l'autre par une session ; après une reprise : non vérifié)

L'ordre du tableau départage : une commande qui porte les deux est celle de l'outil nommé en
premier (Codex lancé depuis une session Claude Code hérite de son environnement).

Absente ou vide : `None`, comme avant — un shell de l'humain, un cron, un outil inconnu. La
valeur n'est pas jugée ici : c'est le moteur qui cherche le claim qu'elle désigne.

    python3 scripts/lib/session_agent.py      → `<identifiant> <client>`, ou rien (sortie 1)
"""
from __future__ import annotations

import os
import sys

CLIENTS = (("CLAUDE_CODE_SESSION_ID", "claude-code"),
           ("CODEX_THREAD_ID", "codex"),
           ("ANTIGRAVITY_CONVERSATION_ID", "antigravity"))

# Les outils dont une session ne peut pas tenir de guetteur : rien ne la réveille entre deux
# messages, elle relève sa boîte au message suivant. Le même ensemble que le moteur
# (`CLIENTS_SANS_GUETTEUR` dans `server.py`) : un test les compare.
CLIENTS_SANS_GUETTEUR = frozenset({"codex"})
# Antigravity n'y est plus depuis le 23/12 : son guetteur se rattache à sa session, et la FIN d'une
# tâche de fond lui rend la main (mesuré sur le vrai : 3 s et 21 s). Une ligne écrite par une tâche
# encore vivante ne le réveille pas : il guette sans `--continu` et relance après chaque annonce.


# La marque de l'owner. Sans identité de session, une commande passait pour l'owner : un outil
# que le brain ne reconnaît pas héritait de ses droits. L'owner se déclare donc, pour UNE
# commande — `brain owner file --finir 12 --lien mon-projet#1` — et le verbe pose cet en-tête sur ses appels au moteur.
# Jamais une variable d'environnement : les agents lancés depuis son terminal en hériteraient.
# Le répartiteur `brain` place ce mot en tête des arguments du verbe ; le même nom et la même
# valeur que le moteur (`MARQUE_DE_L_OWNER` dans `server.py`) : un test les compare.
MOT_OWNER = "--au-nom-de-l-owner"
MARQUE_DE_L_OWNER = {"X-Brain-Owner": "oui"}
VERBES_DE_L_OWNER = ("file", "garde", "question")


def owner_se_declare(argv, verbe: str, env=None) -> tuple[bool, list]:
    """`(l'owner se déclare, les arguments sans le mot)`. Une commande lancée par une session
    d'agent est refusée (sortie 2) : une session agit sous sa propre identité, sans cumul avec
    les droits de l'owner — c'est justement l'accident que la marque ferme."""
    argv = list(argv)
    if not argv or argv[0] != MOT_OWNER:
        return False, argv
    _, client = identite(env)
    if client:
        print(f"brain owner {verbe} : refusé — cette commande part d'une session ({client}). Une session agit "
              f"sous sa propre identité : `brain {verbe} …` ; ce qui revient à l'owner se demande par "
              f"`brain demande` ou `brain question`.", file=sys.stderr)
        raise SystemExit(2)
    return True, argv[1:]


def identite(env=None) -> tuple[str | None, str | None]:
    """`(identifiant, client)` de la session qui lance cette commande, ou `(None, None)`."""
    env = os.environ if env is None else env
    for variable, client in CLIENTS:
        valeur = (env.get(variable) or "").strip()
        if valeur:
            return valeur, client
    return None, None


def agent_session(env=None) -> str | None:
    return identite(env)[0]


def client(env=None) -> str | None:
    return identite(env)[1]


if __name__ == "__main__":
    qui, outil = identite()
    if not qui:
        sys.exit(1)
    print(qui, outil)
