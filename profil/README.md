# profil/ — ton satellite

> Ce dossier est **à toi**. Le noyau n'y suit que ce qu'il livre (ce README, `specs/`,
> `identity.exemple/`, `CLAUDE.md.example`, `.gitignore`) : tout ce que tu y écris est
> ignoré par son git, et ne se mélange jamais à son historique.

## Ce qu'il garde

Ta façon de travailler, tes objectifs — et les specs que le noyau partage (`profil/specs/`). Sa partie invariante est du **noyau** (`KERNEL.md`) : elle ne change qu'avec ta confirmation.

## Le versionner à part — si tu veux

Rien ne l'exige. Pour garder son historique, ou le partager entre tes machines,
fais-en **ton** dépôt :

Le `.gitignore` du brain ne vaut plus dans un dépôt à part : c'est `profil/.gitignore`
qui tait ton identité (`identity/`), `capital.md`, `objectifs.md`, `bact/` et `gaming/`.

**1. Préparer, puis vérifier — avant de commiter :**

```bash
cd <BRAIN_ROOT>/profil
git init
git add .
git ls-files -- identity capital.md objectifs.md bact gaming     # ne doit rien afficher
```

Un fichier s'affiche ? Arrête-toi là : `docs/satellites.md`, « `profil/` : vérifier avant
de commiter ».

**2. Rien ne s'est affiché : commiter.**

```bash
git commit -m "profil : premier état"
```

**3. Avant le premier envoi, vérifier l'historique aussi, puis pousser :**

```bash
git log --all --oneline -- identity capital.md objectifs.md bact gaming     # ne doit rien afficher
```

```bash
git remote add origin <URL_DE_TON_DEPOT>
git push -u origin main
```

Sur plusieurs machines, déclare-le dans `satellites.yml` : voir
`docs/satellites.md`.
