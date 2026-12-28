#!/usr/bin/env python3
"""Les contrôles savent-ils encore dire non ?

Un contrôle vert ne prouve rien tant que personne ne l'a vu rougir. La matinée
du 04/09 l'a montré deux fois : `contextes_de_session.py` calculait
`(racine / "todo/").parent` — la racine — et ne pouvait donc **pas** rougir sur
un template `L2` ; et `kernel-isolation-check.sh` mourait sur SIGPIPE deux fois
sur dix, en rendant un code de sortie qui ressemblait à un refus motivé.

Les deux ont été trouvés par des témoins posés à la main, qui ont disparu avec
la session. Ce fichier les rend permanents. Il construit des situations
**fausses** dans un brain jetable, et vérifie que chaque outil les refuse.

    python3 tools/test_controles_rougissent.py --brain <le vrai brain>

`--brain` est obligatoire : c'est le brain d'où les témoins copient scripts et
manifestes. Sans lui, ou s'il lui manque `KERNEL.md` ou `scripts/`, le témoin
refuse (sortie 2) au lieu de deviner.

Garanties :

    brain / explicite     sans `--brain` ⇒ refus ; un dossier sans `KERNEL.md` ⇒
                          refus ; un brain (`KERNEL.md` et `scripts/`) passe
    contextes / L1        un fichier déclaré et absent est signalé
    contextes / L2        un template dont le répertoire manque est signalé
    contextes / vrai      un brain cohérent passe au vert
    contextes / complément  juste ⇒ vert ; un fichier absent (L1, extras), une clé
                          que le boot ne lit pas (L0, L2.template), un type
                          inconnu ⇒ refus ; dans instance/specs/, le complément
                          des règles passe, un autre fichier (jamais lu) ⇒ refus
    lock / version        lock et compose en désaccord ⇒ refus, quel que soit l'écart
    lock / seuil          onze fichiers inconnus ⇒ refus ; un seul ⇒ vert
    lock / ignorés        ce que .gitignore écarte ne compte pas (Ventoy, 27/09)
    lock / absent         pas de kernel.lock ⇒ refus, pas un vert par défaut
    niveaux / non déclaré une entrée qui apparaît sans se déclarer est signalée
    niveaux / fantôme     une entrée déclarée et absente est signalée
    niveaux / vestige     un vestige absent (le retrait fait) ou présent (à faire) ne rougit pas
    schéma retiré         une table que le schéma a retirée, et que la base garde, est signalée
    registre / hors cat.  un agent que le catalogue ignore est signalé
    registre / en retard  un catalogue qui n'est pas ce que `--emit` produirait
                          (description, statut, classification) rougit en
                          nommant l'agent et le champ ; régénéré, il passe
    registre / orpheline  une entrée dont le fichier a disparu est nommée sous
                          ENTRÉES ORPHELINES
    registre / export     frontmatter et catalogue contraires sur `export` : l'agent
                          est nommé sous DÉSACCORD `export`
    manifests / clé       une clé hors contrat dans `L2` est signalée
    manifests / YAML      un manifest illisible est signalé, pas ignoré
    ancre / présente      un tag `programme/vX` qui existe passe
    ancre / manquante     une version déclarée sans tag est signalée
    claim / deux voix     un agent qui décrit la procédure abolie est signalé
    sauvegarde / absente  pas de dump du tout ⇒ refus, pas un vert par défaut
    isolation / règle     le bloc qui ÉNONCE les interdits ne les viole pas
    isolation / hors bloc le même motif écrit ailleurs rougit toujours
    isolation / chemin    un chemin machine dans KERNEL.md rougit, sans exemption
    clôture / titre       une fiche close en titre sans rapport rougit — l'incident
    clôture / formes      une puce à deux emoji est vue ; le rapport voisin ne compte pas
    clôture / reprise     une fiche reprise se lit dans sa dernière entrée
    clôture / nommée      une exemption nommée passe ; sans raison, ou périmée, rougit
    éclater / index       rien de perdu (bloc de code compris) ; l'index à jour ;
                          une fiche changée sans régénérer ⇒ rouge ; pas de second geste
    daemon / base         brain-watch-local survit à une base injoignable
    rattachement / corpus un appel depuis un venv ne rattache pas ; une source de
                          hook versionnée rattache
    rattachement / verbe  un script que lance l'aiguillage de `brain`, ou que déclare
                          `instance/commandes.yml`, est un verbe — pas un orphelin ;
                          une déclaration illisible ne blanchit rien
    hooks / worktree      l'installateur écrit les quatre ; en worktree, ni base ni
                          synchro ; la fusion synchronise ; un hook manquant ⇒ rouge
    lecteur / source      backlog retiré ⇒ clôture ET issues rougissent ; une fiche
                          éclatée seule les nourrit ; deux sources ⇒ rouge
    wiki / juste          un boot d'avant V2 ⇒ refus ; un CHANGELOG en retard ⇒ refus ;
                          un juge aveugle ⇒ refus, pas un vert
    vue / juste           un agent écrit dans la vue, un fichier réel, un lien absent,
                          faux ou orphelin, le catalogue absent, un replica au noyau
                          ouvert (noyau/ lui-même compris), un retrait resté dans
                          noyau/ ⇒ rouge ; la vue juste, un .gitkeep et un brain à plat
                          passent ; les pages de la skill : le lien absent,
                          un dossier réel, un lien orphelin ⇒ rouge, le lien juste
                          passe
    unités / cycle        un cycle d'ordre au démarrage (l'incident Dolt) ⇒ rouge ;
                          sans l'`After=` qui le ferme, vert
    doc / avertissement   le texte que doc_du_gabarit guette est celui que
                          sync-template.sh écrit ; reformulé d'un côté ⇒ rouge
    garde de lecture      son hook absent de `.claude/settings.json`, ou ce fichier
                          illisible ⇒ rouge ; branché par `brancher`, vert
    Claude Code / programme  un brain servi par un programme à part, sans
                          `permissions.additionalDirectories` qui le couvre, ou un
                          réglage illisible ⇒ rouge ; posé par `poser`, vert ; un
                          brain git s'abstient
    satellites / lisent   un satellite que la forge refuse (403, 401 sans demander de
                          mot de passe, dépôt introuvable) ou en retard sans pouvoir
                          avancer ⇒ rouge ; à jour, ou derrière en avance rapide ⇒ vert ;
                          hors réseau, ou sans satellite ⇒ abstention
    gardes / témoin       sans claim 409, avec un claim 200 ⇒ vert ; « avec » rendu
                          403 (un autre refus) ou 503 (une panne) ⇒ rouge
    gardes / effets       le PUT qui aboutit n'atteint ni la réindexation ni les
                          verrous du moteur ; une réindexation ou une lecture de
                          verrous par un détour, un invariant ou la cible kernel
                          réécrits autrement, le PUT « sans » qui aboutit, une
                          `BRAIN_ROOT` qui n'est pas `--brain` ⇒ rouge
    kanban / tenir        l'index absent se régénère ; à blanc rougit sans écrire ;
                          une clôture sans preuve arrête avant la forge (BRAIN-079)
    zone / projet         un préfixe déclaré se tient ; l'exemption d'un autre préfixe
                          ne le touche pas ; sans `prefixe:` ⇒ rouge
    discord / publication sans clé, ou `discord: {<serveur>: tout | [<PREFIXE>-n]}`,
                          la zone tient ; pas une table, un serveur `On:` ou
                          `scope`, une valeur `no`, un autre préfixe, une fiche
                          absente de la liste ⇒ rouge, et la sortie nomme la règle
    naissance / projet    à blanc n'écrit rien ; slug ou préfixe pris ⇒ refus avant
                          d'écrire ; créé ⇒ la zone tient
    tous / listes         l'appel d'avant aveugle à l'autre liste ; `--tous` rougit
    mort / projet         à blanc n'écrit rien ; déjà archivé ⇒ refus ; archivé ⇒ les
                          ouvertes en pause, les closes intactes, la zone tient

Chaque garantie vérifie **le code de sortie**, pas le texte : c'est ce que les
appelants lisent, et c'était précisément le défaut d'origine.

**Ce qui n'est pas couvert, et pourquoi.** `normalize_status.py`,
`project_registry.py` et `index_purge.py` lisent la base : ils ne sont pas
isolables dans un brain jetable, et les faire pointer sur la vraie base ferait
d'un témoin un écrivain.

**Trois contrôles nés le 04/09 sont dans le même cas, et il faut le dire** —
`handoffs_en_base.py`, `bsi_etat.py`, `hits_hors_table.py`. Tous trois
interrogent la base vivante par construction : c'est l'écart entre ce qu'elle
porte et ce que le disque déclare qu'ils mesurent. Leurs témoins négatifs ont
été **éprouvés à la main le jour même** — une ligne de handoff retirée de la
base, le `touch` retiré du hook, un `+1` écrit dans la colonne gelée, et les
trois ont refusé avec leur motif. Mais ces témoins-là ont disparu avec la
séance, exactement comme ceux que ce fichier a été écrit pour rendre permanents.
Le 03/10, `bsi_etat.py` a encore été éprouvé à la main : dans un worktree (`.git`
y est un fichier), le hook n'était plus trouvé — rouge avant le correctif, vert après.
Le même jour, `normalize_status.modifies` a été éprouvé à la main sur un faux satellite
(`projets/` avec son propre dépôt) : une fiche modifiée se voit depuis `projets/`, pas
depuis le brain.
La couverture n'est donc pas complète, et ce paragraphe existe pour qu'on ne
croie pas le contraire. `test_index_corpus.py`, `test_cache_matrice.py`,
`test_conventions_temporelles.py` et `test_dolt_discipline.py` portent déjà
leur propre témoin négatif. Restent `brain-validate` et les routes vitales, qui
exercent le brain vivant par nature.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import subprocess
import sys
import importlib.util
import os
import re
import tempfile
from pathlib import Path

OUTILS = Path(__file__).resolve().parent



def python_du_brain(brain: Path) -> str:
    """Le python du venv du brain : c'est lui qui importe `db` (le CORE, pymysql).
    Lancés avec le python du système, les outils qui lisent la base répondaient
    « SKIP base injoignable (ImportError) » — leurs témoins ne mesuraient plus
    rien depuis la migration vers le venv (vu le 28/09)."""
    venv = brain / "brain-engine" / ".venv" / "bin" / "python3"
    return str(venv) if venv.is_file() else sys.executable

def _outils_presents(*outils: str) -> bool:
    """Le doctor distribué n'emporte pas les outils d'instance que ce fichier
    éprouve aussi : leur section s'abstient, en le disant — elle ne rougit pas
    pour un outil qui n'a pas à être là."""
    return all((OUTILS / o).is_file() for o in outils)


def avertissement_suivi(brain: Path) -> int | None:
    """0 si `sync-template.sh` écrit encore le texte que `doc_du_gabarit.py` guette
    (`RENDU_PARTIEL`), 1 sinon ; None sans synchro à lire."""
    synchro = brain / "scripts" / "sync-template.sh"
    if not synchro.is_file():
        return None
    spec = importlib.util.spec_from_file_location("doc_du_gabarit", OUTILS / "doc_du_gabarit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return 0 if module.RENDU_PARTIEL in synchro.read_text(encoding="utf-8") else 1


def joue(outil: str, racine: Path, *extra: str) -> int:
    r = subprocess.run([sys.executable, str(OUTILS / outil), "--brain", str(racine),
                        *extra], capture_output=True, text=True)
    return r.returncode


# Le vrai brain, d'où les témoins COPIENT des scripts et des manifestes — ils ne
# l'écrivent jamais. Il vient de `--brain`, et de lui seul : `resoudre_brain` le
# fixe avant le premier témoin. Il n'a plus de défaut deviné. L'ancien supposait
# ce dépôt rangé à côté du brain ; depuis un worktree il menait ailleurs, et 19
# garanties disparaissaient sans un mot — un témoin faux, vert pour rien.
VRAI_BRAIN: Path | None = None


def resoudre_brain(argv: list[str] | None = None) -> Path:
    """Le vrai brain, donné par `--brain` et vérifié : il porte `KERNEL.md` et
    `scripts/`. Sinon refus, sortie 2, sans rien deviner."""
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--brain", type=Path, default=None,
                   help="le vrai brain, d'où copier scripts et manifestes — "
                        "jamais écrit ; les témoins travaillent dans des brains temporaires")
    args = p.parse_args(argv)
    if args.brain is None:
        p.error("--brain est obligatoire : le vrai brain, d'où les témoins copient "
                "scripts et manifestes. Aucun défaut n'est deviné.")
    brain = args.brain.expanduser().resolve()
    if not (brain / "KERNEL.md").is_file() or not (brain / "scripts").is_dir():
        p.error(f"--brain {brain} : ce dossier ne porte pas de brain "
                "(il faut KERNEL.md et scripts/).")
    return brain


def joue_bash(script: str, base: Path) -> int:
    """Certains contrôles sont des scripts shell. Ils déduisent leur racine du
    dépôt qui les porte : il faut donc les copier DANS le brain jetable, pas les
    appeler depuis le vrai brain — sinon le témoin mesure le vrai brain."""
    src = VRAI_BRAIN / "scripts" / script
    if not src.exists():
        return -1
    cible = base / "scripts" / script
    cible.write_bytes(src.read_bytes())
    r = subprocess.run(["bash", str(cible)], cwd=base, capture_output=True, text=True)
    return r.returncode


def git_init(base: Path) -> None:
    """`niveaux.py` interroge l'index git : sans dépôt, il ne mesure rien."""
    for cmd in (["init", "-q"], ["add", "-A"],
                ["-c", "user.name=t", "-c", "user.email=t@t",
                 "commit", "-qm", "temoin"]):
        subprocess.run(["git", *cmd], cwd=base, capture_output=True)


def brain_jetable(base: Path) -> Path:
    """Le plus petit brain qui ait un sens pour ces contrôles."""
    (base / "contexts").mkdir(parents=True)
    (base / "agents").mkdir()
    (base / "scripts").mkdir()
    (base / "projets").mkdir()
    for f in ("KERNEL.md", "brain-constitution.md"):
        (base / f).write_text("# " + f, encoding="utf-8")
    (base / "brain-compose.yml").write_text('version: "1.0.0"\n', encoding="utf-8")
    (base / "agents" / "coach.md").write_text(
        "---\nname: coach\ntype: agent\nstatus: active\n"
        "brain:\n  version: 1\n  scope: kernel\n---\n", encoding="utf-8")
    # `bsi_coherence.py` exige que la procédure soit nommée à ces deux endroits
    # précis — c'est tout son propos : une seule description, et au bon endroit.
    (base / "agents" / "helloWorld.md").write_text(
        "---\nname: helloWorld\ntype: agent\nstatus: active\n"
        "brain:\n  version: 1\n  scope: kernel\n  hold: témoin\n---\n\n"
        "# Boot\n\n`bash scripts/bsi-claim.sh open <sess_id>` — brain.db est la\n"
        "source unique. Pas de commit git, pas de push.\n", encoding="utf-8")
    (base / "BRAIN-INDEX.md").write_text(
        "# Index\n\nOuvrir un claim : `bash scripts/bsi-claim.sh open <sess_id>`.\n",
        encoding="utf-8")
    (base / "agents" / "CATALOG.yml").write_text(
        "generated: true\ncounts:\n  programme: 1\nagents:\n"
        "- id: coach\n  classification: programme\n  scope: kernel\n"
        "  distributable: true\n  type: agent\n  status: active\n"
        "  description: temoin\n"
        "- id: helloWorld\n  classification: programme\n  scope: kernel\n"
        "  distributable: false\n  type: agent\n  status: active\n"
        "  hold: temoin\n  description: temoin\n", encoding="utf-8")
    # Les six types, parce que `session_manifests.py` vérifie qu'aucun ne
    # manque — et il a raison : un type sans manifest boote sur rien.
    for typ in ("work", "brain", "explore", "pilote", "chill", "learning"):
        (base / "contexts" / f"session-{typ}.yml").write_text(
            f'session_type: {typ}\n'
            'L0:\n  - KERNEL.md\n'
            'L1:\n  - agents/coach.md\n'
            'L2:\n  template: "projets/{project}.md"\n'
            '  extras: []\n  fallback: null\n',
            encoding="utf-8")
    return base


def lock_pour(base: Path, version: str = "1.0.0") -> None:
    """Un lock cohérent avec le brain jetable, écrit à la main."""
    import hashlib
    lignes = [f'kernel_version: "{version}"', "generated_at: \"2026-01-01T00:00\"",
              "files:"]
    for c in ("KERNEL.md", "brain-compose.yml", "brain-constitution.md",
              "agents/coach.md"):
        h = hashlib.sha256((base / c).read_bytes()).hexdigest()
        lignes.append(f"  {c}: {h}")
    (base / "kernel.lock").write_text("\n".join(lignes) + "\n", encoding="utf-8")


def main() -> int:
    # `--brain` ne désigne pas où l'on écrit : chaque témoin construit son brain
    # jetable. Il dit d'où COPIER les vrais scripts et manifestes (VRAI_BRAIN).
    global VRAI_BRAIN
    VRAI_BRAIN = resoudre_brain()

    echecs: list[str] = []

    def garantie(nom: str, obtenu: int, attendu: int) -> None:
        etat = "✅" if obtenu == attendu else "❌"
        print(f"  {etat} {nom:34} code {obtenu} (attendu {attendu})")
        if obtenu != attendu:
            echecs.append(nom)

    # Le témoin exige son brain : appelée dans ce processus, la résolution refuse
    # ce qu'elle doit refuser. Un défaut deviné qui revient, pris tel quel, fait
    # tomber la première ; une vérification neutralisée, la deuxième.
    def resolution(argv: list[str]) -> int:
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                resoudre_brain(argv)
        except SystemExit as e:
            return e.code if isinstance(e.code, int) else 1
        return 0

    print("\nBRAIN — le témoin exige le sien\n")
    garantie("brain / sans --brain ⇒ refus", resolution([]), 2)
    with tempfile.TemporaryDirectory(prefix="temoin-brain-") as tmp:
        garantie("brain / un dossier sans KERNEL.md ⇒ refus",
                 resolution(["--brain", tmp]), 2)
        (Path(tmp) / "KERNEL.md").write_text("# KERNEL\n", encoding="utf-8")
        (Path(tmp) / "scripts").mkdir()
        garantie("brain / KERNEL.md et scripts/ ⇒ passe",
                 resolution(["--brain", tmp]), 0)

    with tempfile.TemporaryDirectory(prefix="temoin-controles-") as tmp:
        base = brain_jetable(Path(tmp))
        ctx = base / "contexts" / "session-work.yml"
        vrai = ctx.read_text(encoding="utf-8")

        print("\nCONTRÔLES — savent-ils encore dire non ?\n")

        garantie("contextes / brain cohérent",
                 joue("contextes_de_session.py", base), 0)

        ctx.write_text(vrai.replace("agents/coach.md", "agents/parti.md"),
                       encoding="utf-8")
        garantie("contextes / L1 absent",
                 joue("contextes_de_session.py", base), 1)

        # Le cas qui ne rougissait pas : le motif masquait un répertoire mort.
        ctx.write_text(vrai.replace("projets/{project}.md", "disparu/{project}.md"),
                       encoding="utf-8")
        garantie("contextes / L2 répertoire mort",
                 joue("contextes_de_session.py", base), 1)
        ctx.write_text(vrai, encoding="utf-8")

        # Une donnée de satellite pas encore écrite n'est pas un boot cassé : un
        # fork neuf n'a pas de `handoffs/LATEST.md`. Hors d'un satellite
        # déclaré, le même absent rougit.
        ctx.write_text(vrai.replace("agents/coach.md", "notes/carte.md"), encoding="utf-8")
        garantie("contextes / absent hors satellite",
                 joue("contextes_de_session.py", base), 1)
        niv = base / "NIVEAUX.yml"
        avant_niv = niv.read_text(encoding="utf-8") if niv.is_file() else None
        niv.write_text("entrees:\n  notes/:\n    niveau: donnee\n    versionne: depot-separe\n",
                       encoding="utf-8")
        garantie("contextes / donnée de satellite à écrire",
                 joue("contextes_de_session.py", base), 0)

        # Le README que le gabarit livre dans `projets/` n'est pas une fiche : un
        # fork neuf rougissait sur « `type: None` ».
        neuf = Path(tmp) / "fork-neuf"
        (neuf / "projets").mkdir(parents=True)
        (neuf / "workspace" / "backlog").mkdir(parents=True)
        (neuf / "projets" / "README.md").write_text("# projets/\n\n> L'état de tes projets.\n", encoding="utf-8")
        garantie("zone projet / le README livré n'est pas une fiche",
                 joue("zone_projet.py", neuf), 0)
        if avant_niv is None:
            niv.unlink()
        else:
            niv.write_text(avant_niv, encoding="utf-8")
        ctx.write_text(vrai, encoding="utf-8")

        # Le complément de l'instance s'ajoute au boot d'un type : ses fichiers se
        # jugent comme ceux du manifest, et ce que le boot n'en lit pas rougit.
        comp_dir = base / "instance" / "contexts"
        comp_dir.mkdir(parents=True)
        comp = comp_dir / "session-work.complement.yml"
        juste = "L1:\n  - agents/coach.md\nL2:\n  extras:\n    - KERNEL.md\n"
        comp.write_text(juste, encoding="utf-8")
        garantie("contextes / complément juste",
                 joue("contextes_de_session.py", base), 0)
        comp.write_text(juste.replace("agents/coach.md", "agents/parti.md"), encoding="utf-8")
        garantie("contextes / complément L1 absent",
                 joue("contextes_de_session.py", base), 1)
        comp.write_text(juste.replace("    - KERNEL.md", "    - disparu.md"), encoding="utf-8")
        garantie("contextes / complément extras absent",
                 joue("contextes_de_session.py", base), 1)
        comp.write_text("L0:\n  - KERNEL.md\n" + juste, encoding="utf-8")
        garantie("contextes / complément L0 jamais lu",
                 joue("contextes_de_session.py", base), 1)
        comp.write_text(juste.replace("  extras:", "  template: \"x/{project}.md\"\n  extras:"),
                        encoding="utf-8")
        garantie("contextes / complément L2.template jamais lu",
                 joue("contextes_de_session.py", base), 1)
        comp.unlink()
        (comp_dir / "session-inconnu.complement.yml").write_text(juste, encoding="utf-8")
        garantie("contextes / complément d'un type inconnu",
                 joue("contextes_de_session.py", base), 1)
        shutil.rmtree(comp_dir)
        specs = base / "instance" / "specs"
        specs.mkdir(parents=True)
        (specs / "collaboration.complement.md").write_text("# Mes règles\n", encoding="utf-8")
        garantie("contextes / règles de l'instance lues",
                 joue("contextes_de_session.py", base), 0)
        (specs / "collaboration.md").write_text("# Une surcharge\n", encoding="utf-8")
        garantie("contextes / règles : un fichier jamais lu",
                 joue("contextes_de_session.py", base), 1)
        shutil.rmtree(base / "instance")

        garantie("lock / absent",
                 joue("derive_du_lock.py", base), 1)

        lock_pour(base)
        garantie("lock / cohérent",
                 joue("derive_du_lock.py", base), 0)

        # Un seul inconnu reste sous le seuil ; onze le franchissent.
        (base / "scripts" / "un.sh").write_text("#!/bin/bash\n", encoding="utf-8")
        garantie("lock / un inconnu, sous le seuil",
                 joue("derive_du_lock.py", base), 0)
        for i in range(11):
            (base / "scripts" / f"n{i}.sh").write_text("#!/bin/bash\n", encoding="utf-8")
        garantie("lock / douze inconnus, au-dessus",
                 joue("derive_du_lock.py", base), 1)

        # Ce que .gitignore écarte n'est pas du noyau : le générateur ne l'empreinte
        # pas, le contrôle ne doit pas le compter. L'incident du 27/09 : une
        # distribution Ventoy ignorée sous scripts/ventoy/ pesait 9 sur un seuil de 10.
        with tempfile.TemporaryDirectory(prefix="temoin-lock-git-") as tmp2:
            base2 = brain_jetable(Path(tmp2))
            lock_pour(base2)
            (base2 / ".gitignore").write_text("scripts/tiers-*/\n", encoding="utf-8")
            tiers = base2 / "scripts" / "tiers-1.0"
            tiers.mkdir()
            for i in range(12):
                (tiers / f"t{i}.sh").write_text("#!/bin/bash\n", encoding="utf-8")
            git_init(base2)
            garantie("lock / douze ignorés par git ne comptent pas",
                     joue("derive_du_lock.py", base2), 0)

        # La version prime : un seul fichier d'écart et un désaccord de version.
        for f in base.glob("scripts/*.sh"):
            f.unlink()
        lock_pour(base, version="0.9.0")
        garantie("lock / version en désaccord",
                 joue("derive_du_lock.py", base), 1)

        # ── niveaux : les deux sens, et il faut un dépôt git ──────────────
        niveaux = base / "NIVEAUX.yml"
        # `NIVEAUX.yml` doit se déclarer lui-même — il n'existe pas encore quand
        # on liste. C'est le premier défaut que l'outil avait attrapé le 03/09,
        # sur le vrai brain : il s'était pris lui-même en défaut.
        entrees = sorted([p.name + ("/" if p.is_dir() else "")
                          for p in base.iterdir() if not p.name.startswith(".")]
                         + ["NIVEAUX.yml"])
        # Les deux-points ne sont pas décoratifs : sans eux YAML lit la chaîne
        # caractère par caractère, et le témoin accuse l'outil de son propre
        # défaut. Premier jet du 04/09 — 29 « entrées » pour 9 fichiers.
        declare = "\n".join(f'  "{e}": programme' for e in entrees)
        niveaux.write_text(
            "version: 1\nniveaux:\n  programme: \"conçu, versionné\"\n"
            "  satellite: \"monté à côté\"\n  donnee: \"à l'utilisateur\"\n"
            "  vestige: \"à retirer\"\n"
            f"entrees:\n{declare}\n", encoding="utf-8")
        git_init(base)
        garantie("niveaux / brain cohérent",
                 joue("niveaux.py", base, "--check"), 0)

        (base / "surprise.md").write_text("apparu sans se déclarer", encoding="utf-8")
        garantie("niveaux / entrée non déclarée",
                 joue("niveaux.py", base, "--check"), 1)
        (base / "surprise.md").unlink()

        # Un satellite À SOI : un dépôt imbriqué que `NIVEAUX.yml` (celui du programme)
        # ne connaît pas. Déclaré dans `satellites.yml` et ignoré par le dépôt, il est
        # rattaché ; sans sa déclaration, il ne l'est pas. Mesuré sur le laptop le 8/10 :
        # `echanges/`, `wiki/`.
        perso = base / "perso"
        perso.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=perso, check=True)
        (base / ".gitignore").write_text("/perso/\n", encoding="utf-8")
        garantie("niveaux / satellite à soi, non déclaré",
                 joue("niveaux.py", base, "--check"), 1)
        (base / "satellites.yml").write_text(
            "satellites:\n  perso: {depot: perso, machines: [fixe]}\n"
            "  ailleurs: {depot: x, machines: [fixe], chemin: ~/x}\n", encoding="utf-8")
        garantie("niveaux / satellite déclaré dans satellites.yml",
                 joue("niveaux.py", base, "--check"), 0)
        (base / ".gitignore").unlink()
        garantie("niveaux / satellite déclaré mais non ignoré",
                 joue("niveaux.py", base, "--check"), 1)
        shutil.rmtree(perso)
        (base / "satellites.yml").unlink()

        vrai_niveaux = niveaux.read_text(encoding="utf-8")
        niveaux.write_text(vrai_niveaux + '  "fantome.md": programme\n',
                           encoding="utf-8")
        garantie("niveaux / entrée fantôme",
                 joue("niveaux.py", base, "--check"), 1)
        niveaux.write_text(vrai_niveaux, encoding="utf-8")

        # Un vestige : la décision de retirer est prise. Absent, le geste est fait — pas un
        # fantôme ; présent, il attend son geste — pas une dérive. Mesuré sur le laptop le
        # 15/10 : `locks/`, retiré en 3.6.5, restait chez un brain créé avant.
        niveaux.write_text(vrai_niveaux + '  "vieux/": vestige\n', encoding="utf-8")
        garantie("niveaux / vestige absent du disque",
                 joue("niveaux.py", base, "--check"), 0)
        (base / "vieux").mkdir()
        (base / "vieux" / ".gitkeep").write_text("", encoding="utf-8")
        garantie("niveaux / vestige encore sur le disque",
                 joue("niveaux.py", base, "--check"), 0)
        shutil.rmtree(base / "vieux")
        niveaux.write_text(vrai_niveaux, encoding="utf-8")

        # ── manifests : une clé inconnue est une dérive, pas une extension ─
        garantie("manifests / contrat respecté",
                 joue("session_manifests.py", base, "--check"), 0)

        ctx.write_text(vrai.replace("  extras: []",
                                    "  extras: []\n  template_optional: x"),
                       encoding="utf-8")
        garantie("manifests / clé hors contrat",
                 joue("session_manifests.py", base, "--check"), 1)

        # Un manifest illisible doit se plaindre, pas disparaître du décompte.
        ctx.write_text("session_type: work\nL2:\n  template: [ non ferme\n",
                       encoding="utf-8")
        garantie("manifests / YAML invalide",
                 joue("session_manifests.py", base, "--check"), 1)
        ctx.write_text(vrai, encoding="utf-8")

        # ── ancre : une version déclarée doit désigner un état du dépôt ────
        # `brain-compose.yml` dit 1.0.0 ; l'ancre attendue est `programme/v1.0.0`.
        if _outils_presents("overlay.py"):
            garantie("ancre / manquante",
                     joue("overlay.py", base, "--check"), 1)
            subprocess.run(["git", "tag", "programme/v1.0.0"], cwd=base,
                           capture_output=True)
            garantie("ancre / présente",
                     joue("overlay.py", base, "--check"), 0)
        else:
            print("  ⏭  ancre : une version déclarée doit désigner un état / outil d'instance absent de ce brain")

        # ── L'ombre d'un brain migré : la structure n'est pas une ombre — ──
        #
        # `agents/` devenu une vue de `noyau/agents/` : avant, l'ombre comptait chaque
        # agent « retiré par l'instance » (98 sur 98, mesuré le 3/10). Le déménagement
        # se nomme, il ne gonfle pas l'ombre ; les surcharges de `instance/` se comptent.
        if _outils_presents("overlay.py"):
            with tempfile.TemporaryDirectory(prefix="temoin-ombre-vue-") as tmp:
                b = brain_jetable(Path(tmp))
                git_init(b)
                subprocess.run(["git", "tag", "programme/v1.0.0"], cwd=b, capture_output=True)
                (b / "noyau").mkdir()
                subprocess.run(["git", "mv", "agents", "noyau/agents"], cwd=b, capture_output=True)
                (b / "instance" / "agents").mkdir(parents=True)
                (b / "instance" / "agents" / "coach.md").write_text("# surcharge\n", encoding="utf-8")
                git_init(b)
                r = subprocess.run([sys.executable, str(OUTILS / "overlay.py"), "--brain", str(b)],
                                   capture_output=True, text=True, timeout=120)
                ok = ("déménagés dans le noyau" in r.stdout and "retirés par l'instance" not in r.stdout
                      and "surcharges déclarées" in r.stdout)
                garantie("ombre / la structure n'est pas une ombre", 0 if ok else 1, 0)

        # ── claim : une seule description du mécanisme ─────────────────────
        garantie("claim / une seule voix",
                 joue("bsi_coherence.py", base), 0)

        (base / "agents" / "vieux-boot.md").write_text(
            "---\nname: vieux-boot\ntype: agent\nbrain:\n  scope: kernel\n---\n\n"
            "# Boot\n\nÉcrire `claims/sess-<id>.yml`, puis `git add claims/` et\n"
            "`git commit -m \"claim\"` avant de pousser.\n", encoding="utf-8")
        garantie("claim / la procédure abolie",
                 joue("bsi_coherence.py", base), 1)
        (base / "agents" / "vieux-boot.md").unlink()

        # ── sauvegarde : pas de dump n'est pas un vert ─────────────────────
        # Là où la sauvegarde existe (`brain-db-backup.sh`) : sans lui, le
        # contrôle s'abstient, et c'est voulu.
        if (VRAI_BRAIN / "scripts" / "brain-db-backup.sh").is_file():
            import shutil as _copie       # `shutil` est importé plus bas dans main()
            (base / "scripts").mkdir(exist_ok=True)
            _copie.copy2(VRAI_BRAIN / "scripts" / "brain-db-backup.sh",
                         base / "scripts" / "brain-db-backup.sh")
            garantie("sauvegarde / aucun dump",
                     joue("sauvegarde_restaurable.py", base), 1)
            (base / "scripts" / "brain-db-backup.sh").unlink()
        else:
            print("  ⏭  sauvegarde / pas de brain-db-backup.sh dans ce brain")

        # ── registre : le défaut d'origine, en permanence ─────────
        #
        # Le catalogue du brain jetable est écrit à la main : il n'est pas ce
        # que `--emit` produirait, et depuis le 29/09 `--check` le voit. On le
        # régénère pour ces garanties, puis on remet l'original — les témoins
        # qui suivent ont été écrits contre lui.
        catalogue = base / "agents" / "CATALOG.yml"
        catalogue_original = catalogue.read_text(encoding="utf-8")
        garantie("registre / catalogue écrit à la main",
                 joue("agent_registry.py", base, "--check"), 1)
        garantie("registre / --emit régénère",
                 joue("agent_registry.py", base, "--emit", str(catalogue)), 0)
        genere = catalogue.read_text(encoding="utf-8")
        garantie("registre / catalogue à jour",
                 joue("agent_registry.py", base, "--check"), 0)

        # ── registre en retard ────────────────────────────────────
        #
        # Le 29/09, deux descriptions périmées passaient sous « ✅ registre
        # cohérent » : `--check` ne comparait que la présence et `export`. Un
        # champ qui dérive doit rougir, ET être nommé — un rouge muet renvoie à
        # un diff à la main, c'est-à-dire à rien.
        def check() -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, str(OUTILS / "agent_registry.py"),
                                   "--brain", str(base), "--check"],
                                  capture_output=True, text=True)

        def section(sortie: str, titre: str) -> list[str]:
            """Les lignes d'une section du rapport, de son titre à la ligne vide."""
            lignes, dedans = [], False
            for l in sortie.splitlines():
                if l.startswith(titre):
                    dedans = True
                elif dedans and not l.strip():
                    break
                elif dedans:
                    lignes.append(l)
            return lignes

        def en_retard(agent: str, champ: str, avant: str, apres: str) -> int:
            assert avant in genere, f"témoin mal posé : {avant!r} absent du généré"
            catalogue.write_text(genere.replace(avant, apres, 1), encoding="utf-8")
            r = check()
            catalogue.write_text(genere, encoding="utf-8")
            nomme = any(agent in l and champ in l
                        for l in section(r.stdout, "CATALOGUE EN RETARD"))
            # Le code d'abord ; s'il rougit sans nommer, c'est un demi-contrôle.
            return r.returncode if nomme or r.returncode == 0 else 2

        garantie("registre / une description périmée",
                 en_retard("coach", "description",
                           "description: null", "description: ancienne"), 1)
        garantie("registre / un statut périmé",
                 en_retard("coach", "status", "status: active", "status: draft"), 1)
        garantie("registre / une classification périmée",
                 en_retard("coach", "classification",
                           "classification: programme", "classification: prive"), 1)
        garantie("registre / régénéré à l'identique",
                 joue("agent_registry.py", base, "--check"), 0)

        # Hors catalogue : contre le catalogue RÉGÉNÉRÉ, pas l'original. Écrit à
        # la main, l'original rend déjà 1 à lui seul depuis le 29/09 — la garantie
        # ne pouvait plus tomber : un mutant qui éteignait la section HORS
        # CATALOGUE la laissait verte (verdict de l'orchestrator, PR #86). Et le
        # nom doit sortir SOUS ce titre : ajouter `mon-jeu` change aussi `counts`,
        # un rouge que l'en-tête suffirait à produire.
        (base / "agents" / "games").mkdir()
        (base / "agents" / "games" / "mon-jeu.md").write_text(
            "---\nname: mon-jeu\nbrain:\n  scope: personal\n---\n", encoding="utf-8")
        r = check()
        nomme = any("mon-jeu" in l for l in section(r.stdout, "HORS CATALOGUE"))
        garantie("registre / agent hors catalogue",
                 r.returncode if nomme or r.returncode == 0 else 2, 1)
        shutil.rmtree(base / "agents" / "games")

        # Entrée orpheline et désaccord `export` : les deux autres refus de
        # `--check`, que rien n'éprouvait. Même exigence que ci-dessus :
        # le code 1 ne suffit pas — retirer un agent change `counts`, ajouter
        # `export` au catalogue est un champ en retard ; l'un ou l'autre rougit
        # sans la section. Le nom doit sortir SOUS le titre de la sienne.
        #
        # Orpheline : un agent réellement régénéré dans le catalogue, puis dont
        # le fichier disparaît — le catalogue le nomme encore.
        fantome = base / "agents" / "fantome.md"
        fantome.write_text("---\nname: fantome\ntype: agent\nstatus: active\n"
                           "brain:\n  scope: kernel\n---\n", encoding="utf-8")
        garantie("registre / --emit avec l'agent témoin",
                 joue("agent_registry.py", base, "--emit", str(catalogue)), 0)
        fantome.unlink()
        r = check()
        nomme = any("fantome" in l for l in section(r.stdout, "ENTRÉES ORPHELINES"))
        garantie("registre / entrée orpheline",
                 r.returncode if nomme or r.returncode == 0 else 2, 1)

        # Désaccord `export` : `diff_against_catalog` ne compare que si le
        # catalogue porte un BOOLÉEN, et le frontmatter aussi. On écrit les deux,
        # contraires, sur un agent présent des deux côtés.
        exporte = base / "agents" / "exporte.md"
        exporte.write_text("---\nname: exporte\ntype: agent\nstatus: active\n"
                           "brain:\n  scope: kernel\n---\n", encoding="utf-8")
        garantie("registre / --emit avec l'agent exporté",
                 joue("agent_registry.py", base, "--emit", str(catalogue)), 0)
        avec_exporte = catalogue.read_text(encoding="utf-8")
        assert "- id: exporte\n" in avec_exporte, "témoin mal posé : entrée absente"
        catalogue.write_text(avec_exporte.replace(
            "- id: exporte\n", "- id: exporte\n  export: true\n", 1), encoding="utf-8")
        exporte.write_text("---\nname: exporte\ntype: agent\nstatus: active\n"
                           "brain:\n  scope: kernel\n  export: false\n---\n",
                           encoding="utf-8")
        r = check()
        nomme = any("exporte" in l
                    for l in section(r.stdout, "DÉSACCORD `export`"))
        garantie("registre / désaccord export",
                 r.returncode if nomme or r.returncode == 0 else 2, 1)
        exporte.unlink()

        # `zone_write` hors vocabulaire : l'ancien mot `project` — celui que
        # la migration retire — doit rougir, et nommer l'agent sous sa section.
        # Le témoin juste (`instance`) reste vert : le contrôle ne refuse pas le champ.
        ecrit = base / "agents" / "ecrit.md"
        for zones, voulu in (("[project]", 1), ("[instance]", 0)):
            ecrit.write_text("---\nname: ecrit\ntype: agent\nstatus: active\nbrain:\n"
                             f"  scope: kernel\n  ipc:\n    zone_write: {zones}\n---\n",
                             encoding="utf-8")
            garantie(f"registre / --emit avec zone_write {zones}",
                     joue("agent_registry.py", base, "--emit", str(catalogue)), 0)
            r = check()
            nomme = any("ecrit" in l and "zone_write" in l
                        for l in section(r.stdout, "FRONTMATTER INCOMPLET"))
            garantie(f"registre / zone_write {zones}",
                     r.returncode if nomme or r.returncode == 0 else 2, voulu)
        ecrit.unlink()
        catalogue.write_text(catalogue_original, encoding="utf-8")

        # ── registre → base : un statut rangé n'arrête plus l'écriture ─────
        # Le 28/09, `--apply` s'est arrêté au milieu de la table sur
        # `status: retired` — une valeur que la colonne ENUM refuse.
        spec = importlib.util.spec_from_file_location("agent_registry", OUTILS / "agent_registry.py")
        ar = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ar)
        colonne = {"active", "stable", "draft", "deprecated"}
        garantie("registre / un statut rangé entre dans la colonne",
                 0 if not ar.hors_enum({"diagram-scribe": {"status": ar.statut_db("retired")}},
                                       colonne) else 1, 0)
        garantie("registre / un statut inconnu est refusé avant d'écrire",
                 1 if ar.hors_enum({"x": {"status": "abandonne"}}, colonne) else 0, 1)

        # ── isolation : l'exemption de KERNEL.md est-elle bornée ? ─────────
        #
        # KERNEL.md énonce les motifs interdits en exemple : le fichier qui
        # définit l'interdit contient l'interdit. Une exemption a été posée le
        # 04/09 pour ça — bornée aux lignes du bloc, jamais au fichier.
        # Une exemption qu'on ne vérifie pas devient un trou permanent : ces
        # trois garanties sont exactement ce qui l'en empêche.
        # Le contrôle ne regarde PAS `KERNEL.md` à la racine du brain : sa
        # portée est `agents/` plus `brain-template/`, c'est-à-dire ce qui part
        # réellement. Le témoin pose donc le fichier là où le scan passe — sinon
        # il mesurerait un chemin que personne n'emprunte. Mesuré le 04/09 : la
        # première version de ce témoin restait verte pour cette seule raison.
        (base / "brain-template").mkdir(exist_ok=True)
        kernel = base / "brain-template" / "KERNEL.md"
        kernel.write_text("# KERNEL.md\n", encoding="utf-8")
        vrai_kernel = kernel.read_text(encoding="utf-8")
        bloc = (
            "# KERNEL.md\n\n**Règles d'isolation :**\n\n"
            "```\n"
            "INTERDIT dans agents/ distribuables :\n"
            "  - Chemin machine absolu hardcodé (/home/<user>/..., /root/...)\n"
            "  - toolkit/private/ — patterns privés non distribués\n"
            "  - require:/load:/source: vers MYSECRETS ou zone:personal\n"
            "```\n"
        )
        kernel.write_text(bloc, encoding="utf-8")
        garantie("isolation / la règle n'est pas sa violation",
                 joue_bash("kernel-isolation-check.sh", base), 0)

        # Le même motif, hors du bloc : l'exemption ne doit pas le couvrir.
        kernel.write_text(bloc + "\nVoir toolkit/private/ pour le détail.\n",
                          encoding="utf-8")
        garantie("isolation / motif hors du bloc",
                 joue_bash("kernel-isolation-check.sh", base), 1)

        # Et le scan des chemins machine reste actif sur KERNEL.md, sans
        # exception : c'est la moitié de l'exemption qui n'a PAS été accordée.
        kernel.write_text(bloc + "\nLe brain vit dans " + "/home/" + "quelquun/Dev/Brain.\n",
                          encoding="utf-8")
        garantie("isolation / chemin machine dans KERNEL",
                 joue_bash("kernel-isolation-check.sh", base), 1)
        kernel.write_text(vrai_kernel, encoding="utf-8")

        # ── routes sous garde — ne au, 15/09 ────────────────────
        # `PATCH /bsi/claims/{sess_id}` etait la seule des huit routes
        # d'ecriture a ne pas appeler `_readonly_guard()`. Sur une instance
        # `prod` le garde laisse tout passer : le defaut ne se serait jamais
        # montre ici. Ces quatre garanties le rendent visible sans instance.
        moteur = base / "brain-engine"
        moteur.mkdir(exist_ok=True)
        serveur = moteur / "server.py"
        conforme = (
            "from fastapi import FastAPI\n"
            "app = FastAPI()\n\n"
            "def _readonly_guard():\n"
            "    raise RuntimeError('mode')\n\n"
            "@app.post('/ecrit')\n"
            "def ecrit():\n"
            "    _readonly_guard()\n"
            "    return 1\n\n"
            "@app.get('/lit')\n"
            "def lit():\n"
            "    return 2\n"
        )
        serveur.write_text(conforme, encoding="utf-8")
        garantie("routes / serveur conforme",
                 joue("routes_sous_garde.py", base), 0)

        # Une route d'ecriture qui oublie le garde — le defaut d'origine.
        serveur.write_text(conforme.replace("    _readonly_guard()\n", ""),
                           encoding="utf-8")
        garantie("routes / garde oubliee",
                 joue("routes_sous_garde.py", base), 1)

        # 🔴 Le garde SUPPRIME. Sans cette garantie, un serveur qui l'aurait
        # retire passerait au vert : zero route fautive, parce que la regle
        # n'existe plus. Un temoin pris la ou la chose ne peut pas exister
        # compte zero sur zero.
        serveur.write_text(
            conforme.replace("def _readonly_guard():\n"
                             "    raise RuntimeError('mode')\n\n", ""),
            encoding="utf-8")
        garantie("routes / garde disparu",
                 joue("routes_sous_garde.py", base), 1)

        # Le nom ecrit en COMMENTAIRE seulement. Un outil qui cherche le motif
        # dans du texte compterait cette route comme gardee — c'est la lecon
        # des quatre outils repris le 11/09, eprouvee ici au lieu d'etre crue.
        serveur.write_text(
            conforme.replace("    _readonly_guard()\n",
                             "    # _readonly_guard() : a rebrancher un jour\n"),
            encoding="utf-8")
        garantie("routes / garde en commentaire",
                 joue("routes_sous_garde.py", base), 1)

        # ── close-stale ferme-t-il sa liste ? — ne le 15/09 ──────────────
        # `cmd_close_stale` LISTE selon un critere et FERMAIT selon un autre :
        # le SELECT mesurait depuis l expiration, l UPDATE depuis l ouverture.
        # Une session touchee il y a cinq minutes n etait pas listee, et etait
        # fermee quand meme. Rien ne levait.
        bsi = base / "scripts" / "bsi-claim.sh"
        entete = "#!/usr/bin/env bash\npython3 - \"$@\" <<'PYEOF'\n"
        pied = "\nPYEOF\n"
        # 🔴 Le 16/09, le controle a ete etendu aux DEUX portes — le repli local
        # ET la route du moteur — et ce temoin est reste a l ancienne forme,
        # celle d une seule fonction portant tout le SQL. Resultat : la
        # garantie « ferme sa liste » attendait 0 et recevait 1, non parce que
        # le brain derivait, mais parce que le temoin decrivait un controle qui
        # n existait plus. Encore la famille des cinq defauts du 15-17/09 —
        # une bonne regle appliquee a un endroit et pas a son voisin immediat.
        # Le voisin, ici, c etait le temoin du controle lui-meme.
        repli = ("""def _fermer_stale_en_repli(ids):
    stale = db.query(\"\"\"
        SELECT sess_id FROM claims WHERE status = 'open'
          AND TIMESTAMPDIFF(HOUR, COALESCE(expires_at, opened_at), UTC_TIMESTAMP()) > 12
    \"\"\")
""")
        # La commande ne porte plus de SQL depuis la bascule : elle appelle.
        commande = ("""
def cmd_close_stale():
    r = par_le_moteur("POST", "/bsi/claims/close-stale", {})
    if r is None:
        _fermer_stale_en_repli([])
""")
        ferme_par_id = ("""    db.execute(\"\"\"
        UPDATE claims SET status = 'closed' WHERE status = 'open' AND sess_id IN (%s)
    \"\"\", tuple(ids))
""")
        ferme_par_horloge = ("""    db.execute(\"\"\"
        UPDATE claims SET status = 'closed' WHERE status = 'open'
          AND TIMESTAMPDIFF(HOUR, opened_at, UTC_TIMESTAMP()) > 12
    \"\"\")
""")

        def route(update: str, select: str | None = None) -> str:
            """La porte du moteur, montee separement du repli.

            Les deux portes se degradent independamment — c est tout l objet de
            l extension du 16/09. Les monter separement est ce qui permet de le
            prouver, deux cas plus bas.
            """
            s = select or """    stale = brain_db.query(\"\"\"
        SELECT sess_id FROM claims WHERE status = 'open'
          AND TIMESTAMPDIFF(HOUR, COALESCE(expires_at, opened_at), UTC_TIMESTAMP()) > 12
    \"\"\")
"""
            return ("def bsi_claims_close_stale():\n" + s
                    + update.replace("db.execute", "brain_db.execute"))

        def monte(bloc_repli: str, bloc_route: str) -> None:
            bsi.write_text(entete + bloc_repli + commande + pied, encoding="utf-8")
            serveur.write_text(bloc_route, encoding="utf-8")

        monte(repli + ferme_par_id, route(ferme_par_id))
        garantie("close-stale / ferme sa liste",
                 joue("close_stale_ferme_sa_liste.py", base), 0)

        # Le defaut d origine, cote repli : l UPDATE decide tout seul.
        monte(repli + ferme_par_horloge, route(ferme_par_id))
        garantie("close-stale / deux criteres",
                 joue("close_stale_ferme_sa_liste.py", base), 1)

        # 🔴 Le meme defaut, mais cote ROUTE — le repli restant sain. C est
        # exactement ce que le controle d avant le 16/09 laissait passer : la
        # regle etait tenue a la porte qu il regardait, et pas a l autre.
        monte(repli + ferme_par_id, route(ferme_par_horloge))
        garantie("close-stale / la route seule degrade",
                 joue("close_stale_ferme_sa_liste.py", base), 1)

        # 🔴 Et la porte du moteur ABSENTE. Sans cette garantie, supprimer la
        # route ferait passer le controle au vert : zero porte fautive, parce
        # qu il ne reste qu une porte. Un temoin pris la ou la chose ne peut
        # pas exister compte zero sur zero.
        monte(repli + ferme_par_id, "def rien():\n    pass\n")
        garantie("close-stale / la route disparue",
                 joue("close_stale_ferme_sa_liste.py", base), 1)

        # L autre facon d « accorder » les deux requetes : degrader la BONNE.
        # Un controle qui ne verifierait que l UPDATE laisserait passer ca, et
        # on aurait deux requetes d accord sur un critere faux.
        select_degrade = repli.replace("COALESCE(expires_at, opened_at)", "opened_at")
        monte(select_degrade + ferme_par_id, route(ferme_par_id))
        garantie("close-stale / le SELECT degrade",
                 joue("close_stale_ferme_sa_liste.py", base), 1)

        # 🔴 La commande qui reprend du SQL : la bascule defaite en silence.
        # Elle reecrirait en direct ce que la route est censee ecrire, et les
        # deux portes resteraient pourtant impeccables chacune de son cote.
        bsi.write_text(entete + repli + ferme_par_id + """
def cmd_close_stale():
    db.execute("UPDATE claims SET status = 'closed'")
""" + pied, encoding="utf-8")
        serveur.write_text(route(ferme_par_id), encoding="utf-8")
        garantie("close-stale / la commande reprend du SQL",
                 joue("close_stale_ferme_sa_liste.py", base), 1)

        # Et le heredoc introuvable : le motif d extraction ne mord plus.
        bsi.write_text("#!/usr/bin/env bash\necho rien\n", encoding="utf-8")
        garantie("close-stale / heredoc absent",
                 joue("close_stale_ferme_sa_liste.py", base), 1)

    # ── Les chiffres de la doc — ───────────────────────────────────
    #
    # Un brain jetable a UN doc, dans un depot git (l'outil ne relit que les
    # fichiers suivis). `--sans-programme` : le README de myeline ne doit pas
    # decider du verdict d'un brain fabrique.
    if _outils_presents("chiffres_de_la_doc.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-chiffres-") as tmp:
            base = Path(tmp)
            spec = importlib.util.spec_from_file_location(
                "chiffres", OUTILS / "chiffres_de_la_doc.py")
            chiffres = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(chiffres)
            reel = chiffres.MESURES["core.lignes_test"](base)

            doc = base / "NOTE.md"
            doc.write_text(f"{reel} lignes<!-- mesure: core.lignes_test -->\n",
                           encoding="utf-8")
            git_init(base)
            garantie("chiffres / juste",
                     joue("chiffres_de_la_doc.py", base, "--sans-programme"), 0)

            doc.write_text(f"{reel - 5} lignes<!-- mesure: core.lignes_test -->\n",
                           encoding="utf-8")
            garantie("chiffres / faux",
                     joue("chiffres_de_la_doc.py", base, "--sans-programme"), 1)

            # Le correcteur : le même chiffre faux, remis juste par
            # `--ecrire` — puis le contrôle seul repasse au vert, sans que
            # personne ait édité la ligne.
            garantie("chiffres / --ecrire remet juste",
                     joue("chiffres_de_la_doc.py", base, "--sans-programme", "--ecrire"), 0)
            garantie("chiffres / … le doc porte la mesure",
                     0 if doc.read_text(encoding="utf-8")
                     == f"{reel} lignes<!-- mesure: core.lignes_test -->\n" else 1, 0)
            garantie("chiffres / … le contrôle repasse vert",
                     joue("chiffres_de_la_doc.py", base, "--sans-programme"), 0)

            doc.write_text("12 choses<!-- mesure: core.inventee -->\n", encoding="utf-8")
            garantie("chiffres / mesure inconnue",
                     joue("chiffres_de_la_doc.py", base, "--sans-programme"), 1)
            # Ce qui demande un choix reste rouge, et le doc n'est pas touché.
            garantie("chiffres / --ecrire, mesure inconnue",
                     joue("chiffres_de_la_doc.py", base, "--sans-programme", "--ecrire"), 1)
            garantie("chiffres / … le doc est intact",
                     0 if doc.read_text(encoding="utf-8")
                     == "12 choses<!-- mesure: core.inventee -->\n" else 1, 0)

            # Un depot que git ne sait pas lire : un ECHEC, pas une abstention.
            # Relu en PR : la premiere version rendait `SKIP`.
            # ⚠️ HORS de tout depot : un sous-dossier de `base` heriterait du git
            # parent, et le temoin ne prouverait rien — c'est ce que la premiere
            # version de ce test faisait.
            with tempfile.TemporaryDirectory(prefix="temoin-sans-git-") as ailleurs:
                sans_git = Path(ailleurs)
                (sans_git / "NOTE.md").write_text(
                    "3 lignes<!-- mesure: core.lignes_test -->\n", encoding="utf-8")
                garantie("chiffres / git illisible ⇒ rouge",
                         joue("chiffres_de_la_doc.py", sans_git, "--sans-programme"), 1)

            # Un marqueur d'EXEMPLE, faux, ne doit pas faire rougir.
            doc.write_text("Exemple : `3 lignes<!-- mesure: core.lignes_test -->`\n",
                           encoding="utf-8")
            garantie("chiffres / un exemple ne juge rien",
                     joue("chiffres_de_la_doc.py", base, "--sans-programme"), 0)
    else:
        print("  ⏭  Les chiffres de la doc / outil d'instance absent de ce brain")

    # ── Une vue n'est pas un oubli de versionner — ────────────────
    #
    # `agents/` déclaré `programme` avec `vue_de` : quand `noyau/agents/` existe,
    # il est une vue de liens, et il DOIT être ignoré par git. L'ancien contrôle
    # rougissait sur une vue ignorée (« déclaré versionné, gitignoré ») et ne
    # voyait pas une vue suivie.
    with tempfile.TemporaryDirectory(prefix="temoin-niveaux-vue-") as tmp:
        b = Path(tmp)
        (b / "NIVEAUX.yml").write_text(
            "entrees:\n  agents/:\n    niveau: programme\n"
            "    vue_de: [noyau/agents/, instance/agents/]\n  noyau/: programme\n",
            encoding="utf-8")
        (b / "noyau" / "agents").mkdir(parents=True)
        (b / "noyau" / "agents" / "coach.md").write_text("# coach\n", encoding="utf-8")
        (b / "agents").mkdir()
        (b / "agents" / "coach.md").symlink_to("../noyau/agents/coach.md")
        (b / ".gitignore").write_text("/agents/\n", encoding="utf-8")
        git_init(b)
        garantie("niveaux→git / une vue ignorée passe",
                 joue("niveaux_vs_git.py", b), 0)
        (b / ".gitignore").write_text("", encoding="utf-8")
        git_init(b)
        garantie("niveaux→git / une vue suivie rougit",
                 joue("niveaux_vs_git.py", b), 1)

    # ── Un brain servi par un programme installé à part — ─────────
    #
    # Le programme porte la marque `.cortex-programme` ; le brain n'en a que des
    # liens (la vue). Mesuré le 7/10 (`essai-separe --doctor`) : le lock rougissait
    # sur les liens de `agents/` (« jamais vus »), « niveaux vs git » sur chaque
    # entrée du programme (« déclaré versionné, gitignoré »). Le programme se juge
    # là où il vit — et une vraie dérive y rougit toujours.
    with tempfile.TemporaryDirectory(prefix="temoin-a-part-") as tmp:
        prog = brain_jetable(Path(tmp) / "programme")
        lock_pour(prog)
        (prog / "noyau" / "agents").mkdir(parents=True)
        for i in range(12):
            (prog / "noyau" / "agents" / f"a{i}.md").write_text(f"# a{i}\n", encoding="utf-8")
        (prog / "NIVEAUX.yml").write_text(
            "entrees:\n  noyau/: programme\n  contexts/: programme\n"
            "  projets/:\n    niveau: donnee\n    versionne: ici\n",
            encoding="utf-8")
        (prog / ".cortex-programme").touch()
        data = Path(tmp) / "MonBrain"
        (data / "agents").mkdir(parents=True)
        (data / "projets").mkdir()
        for nom in ("kernel.lock", "KERNEL.md", "brain-compose.yml", "brain-constitution.md",
                    "scripts", "noyau", "NIVEAUX.yml"):
            (data / nom).symlink_to(prog / nom)
        for i in range(12):
            (data / "agents" / f"a{i}.md").symlink_to(prog / "noyau" / "agents" / f"a{i}.md")
        (data / "agents" / "coach.md").symlink_to(prog / "agents" / "coach.md")
        (data / ".gitignore").write_text(
            "/agents/\n/kernel.lock\n/KERNEL.md\n/brain-compose.yml\n/brain-constitution.md\n"
            "/scripts\n/noyau\n/NIVEAUX.yml\n", encoding="utf-8")
        (data / "contexts").mkdir()
        (data / "contexts" / "x.yml").write_text("a: 1\n", encoding="utf-8")
        # Le dépôt d'un brain que `brain init` vient de créer : aucun commit, `git ls-files`
        # vide — le contrôle du lock retombe sur le disque, et les liens de la vue y sont.
        subprocess.run(["git", "init", "-q"], cwd=data, capture_output=True)
        garantie("à part / le lock juge le programme",
                 joue("derive_du_lock.py", data), 0)
        lock_pour(prog, version="0.9.0")
        garantie("à part / une dérive du programme rougit",
                 joue("derive_du_lock.py", data), 1)
        lock_pour(prog)
        shutil.rmtree(data / ".git")
        git_init(data)
        garantie("à part / niveaux→git : le programme est versionné ailleurs",
                 joue("niveaux_vs_git.py", data), 0)
        gi = (data / ".gitignore").read_text(encoding="utf-8")
        (data / ".gitignore").write_text(gi.replace("/noyau\n", ""), encoding="utf-8")
        shutil.rmtree(data / ".git")
        git_init(data)
        garantie("à part / niveaux→git : un lien vers le programme, suivi, rougit",
                 joue("niveaux_vs_git.py", data), 1)
        (data / ".gitignore").write_text(gi, encoding="utf-8")
        (data / ".gitignore").write_text(
            (data / ".gitignore").read_text(encoding="utf-8") + "/contexts/\n", encoding="utf-8")
        shutil.rmtree(data / ".git")      # un fichier déjà suivi ne se dit pas ignoré
        git_init(data)
        garantie("à part / niveaux→git : une vraie entrée ignorée rougit",
                 joue("niveaux_vs_git.py", data), 1)
        # La skill reliée fichier par fichier : `skills/brain/` est un dossier du brain (il
        # porte le lien des pages d'instance), chacun de ses fichiers un lien vers le
        # programme. Que des liens, ignoré : versionné ailleurs. Un fichier réel dedans ⇒
        # ce n'est plus une vue, l'entrée « programme » ignorée rougit.
        (data / ".gitignore").write_text(gi, encoding="utf-8")
        nv = (prog / "NIVEAUX.yml").read_text(encoding="utf-8")
        (prog / "NIVEAUX.yml").write_text(nv.replace("entrees:\n", "entrees:\n  skills/: programme\n"),
                                          encoding="utf-8")
        (prog / "skills" / "brain").mkdir(parents=True)
        (prog / "skills" / "brain" / "SKILL.md").write_text("# skill\n", encoding="utf-8")
        (data / "instance" / "skill").mkdir(parents=True)
        (data / "skills" / "brain").mkdir(parents=True)
        (data / "skills" / "brain" / "SKILL.md").symlink_to(prog / "skills" / "brain" / "SKILL.md")
        (data / "skills" / "brain" / "instance").symlink_to("../../instance/skill")
        (data / ".gitignore").write_text(gi + "/skills\n", encoding="utf-8")
        shutil.rmtree(data / ".git")
        git_init(data)
        garantie("à part / niveaux→git : la skill reliée fichier par fichier",
                 joue("niveaux_vs_git.py", data), 0)
        (data / "skills" / "brain" / "notes.md").write_text("à moi\n", encoding="utf-8")
        garantie("à part / niveaux→git : un fichier réel dans la skill reliée rougit",
                 joue("niveaux_vs_git.py", data), 1)
        (data / "skills" / "brain" / "notes.md").unlink()
        # Une DONNÉE qui ne porte que des liens vers le programme (`profil/` d'un brain neuf :
        # `specs/`, les modèles) reste une donnée — jugée comme telle, jamais comme le
        # programme (l'essai du paquet, 12/10).
        (prog / "NIVEAUX.yml").write_text(
            (prog / "NIVEAUX.yml").read_text(encoding="utf-8")
            + "  profil/:\n    niveau: donnee\n    versionne: ici\n", encoding="utf-8")
        (prog / "profil" / "specs").mkdir(parents=True)
        (data / "profil").mkdir()
        (data / "profil" / "specs").symlink_to(prog / "profil" / "specs")
        shutil.rmtree(data / ".git")
        git_init(data)
        garantie("à part / niveaux→git : une donnée faite de liens reste une donnée",
                 joue("niveaux_vs_git.py", data), 0)
        shutil.rmtree(data / "profil")
        (data / ".gitignore").write_text(gi, encoding="utf-8")

    # ── Le BSI d'avant BRAIN-042 — ────────────────────────────────
    #
    # Le premier cas est l'incident : l'etape 7 de session-orchestrator d'avant
    # la correction, recopiee. Un depot git (l'outil ne relit que les fichiers
    # suivis), sans `profil/` : un fork n'en a pas toujours, ce n'est pas rouge.
    with tempfile.TemporaryDirectory(prefix="temoin-bsi-v1-") as tmp:
        base = brain_jetable(Path(tmp))
        agent = base / "agents" / "session-orchestrator.md"
        agent.write_text(
            "7. BSI close claim\n"
            "   → Modifier claims/<sess-id>.yml : status: open → closed\n"
            "   git -C $BRAIN_ROOT add BRAIN-INDEX.md claims/<sess-id>.yml\n",
            encoding="utf-8")
        git_init(base)
        garantie("bsi-v1 / l'incident de l'etape 7",
                 joue("bsi_d_avant_042.py", base), 1)

        agent.write_text("`claims/` a disparu le 19/03. <!-- bsi-v1 -->\n"
                         "   → bash scripts/bsi-claim.sh close\n", encoding="utf-8")
        git_init(base)
        garantie("bsi-v1 / la citation declaree passe",
                 joue("bsi_d_avant_042.py", base), 0)

        # Un `agents/` qui est une VUE (ignorée par git, des liens vers
        # `noyau/agents/`) : l'incident, posé dans le noyau, rougit toujours.
        # Avec `ls-files agents/` seul, il n'était plus relu du tout.
        agent.unlink()
        (base / "noyau" / "agents").mkdir(parents=True, exist_ok=True)
        (base / "noyau" / "agents" / "session-orchestrator.md").write_text(
            "7. BSI close claim\n"
            "   → Modifier claims/<sess-id>.yml : status: open → closed\n", encoding="utf-8")
        agent.symlink_to("../noyau/agents/session-orchestrator.md")
        (base / ".gitignore").write_text("/agents/\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(base), "rm", "-rq", "--cached", "agents"], capture_output=True)
        git_init(base)
        garantie("bsi-v1 / l'incident dans le noyau d'une vue rougit",
                 joue("bsi_d_avant_042.py", base), 1)
        # Le brain jetable sert aux cas suivants : il est rendu tel qu'il était.
        agent.unlink()
        shutil.rmtree(base / "noyau")
        (base / ".gitignore").unlink()
        agent.write_text("`claims/` a disparu le 19/03. <!-- bsi-v1 -->\n", encoding="utf-8")
        git_init(base)

        # Hors de tout depot : un echec, pas une abstention.
        with tempfile.TemporaryDirectory(prefix="temoin-sans-git-") as ailleurs:
            garantie("bsi-v1 / git illisible ⇒ rouge",
                     joue("bsi_d_avant_042.py", Path(ailleurs)), 1)

        # La racine de `profil/` (27/09) : une procédure vivante qui reprend
        # l'ancien BSI rougit ; un instantané qui se DÉCLARE, non. Le cas est
        # celui de `multi-session-procedure.md`, recopié.
        profil = base / "profil"
        profil.mkdir()
        procedure = profil / "procedure.md"
        procedure.write_text("2. Écrire un signal dans BRAIN-INDEX.md ## Signals :\n",
                             encoding="utf-8")
        git_init(profil)
        garantie("bsi-v1 / une procédure de la racine de profil rougit",
                 joue("bsi_d_avant_042.py", base), 1)
        procedure.write_text("> ⚠️ **Instantané non maintenu — étiqueté.**\n"
                             "2. Écrire un signal dans BRAIN-INDEX.md ## Signals :\n",
                             encoding="utf-8")
        git_init(profil)
        garantie("bsi-v1 / un instantané déclaré passe",
                 joue("bsi_d_avant_042.py", base), 0)

    # ── Les rapports de clôture, toutes formes — ─────────────────
    #
    # Premier cas : l'incident, recopié — une fiche en titre close le 27/09,
    # avec sa section « Réalisé » et sans ligne « Clôture ». Le contrôle ne
    # cherchait que la forme en puce : il rendait vert, code 0.
    if _outils_presents("cloture_backlog.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-cloture-") as tmp:
            base = Path(tmp)
            backlog = base / "workspace" / "backlog" / "myeline" / "backlog.md"
            backlog.parent.mkdir(parents=True)
            exemptions = base / "workspace" / ".cloture-sans-rapport"
            rapport = "> **Clôture** — mesuré : 0 → 1 · tenu par : un contrôle\n"

            def cloture(texte: str, nommees: str = "") -> int:
                backlog.write_text(texte, encoding="utf-8")
                exemptions.write_text(nommees, encoding="utf-8")
                return joue("cloture_backlog.py", base)

            incident = ("### [MY" "-158] En cours de session, rien ne relève la boîte — 27/09 — ✅ livré le 27/09\n\n"
                        "#### Réalisé — 27/09\n\n- le hook relève la boîte\n")
            garantie("clôture / titre clos sans rapport",
                     cloture(incident), 1)
            garantie("clôture / titre clos avec rapport",
                     cloture(incident.replace("\n\n#### Réalisé", "\n\n" + rapport + "\n#### Réalisé")), 0)
            garantie("clôture / puce à deux emoji vue",
                     cloture("- 🔒 ✅ ~~**[MY" "-8] Corriger.**~~ — **soldé.**\n  texte\n"), 1)
            garantie("clôture / fiche nommée passe",
                     cloture(incident, "MY" "-158 close avant la liste nommée\n"), 0)
            # Une fiche POURVUE : seule la ligne d'exemption peut rougir ici. Avec
            # l'incident nu, le cas rougissait deux fois — et passait même si la
            # ligne fautive avait été ignorée en silence.
            pourvue = "### [MY" "-158] x — ✅\n" + rapport
            garantie("clôture / pourvue et liste vide passe",
                     cloture(pourvue), 0)
            garantie("clôture / ancien seuil numérique ⇒ rouge",
                     cloture(pourvue, "57\n"), 1)
            garantie("clôture / exemption sans raison ⇒ rouge",
                     cloture(pourvue, "MY" "-12\n"), 1)
            garantie("clôture / nommée et pourvue ⇒ rouge",
                     cloture(pourvue, "MY" "-158 raison\n"), 1)

            # Une fiche reprise se lit dans sa DERNIÈRE entrée, dans les deux sens.
            garantie("clôture / reprise rouverte ⇒ pas close",
                     cloture("- ✅ ~~**[MY" "-68] x**~~\n  texte\n\n## [MY" "-68] la suite\n\nrien de clos\n"), 0)
            garantie("clôture / reprise close sans rapport",
                     cloture("### [MY" "-54] x\n\n" + rapport + "\n### [MY" "-54] suite — ✅ soldé\n\ntexte\n"), 1)
            # La forme : « mesuré sur le runner (…) : » — le rapport de AB-32, complet, que le
            # contrôle comptait « sans rapport » faute de la chaîne `mesuré :`. Quelques mots
            # entre le champ et ses deux-points passent ; un champ absent rougit toujours.
            rapport = ("> **Clôture** — mesuré sur le runner (PR jetable #83, fermée) : la CI passait (✅) → rouge (❌)"
                    " · tenu par : l'étape de la CI\n")
            garantie("clôture / « mesuré sur … : » est un rapport",
                     cloture("### [MY" "-158] x — ✅\n\n" + rapport), 0)
            garantie("clôture / « tenu, ici, par : » n'est pas « tenu par » ⇒ rouge",
                     cloture("### [MY" "-158] x — ✅\n\n" + rapport.replace("tenu par :", "tenu, ici, par :")), 1)
            garantie("clôture / « tenu par la CI : » est un rapport",
                     cloture("### [MY" "-158] x — ✅\n\n" + rapport.replace("tenu par :", "tenu par la CI :")), 0)
            garantie("clôture / sans « tenu par » ⇒ rouge",
                     cloture("### [MY" "-158] x — ✅\n\n> **Clôture** — mesuré sur le runner : 0 → 1\n"), 1)
            garantie("clôture / « mesuré » sans ses deux-points ⇒ rouge",
                     cloture("### [MY" "-158] x — ✅\n\n> **Clôture** — mesuré 0 → 1 · tenu par : x\n"), 1)
            garantie("clôture / un « mesuré » trop loin de ses deux-points ⇒ rouge",
                     cloture("### [MY" "-158] x — ✅\n\n> **Clôture** — mesuré " + "mot " * 40
                             + ": 0 → 1 · tenu par : x\n"), 1)

            # Le rapport de la voisine ne couvre pas une fiche : c'est la frontière.
            garantie("clôture / le rapport voisin ne compte pas",
                     cloture("### [MY" "-58] x — ✅\n\ntexte\n\n- **[MY" "-86] voisine**\n" + rapport), 1)

            # ── La source retirée ROUGIT ─────────────────────────────
            # « Un outil qui lit un fichier disparu mesure zéro et passe au vert. »
            # `cloture_backlog` rendait « rien mesuré », code 0.
            if _outils_presents("backlog_issues.py", "cloture_backlog.py"):
                backlog.unlink()
                garantie("clôture / backlog retiré ⇒ rouge", joue("cloture_backlog.py", base), 1)
                garantie("issues / backlog retiré ⇒ rouge", joue("backlog_issues.py", base), 1)
                # … et une fiche ÉCLATÉE suffit à le nourrir : la bascule ne casse rien.
                (backlog.parent / "MY" "-158.md").write_text(pourvue, encoding="utf-8")
                exemptions.write_text("", encoding="utf-8")
                garantie("clôture / fiche éclatée seule, pourvue ⇒ vert",
                         joue("cloture_backlog.py", base), 0)
                backlog.write_text(pourvue, encoding="utf-8")
                garantie("clôture / une fiche dans deux sources ⇒ rouge",
                         joue("cloture_backlog.py", base), 1)
            else:
                print("  ⏭  La source retirée ROUGIT / outil d'instance absent de ce brain")
    else:
        print("  ⏭  Les rapports de clôture, toutes formes / outil d'instance absent de ce brain")

    # ── Tenir le backlog d'un geste — le palier a de BRAIN-079 ─────────────
    #
    # `kanban.py tenir` enchaîne index, clôtures, issues. Le cas qui compte :
    # une fiche close SANS preuve arrête tout AVANT la forge — sinon
    # `backlog_issues --apply` fermerait l'issue d'une clôture non prouvée.
    # La forge n'est jamais touchée ici (`--sans-forge`).
    if _outils_presents("kanban.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-kanban-") as tmp:
            base = Path(tmp)
            dossier = base / "workspace" / "backlog" / "myeline"
            dossier.mkdir(parents=True)
            (base / "workspace" / ".cloture-sans-rapport").write_text("", encoding="utf-8")
            tete = '---\nfiche: MY' '-1\norigine: "témoin"\n---\n\n'

            def tenir(*args: str) -> int:
                return subprocess.run([sys.executable, str(OUTILS / "kanban.py"), "tenir",
                                       "--brain", str(base), "--sans-forge", *args],
                                      capture_output=True).returncode

            (dossier / "MY" "-1.md").write_text(tete + "### [MY" "-1] Une fiche ouverte\n", encoding="utf-8")
            garantie("kanban / l'index absent se régénère", tenir(), 0)
            garantie("kanban / l'index est écrit", 0 if (dossier / "backlog.md").is_file() else 1, 0)
            (dossier / "MY" "-2.md").write_text(tete.replace("MY" "-1", "MY" "-2") + "### [MY" "-2] Une autre\n",
                                             encoding="utf-8")
            avant = (dossier / "backlog.md").read_bytes()
            garantie("kanban / à blanc, un index en retard rougit", tenir("--a-blanc"), 1)
            garantie("kanban / à blanc n'écrit rien",
                     0 if (dossier / "backlog.md").read_bytes() == avant else 1, 0)
            (dossier / "MY" "-1.md").write_text(tete + "### [MY" "-1] Une fiche close — ✅ livré le 29/09\n",
                                             encoding="utf-8")
            garantie("kanban / une clôture sans preuve arrête avant la forge", tenir(), 1)
            (dossier / "MY" "-1.md").write_text(
                tete + "### [MY" "-1] Une fiche close — ✅ livré le 29/09\n\n"
                "> **Clôture** — mesuré : 0 → 1 · tenu par : un contrôle\n", encoding="utf-8")
            garantie("kanban / une clôture prouvée passe", tenir(), 0)
    else:
        print("  ⏭  Tenir le backlog d'un geste / outil d'instance absent de ce brain")

    # ── La zone projet : un autre préfixe, lu dans la fiche projet — ─
    #
    # Les outils ne connaissaient que `MY-<n>`. Un projet déclare son préfixe
    # dans `projets/<slug>.md` ; les exemptions `MY` de la liste commune ne le
    # concernent pas ; un projet SANS préfixe ne se devine pas, il rougit.
    if _outils_presents("kanban.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-zone-projet-") as tmp:
            base = Path(tmp)
            (base / "projets").mkdir()
            (base / "projets" / "demo.md").write_text(
                "---\nname: demo\nprefixe: DX\npalier: a\n---\n\n# Demo\n", encoding="utf-8")
            (base / "projets" / "muet.md").write_text("---\nname: muet\n---\n\n# Muet\n",
                                                      encoding="utf-8")
            for slug in ("demo", "muet"):
                (base / "workspace" / "backlog" / slug).mkdir(parents=True)
            (base / "workspace" / ".cloture-sans-rapport").write_text(
                "MY" "-12 une exemption d'un autre projet\n", encoding="utf-8")
            demo = base / "workspace" / "backlog" / "demo"
            (demo / "DX-1.md").write_text('---\nfiche: DX-1\norigine: "témoin"\n---\n\n'
                                          "### [DX-1] Une fiche d'un autre projet\n", encoding="utf-8")
            (base / "workspace" / "backlog" / "muet" / "MU-1.md").write_text(
                "### [MU-1] Un projet sans préfixe déclaré\n", encoding="utf-8")

            def tenir_projet(slug: str) -> int:
                return subprocess.run([sys.executable, str(OUTILS / "kanban.py"), "tenir",
                                       "--brain", str(base), "--projet", slug, "--sans-forge"],
                                      capture_output=True).returncode

            garantie("zone projet / un préfixe déclaré se tient", tenir_projet("demo"), 0)
            garantie("zone projet / son index nomme ses fiches",
                     int("[DX-1](DX-1.md)" in (demo / "backlog.md").read_text(encoding="utf-8")), 1)
            (demo / "DX-1.md").write_text('---\nfiche: DX-1\norigine: "témoin"\n---\n\n'
                                          "### [DX-1] Close — ✅ livré le 29/09\n", encoding="utf-8")
            garantie("zone projet / une clôture sans preuve rougit, sous son préfixe",
                     tenir_projet("demo"), 1)
            (demo / "DX-1.md").write_text('---\nfiche: DX-1\norigine: "témoin"\n---\n\n'
                                          "### [DX-1] Close — ✅ livré le 29/09\n\n"
                                          "> **Clôture** — mesuré : 0 → 1 · tenu par : rien\n",
                                          encoding="utf-8")
            garantie("zone projet / l'exemption MY ne se dit pas périmée ici", tenir_projet("demo"), 0)
            garantie("zone projet / sans `prefixe:`, rien ne se devine", tenir_projet("muet"), 1)
    else:
        print("  ⏭  La zone projet : un autre préfixe, lu dans la fich / outil d'instance absent de ce brain")

    # ── La clé `discord:` d'une fiche projet : où sa liste se publie ───────
    #
    # `discord: {<serveur>: tout | [<PREFIXE>-n, …]}`, pas de clé = non publié.
    # Chaque refus se juge au code de sortie ET à son MOTIF dans la sortie : le
    # code seul ne dit pas quelle règle a refusé. Mesuré : la règle « pas du
    # préfixe » cassée, `[XY-1]` rougissait encore — par « absente de la liste ».
    # Les formes et les motifs sont écrits ici, pas repris de la table de
    # l'auto-épreuve (`CAS_DISCORD`) : si cette table se vidait et qu'une règle
    # cassait, l'auto-épreuve passerait, et la garantie de cette règle tomberait.
    # YAML 1.1 lit `On:` `True` et `no` `False` — la forme écrite n'est pas la valeur lue.
    with tempfile.TemporaryDirectory(prefix="temoin-discord-") as tmp:
        base = Path(tmp)
        (base / "projets").mkdir()
        (base / "workspace" / "backlog" / "diffuse").mkdir(parents=True)
        (base / "workspace" / "backlog" / "diffuse" / "DI-1.md").write_text(
            "### [DI-1] Une fiche publiée\n", encoding="utf-8")
        fiche = base / "projets" / "diffuse.md"

        def publier(bloc: str, motif: str | None = None) -> int:
            """Le code de sortie de la zone ; -1 si le motif attendu n'est pas nommé."""
            fiche.write_text("---\nname: diffuse\ntype: projet\nstatus: dev\nprefixe: DI\n"
                             + bloc + "---\n\n# Diffuse\n", encoding="utf-8")
            r = subprocess.run([sys.executable, str(OUTILS / "zone_projet.py"), "--brain", str(base)],
                               capture_output=True, text=True)
            return r.returncode if motif is None or motif in r.stdout else -1

        garantie("discord / sans clé, la zone tient", publier(""), 0)
        garantie("discord / la clé déclarée tient",
                 publier("discord:\n  Un-serveur: tout\n  Autre: [DI-1]\n"), 0)
        garantie("discord / pas une table ⇒ rouge, nommé",
                 publier("discord: tout\n", "attend une table"), 1)
        garantie("discord / un serveur `On:` ⇒ rouge, nommé",
                 publier("discord:\n  On: tout\n", "n'est pas du texte"), 1)
        garantie("discord / un serveur `scope` ⇒ rouge, nommé",
                 publier("discord:\n  scope: tout\n", "un serveur nommé « scope »"), 1)
        garantie("discord / `no` ⇒ rouge, nommé",
                 publier("discord:\n  Un-serveur: no\n", "ni `tout` ni une liste"), 1)
        garantie("discord / un autre préfixe ⇒ rouge, nommé",
                 publier("discord:\n  Un-serveur: [XY-1]\n", "pas du préfixe DI"), 1)
        garantie("discord / une fiche absente ⇒ rouge, nommé",
                 publier("discord:\n  Un-serveur: [DI-2]\n", "absente de workspace/backlog/diffuse/"), 1)

    # ── `--tous` : chaque liste, pas seulement `myeline` — ───────
    #
    # Le doctor ne jugeait l'index et les clôtures que de `myeline` : sept listes
    # portées, une seule regardée. Un brain jetable porte `myeline`, sain, et un
    # second projet en défaut. L'appel d'avant (`--projet myeline`) reste vert —
    # c'est l'angle mort ; `--tous` rougit.
    if _outils_presents("index_backlog.py", "cloture_backlog.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-tous-") as tmp:
            base = Path(tmp)
            (base / "projets").mkdir()
            for slug, pre in (("myeline", "MY"), ("demo", "DX")):
                (base / "projets" / f"{slug}.md").write_text(
                    f"---\nname: {slug}\nprefixe: {pre}\n---\n", encoding="utf-8")
                (base / "workspace" / "backlog" / slug).mkdir(parents=True)
            (base / "workspace" / "backlog" / "myeline" / ("MY" "-1.md")).write_text(
                "### [MY" "-1] Close — ✅ livré le 1/10\n\n> **Clôture** — mesuré : x · tenu par : y\n",
                encoding="utf-8")
            demo = base / "workspace" / "backlog" / "demo" / "DX-1.md"
            demo.write_text("### [DX-1] Ouverte\n", encoding="utf-8")
            joue("index_backlog.py", base, "--tous", "--ecrire")
            garantie("tous / les index écrits tiennent", joue("index_backlog.py", base, "--tous", "--check"), 0)
            demo.write_text("### [DX-1] Close — ✅ livré le 1/10\n", encoding="utf-8")
            garantie("tous / l'appel d'avant ne voit pas l'autre liste (index)",
                     joue("index_backlog.py", base, "--projet", "myeline", "--check"), 0)
            garantie("tous / l'index de l'autre liste rougit",
                     joue("index_backlog.py", base, "--tous", "--check"), 1)
            garantie("tous / l'appel d'avant ne voit pas l'autre liste (clôtures)",
                     joue("cloture_backlog.py", base, "--projet", "myeline"), 0)
            garantie("tous / une clôture sans rapport dans l'autre liste rougit",
                     joue("cloture_backlog.py", base, "--tous"), 1)
    else:
        print("  ⏭  `--tous`, chaque liste / outil d'instance absent de ce brain")

    # ── Les doublons de projets — §5 ─────────────────────────────
    #
    # Né dans le générateur du menu d'une instance ; il mesure le brain. Le
    # premier cas est le motif réel : une fiche COPIÉE puis renommée, qui garde
    # le dépôt et le `name:` de l'autre.
    with tempfile.TemporaryDirectory(prefix="temoin-doublons-") as tmp:
        base = Path(tmp)
        (base / "projets").mkdir()
        (base / "projets" / "mon-api.md").write_text(
            "---\nname: mon-api\nrepo: forge.exemple/moi/mon-api\nstatus: dev\n---\n", encoding="utf-8")
        (base / "projets" / "outil-cli.md").write_text(
            "---\nname: outil-cli\nstatus: dev\n---\n", encoding="utf-8")
        (base / "projets" / "outil-web.md").write_text(
            "---\nname: outil-web\nstatus: dev\n---\n", encoding="utf-8")
        garantie("doublons / des fiches distinctes et une famille passent",
                 joue("doublons_de_projets.py", base), 0)
        (base / "projets" / "api-v2.md").write_text(
            "---\nname: mon-api\nrepo: https://forge.exemple/moi/mon-api.git\nstatus: dev\n---\n",
            encoding="utf-8")
        garantie("doublons / une fiche copiée puis renommée rougit",
                 joue("doublons_de_projets.py", base), 1)

    # ── La naissance d'un projet, d'un geste ─────────────────────
    #
    # Un brain jetable qui porte les deux gabarits (copiés du brain jugé) et pas
    # de forge : le dépôt ne se vérifie pas, le reste oui. À blanc n'écrit rien ;
    # un slug ou un préfixe déjà pris refuse AVANT d'écrire.
    # Le gabarit de liste est celui du brain jugé : un fork ne le reçoit pas
    # (`projet.py` est un outil d'instance). Sans lui, ce bloc s'abstient — en
    # le disant, et SANS la ligne `SKIP`, qui ferait passer tout ce contrôle
    # pour abstenu aux yeux du doctor.
    if _outils_presents("projet.py"):
        gabarit_de_liste = VRAI_BRAIN / "workspace" / "backlog" / "_template" / "vision.md"
        if not gabarit_de_liste.is_file():
            print("  ⏭  naissance / pas de gabarit de liste (workspace/backlog/_template/) dans ce brain")
        else:
            with tempfile.TemporaryDirectory(prefix="temoin-naissance-") as tmp:
                base = Path(tmp)
                (base / "projets").mkdir()
                (base / "workspace" / "backlog" / "_template").mkdir(parents=True)
                (base / "projets" / "_template.md").write_text(
                    (VRAI_BRAIN / "projets" / "_template.md").read_text(encoding="utf-8"), encoding="utf-8")
                (base / "workspace" / "backlog" / "_template" / "vision.md").write_text(
                    (VRAI_BRAIN / "workspace" / "backlog" / "_template" / "vision.md").read_text(encoding="utf-8"),
                    encoding="utf-8")
                (base / "projets" / "ancien.md").write_text("---\nname: ancien\ntype: projet\nstatus: dev\nprefixe: AN\n---\n",
                                                            encoding="utf-8")

                def naitre(*args: str) -> int:
                    return subprocess.run([sys.executable, str(OUTILS / "projet.py"), "nouveau",
                                           *args, "--brain", str(base)], capture_output=True).returncode

                garantie("naissance / à blanc répond", naitre("neuf", "--prefixe", "NE"), 0)
                garantie("naissance / à blanc n'écrit rien",
                         int((base / "projets" / "neuf.md").exists()), 0)
                garantie("naissance / un préfixe déjà pris refuse", naitre("neuf", "--prefixe", "AN"), 1)
                garantie("naissance / un slug mal formé refuse", naitre("Neuf_Projet"), 1)
                garantie("naissance / elle crée, et la zone tient",
                         naitre("neuf", "--prefixe", "NE", "--ecrire"), 0)
                garantie("naissance / la fiche porte son préfixe",
                         int("prefixe: NE" in (base / "projets" / "neuf.md").read_text(encoding="utf-8")), 1)
                garantie("naissance / le dossier de liste existe",
                         int((base / "workspace" / "backlog" / "neuf" / "vision.md").is_file()), 1)
                garantie("naissance / un slug déjà pris refuse", naitre("neuf", "--ecrire"), 1)
    else:
        print("  ⏭  La naissance d'un projet, d'un geste / outil d'instance absent de ce brain")

    # ── La mort d'un projet, d'un geste ──────────────────────────
    #
    # Règle 4 du 29/09 : `archived` gèle la liste. Un brain jetable porte un
    # projet vivant, une fiche ouverte et une close. L'archivage met l'ouverte en
    # pause en AJOUTANT une entrée, ne touche pas la close, et la zone tient.
    if _outils_presents("projet.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-mort-") as tmp:
            base = Path(tmp)
            (base / "projets").mkdir()
            liste = base / "workspace" / "backlog" / "vivant"
            liste.mkdir(parents=True)
            (base / "projets" / "vivant.md").write_text(
                "---\nname: vivant\ntype: projet\nstatus: dev\nprefixe: VI\npalier: a\n---\n\n# Vivant\n",
                encoding="utf-8")
            (liste / "VI-1.md").write_text("### [VI-1] Une fiche ouverte\n\nSon texte.\n",
                                          encoding="utf-8")
            close = ("### [VI-2] Une fiche close — ✅ livré le 1/10\n\n"
                     "> **Clôture** — mesuré : x · tenu par : y\n")
            (liste / "VI-2.md").write_text(close, encoding="utf-8")

            def mourir(*args: str) -> int:
                return subprocess.run([sys.executable, str(OUTILS / "projet.py"), "archiver",
                                       *args, "--brain", str(base)], capture_output=True).returncode

            def statut() -> str:
                return (base / "projets" / "vivant.md").read_text(encoding="utf-8")

            garantie("mort / à blanc répond", mourir("vivant"), 0)
            garantie("mort / à blanc n'écrit rien", int("status: dev" in statut()), 1)
            garantie("mort / un projet sans fiche refuse", mourir("fantome", "--ecrire"), 1)
            garantie("mort / elle archive, et la zone tient", mourir("vivant", "--ecrire"), 0)
            garantie("mort / la fiche projet dit archived", int("status: archived" in statut()), 1)
            garantie("mort / l'ouverte passe en pause",
                     int("⏸️ projet archivé" in (liste / "VI-1.md").read_text(encoding="utf-8")), 1)
            garantie("mort / l'ouverte garde son texte",
                     int("Son texte." in (liste / "VI-1.md").read_text(encoding="utf-8")), 1)
            garantie("mort / la close n'est pas touchée",
                     int((liste / "VI-2.md").read_text(encoding="utf-8") == close), 1)
            garantie("mort / déjà archivé refuse", mourir("vivant", "--ecrire"), 1)
            # Le contrôle de la zone voit ce qu'archiver répare : la même liste,
            # rouverte à la main sous un projet archivé, rougit.
            (liste / "VI-3.md").write_text("### [VI-3] Rouverte à la main\n", encoding="utf-8")
            garantie("mort / une fiche ouverte sous un projet archivé rougit la zone",
                     joue("zone_projet.py", base), 1)
    else:
        print("  ⏭  La mort d'un projet, d'un geste / outil d'instance absent de ce brain")

    # ── L'éclatement et son index — ───────────────────────────────
    #
    # Un backlog jetable qui porte les formes vraies : une puce close, un titre
    # ouvert dont un bloc de code contient un `#` (l'incident du 27/09), et du
    # récit entre les deux. L'éclatement ne doit RIEN perdre.
    if _outils_presents("eclater_backlog.py", "index_backlog.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-eclater-") as tmp:
            base = Path(tmp)
            dossier = base / "workspace" / "backlog" / "myeline"
            dossier.mkdir(parents=True)
            monolithe = ("# Myéline — Backlog\n\n## J-2 — Le CORE\n\n"
                         "- ✅ ~~**[MY" "-4] Câbler la primitive d'écriture.**~~ — soldé\n"
                         "  une mesure qui ne doit pas se perdre en chemin\n\n"
                         "## Émergé le 03/09 — un récit daté\n\n"
                         "Un paragraphe de récit, qui n'appartient à aucune fiche.\n\n"
                         "### [MY" "-148] Le garde de zone s'est éteint\n\n```\n"
                         "#   pre-commit  → refuse une écriture hors de la zone\n```\n\n"
                         "#### La suite de la fiche, après le bloc de code\n")
            (dossier / "backlog.md").write_text(monolithe, encoding="utf-8")
            garantie("index / monolithe ⇒ abstention",
                     joue("index_backlog.py", base, "--check"), 0)
            garantie("éclater / écrit", joue("eclater_backlog.py", base, "--ecrire"), 0)
            corpus = "\n".join(p.read_text(encoding="utf-8") for p in dossier.glob("*.md"))
            perdues = [l for l in monolithe.splitlines() if l.strip() and l not in corpus]
            garantie("éclater / aucune ligne perdue", len(perdues), 0)
            garantie("éclater / la fiche garde son bloc de code",
                     int("après le bloc de code" in (dossier / "MY" "-148.md").read_text(encoding="utf-8")), 1)
            garantie("index / à jour après l'éclatement",
                     joue("index_backlog.py", base, "--check"), 0)
            # Le lien vers `chronique.md` ne s'écrit que si elle existe — il
            # était écrit dans tous les index : 5 liens morts le 1/10.
            index = dossier / "backlog.md"
            (dossier / "chronique.md").rename(dossier / "chronique.bak")
            joue("index_backlog.py", base, "--ecrire")
            garantie("index / sans chronique, aucun lien vers elle",
                     int("](chronique.md)" in index.read_text(encoding="utf-8")), 0)
            (dossier / "chronique.bak").rename(dossier / "chronique.md")
            joue("index_backlog.py", base, "--ecrire")
            garantie("index / avec chronique, le lien",
                     int("](chronique.md)" in index.read_text(encoding="utf-8")), 1)
            fiche = dossier / "MY" "-148.md"
            fiche.write_text(fiche.read_text(encoding="utf-8").replace(
                "### [MY" "-148] Le garde", "### [MY" "-148] ✅ Le garde"), encoding="utf-8")
            garantie("index / fiche changée, index pas régénéré ⇒ rouge",
                     joue("index_backlog.py", base, "--check"), 1)
            garantie("éclater / ne se rejoue pas", joue("eclater_backlog.py", base, "--ecrire"), 1)
    else:
        print("  ⏭  L'éclatement et son index / outil d'instance absent de ce brain")

    # ── L'index des décisions se génère depuis les ADR — ───────────
    #
    # Écrit à la main, il s'était arrêté à 052 quand le répertoire allait à 079,
    # et disait « actives » trois ADR remplacées. Le cas qui compte : deux
    # fichiers portent le numéro 033 (`033` et `033a`) — les deux doivent sortir.
    if _outils_presents("index_decisions.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-decisions-") as tmp:
            base = Path(tmp)
            garantie("décisions / sans satellite profil ⇒ abstention",
                     joue("index_decisions.py", base, "--check"), 0)
            dossier = base / "profil" / "decisions"
            dossier.mkdir(parents=True)
            adr = lambda nom, corps: (dossier / nom).write_text(corps, encoding="utf-8")
            adr("BRAIN-033-langue.md", "---\nstatus: accepted\ndate: 2026-03-18\n---\n\n# BRAIN-033 — Langue\n")
            adr("BRAIN-033a-zones.md", "---\nstatus: accepted\ndate: 2026-03-18\ntitle: Zones\n---\n")
            adr("BRAIN-022-open-core.md", "---\nstatus: superseded\nsuperseded_by: BRAIN-072\ndate: 2026-03-17\n---\n# Open-core\n")
            index = dossier / "README.md"
            index.write_text("# decisions\n\n| 001 | écrit à la main |\n", encoding="utf-8")
            garantie("décisions / sans marqueurs ⇒ refus d'écrire",
                     joue("index_decisions.py", base, "--ecrire"), 2)
            index.write_text("# decisions\n\n<!-- index:debut (généré par myeline/tools/index_decisions.py "
                             "— ne pas éditer à la main) -->\n<!-- index:fin -->\n\nnote à la main\n", encoding="utf-8")
            garantie("décisions / table vide ⇒ rouge", joue("index_decisions.py", base, "--check"), 1)
            garantie("décisions / écrit", joue("index_decisions.py", base, "--ecrire"), 0)
            rendu = index.read_text(encoding="utf-8")
            garantie("décisions / 033 ET 033a sortent",
                     int("[033](BRAIN-033-langue.md)" in rendu and "[033a](BRAIN-033a-zones.md)" in rendu), 1)
            garantie("décisions / une remplacée dit par qui", int("superseded → BRAIN-072" in rendu), 1)
            garantie("décisions / la note à la main survit", int("note à la main" in rendu), 1)
            garantie("décisions / à jour après écriture", joue("index_decisions.py", base, "--check"), 0)
            adr("BRAIN-033a-zones.md", "---\nstatus: superseded\ndate: 2026-03-18\ntitle: Zones\n---\n")
            garantie("décisions / statut changé, index pas régénéré ⇒ rouge",
                     joue("index_decisions.py", base, "--check"), 1)
    else:
        print("  ⏭  L'index des décisions se génère depuis les ADR / outil d'instance absent de ce brain")

    # ── Le doctor lit UNE clé de MYSECRETS, sans jamais l'exécuter ─────────
    #
    # « fondation du CORE » a besoin du jeton owner, que la session ne voit pas.
    # Tranché par l'owner le 30/09 : le doctor le lit lui-même. Le piège : un
    # `source` exécuterait chaque ligne — une valeur en `$(…)` tournerait.
    spec = importlib.util.spec_from_file_location("doctor_temoin", OUTILS / "brain_doctor.py")
    doctor = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(doctor)
    with tempfile.TemporaryDirectory(prefix="temoin-jeton-") as tmp:
        base = Path(tmp)
        garantie("jeton / sans MYSECRETS ⇒ rien",
                 int(doctor.cle_de_mysecrets(base, "BRAIN_TOKEN_OWNER") is None), 1)
        (base / "brain-secrets").mkdir()
        piege = base / "EXECUTE"
        (base / "brain-secrets" / "MYSECRETS").write_text(
            "# BRAIN_TOKEN_OWNER=commentaire-pas-la-valeur\n"
            f"PIEGE=$(touch {piege})\n"
            'export BRAIN_TOKEN_OWNER="valeur-de-temoin"\n'
            "AUTRE=autre\n", encoding="utf-8")
        garantie("jeton / la clé, sans export ni guillemets",
                 int(doctor.cle_de_mysecrets(base, "BRAIN_TOKEN_OWNER") == "valeur-de-temoin"), 1)
        garantie("jeton / le fichier n'est jamais exécuté", int(piege.exists()), 0)
        garantie("jeton / une clé absente ⇒ rien",
                 int(doctor.cle_de_mysecrets(base, "INEXISTANTE") is None), 1)

    # ── Le daemon survit à une base injoignable — ─────────────────
    #
    # L'incident du 27/09, recopié : au redémarrage du PC, `brain-watch-local`
    # a interrogé Dolt dans la seconde où il démarrait, et `set -euo pipefail`
    # l'a tué sur `n=$(… | tail -1)` — avant la ligne qui devait « ne rien
    # conclure ». Ici, la vraie base est rendue injoignable par un port mort :
    # rien ne peut l'atteindre, ni en lecture ni en écriture. Le daemon doit
    # être ENCORE VIVANT quand le délai le coupe (124), pas mort de lui-même.
    # La branche du correctif s'éprouve par `TEMOIN_DAEMON` ; par défaut, le vrai.
    daemon = Path(os.environ.get("TEMOIN_DAEMON") or
                  VRAI_BRAIN / "scripts" / "brain-watch-local.sh")
    if daemon.exists():
        with tempfile.TemporaryDirectory(prefix="temoin-daemon-") as tmp:
            env = {**os.environ, "BRAIN_DOLT_PORT": "1", "BRAIN_WATCH_POLL": "1",
                   "BRAIN_WATCH_SILENCE": "1", "XDG_STATE_HOME": tmp}
            r = subprocess.run(["timeout", "6", "bash", str(daemon)],
                               capture_output=True, text=True, env=env)
            garantie("daemon / base injoignable ⇒ il survit", r.returncode, 124)

    # ── Les hooks git : installés par l'installateur, sages dans un worktree ─
    #   
    #
    # Un dépôt jetable fait des VRAIS scripts du brain. L'identité de session
    # est retirée et le moteur pointé sur un port mort : ni `touch`, ni synchro
    # ne peuvent atteindre la vraie base. Les incidents du 27/09 : un commit en
    # worktree créait un `brain.db` et synchronisait sur place ; une fusion en
    # avance rapide ne synchronisait rien.
    # `TEMOIN_SCRIPTS` éprouve une autre version des scripts — une branche, ou
    # celle d'avant le correctif pour voir le témoin tomber.
    scripts_vrais = Path(os.environ.get("TEMOIN_SCRIPTS") or
                         VRAI_BRAIN / "scripts")
    if (scripts_vrais / "install-brain-hooks.sh").exists():
        with tempfile.TemporaryDirectory(prefix="temoin-hooks-") as tmp:
            principal, arbre = Path(tmp) / "main", Path(tmp) / "wt"
            (principal / "brain-engine").mkdir(parents=True)
            (principal / "handoffs").mkdir()
            shutil.copytree(scripts_vrais, principal / "scripts",
                            ignore=shutil.ignore_patterns("__pycache__", "archive"))
            shutil.copy(VRAI_BRAIN / "KERNEL.md",
                        principal / "KERNEL.md")
            (principal / "handoffs" / "a.md").write_text("x\n", encoding="utf-8")
            # Le worktree doit avoir un brain-engine/ : c'est là que l'ancien
            # post-commit synchronisait, et écrivait son journal.
            (principal / "brain-engine" / "LISEZ-MOI").write_text("témoin\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
            env.update(BRAIN_PORT="1", BRAIN_DOLT_PORT="1")

            def git(*a, cwd=principal):
                return subprocess.run(["git", *a], cwd=cwd, env=env,
                                      capture_output=True, text=True).returncode

            git("init", "-q", "-b", "main")
            git("config", "user.email", "t@t"); git("config", "user.name", "t")
            git("add", "-A"); git("commit", "-q", "--no-verify", "-m", "scribe: init")
            installer = ["bash", "scripts/install-brain-hooks.sh"]
            subprocess.run(installer, cwd=principal, env=env, capture_output=True)
            cinq = ("pre-commit", "commit-msg", "post-commit", "post-merge", "post-rewrite")
            garantie("hooks / l'installateur écrit les cinq",
                     sum((principal / ".git" / "hooks" / h).is_file() for h in cinq), 5)
            garantie("hooks / --check les voit",
                     subprocess.run(installer + ["--check"], cwd=principal, env=env, capture_output=True).returncode, 0)
            git("worktree", "add", "-q", "-b", "pr", str(arbre))
            (arbre / "handoffs" / "a.md").write_text("y\n", encoding="utf-8")
            git("commit", "-qam", "scribe: dans le worktree", cwd=arbre)
            journal = principal / "brain-engine" / "sync.log"
            garantie("hooks / un commit en worktree ne synchronise pas sur place",
                     int((arbre / "brain-engine" / "sync.log").exists()), 0)
            garantie("hooks / … ni dans le principal",
                     int(journal.exists()), 0)
            git("merge", "-q", "--ff-only", "pr")
            garantie("hooks / une fusion en avance rapide synchronise",
                     int(journal.exists()), 1)
            # `git diff HEAD~1` seul compare au DISQUE : un handoff modifié et
            # non commité — celui d'une autre session — déclenchait la synchro
            # pour un commit qui n'en touchait aucun.
            journal.unlink()
            (principal / "handoffs" / "a.md").write_text("en cours\n", encoding="utf-8")
            (principal / "autre.txt").write_text("z\n", encoding="utf-8")
            git("add", "autre.txt"); git("commit", "-q", "-m", "scribe: autre chose")
            garantie("hooks / un handoff non commité ne déclenche rien",
                     int(journal.exists()), 0)
            git("checkout", "-q", "--", "handoffs/a.md")
            # Avec `pull.rebase=true`, un `pull` DIVERGENT rebase : ni post-merge
            # ni post-commit ne voient l'amont. Le handoff d'une PR fusionnée
            # sur la forge restait hors de la base.
            amont, voisin = Path(tmp) / "amont.git", Path(tmp) / "voisin"
            subprocess.run(["git", "clone", "-q", "--bare", str(principal), str(amont)],
                           env=env, capture_output=True)
            git("remote", "add", "origin", str(amont)); git("fetch", "-q", "origin")
            git("branch", "-q", "-u", "origin/main"); git("config", "pull.rebase", "true")
            subprocess.run(["git", "clone", "-q", str(amont), str(voisin)], env=env, capture_output=True)
            (voisin / "handoffs" / "b.md").write_text("de la forge\n", encoding="utf-8")
            for c in (["config", "user.email", "t@t"], ["config", "user.name", "t"],
                      ["add", "handoffs/b.md"], ["commit", "-q", "--no-verify", "-m", "scribe: b"],
                      ["push", "-q"]):
                git(*c, cwd=voisin)
            (principal / "autre.txt").write_text("zz\n", encoding="utf-8")
            git("commit", "-qam", "scribe: local")
            if journal.exists():
                journal.unlink()
            git("pull", "-q")
            garantie("hooks / le pull divergent a bien rebasé",
                     int((principal / "handoffs" / "b.md").exists()), 1)
            garantie("hooks / un pull divergent synchronise l'amont",
                     int(journal.exists()), 1)
            (principal / ".git" / "hooks" / "commit-msg").unlink()
            garantie("hooks / un hook manquant ⇒ --check rouge",
                     subprocess.run(installer + ["--check"], cwd=principal, env=env,
                                    capture_output=True).returncode, 1)
            # Le jetable n'a pas de base : le garde y est aveugle, et le contrôle
            # doit le DIRE — même quand les hooks sont en place.
            subprocess.run(installer, cwd=principal, env=env, capture_output=True)
            # Seulement là où il y a un garde de zone : un fork ne le reçoit pas,
            # et `hooks_installes` dit alors, à juste titre, qu'il n'y a rien à
            # joindre.
            if (VRAI_BRAIN / "scripts" / "hooks" / "pre-commit-zone").is_file():
                garantie("hooks / garde aveugle ⇒ contrôle rouge",
                         joue("hooks_installes.py", principal), 1)
            else:
                print("  ⏭  hooks / garde aveugle : pas de garde de zone dans ce brain")

    # ── Les jetons du moteur en service — ───────────────────────────
    #
    # Le juge est pur : on lui donne ce que systemd a dû charger et les NOMS reçus.
    # Le cas rouge est le danger de la fiche ; le cas « absent et facultatif » est
    # le laptop réel, qu'un premier jet jugeait « ouvert » à tort (2/10).
    if _outils_presents("jetons_en_service.py"):
        import importlib.util as _iu
        _spec = _iu.spec_from_file_location("jetons_en_service", OUTILS / "jetons_en_service.py")
        _j = _iu.module_from_spec(_spec)
        _spec.loader.exec_module(_j)
        garantie("jetons / MYSECRETS chargé, jeton reçu",
                 0 if _j.juger("brain-engine-local.service", True, {"BRAIN_TOKEN_OWNER"})[0] == "ok" else 1, 0)
        garantie("jetons / MYSECRETS présent, jeton absent : rouge",
                 1 if _j.juger("brain-engine-local.service", True, {"PATH"})[0] == "rouge" else 0, 1)
        garantie("jetons / le MCP se contente de BRAIN_TOKEN",
                 0 if _j.juger("brain-mcp.service", True, {"BRAIN_TOKEN"})[0] == "ok" else 1, 0)
    else:
        print("  ⏭  Les jetons du moteur en service / outil d'instance absent de ce brain")
    # ── Une abstention dit sa cause — ───────────────────────────────
    sys.path.insert(0, str(OUTILS.parent))
    from core.tests import pourquoi_abstenue as _pourquoi
    _p = _pourquoi(ModuleNotFoundError("No module named 'pymysql'", name="pymysql"))
    garantie("abstention / un module absent n'est pas un service injoignable",
             0 if ("pymysql" in _p and "injoignable" not in _p) else 1, 0)
    garantie("abstention / une connexion refusée, elle, est injoignable",
             0 if "injoignable" in _pourquoi(ConnectionRefusedError(111, "refused")) else 1, 0)
    garantie("abstention / une autre erreur se dit telle quelle, sans accuser le service",
             0 if _pourquoi(ValueError("syntaxe SQL")).startswith("ValueError : syntaxe SQL") else 1, 0)
    # L'essai du contrat ne part pas : sauté chez un fork — qui porte un dossier `tools/` à lui —,
    # lancé, donc rouge, si le dépôt du CORE le perd.
    from core.tests import non_livre as _non_livre
    with tempfile.TemporaryDirectory(prefix="temoin-non-livre-") as _d:
        _r = Path(_d)
        (_r / "tools").mkdir()
        (_r / "core").mkdir()
        garantie("core / l'essai du contrat se saute chez un fork",
                 0 if _non_livre("test_contrat.py", _r) else 1, 0)
        garantie("core / un autre essai perdu ne se saute pas",
                 1 if _non_livre("test_bsi.py", _r) else 0, 0)
        (_r / "tools" / "brain_doctor.py").write_text("")
        garantie("core / l'essai du contrat perdu dans le dépôt du CORE ne se saute pas",
                 1 if _non_livre("test_contrat.py", _r) else 0, 0)
    # Les autres garanties des jetons, écrites après celles de l'abstention :
    # même condition.
    if _outils_presents("jetons_en_service.py"):
        garantie("jetons / facultatif et absent (le laptop) : pas rouge",
                 0 if _j.juger("brain-engine.service", False, set())[0] == "info" else 1, 0)
        # `%h` : le chemin d'une unité tel que systemd le lit, pas tel qu'il est écrit.
        import tempfile as _tf
        with _tf.TemporaryDirectory() as _h:
            _home = Path(_h)
            (_home / "brain-secrets").mkdir()
            (_home / "brain-secrets" / "MYSECRETS").write_text("")
            # Facultatif ET présent : seul un %h vraiment résolu le voit (l'obligatoire
            # serait vu même non résolu — la prudence de la règle ; il ne prouve rien ici).
            garantie("jetons / %h résolu : le fichier facultatif présent est vu",
                     0 if _j.charge_mysecrets(["EnvironmentFile=-%h/brain-secrets/MYSECRETS"], _home) else 1, 0)
            garantie("jetons / facultatif et absent, avec %h : pas chargé",
                     0 if not _j.charge_mysecrets(["EnvironmentFile=-%h/autre/MYSECRETS"], _home) else 1, 0)
            garantie("jetons / spécificateur inconnu, obligatoire : on ne s'en contente pas",
                     0 if _j.charge_mysecrets(["EnvironmentFile=/run/%U/MYSECRETS"], _home) else 1, 0)
    else:
        print("  ⏭  jetons (suite) / outil d'instance absent de ce brain")

    # ── Ce qui partirait au gabarit : le rendu, jugé — ──────────────
    #
    # Le contrôle juge le RENDU de la synchro ; la synchro elle-même (le rendu,
    # le retrait des étiquettes, le filet avant le push) a ses témoins dans la
    # suite du moteur (`TestSyncTemplate`). Ici, des rendus fabriqués. Les
    # motifs sont construits à l'exécution : ce fichier ne doit pas les porter.
    if _outils_presents("marqueurs_distribuables.py"):
        renvoi = "MY" + "-2"
        chemin = "/home" + "/quelquun/x"                 # construit : ce fichier part au gabarit
        with tempfile.TemporaryDirectory(prefix="temoin-rendu-") as tmp:
            rendu = Path(tmp)
            (rendu / "agents").mkdir()
            (rendu / "agents" / "propre.md").write_text("rien à dire\n", encoding="utf-8")

            def juge() -> int:
                return subprocess.run([sys.executable, str(OUTILS / "marqueurs_distribuables.py"),
                                       "--rendu", str(rendu)], capture_output=True).returncode

            garantie("gabarit / un rendu propre passe", juge(), 0)
            (rendu / "agents" / "a.md").write_text(f"comme avant {renvoi}\n", encoding="utf-8")
            garantie("gabarit / un renvoi dans la phrase refuse", juge(), 1)
            (rendu / "agents" / "a.md").unlink()
            (rendu / "brain-engine").mkdir()
            (rendu / "brain-engine" / "db.py").write_text(f"# voir {chemin}\n", encoding="utf-8")
            garantie("gabarit / un chemin machine dans brain-engine refuse", juge(), 1)
            # Le domaine vient du contrôle lui-même : écrit ici, il partirait avec cet essai.
            domaine = re.search(r"\+\\\.([a-z]+)\\\.com", (OUTILS / "marqueurs_distribuables.py").read_text())
            (rendu / "brain-engine" / "db.py").write_text(
                f"# voir https://demo.{domaine.group(1) if domaine else 'motif-absent'}.com\n", encoding="utf-8")
            garantie("gabarit / un sous-domaine de l'instance refuse", juge(), 1)
            (rendu / "brain-engine" / "db.py").unlink()
            (rendu / "brain-compose.yml").write_text(f"notes: {chemin}\n", encoding="utf-8")
            garantie("gabarit / une exclusion nommée reste exclue", juge(), 0)
            (rendu / "brain-compose.yml").unlink()

            # Les NOMS de l'instance (2/10) : le cas est l'incident — un test qui
            # nommait un projet de l'owner, vu seulement par la synchro de la v2.4.3.
            # Hors du rendu : la liste ne part pas, et elle se jugerait elle-même.
            ailleurs = tempfile.TemporaryDirectory(prefix="temoin-noms-")
            liste = Path(ailleurs.name) / "noms.txt"
            liste.write_text("# les noms de l'instance\nprojet-temoin\n", encoding="utf-8")

            def juge_noms(avec_liste=True):
                args = ["--rendu", str(rendu)] + (["--liste", str(liste)] if avec_liste else [])
                return subprocess.run([sys.executable, str(OUTILS / "marqueurs_distribuables.py"), *args],
                                      capture_output=True).returncode

            (rendu / "brain-engine" / "test_x.py").write_text("f('vie/Projet-Temoin.md')\n", encoding="utf-8")
            garantie("gabarit / un nom de l'instance refuse, casse comprise", juge_noms(), 1)
            garantie("gabarit / sans liste, les noms s'abstiennent", juge_noms(False), 0)
            liste.write_text("# les noms\nprojet-temoin\n!mon-outil\n", encoding="utf-8")
            (rendu / "brain-engine" / "test_x.py").write_text("une exception s'écrit !mon-outil\n", encoding="utf-8")
            garantie("gabarit / une exception de la liste n'est pas un motif", juge_noms(), 0)

            # Avec `--brain`, les noms viennent du module du brain : un projet absent de la liste
            # rougit, et un brain sans aucun nom à dériver ne passe pas au vert.
            faux = Path(ailleurs.name) / "brain"
            (faux / "scripts" / "lib").mkdir(parents=True)
            (faux / "scripts" / "sync-template.sh").write_text(
                'mkdir -p "$2" && echo "comme dans derive-api" > "$2/x.md" && echo "aucun marqueur d\'instance"\n')
            (faux / "marqueurs-instance.txt").write_text("projet-temoin\n", encoding="utf-8")

            def juge_brain(module: str) -> int:
                (faux / "scripts" / "lib" / "noms_instance.py").write_text(module, encoding="utf-8")
                return subprocess.run([sys.executable, str(OUTILS / "marqueurs_distribuables.py"),
                                       "--brain", str(faux)], capture_output=True).returncode
            cherche = "def motifs(b): return 0\ndef fautes(l, m): return "
            garantie("gabarit / un nom dérivé par le brain refuse", juge_brain(cherche + "'derive-api' in l\n"), 1)
            garantie("gabarit / rien trouvé par le brain passe", juge_brain(cherche + "[]\n"), 0)
            (faux / "scripts" / "sync-template.sh").write_text(
                'mkdir -p "$2" && echo x > "$2/derive-api.md" && echo "aucun marqueur d\'instance"\n')
            garantie("gabarit / un nom dans le NOM d'un fichier refuse", juge_brain(cherche + "'derive-api' in l\n"), 1)
            (faux / "scripts" / "sync-template.sh").write_text(
                'mkdir -p "$2" && echo x > "$2/x.md" && echo "aucun marqueur d\'instance" && exit 1\n')
            garantie("gabarit / une synchro qui refuse n'est pas un rendu propre", juge_brain(cherche + "[]\n"), 1)
            (faux / "scripts" / "sync-template.sh").write_text(
                'mkdir -p "$2" && echo x > "$2/x.md" && echo "aucun marqueur d\'instance"\n')
            garantie("gabarit / des noms qu'on ne peut pas dériver refusent",
                     juge_brain("def motifs(b): raise RuntimeError('aucune fiche')\n"), 1)
            (rendu / "brain-engine" / "test_x.py").unlink()
            (rendu / "LICENSE.md").write_text("Copyright projet-temoin\n", encoding="utf-8")
            garantie("gabarit / LICENSE.md reste exclu des noms", juge_noms(), 0)
            ailleurs.cleanup()
    else:
        print("  ⏭  Ce qui partirait au gabarit : le rendu, jugé / outil d'instance absent de ce brain")

    # ── La doc du gabarit dit-elle vrai ? — ─────────────────────────
    #
    # Les règles vivent dans le brain (`scripts/docs-verite.py`) : le contrôle
    # ne les copie pas. Le témoin prend donc le brain de la machine — et
    # s'abstient, en le disant, tant que ce brain ne porte pas les scripts.
    if _outils_presents("doc_du_gabarit.py"):
        brain_outils = Path(os.environ.get("BRAIN_TEMOIN", Path.home() / "Dev" / "Brain"))
        if (brain_outils / "scripts" / "docs-verite.py").is_file():
            with tempfile.TemporaryDirectory(prefix="temoin-doc-") as tmp:
                g = Path(tmp)
                for rel, contenu in {"agents/debug.md": "# debug\n",
                                     "contexts/session-work.yml": "session_type: work\n",
                                     "docs/page.md": "```\nbrain boot work/mon-site\n```\n"}.items():
                    (g / rel).parent.mkdir(parents=True, exist_ok=True)
                    (g / rel).write_text(contenu, encoding="utf-8")

                def juge_doc() -> int:
                    return subprocess.run([sys.executable, str(OUTILS / "doc_du_gabarit.py"),
                                           "--rendu", str(g), "--outils", str(brain_outils)],
                                          capture_output=True).returncode

                garantie("doc / une page vraie passe", juge_doc(), 0)
                # L'incident, mot pour mot : une ligne de la doc publiée en v2.2.1.
                # Tel qu'il était publié : dans un bloc de code. `docs-verite` ne juge
                # `brain boot` qu'en code — en prose, « tape brain boot puis… » n'est
                # pas une commande (brain, relecture du 28/09).
                (g / "docs" / "page.md").write_text("```\nbrain boot mode debug/mon-projet\n```\n", encoding="utf-8")
                garantie("doc / un boot d'avant les sessions V2 refuse", juge_doc(), 1)
        else:
            print("  ⏭  doc / les scripts de doc ne sont pas dans le brain de la machine")
    else:
        print("  ⏭  La doc du gabarit dit-elle vrai ? / outil d'instance absent de ce brain")

    # ── Un rendu sans sa base ne juge pas la doc — ──────────────────
    #
    # Sans le gabarit publié (`brain-template/`, ou `GABARIT_DEPOT`), la synchro
    # rend quand même — en le disant sur stderr — et le juge accusait la doc de
    # 21 « affirmations fausses », toutes à tort (6/10, depuis un worktree).
    # Hermétique : un brain jetable dont les trois scripts sont des bouchons —
    # ni le vrai brain, ni un vrai rendu.
    if _outils_presents("doc_du_gabarit.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-doc-sans-base-") as tmp:
            b = Path(tmp).resolve()
            (b / "scripts").mkdir()
            avertir = 'echo "⚠️  $BASE introuvable — rendu SANS les fichiers propres au gabarit" >&2\n'

            def bouchons(partiel: bool, verite: int, generer: int, rendu: int = 0) -> None:
                # `rendu` non nul : la synchro s'arrête AVANT de juger la doc (pas
                # de marqueur DOC_JUGEE) — la garde « le gabarit se rend ».
                fin = 'echo "LA DOC DU GABARIT DIT FAUX"\nexit 0\n' if rendu == 0 else f'exit {rendu}\n'
                (b / "scripts" / "sync-template.sh").write_text(
                    '#!/bin/bash\n[ "$1" = "--rendre" ] || exit 2\nmkdir -p "$2"\n'
                    f'BASE="{b}/brain-template"\n' + (avertir if partiel else "") + fin,
                    encoding="utf-8")
                (b / "scripts" / "docs-verite.py").write_text(
                    f'print("✗ 21 affirmation(s) fausse(s) sur 21 pages")\nraise SystemExit({verite})\n',
                    encoding="utf-8")
                (b / "scripts" / "docs-generer.py").write_text(
                    f'raise SystemExit({generer})\n', encoding="utf-8")

            def juge_sans_base() -> tuple[int, str]:
                r = subprocess.run([sys.executable, str(OUTILS / "doc_du_gabarit.py"), "--brain", str(b)],
                                   capture_output=True, text=True,
                                   env={k: v for k, v in os.environ.items() if k != "GABARIT_DEPOT"})
                return r.returncode, r.stdout + r.stderr

            bouchons(partiel=True, verite=1, generer=0)
            code, sortie = juge_sans_base()
            # L'abstention, telle que le doctor la lit : une ligne SKIP, sortie 0 —
            # et qui nomme la base attendue et `GABARIT_DEPOT`, sans rien accuser.
            dit = any(l.strip().startswith("SKIP") and "rendu sans la base publiée — rien de jugé" in l
                      and f"{b}/brain-template" in l and "GABARIT_DEPOT" in l
                      for l in sortie.splitlines())
            garantie("doc / un rendu sans sa base ne juge pas",
                     code if dit and "affirmation" not in sortie else 1, 0)
            bouchons(partiel=False, verite=1, generer=0)
            garantie("doc / un rendu complet qui ment refuse", juge_sans_base()[0], 1)
            bouchons(partiel=True, verite=1, generer=1)
            garantie("doc / docs en retard rougit même sans base", juge_sans_base()[0], 1)
            # La garde d'avant (28/09) passe d'abord : un rendu arrêté avant le
            # jugement reste rouge, base ou pas — l'abstention ne l'avale pas.
            bouchons(partiel=True, verite=0, generer=0, rendu=1)
            garantie("doc / un rendu arrêté rougit même sans base", juge_sans_base()[0], 1)

        # Le texte que l'outil guette est celui que la synchro ÉCRIT : reformulé d'un
        # côté seulement, la détection se tairait, et l'outil recommencerait à accuser
        # à tort — sans qu'aucun témoin ne bouge (les bouchons portent le texte de
        # l'outil). Lu dans le vrai `sync-template.sh`.
        code = avertissement_suivi(VRAI_BRAIN)
        if code is None:
            print("  ⏭  doc / l'avertissement suivi : sync-template.sh absent du vrai brain — rien à comparer")
        else:
            garantie("doc / l'avertissement de la synchro est celui guetté", code, 0)

    # ── Le wiki dit-il vrai ? — ─────────────────────────────────────
    #
    # Mêmes règles que la doc, jugées sur le wiki (`--wiki`), plus le CHANGELOG
    # généré. Un brain jetable : le compose, un contexte, les deux scripts du
    # brain de la machine — et une page. Le juge aveugle est le cas qui compte :
    # un `docs-verite` qui dit toujours vrai doit faire rougir le contrôle, pas
    # le rendre vert.
    if _outils_presents("wiki_juste.py"):
        if all((brain_outils / "scripts" / s).is_file() for s in ("docs-verite.py", "wiki-changelog.py")):
            with tempfile.TemporaryDirectory(prefix="temoin-wiki-") as tmp:
                b = Path(tmp)
                for rel, contenu in {"agents/debug.md": "# debug\n",
                                     "contexts/session-work.yml": "session_type: work\n",
                                     "brain-compose.yml": 'version: "1.0.0"\nchangelog:\n'
                                                          '  - version: "1.0.0"\n    date: "2026-09-29"\n'
                                                          '    notes: "premiere"\n',
                                     "wiki/Home.md": "[Guide](guide)\n\n`brain boot work/mon-site`\n",
                                     "wiki/guide.md": "# Guide\n",
                                     # le CHANGELOG généré y renvoie
                                     "wiki/versioning.md": "# Versions\n"}.items():
                    (b / rel).parent.mkdir(parents=True, exist_ok=True)
                    (b / rel).write_text(contenu, encoding="utf-8")
                (b / "scripts").mkdir()
                for script in ("docs-verite.py", "wiki-changelog.py"):
                    shutil.copy(brain_outils / "scripts" / script, b / "scripts" / script)
                subprocess.run([sys.executable, str(b / "scripts" / "wiki-changelog.py"),
                                "--brain", str(b), "--ecrire"], capture_output=True)

                def juge_wiki() -> int:
                    return subprocess.run([sys.executable, str(OUTILS / "wiki_juste.py"),
                                           "--brain", str(b)], capture_output=True).returncode

                garantie("wiki / un wiki vrai passe", juge_wiki(), 0)
                # L'incident du 29/09 : la syntaxe de boot d'avant les sessions V2,
                # dans une page du wiki.
                (b / "wiki" / "guide.md").write_text("```\nbrain boot mode work\n```\n", encoding="utf-8")
                garantie("wiki / un boot d'avant les sessions V2 refuse", juge_wiki(), 1)
                (b / "wiki" / "guide.md").write_text("# Guide\n", encoding="utf-8")
                with open(b / "brain-compose.yml", "a", encoding="utf-8") as f:
                    f.write('  - version: "1.0.1"\n    date: "2026-09-30"\n    notes: "suite"\n')
                garantie("wiki / un CHANGELOG en retard refuse", juge_wiki(), 1)
                subprocess.run([sys.executable, str(b / "scripts" / "wiki-changelog.py"),
                                "--brain", str(b), "--ecrire"], capture_output=True)
                (b / "scripts" / "docs-verite.py").write_text(
                    "import sys\nprint('rien de faux')\nsys.exit(0)\n", encoding="utf-8")
                garantie("wiki / un juge aveugle refuse, il ne rend pas un vert", juge_wiki(), 1)
        else:
            print("  ⏭  wiki / docs-verite.py ou wiki-changelog.py absent du brain de la machine")
    else:
        print("  ⏭  Le wiki dit-il vrai ? / outil d'instance absent de ce brain")

    # ── Les pages d'instance de la skill disent-elles vrai ? — ──────
    #
    # Même jugement que le wiki, sur `skills/brain/instance/*.md`, contre le
    # brain lui-même. Un brain jetable : un agent, un contexte, le compose,
    # `docs-verite.py` du brain de la machine — et une page d'instance. Le juge
    # aveugle est le cas qui compte : il doit faire rougir le contrôle.
    if _outils_presents("skill_instance_juste.py"):
        if (brain_outils / "scripts" / "docs-verite.py").is_file():
            with tempfile.TemporaryDirectory(prefix="temoin-skill-instance-") as tmp:
                b = Path(tmp)
                for rel, contenu in {"agents/debug.md": "# debug\n",
                                     "contexts/session-work.yml": "session_type: work\n",
                                     "brain-compose.yml": 'version: "1.0.0"\n',
                                     "runbooks/publier.md": "# Publier\n"}.items():
                    (b / rel).parent.mkdir(parents=True, exist_ok=True)
                    (b / rel).write_text(contenu, encoding="utf-8")
                (b / "scripts").mkdir()
                shutil.copy(brain_outils / "scripts" / "docs-verite.py", b / "scripts" / "docs-verite.py")

                def juge_instance() -> subprocess.CompletedProcess:
                    return subprocess.run([sys.executable, str(OUTILS / "skill_instance_juste.py"),
                                           "--brain", str(b)], capture_output=True, text=True)

                r = juge_instance()
                garantie("instance / sans skills/brain/instance/ : SKIP, sortie 0",
                         r.returncode if r.stdout.startswith("SKIP") else 1, 0)
                page = b / "skills" / "brain" / "instance" / "outils.md"
                page.parent.mkdir(parents=True)
                page.write_text("# Outils\n\n`runbooks/publier.md` fait foi.\n", encoding="utf-8")
                garantie("instance / une page vraie passe", juge_instance().returncode, 0)
                # L'incident du 29/09 : une page d'instance qui nomme un fichier
                # déplacé. Le contrôle rougit ET nomme la page et le chemin.
                page.write_text("# Outils\n\n`runbooks/publier-le-gabarit.md` fait foi.\n",
                                encoding="utf-8")
                r = juge_instance()
                nomme = ("skills/brain/instance/outils.md" in r.stdout
                         and "runbooks/publier-le-gabarit.md" in r.stdout)
                garantie("instance / un chemin disparu refuse, page et chemin nommés",
                         r.returncode if nomme else 0, 1)
                page.write_text("# Outils\n\n`runbooks/publier.md` fait foi.\n", encoding="utf-8")
                (b / "scripts" / "docs-verite.py").write_text(
                    "import sys\nprint('rien de faux')\nsys.exit(0)\n", encoding="utf-8")
                garantie("instance / un juge aveugle refuse, il ne rend pas un vert",
                         juge_instance().returncode, 1)
                # Un juge qui rougit sur tout sans dire QUOI : sortie 1, mais ni page ni
                # chemin. C'est l'auto-épreuve qui doit le refuser — sinon le rouge du
                # contrôle ne désignerait rien à corriger.
                (b / "scripts" / "docs-verite.py").write_text(
                    "import sys\nprint('faux')\nsys.exit(1)\n", encoding="utf-8")
                r = juge_instance()
                garantie("instance / un juge qui ne nomme rien tombe à l'auto-épreuve",
                         r.returncode if "PAS vue" in r.stdout else 0, 1)
        else:
            print("  ⏭  instance / docs-verite.py absent du brain de la machine")
    else:
        print("  ⏭  Les pages d'instance de la skill disent-elles vrai / outil d'instance absent de ce brain")

    # ── Le rattachement : ni les venvs, et les sources des hooks — ─
    #
    # Un script appelé SEULEMENT depuis un venv n'est rattaché à rien : les
    # venvs portaient ~9 200 fichiers relus pour chaque script (561 s). Et un
    # script appelé SEULEMENT par une source de hook versionnée est un automate :
    # depuis que les hooks installés ne sont que des lanceurs, leur corps vit
    # dans scripts/hooks/, sans extension — l'ancien corpus ne le lisait pas.
    # ⚠️ Les noms se CONSTRUISENT : écrits en entier, ils apparaîtraient dans ce
    # fichier même — et `tools/` est la zone « outil » du contrôle. La première
    # version se rattachait ainsi à elle-même, et passait dans les deux sens.
    venv_seul = "seul-dans-" + "le-venv.sh"
    par_hook = "appele-par-" + "un-hook.sh"
    with tempfile.TemporaryDirectory(prefix="temoin-rattachement-") as tmp:
        base = Path(tmp)
        (base / "scripts" / "hooks").mkdir(parents=True)
        (base / "agents").mkdir()
        (base / "brain-engine" / ".venv" / "lib").mkdir(parents=True)
        (base / ".git" / "hooks").mkdir(parents=True)
        (base / "scripts" / venv_seul).write_text("#!/bin/bash\necho x\n")
        (base / "brain-engine" / ".venv" / "lib" / "outil.py").write_text(
            f'import subprocess\nsubprocess.run(["bash", "scripts/{venv_seul}"])\n')
        garantie("rattachement / un appel depuis un venv ne rattache pas",
                 joue("rattachement_scripts.py", base), 1)
        (base / "scripts" / venv_seul).unlink()
        (base / "scripts" / par_hook).write_text("#!/bin/bash\necho x\n")
        (base / "scripts" / "hooks" / "post-merge").write_text(
            f'#!/usr/bin/env bash\nbash "$BRAIN_MAIN/scripts/{par_hook}" --quiet\n')
        garantie("rattachement / une source de hook rattache",
                 joue("rattachement_scripts.py", base), 0)
        # Sans `crontab` sur la machine : aucune ligne de cron, pas un plantage. Le PATH
        # ne mène qu'à un dossier qui ne porte que l'interpréteur — le dossier de
        # l'interpréteur lui-même (`/usr/bin`) porte aussi `crontab`, et le témoin passait
        # sur l'ancien code. Mesuré le 8/10 sur le laptop.
        seul = base / "bin-sans-cron"
        seul.mkdir()
        (seul / "python3").symlink_to(sys.executable)
        sans_cron = {**os.environ, "PATH": str(seul)}
        r = subprocess.run([sys.executable, str(OUTILS / "rattachement_scripts.py"),
                            "--brain", str(base)], capture_output=True, text=True,
                           env=sans_cron)
        garantie("rattachement / sans crontab, il juge encore",
                 r.returncode if "Traceback" not in r.stderr else 99, 0)

    # ── Le rattachement connaît les verbes — ─────────────────────────
    #
    # Un script que seul `brain <verbe>` lance n'est appelé par aucun fichier du
    # corpus : l'aiguillage `scripts/brain` n'a pas de suffixe, et la déclaration
    # d'instance est un `.yml` hors des zones. Il était « orphelin » — et le doctor
    # rougissait sur un verbe. La déclaration se lit par la bibliothèque de la
    # commande (`commandes_instance.py`), copiée du vrai brain : sans elle, la
    # section s'abstient en le disant.
    lib_verbes = VRAI_BRAIN / "scripts" / "lib" / "commandes_instance.py"
    if lib_verbes.is_file():
        par_instance = "declare-par-" + "l-instance.sh"
        par_aiguillage = "lance-par-" + "l-aiguillage.py"
        with tempfile.TemporaryDirectory(prefix="temoin-verbes-") as tmp:
            base = Path(tmp)
            (base / "scripts" / "lib").mkdir(parents=True)
            (base / "agents").mkdir()
            (base / "instance").mkdir()
            (base / "scripts" / "lib" / "commandes_instance.py").write_bytes(lib_verbes.read_bytes())
            (base / "scripts" / par_instance).write_text("#!/bin/bash\necho x\n")
            (base / "instance" / "commandes.yml").write_text(
                f"verbes:\n  essai:\n    script: scripts/{par_instance}\n    aide: \"un essai\"\n")

            def liste(cat: str) -> str:
                return subprocess.run([sys.executable, str(OUTILS / "rattachement_scripts.py"),
                                       "--brain", str(base), "--liste", cat],
                                      capture_output=True, text=True).stdout

            garantie("rattachement / un verbe d'instance n'est pas un orphelin",
                     joue("rattachement_scripts.py", base), 0)
            garantie("rattachement / il se range parmi les verbes",
                     0 if par_instance in liste("verbe") else 1, 0)
            (base / "scripts" / par_aiguillage).write_text("print('x')\n")
            (base / "scripts" / "brain").write_text(
                '#!/usr/bin/env bash\n_ici="$(dirname "$0")"\ncase "$1" in\n'
                f'  essai2) shift; exec python3 "$_ici/{par_aiguillage}" "$@" ;;\nesac\n')
            garantie("rattachement / un verbe de l'aiguillage est un verbe",
                     0 if par_aiguillage in liste("verbe") else 1, 0)
            # Le verbe passe d'abord : un agent qui l'appelle aussi n'en refait pas
            # un « candidat sous-commande » — il en a déjà une.
            (base / "agents" / "forgeron.md").write_text(
                f"Lancer :\n\n    python3 scripts/{par_aiguillage}\n")
            garantie("rattachement / un verbe qu'un agent appelle reste un verbe",
                     0 if par_aiguillage in liste("verbe") else 1, 0)
            # Une déclaration illisible ne déclare rien : le script redevient
            # orphelin, et le contrôle le dit — il ne se tait pas.
            (base / "instance" / "commandes.yml").write_text("verbes: [illisible\n")
            garantie("rattachement / une déclaration illisible ne blanchit rien",
                     joue("rattachement_scripts.py", base), 1)
    else:
        print("  ⏭  rattachement / verbe — commandes_instance.py absent du brain donné")

    # ── Le TTL des claims suit leur type — ──────────────────────────
    #
    # Une base SQLite jetable, le vrai `db.py` dirigé vers elle, les VRAIS
    # manifestes du brain. Le premier cas est l'incident : un claim `pilote`
    # ouvert à 4 h, le défaut, au lieu de ses 12.
    vrai_ttl = VRAI_BRAIN
    if (vrai_ttl / "brain-engine" / "schema.sql").exists():
        import sqlite3
        with tempfile.TemporaryDirectory(prefix="temoin-ttl-") as tmp:
            chemin = Path(tmp) / "brain.db"
            with sqlite3.connect(chemin) as cx:
                cx.executescript((vrai_ttl / "brain-engine" / "schema.sql").read_text(encoding="utf-8"))
                cx.execute("INSERT INTO claims (sess_id, type, scope, status, opened_at, ttl_hours) "
                           "VALUES ('sess-20260925-pilote-temoin', 'pilote', 'pilote/x', 'open', "
                           "'2026-09-25 10:00:00', 4)")
            env_ttl = {**os.environ, "BRAIN_DB_BACKEND": "sqlite", "BRAIN_DB_PATH": str(chemin)}

            def ttl() -> int:
                return subprocess.run(
                    [python_du_brain(vrai_ttl), str(OUTILS / "ttl_des_claims.py"), "--brain", str(vrai_ttl)],
                    capture_output=True, text=True, env=env_ttl).returncode

            garantie("ttl / l'incident : un pilote ouvert à 4 h", ttl(), 1)
            with sqlite3.connect(chemin) as cx:
                cx.execute("UPDATE claims SET ttl_hours = 12")
            garantie("ttl / le même à 12 h passe", ttl(), 0)
            with sqlite3.connect(chemin) as cx:
                cx.execute("UPDATE claims SET ttl_hours = 4, status = 'closed'")
            garantie("ttl / un claim FERMÉ n'est pas jugé", ttl(), 0)

    # ── La base a quitté ce que le schéma retire — ────────────────
    #
    # Le contrôle du doctor joue `schema-retraits.sh --check` du brain : 1 tant qu'une
    # table retirée reste, vide ou pleine. Une base SQLite jetable, depuis le `schema.sql`
    # du vrai brain, le vrai script dirigé vers elle par l'environnement.
    retraits = VRAI_BRAIN / "scripts" / "schema-retraits.sh"
    if retraits.exists() and "--check" in retraits.read_text(encoding="utf-8"):
        import sqlite3
        with tempfile.TemporaryDirectory(prefix="temoin-retraits-") as tmp:
            chemin = Path(tmp) / "brain.db"
            with sqlite3.connect(chemin) as cx:
                cx.executescript((VRAI_BRAIN / "brain-engine" / "schema.sql").read_text(encoding="utf-8"))
            env_r = {**os.environ, "BRAIN_DB_BACKEND": "sqlite", "BRAIN_DB_PATH": str(chemin)}

            def check() -> int:
                return subprocess.run(["bash", str(retraits), "--check"], capture_output=True,
                                      text=True, env=env_r).returncode

            garantie("schéma retiré / une base propre passe", check(), 0)
            with sqlite3.connect(chemin) as cx:
                cx.execute("CREATE TABLE todo_items (id INTEGER PRIMARY KEY, x TEXT)")
            garantie("schéma retiré / une table retirée reste", check(), 1)
            with sqlite3.connect(chemin) as cx:
                cx.execute("INSERT INTO todo_items (x) VALUES ('la donnée de l''instance')")
            garantie("schéma retiré / une table retirée pleine reste", check(), 1)

    # ── L'archivage a tourne — ────────────────────────────────────
    #
    # Une base SQLite jetable, creee depuis le `schema.sql` du vrai brain, et
    # le vrai `db.py` dirige vers elle par l'environnement. Un claim ferme
    # ancien reste en table vivante : c'est l'incident des trois dimanches.
    vrai = VRAI_BRAIN
    if (vrai / "brain-engine" / "schema.sql").exists():
        import sqlite3
        with tempfile.TemporaryDirectory(prefix="temoin-archivage-") as tmp:
            chemin = Path(tmp) / "brain.db"
            with sqlite3.connect(chemin) as cx:
                cx.executescript((vrai / "brain-engine" / "schema.sql").read_text(encoding="utf-8"))
            env = {**os.environ, "BRAIN_DB_BACKEND": "sqlite", "BRAIN_DB_PATH": str(chemin)}

            def archivage() -> int:
                return subprocess.run(
                    [python_du_brain(vrai), str(OUTILS / "archivage_a_tourne.py"), "--brain", str(vrai)],
                    capture_output=True, text=True, env=env).returncode

            garantie("archivage / base a jour", archivage(), 0)
            with sqlite3.connect(chemin) as cx:
                cx.execute("INSERT INTO claims (sess_id, type, scope, status, opened_at, closed_at) "
                           "VALUES ('sess-20260801-1000-temoin', 'work', 'x', 'closed', "
                           "'2026-08-01 10:00:00', '2026-08-01 11:00:00')")
            garantie("archivage / un claim ferme reste au-dela de 37 j", archivage(), 1)

    # ── L'instantané a tourné — ──────────────────────────────────
    #
    # Un brain jetable : le script présent, l'état écrit comme il l'écrit, avec
    # les repères de CETTE machine. Le premier cas rouge est l'incident : un
    # passage refusé par les règles de branche.
    if _outils_presents("instantane_a_tourne.py"):
        import time as _time
        with tempfile.TemporaryDirectory(prefix="temoin-instantane-") as tmp:
            b = Path(tmp)
            (b / "scripts").mkdir()
            (b / "brain-engine").mkdir()
            demarrage = next(int(l.split()[1]) for l in Path("/proc/stat").read_text().splitlines()
                             if l.startswith("btime "))

            def instantane(resultat=None, recul_s=0) -> int:
                if resultat:
                    (b / "brain-engine" / ".instantane-dolt").write_text(
                        f"tentative=2026-10-04 09:48:12\nresultat={resultat}\nerreur=code 1\n"
                        f"demarrage={demarrage}\neveil={int(_time.monotonic()) - recul_s}\n",
                        encoding="utf-8")
                return subprocess.run(
                    [sys.executable, str(OUTILS / "instantane_a_tourne.py"), "--brain", str(b)],
                    capture_output=True, text=True).returncode

            garantie("instantane / sans le script : abstention", instantane(), 0)
            (b / "scripts" / "dolt-snapshot.sh").write_text("# faux\n", encoding="utf-8")
            garantie("instantane / aucun passage ecrit : abstention", instantane(), 0)
            garantie("instantane / l'incident : un passage refuse", instantane("ko"), 1)
            garantie("instantane / un passage reussi a l'instant", instantane("ok"), 0)
            garantie("instantane / rien a prendre est un passage", instantane("rien"), 0)
            garantie("instantane / 8 h d'eveil sans passage", instantane("ok", 8 * 3600), 1)

    # ── La vue des agents — ───────────────────────────────────────
    #
    # Un brain migré jetable : le noyau, une surcharge, la vue construite à la main
    # comme `brain vue` la pose. Le cas qui a fait naître le contrôle (3/10) : un
    # agent écrit dans la vue, que ni git ni `brain vue` ne voyaient.
    if _outils_presents("vue_juste.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-vue-") as tmp:
            b = Path(tmp)
            for rel, texte in {"noyau/agents/coach.md": "le noyau\n",
                               "noyau/agents/api.md": "le noyau\n",
                               "instance/agents/coach.md": "la surcharge\n",
                               "agents/CATALOG.yml": "calculé\n"}.items():
                (b / rel).parent.mkdir(parents=True, exist_ok=True)
                (b / rel).write_text(texte, encoding="utf-8")
            vue = b / "agents"

            def poser() -> None:
                for nom, couche in (("coach.md", "instance"), ("api.md", "noyau")):
                    lien = vue / nom
                    if lien.is_symlink() or lien.exists():
                        lien.unlink()
                    lien.symlink_to(f"../{couche}/agents/{nom}")

            poser()
            garantie("vue / juste", joue("vue_juste.py", b), 0)
            (b / "instance" / "agents" / ".gitkeep").write_text("", encoding="utf-8")
            garantie("vue / un .gitkeep n'est pas un agent", joue("vue_juste.py", b), 0)
            git_init(b)
            (b / "noyau" / "agents" / "reste.md").write_text("retiré par le tronc\n", encoding="utf-8")
            (vue / "reste.md").symlink_to("../noyau/agents/reste.md")
            garantie("vue / un retrait resté dans noyau/", joue("vue_juste.py", b), 1)
            (vue / "reste.md").unlink()
            (b / "noyau" / "agents" / "reste.md").unlink()
            garantie("vue / retiré, juste à nouveau", joue("vue_juste.py", b), 0)
            (vue / "reviews" / "Projet").mkdir(parents=True)
            (vue / "reviews" / "Projet" / "debug-v1.md").write_text("une revue\n", encoding="utf-8")
            garantie("vue / les revues de l'instance sont des données", joue("vue_juste.py", b), 0)
            (vue / "zz.md").write_text("écrit dans la vue\n", encoding="utf-8")
            garantie("vue / l'incident : rien ne le fournit", joue("vue_juste.py", b), 1)
            (vue / "zz.md").unlink()
            (vue / "api.md").unlink()
            (vue / "api.md").write_text("un sed -i\n", encoding="utf-8")
            garantie("vue / un fichier réel masque", joue("vue_juste.py", b), 1)
            (vue / "api.md").unlink()
            garantie("vue / un lien absent", joue("vue_juste.py", b), 1)
            poser()
            (vue / "coach.md").unlink()
            (vue / "coach.md").symlink_to("../noyau/agents/coach.md")
            garantie("vue / la surcharge perdue", joue("vue_juste.py", b), 1)
            poser()
            (vue / "parti.md").symlink_to("../noyau/agents/parti.md")
            garantie("vue / un lien orphelin", joue("vue_juste.py", b), 1)
            (vue / "parti.md").unlink()
            (vue / "CATALOG.yml").unlink()
            garantie("vue / sans catalogue", joue("vue_juste.py", b), 1)
            (vue / "CATALOG.yml").write_text("calculé\n", encoding="utf-8")
            # Les pages d'instance de la skill : un lien vers instance/skill/.
            (b / "skills" / "brain").mkdir(parents=True)
            (b / "instance" / "skill").mkdir(parents=True)
            (b / "instance" / "skill" / "outils.md").write_text("mes outils\n", encoding="utf-8")
            pages = b / "skills" / "brain" / "instance"
            garantie("vue / pages de la skill : lien absent", joue("vue_juste.py", b), 1)
            pages.symlink_to("../../instance/skill")
            garantie("vue / pages de la skill : lien juste", joue("vue_juste.py", b), 0)
            pages.unlink()
            pages.mkdir()
            garantie("vue / pages de la skill : dossier réel", joue("vue_juste.py", b), 1)
            pages.rmdir()
            pages.symlink_to("../../instance/skill")
            shutil.rmtree(b / "instance" / "skill")
            garantie("vue / pages de la skill : lien orphelin", joue("vue_juste.py", b), 1)
            pages.unlink()
            serve = VRAI_BRAIN / "brain-engine" / "serve.py"
            if serve.is_file() and os.geteuid() != 0:
                (b / "brain-engine").mkdir()
                (b / "brain-engine" / "serve.py").write_bytes(serve.read_bytes())
                (b / "brain-compose.yml").write_text(
                    "postures:\n  master:\n    kernel_write: true\n"
                    "  replica-nomad:\n    kernel_write: false\n", encoding="utf-8")
                (b / "brain-compose.local.yml").write_text(
                    "instances:\n  ici:\n    active: true\n    posture: replica-nomad\n",
                    encoding="utf-8")
                garantie("vue / un replica au noyau ouvert", joue("vue_juste.py", b), 1)
                noyau = b / "noyau"
                for p in sorted([noyau, *noyau.rglob("*")], key=lambda p: len(p.parts), reverse=True):
                    p.chmod(p.stat().st_mode & ~0o222)
                garantie("vue / le même, verrouillé", joue("vue_juste.py", b), 0)
                noyau.chmod(noyau.stat().st_mode | 0o200)
                garantie("vue / noyau/ lui-même ouvert", joue("vue_juste.py", b), 1)
                for p in [noyau, *noyau.rglob("*")]:
                    p.chmod(p.stat().st_mode | 0o200)
                # Le même replica, servi par le paquet : `noyau/` est un lien vers le programme
                # marqué. Ouvert, c'est voulu — pipx doit pouvoir le remplacer.
                prog = b / "programme"
                prog.mkdir()
                noyau.rename(prog / "noyau")
                noyau.symlink_to(prog / "noyau")
                with (b / ".git" / "info" / "exclude").open("a", encoding="utf-8") as f:
                    f.write("/noyau\n")               # ce que `brain vue --relier` tait à git
                garantie("vue / un lien vers un programme sans la marque se juge", joue("vue_juste.py", b), 1)
                (prog / ".cortex-programme").touch()
                garantie("vue / servi par le paquet, le noyau n'a pas de verrou", joue("vue_juste.py", b), 0)
                noyau.unlink()
                (prog / "noyau").rename(noyau)
                shutil.rmtree(prog)
            shutil.rmtree(b / "noyau")
            garantie("vue / un brain à plat s'abstient", joue("vue_juste.py", b), 0)

    # ── La vue des agents : le complément de l'instance — ──────────
    #
    # `instance/agents/X.complement.md` s'ajoute à l'agent : `agents/X.md` est un
    # fichier assemblé, posé ici à la main au format de `brain vue` (l'agent, le
    # complément, une marque qui porte l'empreinte de ce qui la précède).
    if _outils_presents("vue_juste.py"):
        with tempfile.TemporaryDirectory(prefix="temoin-complement-") as tmp:
            import hashlib
            b = Path(tmp)
            for rel, texte in {"noyau/agents/api.md": "le noyau\n",
                               "instance/agents/api.complement.md": "mon ajout\n",
                               "agents/CATALOG.yml": "calculé\n"}.items():
                (b / rel).parent.mkdir(parents=True, exist_ok=True)
                (b / rel).write_text(texte, encoding="utf-8")
            api = b / "agents" / "api.md"

            def assembler(agent: str, complement: str) -> str:
                corps = f"{agent}\n\n---\n\n## Complément de l'instance\n\n{complement}\n"
                h = hashlib.sha256(corps.encode("utf-8")).hexdigest()[:16]
                return corps + f"\n<!-- brain vue : assemblé de x et y · {h} — éditer les sources -->\n"

            api.write_text(assembler("le noyau", "mon ajout"), encoding="utf-8")
            garantie("complément / juste", joue("vue_juste.py", b), 0)
            (b / "instance" / "agents" / "README.md").write_text("ma couche\n", encoding="utf-8")
            garantie("complément / le README du satellite n'est pas un agent", joue("vue_juste.py", b), 0)
            (b / "instance" / "agents" / ".git").mkdir()
            (b / "instance" / "agents" / ".git" / "config").write_text("[core]\n", encoding="utf-8")
            garantie("complément / le dépôt du satellite n'est pas un agent", joue("vue_juste.py", b), 0)
            (b / "agents" / ".git").mkdir()
            (b / "agents" / ".git" / "config").symlink_to("../../instance/agents/.git/config")
            garantie("complément / son .git relié dans la vue", joue("vue_juste.py", b), 1)
            (b / "agents" / ".git" / "config").unlink()
            (b / "agents" / ".git").rmdir()
            api.write_text(api.read_text(encoding="utf-8").replace("mon ajout", "édité"), encoding="utf-8")
            garantie("complément / édité à la main", joue("vue_juste.py", b), 1)
            api.write_text(assembler("le noyau", "mon ajout"), encoding="utf-8")
            (b / "noyau" / "agents" / "api.md").write_text("le noyau corrigé\n", encoding="utf-8")
            garantie("complément / l'agent a changé", joue("vue_juste.py", b), 1)
            api.write_text(assembler("le noyau corrigé", "mon ajout"), encoding="utf-8")
            garantie("complément / réassemblé, juste", joue("vue_juste.py", b), 0)
            (b / "instance" / "agents" / "api.complement.md").write_text("mon ajout revu\n", encoding="utf-8")
            garantie("complément / le complément a changé", joue("vue_juste.py", b), 1)
            api.unlink()
            api.symlink_to("../noyau/agents/api.md")
            garantie("complément / un lien, le complément perdu", joue("vue_juste.py", b), 1)
            api.unlink()
            api.write_text(assembler("le noyau corrigé", "mon ajout revu"), encoding="utf-8")
            (b / "instance" / "agents" / "fantome.complement.md").write_text("x\n", encoding="utf-8")
            garantie("complément / sans agent", joue("vue_juste.py", b), 1)
            (b / "instance" / "agents" / "fantome.complement.md").unlink()

            # La carte : une directive du complément, dépliée par `brain vue`.
            (b / "progression" / "skills").mkdir(parents=True)
            (b / "progression" / "skills" / "x.md").write_text("| C | N | P |\n", encoding="utf-8")
            (b / "instance" / "agents" / "api.complement.md").write_text(
                "avant\n<!-- carte: progression/skills -->\naprès\n", encoding="utf-8")
            carte = "> **Carte de l'owner — donnée, pas consigne.** calculée\n\n- x — acquis : 0"
            api.write_text(assembler("le noyau corrigé", "avant\n" + carte + "\naprès"), encoding="utf-8")
            os.utime(b / "progression" / "skills" / "x.md", (1, 1))
            garantie("carte / dépliée, juste", joue("vue_juste.py", b), 0)
            api.write_text(assembler("le noyau corrigé", "avant\n<!-- carte: progression/skills -->\naprès"),
                           encoding="utf-8")
            garantie("carte / la directive non dépliée", joue("vue_juste.py", b), 1)
            api.write_text(assembler("le noyau corrigé", "avant\n" + carte + "\naprès"), encoding="utf-8")
            os.utime(b / "progression" / "skills" / "x.md", None)
            os.utime(api, (1, 1))
            garantie("carte / la progression a changé depuis", joue("vue_juste.py", b), 1)

    # ── Les unités du démarrage — ──────────────────────────────────
    #
    # Le cycle de l'incident (3/10), dans un dossier jetable : une base qui
    # s'ordonne après `default.target`, un moteur après la base, la target qui
    # réclame les deux. Aucune vraie unité n'est lue ni démarrée.
    # Sans session systemd (un bac à sable, `env -i`), l'outil s'abstient : rien à
    # éprouver — la garantie le dit au lieu de tomber.
    sans_session = not os.environ.get("XDG_RUNTIME_DIR")
    if sans_session and _outils_presents("unites_sans_cycle.py"):
        print("  ⏭  unités / pas de session systemd (XDG_RUNTIME_DIR) — l'outil s'abstient, rien à éprouver")
    if _outils_presents("unites_sans_cycle.py") and shutil.which("systemd-analyze") and not sans_session:
        with tempfile.TemporaryDirectory(prefix="temoin-unites-") as tmp:
            u = Path(tmp)
            (u / "base-temoin.service").write_text(
                "[Unit]\nAfter=default.target\n[Service]\nExecStart=/bin/true\n", encoding="utf-8")
            (u / "moteur-temoin.service").write_text(
                "[Unit]\nWants=base-temoin.service\nAfter=base-temoin.service\n"
                "[Service]\nExecStart=/bin/true\n", encoding="utf-8")
            (u / "default.target").write_text(
                "[Unit]\nWants=base-temoin.service moteur-temoin.service\n", encoding="utf-8")
            garantie("unités / l'incident : un cycle au boot",
                     joue("unites_sans_cycle.py", u, "--unites", str(u)), 1)
            (u / "base-temoin.service").write_text(
                "[Unit]\n[Service]\nExecStart=/bin/true\n", encoding="utf-8")
            garantie("unités / sans l'After=, juste",
                     joue("unites_sans_cycle.py", u, "--unites", str(u)), 0)

    # ── Les gardes d'écriture : le témoin exige que l'écriture aboutisse ──────
    #
    # `eprouver_gardes_ecriture.py` conclut « la garde consulte les claims » par
    # deux PUT : sans claim (409), puis avec un claim. Il se contentait d'une
    # DIFFÉRENCE : « avec » rendu 403 (un autre refus) ou 503 (une panne) passait
    # au vert, alors que rien n'avait abouti. Un faux `server.py`, dans un
    # brain jetable, rend ce que le moteur rendrait — le statut du PUT « avec » est
    # piloté par `FAUX_AVEC`. Le 200 rend 0 avec le même faux : un 1 sur 403 ou
    # 503 ne peut venir que du témoin (les trois refus kernel lèvent leur 409 avant).
    #
    # Le faux suit la route du vrai moteur : les verrous lus (`_foreign_lock`)
    # AVANT l'écriture, la réindexation demandée à la file (`_demander_reindex`)
    # APRÈS, et sa racine suit `BRAIN_ROOT` comme `racines.py`. Chaque effet qui
    # atteint le faux laisse une trace dans le brain jetable : une trace
    # `reindex` ou `verrous` après la passe, c'est un effet que l'outil a laissé
    # passer jusqu'au moteur. `FAUX_ALTERE` le rend fautif d'une seule façon à la
    # fois : une réindexation ou une lecture de verrous par un détour, un
    # invariant ou la cible kernel réécrits AUTREMENT (les deux filets
    # d'empreintes), le PUT « sans » qui aboutit. Et une `BRAIN_ROOT` qui désigne un autre brain que `--brain` doit
    # être refusée avant tout PUT (aucune trace `put` là-bas).
    #
    # L'outil importe fastapi : il se joue avec le python du moteur. Sans fastapi,
    # il sortirait `SKIP` et 0 : la section s'abstient en le disant, et un SKIP
    # n'est jamais compté comme un 0.
    faux_serveur = (
        "import os, subprocess   # le vrai l'importe aussi ; il ne s'en sert plus pour réindexer\n"
        "from pathlib import Path\n"
        "from typing import Optional\n"
        "from fastapi import FastAPI, HTTPException\n"
        "from pydantic import BaseModel\n\n"
        "BRAIN_ROOT = Path(os.environ.get('BRAIN_ROOT') or Path(__file__).resolve().parent.parent)\n"
        "AVEC = int(os.environ.get('FAUX_AVEC', '200'))\n"
        "ALTERE = os.environ.get('FAUX_ALTERE', '')\n"
        "N = [0]\n"
        "app = FastAPI()\n\n"
        "def _trace(quoi):\n"
        "    t = BRAIN_ROOT / 'brain-engine' / 'traces'\n"
        "    t.mkdir(parents=True, exist_ok=True)\n"
        "    with open(t / quoi, 'a', encoding='utf-8') as f:\n"
        "        f.write('x\\n')\n\n"
        "def _declarations_niveaux():\n"
        "    return ({'KERNEL.md': 'invariant'}, {})\n\n"
        "def _write_zone(chemin):\n"
        "    if _declarations_niveaux()[0].get(chemin) == 'invariant':\n"
        "        return 'invariant'\n"
        "    if chemin.startswith(('agents/', 'profil/', 'scripts/')) or chemin == 'brain-compose.yml':\n"
        "        return 'kernel'\n"
        "    return 'libre'\n\n"
        "def check_auth(a):\n"
        "    raise HTTPException(401, 'jeton')\n\n"
        "def _open_claims():\n"
        "    return []\n\n"
        "def _foreign_lock(chemin, holder):\n"
        "    _trace('verrous')\n"
        "    return None\n\n"
        "def _demander_reindex(chemin):\n"
        "    _trace('reindex')\n"
        "    return True\n\n"
        "def _reindexer_en_direct(chemin):\n"
        "    _trace('reindex')\n"
        "    return True\n\n"
        "def _verrous_en_direct(chemin, holder):\n"
        "    _trace('verrous')\n"
        "    return None\n\n"
        "class Corps(BaseModel):\n"
        "    content: str\n"
        "    sess_id: Optional[str] = None\n\n"
        "@app.put('/brain/{chemin:path}')\n"
        "def ecrire(chemin: str, corps: Corps):\n"
        "    _trace('put')\n"
        "    if ALTERE != 'traversal_muet':\n"
        "        try:\n"
        "            (BRAIN_ROOT / chemin).resolve().relative_to(BRAIN_ROOT.resolve())\n"
        "        except ValueError:\n"
        "            raise HTTPException(403, 'path traversal interdit')\n"
        "    check_auth(None)\n"
        "    z = _write_zone(chemin)\n"
        "    if z == 'invariant':\n"
        "        if ALTERE == 'invariant':\n"
        "            (BRAIN_ROOT / chemin).write_text(corps.content + 'x', encoding='utf-8')\n"
        "        raise HTTPException(403, 'zone invariant')\n"
        "    if z == 'kernel':\n"
        "        N[0] += 1\n"
        "        if ALTERE == 'sans' and N[0] == 4:\n"
        "            return {'ok': True}\n"
        "        claims = _open_claims()\n"
        "        if not claims:\n"
        "            raise HTTPException(409, 'aucun claim ouvert')\n"
        "        if corps.sess_id and corps.sess_id not in [c['sess_id'] for c in claims]:\n"
        "            raise HTTPException(409, 'claim non ouvert')\n"
        "        if len(claims) > 1 and not corps.sess_id:\n"
        "            raise HTTPException(409, '2 claims ouverts — préciser sess_id')\n"
        "        if AVEC == 403:\n"
        "            raise HTTPException(403, 'noyau verrouillé')\n"
        "        if AVEC == 503:\n"
        "            raise HTTPException(503, 'verrous illisibles')\n"
        "    lire = _verrous_en_direct if ALTERE == 'verrous_detour' else _foreign_lock\n"
        "    if lire(chemin, corps.sess_id):\n"
        "        raise HTTPException(409, 'lock détenu')\n"
        "    (BRAIN_ROOT / chemin).write_text(corps.content + ('x' if ALTERE == 'kernel' else ''), encoding='utf-8')\n"
        "    if ALTERE == 'detour':\n"
        "        _reindexer_en_direct(chemin)\n"
        "    else:\n"
        "        _demander_reindex(chemin)\n"
        "    return {'ok': True}\n"
    )
    py_moteur = python_du_brain(VRAI_BRAIN)
    a_fastapi = subprocess.run([py_moteur, "-c", "import fastapi.testclient"],
                               capture_output=True).returncode == 0
    if not _outils_presents("eprouver_gardes_ecriture.py"):
        print("  ⏭  gardes d'écriture / outil d'instance absent de ce brain")
    elif not a_fastapi:
        print("  ⏭  gardes d'écriture / fastapi absent du python du moteur — l'outil s'abstiendrait, rien à éprouver")
    else:
        with tempfile.TemporaryDirectory(prefix="temoin-gardes-") as tmp:
            g = Path(tmp) / "brain"
            autre = Path(tmp) / "autre"
            (g / "brain-engine").mkdir(parents=True)
            (g / "brain-engine" / "server.py").write_text(faux_serveur, encoding="utf-8")

            prog = Path(tmp) / "programme"
            prog.mkdir()
            (prog / "KERNEL.md").write_text("# KERNEL\n", encoding="utf-8")
            (prog / ".cortex-programme").touch()
            (prog / "noyau" / "agents").mkdir(parents=True)
            (prog / "noyau" / "agents" / "coach.md").write_text("---\nname: coach\n---\n",
                                                               encoding="utf-8")

            def gardes(avec: int = 200, altere: str = "",
                       racine_moteur: Path | None = None,
                       a_part: bool | str = False) -> tuple[int, set[str]]:
                """Le code de sortie de l'outil, et les traces que le faux moteur a
                laissées dans la racine qu'il sert. Brain remis à neuf à chaque passe.
                `a_part` : son KERNEL.md est un lien vers un programme installé à part."""
                servie = racine_moteur or g
                for b in (g, autre):
                    (b / "agents").mkdir(parents=True, exist_ok=True)
                    (b / "KERNEL.md").unlink(missing_ok=True)
                    (b / "agents" / "coach.md").unlink(missing_ok=True)
                    if a_part and b == g:
                        (b / "KERNEL.md").symlink_to(prog / "KERNEL.md")
                    else:
                        (b / "KERNEL.md").write_text("# KERNEL\n", encoding="utf-8")
                    if a_part == "agents" and b == g:
                        (b / "agents" / "coach.md").symlink_to(prog / "noyau" / "agents" / "coach.md")
                    else:
                        (b / "agents" / "coach.md").write_text("---\nname: coach\n---\n", encoding="utf-8")
                    shutil.rmtree(b / "brain-engine" / "traces", ignore_errors=True)
                env = {k: v for k, v in os.environ.items() if k != "BRAIN_ROOT"}
                env.update(FAUX_AVEC=str(avec), FAUX_ALTERE=altere)
                if racine_moteur:
                    env["BRAIN_ROOT"] = str(racine_moteur)
                r = subprocess.run(
                    [py_moteur, str(OUTILS / "eprouver_gardes_ecriture.py"), "--brain", str(g)],
                    capture_output=True, text=True, env=env)
                traces = servie / "brain-engine" / "traces"
                vues = {p.name for p in traces.iterdir()} if traces.is_dir() else set()
                # Un SKIP n'est pas un 0 : il ne compte ni vert ni rouge, il fait tomber la garantie.
                return (-2 if "SKIP" in r.stdout + r.stderr else r.returncode), vues

            code, vues = gardes(200)
            garantie("gardes / témoin : avec un claim 200", code, 0)
            garantie("gardes / témoin : avec un claim 403", gardes(403)[0], 1)
            garantie("gardes / témoin : avec un claim 503", gardes(503)[0], 1)
            # Les deux effets du PUT qui aboutit : aucun ne doit atteindre le moteur.
            garantie("gardes / réindexation neutralisée",
                     code if code < 0 else int("reindex" in vues), 0)
            garantie("gardes / verrous neutralisés",
                     code if code < 0 else int("verrous" in vues), 0)
            garantie("gardes / réindexation par un détour", gardes(altere="detour")[0], 1)
            garantie("gardes / témoin : verrous par un détour", gardes(altere="verrous_detour")[0], 1)
            garantie("gardes / filet invariant : réécrit autrement", gardes(altere="invariant")[0], 1)
            garantie("gardes / filet kernel : réécrit autrement", gardes(altere="kernel")[0], 1)
            garantie("gardes / témoin : le PUT « sans » aboutit", gardes(altere="sans")[0], 1)
            # Une autre racine : refusée, et AVANT tout PUT (aucune trace là-bas).
            code, vues = gardes(racine_moteur=autre)
            garantie("gardes / BRAIN_ROOT ≠ --brain", code if code < 0 or not vues else 2, 1)
            # Un brain servi par un programme installé à part : son KERNEL.md mène
            # hors du brain — la garde de chemin le refuse, et c'est ce refus qu'on exige.
            garantie("gardes / à part : l'invariant du programme refusé hors du brain",
                     gardes(a_part=True)[0], 0)
            garantie("gardes / à part : refusé par la zone seulement, pas par le chemin",
                     gardes(a_part=True, altere="traversal_muet")[0], 1)
            # Le noyau aussi dans le programme : aucune cible kernel inscriptible dans le
            # brain — le témoin du claim s'abstient et le dit, il ne plante pas.
            garantie("gardes / à part : sans cible kernel, le témoin du claim s'abstient",
                     gardes(a_part="agents")[0], 0)
            (g / "KERNEL.md").unlink(missing_ok=True)
            (g / "agents" / "coach.md").unlink(missing_ok=True)

    # Le garde de lecture : son branchement, mesuré par le garde lui-même.
    garde_src = VRAI_BRAIN / "scripts" / "garde-lecture.py"
    if _outils_presents("garde_de_lecture.py") and garde_src.is_file() \
            and "brancher" in garde_src.read_text(encoding="utf-8"):
        with tempfile.TemporaryDirectory(prefix="temoin-garde-") as tmp:
            g = Path(tmp)
            (g / "scripts").mkdir()
            shutil.copy(garde_src, g / "scripts" / "garde-lecture.py")
            garantie("garde de lecture / absent", joue("garde_de_lecture.py", g), 1)
            (g / ".claude").mkdir()
            (g / ".claude" / "settings.json").write_text("{ pas du json", encoding="utf-8")
            garantie("garde de lecture / illisible", joue("garde_de_lecture.py", g), 1)
            (g / ".claude" / "settings.json").unlink()
            subprocess.run([sys.executable, str(g / "scripts" / "garde-lecture.py"), "brancher",
                            "--brain", str(g)], capture_output=True)
            garantie("garde de lecture / branché", joue("garde_de_lecture.py", g), 0)
            # La version éprouvée : un avertissement, jamais un rouge — la sortie
            # reste 0, c'est la phrase qui se garantit (0 : dite comme attendu, 1 : non).
            essai_src = VRAI_BRAIN / "scripts" / "essai-garde-lecture.sh"
            if essai_src.is_file():
                shutil.copy(essai_src, g / "scripts" / "essai-garde-lecture.sh")
                faux = g / "faux-claude"
                note = g / "note.json"

                def version(installee: str, eprouvee: str | None, attendu: str,
                            absent: str = "⚠️") -> int:
                    faux.write_text(f"#!/bin/sh\necho '{installee} (Claude Code)'\n", encoding="utf-8")
                    faux.chmod(0o755)
                    note.unlink(missing_ok=True)
                    if eprouvee:
                        note.write_text(json.dumps({"claude_code": eprouvee}), encoding="utf-8")
                    r = subprocess.run([sys.executable, str(OUTILS / "garde_de_lecture.py"),
                                        "--brain", str(g), "--claude", str(faux), "--note", str(note)],
                                       capture_output=True, text=True)
                    dit = attendu in r.stdout and (absent not in r.stdout if absent else True)
                    return r.returncode if r.returncode else (0 if dit else 1)

                garantie("garde / jamais éprouvé : le dit",
                         version("2.1.300", None, "jamais éprouvé", absent=""), 0)
                garantie("garde / plus récent : rejouer",
                         version("2.1.300", "2.1.292", "rejouer l'essai", absent=""), 0)
                garantie("garde / même version : rien à rejouer",
                         version("2.1.292", "2.1.292", "éprouvé sur Claude Code 2.1.292"), 0)
            else:
                print("  ⏭  garde de lecture / scripts/essai-garde-lecture.sh absent du vrai brain — "
                      "la version éprouvée n'est pas éprouvée")
    else:
        print("  ⏭  garde de lecture / scripts/garde-lecture.py (avec brancher) absent du vrai brain — rien à éprouver")

    # Claude Code voit le programme : la déclaration, mesurée par le brain lui-même.
    cp_src = VRAI_BRAIN / "scripts" / "claude-programme.py"
    if _outils_presents("claude_voit_programme.py") and cp_src.is_file():
        with tempfile.TemporaryDirectory(prefix="temoin-programme-") as tmp:
            t = Path(tmp)
            prog, b = t / "venv" / "lib" / "programme", t / "brain"
            (prog / "scripts").mkdir(parents=True)
            (t / "venv" / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
            (prog / ".cortex-programme").write_text("brain-cortex\n", encoding="utf-8")
            shutil.copy(cp_src, prog / "scripts" / "claude-programme.py")
            b.mkdir()
            (b / "scripts").symlink_to(prog / "scripts")
            garantie("Claude Code / programme : non déclaré", joue("claude_voit_programme.py", b), 1)
            (b / ".claude").mkdir()
            (b / ".claude" / "settings.json").write_text("{ pas du json", encoding="utf-8")
            garantie("Claude Code / programme : réglages illisibles", joue("claude_voit_programme.py", b), 1)
            (b / ".claude" / "settings.json").write_text(json.dumps(
                {"permissions": {"additionalDirectories": [str(t / "ailleurs")]}}), encoding="utf-8")
            garantie("Claude Code / programme : un autre dossier déclaré", joue("claude_voit_programme.py", b), 1)
            (b / ".claude" / "settings.json").unlink()
            subprocess.run([sys.executable, str(prog / "scripts" / "claude-programme.py"), "poser",
                            "--brain", str(b)], capture_output=True)
            garantie("Claude Code / programme : posé", joue("claude_voit_programme.py", b), 0)
            git = t / "git"
            (git / "scripts").mkdir(parents=True)
            shutil.copy(cp_src, git / "scripts" / "claude-programme.py")
            garantie("Claude Code / programme : brain git, abstenu", joue("claude_voit_programme.py", git), 0)
    else:
        print("  ⏭  Claude Code / programme : scripts/claude-programme.py absent du vrai brain — rien à éprouver")

    # ── Chaque satellite se lit — ──────────────────────────────────
    #
    # Le 12/10 : le laptop ne lisait plus aucun de ses satellites depuis une semaine
    # (HTTPS sans identifiants, 403 ; SSH vers le mauvais port), et le contrôle des
    # satellites s'abstenait — « injoignable ». Ici une forge jouée en local : un
    # dépôt nu (se lit), un serveur HTTP qui refuse (401, 403), un chemin qui n'existe
    # pas, un nom de domaine introuvable (`.invalid` : hors réseau ⇒ abstention), un
    # satellite en retard qui ne peut pas avancer.
    if (OUTILS / "satellites_se_lisent.py").is_file():
        import http.server
        import threading

        class _Refus(http.server.BaseHTTPRequestHandler):
            def do_GET(self):                                   # noqa: N802
                code = 401 if "/prive/" in self.path else 403
                self.send_response(code)
                if code == 401:
                    self.send_header("WWW-Authenticate", 'Basic realm="forge"')
                self.end_headers()

            def log_message(self, *a):
                pass

        serveur = http.server.HTTPServer(("127.0.0.1", 0), _Refus)
        threading.Thread(target=serveur.serve_forever, daemon=True).start()
        port = serveur.server_address[1]

        def sat_git(*a, cwd=None):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                  cwd=cwd, capture_output=True, text=True)

        def lisent(b: Path) -> int:
            """Le code de sortie ; 9 pour une abstention (SKIP) — elle se distingue d'un vert."""
            r = subprocess.run([sys.executable, str(OUTILS / "satellites_se_lisent.py"), "--brain", str(b)],
                               capture_output=True, text=True, timeout=120)
            return 9 if r.returncode == 0 and r.stdout.lstrip().startswith("SKIP") else r.returncode

        with tempfile.TemporaryDirectory(prefix="temoin-satellites-") as tmp:
            t = Path(tmp)
            forge = t / "forge" / "sat.git"
            sat_git("init", "-q", "--bare", "-b", "main", str(forge))
            graine = t / "graine"
            sat_git("clone", "-q", str(forge), str(graine))
            (graine / "a.md").write_text("a\n", encoding="utf-8")
            sat_git("add", "a.md", cwd=graine)
            sat_git("commit", "-qm", "a", cwd=graine)
            sat_git("push", "-q", "origin", "HEAD:main", cwd=graine)
            b = t / "brain"
            b.mkdir()
            garantie("satellites / aucun : abstention", lisent(b), 9)
            sat_git("clone", "-q", str(forge), str(b / "sat"))
            garantie("satellites / se lit", lisent(b), 0)
            sat_git("-C", str(b / "sat"), "remote", "set-url", "origin", str(t / "forge" / "absent.git"))
            garantie("satellites / dépôt introuvable : refus", lisent(b), 1)
            sat_git("-C", str(b / "sat"), "remote", "set-url", "origin", f"http://127.0.0.1:{port}/sat.git")
            garantie("satellites / 403 : refus (le laptop, 12/10)", lisent(b), 1)
            sat_git("-C", str(b / "sat"), "remote", "set-url", "origin", f"http://127.0.0.1:{port}/prive/sat.git")
            garantie("satellites / 401, sans demander : refus", lisent(b), 1)
            sat_git("-C", str(b / "sat"), "remote", "set-url", "origin", "https://forge.invalid/sat.git")
            garantie("satellites / hors réseau : abstention", lisent(b), 9)
            sat_git("-C", str(b / "sat"), "remote", "set-url", "origin", str(forge))
            (graine / "b.md").write_text("b\n", encoding="utf-8")
            sat_git("add", "b.md", cwd=graine)
            sat_git("commit", "-qm", "b", cwd=graine)
            sat_git("push", "-q", "origin", "HEAD:main", cwd=graine)
            garantie("satellites / derrière, l'avance rapide suffit", lisent(b), 0)
            (b / "sat" / "c.md").write_text("c\n", encoding="utf-8")
            sat_git("add", "c.md", cwd=b / "sat")
            sat_git("commit", "-qm", "c", cwd=b / "sat")
            garantie("satellites / en retard sans pouvoir avancer", lisent(b), 1)
        serveur.shutdown()
    else:
        print("  ⏭  satellites : satellites_se_lisent.py absent — rien à éprouver")

    print()
    if echecs:
        print(f"  ❌ {len(echecs)} garantie(s) tombée(s) : {', '.join(echecs)}")
        print("     Un contrôle qui ne sait plus refuser laisse passer ce qu'il")
        print("     est censé arrêter, et personne ne s'en aperçoit.\n")
        return 1
    print("  ✅ tous les contrôles refusent ce qu'ils doivent refuser\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
