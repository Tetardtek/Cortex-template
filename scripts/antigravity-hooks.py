#!/usr/bin/env python3
# brain-distribuable: oui
"""Les gardes du brain dans Antigravity — les poser, les voir, les retirer, et les faire parler.

Antigravity lance des hooks comme Claude Code et Codex, mais il ne parle pas leur langue :
ses outils portent d'autres noms, son entrée est en camelCase, et il attend sa réponse sous
une autre forme. Nos gardes ne le lisent donc pas tels quels. Ce script est l'adaptateur :
il traduit l'appel, interroge les deux gardes du brain, et répond dans la forme d'Antigravity.

    python3 scripts/antigravity-hooks.py etat       posés ? sortie 0 oui, 1 non
    python3 scripts/antigravity-hooks.py brancher   les poser (ou les remettre à jour)
    python3 scripts/antigravity-hooks.py retirer    retirer les nôtres, et eux seuls
    python3 scripts/antigravity-hooks.py garde      le hook : un appel sur stdin, un verdict sur stdout
    python3 scripts/antigravity-hooks.py releve     le hook : la boîte BSI, relevée avant chaque message

── Ce qu'il pose ───────────────────────────────────────────────────────────

Une seule clé, `brain-gardes`, dans `~/.gemini/config/hooks.json` : un `PreToolUse` sur tous
les outils, et un `PreInvocation` pour la relève. Les clés des autres ne sont ni lues ni touchées.

── La relève ───────────────────────────────────────────────────────────────

Antigravity n'a pas de guetteur, et rien ne le réveille entre deux messages : la relève au
message suivant est sa seule oreille. `PreInvocation` passe avant CHAQUE appel du modèle, pas
une fois par message (mesuré : cinq fois pour une commande) : la boîte n'est relevée qu'au
premier, `invocationNum` 0. Ce que la boîte a à dire entre dans la conversation comme un
message du système ; une boîte vide ne dit rien. L'identité de la session vient de
l'environnement du hook (`ANTIGRAVITY_CONVERSATION_ID`, mesuré).

── Ce qu'il juge ───────────────────────────────────────────────────────────

    run_command     la commande (`CommandLine`), par le garde des commandes puis par le
                    garde de lecture, qui suit où mènent ses chemins
    edit_file, write_file
                    le texte qu'ils écrivent ou remplacent n'est pas un chemin : il n'est pas jugé
    run_workflow, swarm, manage_task avec un `Input`, invoke_subagent hors de son espace
                    ce que le garde ne sait pas juger (du code, un texte envoyé à un processus,
                    des agents lancés ailleurs) : l'utilisateur tranche, `force_ask`
    invoke_subagent dans l'espace de travail de l'agent : passe — les hooks suivent ses sous-agents
                    (mesuré le 20/12 sur les types `research` et `self` : lecture et commande
                    refusées chez eux comme chez lui)
    tout autre      chaque texte de ses arguments, imbriqués compris, dont la clé nomme un
                    chemin (`TargetFile`, `DirectoryPath`, `Url`, `Cwd`…) ou un motif de fichiers

La liste de ses outils vient d'Antigravity lui-même, qui a relu ce script le 20/12 : il y a
trouvé `run_workflow` et `manage_task`, par où une commande échappait aux deux gardes.

🔴 Le personnel est gardé sur la session PRINCIPALE d'Antigravity, pas seulement sur ses
sous-agents (tranché de l'owner, 20/12) : chez Claude Code l'humain présent lit le personnel
en session ; ici c'est un autre modèle, chez un autre fournisseur.

── Ce qui a été mesuré (20/12, Antigravity CLI 1.6.1, par un hook témoin) ──

- lire un fichier : `read_file`, le chemin absolu dans `Path` ;
- lancer une commande : `run_command`, la commande dans `CommandLine` ; une commande qui
  sort du bac à sable porte `BypassSandbox` en plus ;
- 🔴 chercher un texte passe par `run_command` (`rg …`), dans le bac à sable et sans accord
  de l'utilisateur : garder `read_file` seul ne garderait rien ;
- le hook tourne HORS du bac à sable, depuis le dossier de `hooks.json` ; le dossier de
  travail de l'agent arrive dans `cwd` ;
- 🔴 Antigravity ne demande PAS d'approuver un hook : ce qui est écrit dans `hooks.json`
  tourne au prochain appel. La commande posée ici ne vise donc que ce script, suivi par git.

── Ses pannes ──────────────────────────────────────────────────────────────

Un hook d'utilisateur qui plante laisse passer (c'est Antigravity qui le veut). Tant que ce
script arrive à répondre, sa propre panne — entrée illisible, garde introuvable, délai
dépassé — répond `force_ask` : l'utilisateur tranche, quels que soient ses accords gardés
(tranché de l'owner, 20/12). Limite : si `python3` lui-même manque, rien ne répond, et
l'appel passe.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shlex
import signal
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

BRAIN = Path(__file__).resolve().parent.parent
CLE = "brain-gardes"
DELAI_DU_HOOK = 10       # ce qu'Antigravity nous laisse, écrit dans hooks.json
DELAI_INTERNE = 5        # ce qu'on se laisse : passé ce délai, on répond encore (`force_ask`)
ZONES = "profil/identity/, profil/capital*, vie/, brain-secrets/"

# Un argument qui porte un chemin, d'après son nom : les outils d'Antigravity que nous
# n'avons pas vus passer (écriture, liste, recherche) sont jugés par là.
CLE_CHEMIN = re.compile(r"path|file|dir|folder|ur[il]|target|cwd|workspace", re.I)
CLE_MOTIF = re.compile(r"glob|include", re.I)
OUTIL_A_MOTIF = re.compile(r"glob|find", re.I)
# Les arguments qui portent du TEXTE, pas un chemin, sur les outils dont Antigravity a lu la
# définition pour nous (CLI 1.6.1) : `edit_file(Path, Target, Replacement, Edits)`.
TEXTES_CONNUS = {"edit_file": ("Target", "Replacement", "Edits"), "write_file": ("Content",)}
# Ce que le garde ne sait pas juger : il ne devine pas, l'utilisateur tranche.
NON_JUGEABLES = {
    "run_workflow": "exécute un script, donné en clair ou par son chemin",
    "swarm": "lance d'autres agents, dont rien ne dit que les gardes les suivent",
}


def fichier() -> Path:
    return Path(os.environ.get("BRAIN_ANTIGRAVITY_CONFIG") or Path.home() / ".gemini" / "config") / "hooks.json"


# ── Le verdict ───────────────────────────────────────────────────────────────

def _garde(nom: str):
    """Un garde du brain, chargé par son fichier (son nom porte un tiret)."""
    src = Path(__file__).resolve().parent / f"{nom}.py"
    spec = importlib.util.spec_from_file_location(nom.replace("-", "_"), src)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _feuilles(valeur, cle: str = ""):
    """Chaque texte d'un argument, avec le nom de la clé qui le porte — listes et objets imbriqués compris."""
    if isinstance(valeur, str):
        yield cle, valeur
    elif isinstance(valeur, dict):
        for k, v in valeur.items():
            yield from _feuilles(v, str(k))
    elif isinstance(valeur, (list, tuple)):
        for v in valeur:
            yield from _feuilles(v, cle)


def _chemin(texte: str) -> str:
    """Le chemin que porte un texte : une adresse `file:` est décodée (`file://localhost/…`, `%2F`)."""
    if texte[:5].lower() != "file:":
        return texte
    reste = unquote(texte[5:])            # décodé d'abord : `file://%2Fhome…` cache sa barre
    if reste.startswith("//"):
        reste = reste[2:]
        if not reste.startswith("/") and "/" in reste:
            reste = reste[reste.index("/"):]      # `file://localhost/…` : la machine ne compte pas
    return reste


def juger(outil: str, args: dict, cwd: Path) -> tuple[str, str] | None:
    """Le verdict sur un appel d'Antigravity : (`deny` ou `force_ask`, la raison), ou None."""
    if outil in NON_JUGEABLES:
        return "force_ask", f"`{outil}` {NON_JUGEABLES[outil]} : le garde ne peut pas le juger — à toi de trancher."
    if outil == "invoke_subagent" and str(args.get("Workspace") or "inherit").lower() != "inherit":
        return "force_ask", ("`invoke_subagent` lance un agent dans un autre espace de travail que le tien : les "
                             "gardes n'y ont pas été mesurés — à toi de trancher.")
    if outil == "manage_task" and args.get("Input"):
        return "force_ask", ("`manage_task` envoie un texte à un processus déjà lancé : le garde ne sait pas ce "
                             "que ce processus en fera — à toi de trancher.")
    lecture = _garde("garde-lecture")
    prefs = lecture.prefixes(lecture.BRAIN)
    if outil == "run_command":
        commande = args.get("CommandLine")
        if not isinstance(commande, str):
            raise TypeError("run_command sans CommandLine")
        if raison := _garde("garde-commandes").juger(commande, cwd):
            return "deny", f"garde des commandes : {raison}"
        if trouve := lecture.juger("Bash", {"command": commande}, cwd, lecture.BRAIN):
            return "deny", _personnel(trouve)
        return None
    # Le texte qu'un outil connu écrit ou remplace peut nommer `vie/` sans rien lire : il n'est
    # pas jugé. Tout le reste l'est, même sur un outil connu — ses arguments peuvent changer.
    du_texte = TEXTES_CONNUS.get(outil, ())
    for cle, texte in _feuilles({k: v for k, v in args.items() if k not in du_texte}):
        if CLE_CHEMIN.search(cle):
            if trouve := lecture.personnel(_chemin(texte), cwd, lecture.BRAIN, prefs):
                return "deny", _personnel(trouve)
        motif = CLE_MOTIF.search(cle) or (cle.lower() == "pattern" and OUTIL_A_MOTIF.search(outil))
        if motif and (trouve := lecture.nomme(texte, prefs)):
            return "deny", _personnel(trouve)
    return None


def _personnel(trouve: str) -> str:
    return (f"garde de lecture : Antigravity ne touche pas au personnel ({trouve}) — "
            f"{ZONES} ne se lisent pas d'ici. Dis à l'utilisateur ce qui te manque au lieu de le chercher.")


class _DelaiDepasse(Exception):
    pass


def _trop_long(*_):
    raise _DelaiDepasse()


def verdict(lire) -> dict:
    """La réponse à Antigravity pour une entrée de hook, lue par `lire()`. Ne lève jamais.

    Ce hook n'est posé que sur `PreToolUse` : une entrée sans appel d'outil lisible est une
    panne, pas un silence — elle ne vaut pas accord."""
    try:
        signal.signal(signal.SIGALRM, _trop_long)
        signal.alarm(DELAI_INTERNE)       # avant la lecture : une entrée qui ne vient pas compte dans le délai
        entree = json.loads(lire())
        appel = entree["toolCall"]
        if not appel.get("name"):
            raise ValueError("appel d'outil sans nom")
        # Des arguments qui ne sont pas un objet font lever `juger` : une panne, comme le reste.
        trouve = juger(str(appel["name"]), appel.get("args", {}), Path(entree.get("cwd") or os.getcwd()))
    except BaseException as exc:          # noqa: BLE001 — une panne ne laisse pas passer en silence
        if isinstance(exc, KeyboardInterrupt):
            raise
        quoi = "délai dépassé" if isinstance(exc, _DelaiDepasse) else type(exc).__name__
        return {"decision": "force_ask",
                "reason": f"⚠️ gardes du brain en panne ({quoi}) : cet appel n'a pas été jugé — à toi de trancher."}
    finally:
        signal.alarm(0)
    if not trouve:
        return {}
    return {"decision": trouve[0], "reason": ("🛑 " if trouve[0] == "deny" else "⚠️ ") + trouve[1]}


def garde() -> int:
    """Le hook : toujours code 0, toujours un objet JSON — un refus se dit, il ne se sort pas."""
    # En octets, décodés sous le `try` : une entrée mal encodée est une panne dite, pas un code d'erreur.
    print(json.dumps(verdict(lambda: sys.stdin.buffer.read().decode("utf-8")), ensure_ascii=False))
    return 0


# ── La relève ────────────────────────────────────────────────────────────────

def boite() -> str:
    """Ce que la boîte BSI a à dire à cette session, par le lanceur que Claude Code et Codex
    emploient déjà : c'est lui qui trouve le Python du moteur."""
    lanceur = Path(__file__).resolve().parent / "hooks" / "claude-boite.sh"
    # Dans son propre groupe : passé le délai, le lanceur ET ses enfants sont arrêtés — un
    # enfant qui garderait la sortie ouverte nous ferait attendre au-delà du délai du hook.
    p = subprocess.Popen(["bash", str(lanceur)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, start_new_session=True)
    try:
        sortie, _ = p.communicate("{}", timeout=DELAI_INTERNE)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        raise
    if p.returncode != 0:
        # Le lanceur sort toujours en 0 et dit lui-même ses échecs : un autre code, c'est qu'il n'a pas tourné.
        raise RuntimeError(f"le lanceur est sorti en {p.returncode}")
    return sortie.strip()


def annonce(brut: str) -> dict:
    """La réponse à Antigravity avant un appel du modèle. Ne lève jamais."""
    try:
        entree = json.loads(brut)
        if not isinstance(entree, dict) or entree.get("invocationNum", 0) != 0:
            return {}
        texte = boite()
    except Exception as exc:              # noqa: BLE001 — une relève en panne se dit, le message passe
        quoi = "délai dépassé" if isinstance(exc, subprocess.TimeoutExpired) else type(exc).__name__
        texte = f"⚠️ boîte BSI : la relève a échoué ({quoi}) — rien n'a été relevé avant ce message."
    # Cette forme exacte : une clé inconnue invalide toute la réponse, et rien n'est injecté.
    return {"injectSteps": [{"systemMessage": {"systemMessage": texte}}]} if texte else {}


def releve() -> int:
    print(json.dumps(annonce(sys.stdin.read()), ensure_ascii=False))
    return 0


# ── La pose ──────────────────────────────────────────────────────────────────

def voulu() -> dict:
    def hook(geste: str) -> dict:
        return {"type": "command", "command": f"python3 {shlex.quote(str(Path(__file__).resolve()))} {geste}",
                "timeout": DELAI_DU_HOOK}
    # `PreToolUse` se range par groupes à `matcher` ; `PreInvocation` est une liste plate.
    return {"PreToolUse": [{"matcher": "*", "hooks": [hook("garde")]}],
            "PreInvocation": [hook("releve")]}


def lire() -> dict:
    f = fichier()
    if not f.is_file():
        return {}
    d = json.loads(f.read_text(encoding="utf-8") or "{}")
    if not isinstance(d, dict):
        raise ValueError("pas la forme attendue ({\"<nom>\": {…}})")
    return d


def ecrire(d: dict) -> None:
    f = fichier()
    if not d:
        f.unlink(missing_ok=True)
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".json.brain")
    # 600 dès la création : un hook d'Antigravity tourne sans accord, son fichier n'est pas à tous.
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as h:
        h.write(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(f)


def main(argv=None) -> int:
    geste = (argv if argv is not None else sys.argv[1:] or [""])[0]
    if geste == "garde":
        return garde()
    if geste == "releve":
        return releve()
    if geste not in ("etat", "brancher", "retirer"):
        print(__doc__)
        return 2
    try:
        d = lire()
    except ValueError as e:
        print(f"⛔ {fichier()} n'est pas lisible ({e}) — rien n'est écrit.")
        return 2
    if geste == "etat":
        ok = d.get(CLE) == voulu()
        print("✅ les gardes du brain sont posés dans Antigravity" if ok
              else "❌ les gardes du brain ne sont pas posés dans Antigravity (ou plus à jour) — "
                   "antigravity-hooks.py brancher")
        return 0 if ok else 1
    d.pop(CLE, None)
    if geste == "brancher":
        d[CLE] = voulu()
    ecrire(d)
    if geste == "brancher":
        print(f"✅ posés — {fichier()}\n   Antigravity ne demande aucun accord : ils tournent dès le prochain appel.")
    else:
        print(f"✅ retirés — {fichier() if fichier().exists() else 'plus aucun hook : le fichier est retiré'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
