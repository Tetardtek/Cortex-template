#!/usr/bin/env python3
"""Un test attend-il une sentinelle que sa source n'envoie jamais ? — ne le 16/09.

Ce qui pourrirait en silence sans lui : **une branche d'erreur qui ne s'execute
jamais, dans un code qui a l'air de la gerer.**

C'est le defaut de. `bsi_network` testait :

    if peer_claims is not None and isinstance(peer_claims, list):
        status = 'online'
    else:
        status = 'offline'

Le test etait juste, ecrit d'avance, et attendait un `None`. Mais
`_fetch_peer_claims` rendait `[]` sur echec — jamais `None`. **La branche
`offline` n'etait atteignable par aucune valeur**, et un peer eteint
s'affichait `online`.

Le garde-fou existait ; sa sentinelle avait ete retiree en amont, et rien ne
reliait les deux. C'est pire qu'une absence de garde-fou : le code MONTRE qu'il
gere le cas.

    python3 tools/sentinelle_jamais_envoyee.py --brain ~/Dev/Brain

── Ce qu'il cherche, exactement ─────────────────────────────────────────────

    une variable affectee depuis un appel a une fonction du meme fichier
    testee par `is None` ou `is not None`
    alors qu'AUCUN `return` de cette fonction ne peut valoir None

── Trois affinages, et pourquoi ils comptent ────────────────────────────────

Le premier jet ne trouvait RIEN — pas meme le defaut d'origine, qu'il avait sous les yeux :
il traitait tout `return <expression>` comme un None possible, donc se taisait
sur toute fonction reelle. **Un balayage qui ne trouve rien doit d'abord
prouver qu'il trouve le cas connu.** C'est le role du temoin, plus bas.

Le deuxieme rendait 4 resultats dont 2 faux :

    `return min(ages) if ages else None`   un IfExp — le None n'est pas a la racine
    `conn = None` puis `conn = connect()`  la variable a DEUX sources

Corriges : on cherche la constante `None` partout dans l'expression retournee,
et une variable affectee au moins une fois depuis autre chose qu'un appel n'est
pas suivie. Il reste alors exactement un resultat : le defaut d'origine.

Le troisieme, le 25/12/2026, accusait cinq tests legitimes : leur source etait un
passe-plat, `def _geste(fn): return fn()`. Une fonction qui rend l'appel d'un de ses
PARAMETRES n'est plus dite « jamais None » : elle rend ce que rend la fonction
qu'on lui passe.

Ce que cette regle NE sait PAS, et qu'il faut savoir avant de la croire :

    accuse encore a tort    `g = fn` puis `return g()` ; `return obj.lire()` ;
                            `return fns[0]()` ; `r = [fn()]` puis `return r[0]` — le
                            passe-plat n'est reconnu que par l'appel DIRECT d'un parametre,
                            rendu tel quel ou par un nom qui l'a recu (`r = fn()`,
                            `(r := fn())`) — sauf si ce nom est remplace A COUP SUR avant de
                            sortir (`if r is None: r = []` ou `r = []`, poses plus bas
                            directement dans le corps, sans `return` du nom entre les deux)
    n'accuse plus           `if (r := fn()): return r` puis `return []` : la garde de verite
                            n'est pas lue ; ni `r = fn()` puis `if not r: r = []`, `r = r or []`,
                            `try: … finally: r = []` : seules deux formes de remplacement
                            certain sont reconnues
    n'accuse plus           `try: return transport() except OSError: return []` quand
                            `transport` est un parametre : la forme du defaut d'origine,
                            avec la dependance injectee. Compromis assume — on ne sait
                            pas ce que rend ce qu'on recoit
    ne regarde que          les `return` de la fonction elle-meme, pas ceux des fonctions
                            qu'elle definit
    accuse aussi a tort     `if x: return 1` sans `return` final (la chute rend None) quand
                            un `return` existe ailleurs ; une fonction interne qui appelle
                            le parametre de sa fonction englobante — limites d'avant
                            le 25/12 ; et tout `return x` d'un nom dont il ne suit pas
                            la valeur (`x = None` plus haut) est tenu pour « jamais None »
    ne voit jamais          `v = await source()` : aucune coroutine n'est suivie
    le temoin du balayage   ne joue `analyse` que sur le defaut d'origine, dans un fichier
                            fabrique : il prouve que le balayage trouve encore, pas qu'il
                            trouve tout
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

# Un couple (fichier, fonction appelee) dont on a etabli que le test est
# legitime se declare ICI, avec sa raison. Vide est le bon etat.
EXEMPTIONS: dict[tuple[str, str], str] = {}


def contient_none(noeud: ast.AST) -> bool:
    """La constante `None` apparait-elle quelque part dans l'expression ?

    `return min(ages) if ages else None` la porte dans une branche d'`IfExp` ;
    `return x or None` dans un `BoolOp`. Chercher a la racine seulement fait
    passer les deux pour « ne rend jamais None ».

    Deux formes seulement ne le laissent PAS sortir (sondes du juge de Myeline, le
    25/12/2026) : le test d'un `if` — `return 1 if x is None else 2` rend un entier — et
    une collection ECRITE sur place — `return [None]`, `return {i: None for i in ids}`
    rendent une liste, un dictionnaire. Partout ailleurs un `None` dans l'expression peut
    etre la valeur de repli qui sort : `next(it, None)`, `d.get(k, None)`, `[None, 42][0]`.
    Les compter « jamais None » accusait 37 fonctions du moteur de plus, dont
    `_foreign_lock` qui rend `next((…), None)` (releve en relecture, le meme jour).

    Le test d'un `if` ne blanchit que si ses BRANCHES ne peuvent pas sortir ce qu'il vient
    de comparer a None : `return x if x is None else x.strip()` rend None, et le dit dans
    son test. Un test qui porte None, avec une branche qui n'est ni une constante ni une
    collection ecrite : le None peut sortir (sonde d'un sous-agent de relecture).
    """
    def porte_none(x: ast.AST) -> bool:
        return any(isinstance(y, ast.Constant) and y.value is None for y in ast.walk(x))

    def ecrite(x: ast.AST) -> bool:                # une valeur ecrite sur place, jamais None
        return isinstance(x, COLLECTIONS_ECRITES) or (isinstance(x, ast.Constant) and x.value is not None)
    if any(not ecrite(x) and porte_none(x) for x in rendables(noeud)):
        return True
    return any(isinstance(n, ast.IfExp) and porte_none(n.test)
               and any(not ecrite(x) for x in rendables(n))
               for n in _conditions_rendables(noeud))


def _conditions_rendables(valeur: ast.AST) -> list[ast.IfExp]:
    """Les `a if t else b` dont une branche peut sortir du `return` — pas ceux enfouis ailleurs."""
    if isinstance(valeur, ast.IfExp):
        return [valeur] + _conditions_rendables(valeur.body) + _conditions_rendables(valeur.orelse)
    if isinstance(valeur, ast.BoolOp):
        ops = valeur.values[-1:] if isinstance(valeur.op, ast.Or) else valeur.values
        return [c for v in ops for c in _conditions_rendables(v)]
    if isinstance(valeur, (ast.Await, ast.NamedExpr)):
        return _conditions_rendables(valeur.value)
    return []


# Une collection ecrite sur place n'est jamais None, quoi qu'elle contienne.
COLLECTIONS_ECRITES = (ast.List, ast.Tuple, ast.Set, ast.Dict,
                       ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def rendables(valeur: ast.AST) -> list[ast.AST]:
    """Les expressions dont la VALEUR peut sortir telle quelle d'un `return`.

    `return a if t else b` rend `a` ou `b`, jamais `t` ; `return a or b` ne rend `a` que
    s'il est vrai, donc seul `b` peut etre None ; `return a and b` rend l'un des deux. `return [fn()]`, `return bool(fn())`, `return 1 if fn() else 0` ne rendent pas
    ce que rend `fn` : une liste, un booleen, un entier (releve en relecture).
    """
    if isinstance(valeur, ast.IfExp):
        return rendables(valeur.body) + rendables(valeur.orelse)
    if isinstance(valeur, ast.BoolOp):
        # `a or b` ne rend `a` que s'il est vrai — donc jamais None : seul le DERNIER operande
        # peut sortir None. `a and b` rend `a` des qu'il est faux, None compris : tous comptent.
        ops = valeur.values[-1:] if isinstance(valeur.op, ast.Or) else valeur.values
        return [r for v in ops for r in rendables(v)]
    if isinstance(valeur, (ast.Await, ast.NamedExpr)):
        return rendables(valeur.value)           # `(r := fn())` rend ce que rend `fn()`
    return [valeur]


def rend_ce_qu_on_lui_passe(f: ast.AST, valeur: ast.AST) -> bool:
    """La fonction peut-elle rendre, telle quelle, la valeur de l'appel d'un de ses PARAMETRES ?

    `def _geste(fn): return fn()` ne decide pas de ce qu'il rend : il rend ce que
    rend la fonction qu'on lui passe, et celle-la peut rendre None. Le dire
    « ne rend jamais None » a accuse cinq tests legitimes le 25/12/2026. Seule une
    valeur RENDABLE compte : un appel enfoui dans une liste ou dans le test d'un
    `if` ne fait pas un passe-plat.
    """
    args = getattr(f, "args", None)
    if args is None:
        return False
    parametres = {a.arg for a in args.posonlyargs + args.args + args.kwonlyargs}
    parametres |= {a.arg for a in (args.vararg, args.kwarg) if a}

    def appelle_un_parametre(x: ast.AST) -> bool:
        return isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id in parametres
    # `r = fn()` puis `return r` : le nom rendu a recu, quelque part dans la fonction elle-meme,
    # l'appel d'un parametre (sonde du juge de Myeline, le 25/12/2026).
    # Un relais cesse de l'etre quand son None est REMPLACE A COUP SUR avant de sortir — et
    # seulement alors : `r = fn()` puis `if r is None: r = []`, ou `r = fn()` puis `r = []`
    # pose plus bas dans le corps, sans condition. C'est le defaut vise, et le dire passe-plat
    # le blanchissait (sonde d'un sous-agent de relecture). Une autre affectation ne prouve
    # rien si rien ne dit qu'elle s'execute quand le nom vaut None : `if x: r = []` et
    # `if r is not None: r = []` laissent sortir le None recu (releve en relecture).
    relais: dict[str, int] = {}                     # nom -> ligne de sa derniere reception
    for n in noeuds_propres(f):
        if isinstance(n, ast.Assign):
            cibles, source = n.targets, n.value
        elif isinstance(n, (ast.AnnAssign, ast.NamedExpr)) and n.value is not None:
            cibles, source = [n.target], n.value
        else:
            continue
        if any(appelle_un_parametre(x) for x in rendables(source)):
            for c in cibles:
                if isinstance(c, ast.Name):
                    relais[c.id] = max(relais.get(c.id, 0), n.lineno)

    def ecrit_autre_chose(n: ast.AST, nom: str) -> bool:
        return (isinstance(n, ast.Assign) and any(isinstance(c, ast.Name) and c.id == nom for c in n.targets)
                and not any(appelle_un_parametre(x) for x in rendables(n.value)) and not contient_none(n.value))
    def si_none(n: ast.AST, nom: str) -> bool:
        return (isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
                and isinstance(n.test.left, ast.Name) and n.test.left.id == nom
                and len(n.test.ops) == 1 and isinstance(n.test.ops[0], ast.Is)
                and isinstance(n.test.comparators[0], ast.Constant) and n.test.comparators[0].value is None
                and any(ecrit_autre_chose(x, nom) for x in n.body))
    for nom, recu in list(relais.items()):
        remplacements = ([n.lineno for n in getattr(f, "body", []) if ecrit_autre_chose(n, nom) and n.lineno > recu]
                         # … pose DIRECTEMENT dans le corps : sous un autre `if`, rien ne dit
                         # qu'il s'execute (releve en relecture).
                         + [n.lineno for n in getattr(f, "body", []) if si_none(n, nom) and n.lineno > recu])
        if not remplacements:
            continue
        # … « avant de sortir » : un `return` qui rend le nom ENTRE la reception et le
        # remplacement sort le None recu — `r = fn()`, `if x: return r`, `r = []`, `return r`
        # (releve en relecture).
        sorti_avant = any(recu <= r.lineno < min(remplacements) and r.value is not None
                          and any(isinstance(x, ast.Name) and x.id == nom for x in rendables(r.value))
                          for r in retours_propres(f))
        if not sorti_avant:
            del relais[nom]
    return any(appelle_un_parametre(x) or (isinstance(x, ast.Name) and x.id in relais)
               for x in rendables(valeur))


def noeuds_propres(f: ast.AST) -> list[ast.AST]:
    """Les noeuds de la fonction ELLE-MEME, sans descendre dans celles qu'elle definit."""
    trouves, pile = [], list(ast.iter_child_nodes(f))
    while pile:
        n = pile.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        trouves.append(n)
        pile.extend(ast.iter_child_nodes(n))
    return trouves


def retours_propres(f: ast.AST) -> list[ast.Return]:
    """Les `return` de la fonction ELLE-MEME, pas ceux des fonctions qu'elle definit.

    `def src(fn): def cb(): return fn() ... return []` rend toujours `[]` : le `return fn()`
    appartient a `cb`. Les compter pour `src` la blanchissait (releve par un sous-agent de
    relecture, le 25/12/2026).
    """
    return [n for n in noeuds_propres(f) if isinstance(n, ast.Return)]


def jamais_none(f: ast.AST) -> bool:
    retours = retours_propres(f)
    if not retours:
        return False                       # tombe en fin de corps -> None
    for r in retours:
        if r.value is None or contient_none(r.value):
            return False
        if rend_ce_qu_on_lui_passe(f, r.value):
            return False                   # un passe-plat : on ne sait pas ce qu'il rend
    return True


def valeur_de_secours(f: ast.AST) -> list[str]:
    """Ce que la fonction rend depuis ses `except` — la cause habituelle."""
    sortie = []
    for h in ast.walk(f):
        if not isinstance(h, ast.ExceptHandler):
            continue
        for r in h.body:
            if not isinstance(r, ast.Return):
                continue
            v = r.value
            if isinstance(v, ast.List) and not v.elts:
                sortie.append("[]")
            elif isinstance(v, ast.Dict) and not v.keys:
                sortie.append("{}")
            elif isinstance(v, ast.Constant) and v.value in ("", 0, False):
                sortie.append(repr(v.value))
    return sortie


def _parametres(f: ast.AST) -> set[str]:
    args = getattr(f, "args", None)
    if args is None:
        return set()
    return ({a.arg for a in args.posonlyargs + args.args + args.kwonlyargs}
            | {a.arg for a in (args.vararg, args.kwarg) if a})


def ecrases_sans_condition(f: ast.AST) -> dict[str, int]:
    """Les parametres dont la valeur recue est PERDUE : `nom = appel()` pose directement dans
    le corps de la fonction (ni `if`, ni `try`, ni boucle), et c'est la seule ecriture du nom.

    Rend `{nom: ligne de cette ecriture}`. Apres cette ligne, tester `nom is None` teste ce
    que rend l'appel, plus ce que l'appelant a passe : `def c(v): v = s(); if v is None: …`
    est le defaut vise, et ne plus suivre AUCUN parametre le laissait passer (sonde d'un
    sous-agent de relecture). Un test pose AVANT cette ligne porte sur le parametre.
    """
    ecritures: dict[str, int] = {}
    for n in ast.walk(f):
        for nom in ([t.id for t in n.targets if isinstance(t, ast.Name)] if isinstance(n, ast.Assign)
                    else [n.target.id] if isinstance(n, (ast.AugAssign, ast.AnnAssign, ast.NamedExpr, ast.For))
                    and isinstance(n.target, ast.Name) else []):
            ecritures[nom] = ecritures.get(nom, 0) + 1
    parametres = _parametres(f)
    return {n.targets[0].id: n.lineno for n in getattr(f, "body", [])
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name)
            and isinstance(n.value, ast.Call) and n.targets[0].id in parametres
            and ecritures.get(n.targets[0].id) == 1}


def sources(f: ast.AST) -> dict[str, str | None]:
    """Nom de variable -> fonction appelee, ou None si une source n'en est pas une.

    Une variable affectee DEUX fois — `conn = None` puis `conn = connect()` —
    n'est pas suivie : le test `is not None` y est legitime, et l'accuser
    ferait de ce controle un bruit qu'on apprend a ignorer. Un PARAMETRE est une source
    lui aussi : `def f(etats=None): if etats is None: etats = lire()` teste ce que
    l'appelant a passe, pas ce que `lire` rend (trouve le 25/12/2026 sur le moteur, des
    que `{i: None for i in ids}` n'a plus suffi a blanchir la source). Sauf quand le
    parametre est ECRASE sans condition : voir `ecrases_sans_condition`.
    """
    vues: dict[str, str | None] = {p: None for p in _parametres(f) if p not in ecrases_sans_condition(f)}
    for n in ast.walk(f):
        if not (isinstance(n, ast.Assign) and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)):
            continue
        nom = n.targets[0].id
        if isinstance(n.value, ast.Call):
            a = n.value.func
            appelee = a.id if isinstance(a, ast.Name) else getattr(a, "attr", "")
            vues[nom] = None if nom in vues and vues[nom] != appelee else appelee
        else:
            vues[nom] = None               # une source qui n'est pas un appel
    return vues


def analyse(chemin: Path) -> list[tuple[int, str, str, list[str]]]:
    try:
        arbre = ast.parse(chemin.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return []
    fonctions = {f.name: f for f in ast.walk(arbre)
                 if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
    trouves = []
    for f in ast.walk(arbre):
        if not isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        src, ecrases = sources(f), ecrases_sans_condition(f)
        for n in ast.walk(f):
            if not (isinstance(n, ast.Compare)
                    and any(isinstance(o, (ast.Is, ast.IsNot)) for o in n.ops)):
                continue
            cible = n.comparators[0]
            if not (isinstance(cible, ast.Constant) and cible.value is None):
                continue
            if not isinstance(n.left, ast.Name):
                continue
            appelee = src.get(n.left.id)
            if not appelee or appelee not in fonctions:
                continue
            if n.lineno <= ecrases.get(n.left.id, 0):
                continue                   # teste AVANT l'ecrasement : c'est le parametre
            if not jamais_none(fonctions[appelee]):
                continue
            trouves.append((n.lineno, f.name, appelee,
                            valeur_de_secours(fonctions[appelee])))
    return trouves


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brain", default=str(Path.home() / "Dev/Brain"), type=Path)
    args = ap.parse_args()
    moteur = args.brain.expanduser().resolve() / "brain-engine"
    if not moteur.is_dir():
        print(f"❌ moteur introuvable : {moteur}")
        return 1

    fichiers = [p for p in sorted(moteur.glob("*.py"))
                if not p.name.startswith("test_")]
    if not fichiers:
        print("❌ aucun fichier a analyser — le motif de collecte ne mord plus")
        return 1

    # ── Le temoin ───────────────────────────────────────────────────────
    #
    # Ce controle sait-il trouver quoi que ce soit ? On lui donne le defaut
    # d'origine, reconstitue en memoire. Sans lui, un balayage casse annoncerait
    # « aucun ecart » et ce serait indiscernable d'un code sain — exactement le
    # defaut qu'il surveille, applique a lui-meme.
    faux = ast.parse(
        "def source():\n"
        "    try:\n"
        "        return charger()\n"
        "    except Exception:\n"
        "        return []\n"
        "def appelant():\n"
        "    v = source()\n"
        "    if v is not None:\n"
        "        return 'online'\n"
        "    return 'offline'\n"
        "def avec_un_defaut(v=None):\n"
        "    if v is None:\n"
        "        v = source()\n"
        "    return v\n"
        "def defaut_avant_la_barre(v=None, /):\n"
        "    if v is None:\n"
        "        v = source()\n"
        "    return v\n"
        "def defaut_nomme(*, v=None):\n"
        "    if v is None:\n"
        "        v = source()\n"
        "    return v\n"
        "def reste_des_arguments(*v):\n"
        "    if v is None:\n"
        "        v = source()\n"
        "    return v\n"
        "def reste_nomme(**v):\n"
        "    if v is None:\n"
        "        v = source()\n"
        "    return v\n"
        "def parametre_ecrase(v):\n"
        "    v = source()\n"
        "    if v is not None:\n"
        "        return v\n"
        "    return 'jamais'\n"
        "def parametre_teste_puis_ecrase(v):\n"
        "    if v is None:\n"
        "        return 'rien'\n"
        "    v = source()\n"
        "    return v\n"
        "def premiere(lignes):\n"
        "    return next((r for r in lignes if r), None)\n"
        "def appelant_d_un_repli(lignes):\n"
        "    v = premiere(lignes)\n"
        "    if v is not None:\n"
        "        return v\n"
        "    return 'aucune'\n")
    fns = {f.name: f for f in ast.walk(faux)
           if isinstance(f, ast.FunctionDef)}
    if not jamais_none(fns["source"]):
        print("❌ temoin : le defaut d'origine (une sentinelle jamais envoyée) n'est plus reconnu —")
        print("   ce controle ne mesure plus rien, et son vert ne vaut rien.")
        return 1
    # … et le balayage ENTIER le trouve, pas seulement `jamais_none` : la source, la variable,
    # le test `is not None`, dans un fichier (angle mort releve par le juge de Myeline).
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        fabrique = Path(tmp) / "faux.py"
        fabrique.write_text(ast.unparse(faux), encoding="utf-8")
        balayage = [(fn, appelee, secours) for _, fn, appelee, secours in analyse(fabrique)]
    if balayage != [("appelant", "source", ["[]"]), ("parametre_ecrase", "source", ["[]"])]:
        print(f"❌ temoin : le balayage du defaut d'origine rend {balayage} —")
        print("   attendu : appelant() et parametre_ecrase() testent ce que source() ne rend jamais,")
        print("   `[]` sur echec — et eux seuls : un parametre teste AVANT d'etre ecrase, ou rempli")
        print("   sous condition (`v=None`, `/`, `*`, `*v`, `**v`), porte ce que l'appelant passe, et")
        print("   `premiere()` rend bien None quand `next(…, None)` ne trouve rien.")
        return 1
    print("  ✅ témoin — le défaut d'origine est reconnu, par la règle et par le balayage entier")
    # Le contre-temoin : un passe-plat rend ce que rend la fonction qu'il recoit. Et son
    # voisin, qui recoit un parametre sans le rendre, reste « jamais None » — la regle ne
    # doit pas blanchir toute fonction a parametre.
    plats = ast.parse(
        "def passe_plat(fn):\n"
        "    try:\n"
        "        return fn()\n"
        "    except KeyError as exc:\n"
        "        raise RuntimeError(str(exc))\n"
        "def pas_un_passe_plat(fn):\n"
        "    fn()\n"
        "    return charger()\n"
        "def plat_dans_une_branche(fn, ok):\n"
        "    return fn() if ok else charger()\n"
        "def plat_en_repli(fn):\n"
        "    return charger() or fn()\n"
        "def plat_puis_repli(fn):\n"
        "    return fn() or 1\n"
        "def plat_et_suite(fn):\n"
        "    return fn() and 1\n"
        "def plat_nomme(*, fn):\n"
        "    return fn()\n"
        "async def plat_attendu(fn):\n"
        "    return await fn()\n"
        "def plat_dans_une_interne(fn):\n"
        "    def rappel():\n"
        "        return fn()\n"
        "    inscrire(rappel)\n"
        "    return []\n"
        "def none_dans_une_interne():\n"
        "    def rappel():\n"
        "        return None\n"
        "    return []\n"
        "def dans_une_liste(fn):\n"
        "    return [fn()]\n"
        "def en_booleen(fn):\n"
        "    return bool(fn())\n"
        "def dans_le_test(fn):\n"
        "    return 1 if fn() else 0\n"
        "def plat_par_un_nom(fn):\n"
        "    r = fn()\n"
        "    return r\n"
        "def plat_par_un_morse(fn):\n"
        "    return (r := fn())\n"
        "def nom_qui_ne_recoit_pas_le_plat(fn):\n"
        "    fn()\n"
        "    r = charger()\n"
        "    return r\n"
        "def none_dans_une_liste():\n"
        "    return [None]\n"
        "def none_dans_le_test(x):\n"
        "    return 1 if x is None else 2\n"
        "def none_dans_une_branche(ages):\n"
        "    return min(ages) if ages else None\n"
        "def none_en_repli(x):\n"
        "    return x or None\n"
        "def none_en_repli_d_un_appel(lignes):\n"
        "    return next((r for r in lignes if r), None)\n"
        "def none_en_defaut_d_une_lecture(d):\n"
        "    return d.get('etat', None)\n"
        "def none_tire_d_une_liste():\n"
        "    return [None, 42][0]\n"
        "def none_dans_un_dictionnaire_construit(ids):\n"
        "    return {i: None for i in ids}\n"
        "def none_dans_un_tuple():\n"
        "    return (None, 'raison')\n"
        "def none_dans_un_ensemble():\n"
        "    return {None}\n"
        "def none_dans_une_liste_construite(xs):\n"
        "    return [None for _ in xs]\n"
        "def none_dans_un_ensemble_construit(xs):\n"
        "    return {None for _ in xs}\n"
        "def none_dans_un_generateur(xs):\n"
        "    return (None for _ in xs)\n"
        "def none_rendu_par_le_test(x):\n"
        "    return x if x is None else x.strip()\n"
        "def none_rendu_par_l_autre_branche(x):\n"
        "    return x.strip() if x is not None else x\n"
        "def plat_par_un_nom_annote(fn):\n"
        "    r: object = fn()\n"
        "    return r\n"
        "def plat_par_un_morse_pose_avant(fn):\n"
        "    (r := fn())\n"
        "    return r\n"
        "def plat_dans_une_branche_du_nom(fn, ok):\n"
        "    r = fn() if ok else charger()\n"
        "    return r\n"
        "def plat_repare_avant_de_sortir(fn):\n"
        "    r = fn()\n"
        "    if r is None:\n"
        "        r = []\n"
        "    return r\n"
        "def plat_ecrase_avant_de_sortir(fn):\n"
        "    r = fn()\n"
        "    r = []\n"
        "    return r\n"
        "def plat_remplace_sous_une_autre_condition(fn, x):\n"
        "    r = fn()\n"
        "    if x:\n"
        "        r = []\n"
        "    return r\n"
        "def plat_remplace_quand_il_n_est_pas_none(fn):\n"
        "    r = fn()\n"
        "    if r is not None:\n"
        "        r = []\n"
        "    return r\n"
        "def plat_recu_apres_une_valeur(fn):\n"
        "    r = []\n"
        "    r = fn()\n"
        "    return r\n"
        "def plat_repare_par_un_none(fn):\n"
        "    r = fn()\n"
        "    if r is None:\n"
        "        r = None\n"
        "    return r\n"
        "def plat_sorti_avant_d_etre_remplace(fn, x):\n"
        "    r = fn()\n"
        "    if x:\n"
        "        return r\n"
        "    r = []\n"
        "    return r\n"
        "def plat_sorti_avant_d_etre_repare(fn, x):\n"
        "    r = fn()\n"
        "    if x:\n"
        "        return r\n"
        "    if r is None:\n"
        "        r = []\n"
        "    return r\n"
        "def plat_repare_sous_une_autre_condition(fn, x):\n"
        "    r = fn()\n"
        "    if x:\n"
        "        if r is None:\n"
        "            r = []\n"
        "    return r\n"
        "def nom_recu_dans_une_interne(fn):\n"
        "    def rappel():\n"
        "        r = fn()\n"
        "        return r\n"
        "    return r\n")
    pl = {f.name: f for f in ast.walk(plats) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if jamais_none(pl["passe_plat"]):
        print("❌ temoin : une fonction qui rend ce que rend son parametre est dite « jamais None » —")
        print("   ce controle accuse des tests legitimes.")
        return 1
    if not jamais_none(pl["pas_un_passe_plat"]):
        print("❌ temoin : recevoir un parametre suffit a blanchir une fonction —")
        print("   ce controle ne voit plus le defaut derriere un parametre.")
        return 1
    for nom in ("plat_dans_une_branche", "plat_en_repli", "plat_et_suite", "plat_nomme", "plat_attendu",
                "plat_par_un_nom", "plat_par_un_morse", "none_dans_une_branche", "none_en_repli",
                "none_en_repli_d_un_appel", "none_en_defaut_d_une_lecture", "none_tire_d_une_liste",
                "none_rendu_par_le_test", "none_rendu_par_l_autre_branche", "plat_par_un_nom_annote",
                "plat_par_un_morse_pose_avant", "plat_dans_une_branche_du_nom",
                "plat_remplace_sous_une_autre_condition", "plat_remplace_quand_il_n_est_pas_none",
                "plat_recu_apres_une_valeur", "plat_repare_par_un_none",
                "plat_sorti_avant_d_etre_remplace", "plat_sorti_avant_d_etre_repare",
                "plat_repare_sous_une_autre_condition"):
        if jamais_none(pl[nom]):
            print(f"❌ temoin : `{nom}` peut rendre None, ou ce que rend son parametre, et est dite « jamais None ».")
            return 1
    for nom in ("plat_puis_repli", "dans_une_liste", "en_booleen", "dans_le_test",
                "plat_dans_une_interne", "none_dans_une_interne", "nom_qui_ne_recoit_pas_le_plat",
                "none_dans_une_liste", "none_dans_le_test", "none_dans_un_dictionnaire_construit",
                "none_dans_un_tuple", "none_dans_un_ensemble", "none_dans_une_liste_construite",
                "none_dans_un_ensemble_construit", "none_dans_un_generateur",
                "plat_repare_avant_de_sortir", "plat_ecrase_avant_de_sortir", "nom_recu_dans_une_interne"):
        if not jamais_none(pl[nom]):
            print(f"❌ temoin : `{nom}` ne rend jamais None (une liste, un booleen, un entier) —")
            print("   un appel enfoui dans l'expression, ou le `return` d'une fonction interne, suffit a la blanchir.")
            return 1
    print("  ✅ témoin — un passe-plat n'est pas accusé (seul ou dans une branche) ; son voisin,")
    print("     et un appel enfoui dans une liste, un bool() ou le test d'un if, le sont toujours\n")

    total = 0
    for chemin in fichiers:
        for ligne, fn, appelee, secours in analyse(chemin):
            cle = (chemin.name, appelee)
            if cle in EXEMPTIONS:
                print(f"  ⏭️  {chemin.name}:{ligne} {fn}() -> {appelee}() — "
                      f"exempte : {EXEMPTIONS[cle]}")
                continue
            total += 1
            print(f"  🔴 {chemin.name}:{ligne}  {fn}() teste `is [not] None`")
            print(f"       source `{appelee}()` — ne rend JAMAIS None"
                  f"{', mais ' + ', '.join(secours) + ' sur echec' if secours else ''}")

    print()
    if total:
        print(f"  ❌ {total} branche(s) qui ne s'executeront jamais.")
        print("     Le test est juste et attend une sentinelle que sa source")
        print("     n'envoie pas. C'est pire qu'une absence de garde-fou :")
        print("     le code MONTRE qu'il gere le cas.")
        return 1
    print(f"  ✅ aucun test n'attend une sentinelle qu'il ne recevra pas "
          f"({len(fichiers)} fichiers)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
