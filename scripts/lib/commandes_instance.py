#!/usr/bin/env python3
# brain-distribuable: oui
"""Les verbes que l'instance déclare — `instance/commandes.yml`, lu par `brain`.

    commandes_instance.py aide <brain> <verbe du programme>…   la section « Les verbes de cette instance »
    commandes_instance.py resoudre <brain> <verbe>             « <interprète>\\t<script> » ; 1 non déclaré
    commandes_instance.py noms <brain>                          les verbes déclarés, un par ligne

`scripts/brain` porte l'aide du programme et part au gabarit : un verbe propre à une instance
n'avait nulle part où se dire. Il se déclare ici, dans le dossier du brain :

    verbes:
      valider:
        script: scripts/brain-validate.sh     # relatif au dossier du brain
        aide: "les dérives entre les fichiers et la base"

Un verbe du programme ne se reprend pas (le programme passe d'abord, et l'aide le dit) ; un
script absent se dit, il ne se lance pas. `.py` par le python du brain, le reste par `bash`.
"""
from __future__ import annotations

import sys
from pathlib import Path

FICHIER = Path("instance") / "commandes.yml"


def lire(brain: Path) -> tuple[dict, str | None]:
    """({verbe: déclaration}, erreur) — un fichier absent : aucun verbe, sans erreur."""
    chemin = brain / FICHIER
    if not chemin.is_file():
        return {}, None
    try:
        import yaml
        d = yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}
        verbes = d.get("verbes") or {}
        if not isinstance(verbes, dict):
            raise ValueError("`verbes:` n'est pas une table")
    except Exception as e:                                  # noqa: BLE001 — tout défaut se dit
        return {}, f"{FICHIER} illisible : {e}"
    return {str(k): (v if isinstance(v, dict) else {}) for k, v in verbes.items()}, None


def script_de(brain: Path, decl: dict) -> Path | None:
    s = decl.get("script")
    return brain / str(s) if s else None


def aide(brain: Path, du_programme: set[str]) -> int:
    verbes, erreur = lire(brain)
    if erreur:
        print(f"\nLes verbes de cette instance : ⚠️ {erreur}")
        return 0
    if not verbes:
        return 0
    print("\nLes verbes de cette instance (instance/commandes.yml) :")
    for nom, decl in verbes.items():
        texte = str(decl.get("aide") or "").strip() or "⚠️ sans `aide:`"
        script = script_de(brain, decl)
        if nom in du_programme:
            texte = f"⚠️ verbe du programme — la déclaration est ignorée ({texte})"
        elif script is None:
            texte = f"⚠️ sans `script:` ({texte})"
        elif not script.is_file():
            texte = f"⚠️ {decl.get('script')} absent ({texte})"
        print(f"  brain {nom:<26} {texte}")
    return 0


def resoudre(brain: Path, verbe: str) -> int:
    verbes, erreur = lire(brain)
    if erreur:
        print(f"brain : {erreur}", file=sys.stderr)
        return 2
    if verbe not in verbes:
        return 1
    script = script_de(brain, verbes[verbe])
    if script is None or not script.is_file():
        print(f"brain {verbe} : verbe de l'instance, mais "
              f"{verbes[verbe].get('script') or 'son `script:`'} absent — rien n'est lancé "
              f"({FICHIER})", file=sys.stderr)
        return 2
    print(f"{sys.executable if script.suffix == '.py' else 'bash'}\t{script}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    geste, brain = argv[0], Path(argv[1])
    if geste == "aide":
        return aide(brain, set(argv[2:]))
    if geste == "resoudre" and len(argv) == 3:
        return resoudre(brain, argv[2])
    if geste == "noms":
        print("\n".join(lire(brain)[0]))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
