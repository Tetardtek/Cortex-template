#!/usr/bin/env python3
"""`close-stale` ferme-t-il exactement ce qu'il a liste ? — ne le 15/09.

Ce qui pourrirait en silence sans lui : **une session vivante fermee sous les
pieds de qui travaille dedans.**

`cmd_close_stale` pose deux requetes — une qui LISTE les claims oublies, une
qui les FERME. Tant qu'elles portent chacune leur propre critere temporel,
rien ne garantit qu'elles designent le meme ensemble, et une divergence ne
leve aucune erreur : la commande annonce ce qu'elle a liste, et ferme autre
chose.

    python3 tools/close_stale_ferme_sa_liste.py --brain ~/Dev/Brain

── Ce qui l'a fait naitre ───────────────────────────────────────────────────

Mesure du 15/09, en instruisant :

    SELECT  TIMESTAMPDIFF(HOUR, COALESCE(expires_at, opened_at+ttl), now) > seuil
    UPDATE  TIMESTAMPDIFF(HOUR, opened_at,                           now) > seuil

Le SELECT mesurait depuis l'EXPIRATION — la correction du 04/09, qui a donne
son role a `expires_at` : repousse par `touch` a chaque commit, il est le signe
de vie d'une session. L'UPDATE mesurait depuis l'OUVERTURE, ce que le
commentaire du meme fichier decrit comme le defaut corrige. **Seule la premiere
requete avait recu la correction.**

Une session ouverte depuis 20 h mais touchee il y a cinq minutes n'etait donc
pas listee — son `expires_at` est dans le futur — et etait fermee quand meme.
C'est exactement ce que le commentaire de `brain-close-stale.service` dit
vouloir eviter : *« Fermer un claim sous les pieds de qui travaille dedans
fausse sa duree et le declare mort a tort. »*

Le defaut n'a jamais frappe — l'UPDATE ne part que si le SELECT a trouve au
moins un claim, et les 21 fermetures `stale-auto-closed` de la base sont toutes
anterieures au 04/09. **Un zero mesure, pas une innocuite** : le timer tourne
tous les jours a 06:00.

── L'invariant que ce controle tient ────────────────────────────────────────

    le SELECT     porte le critere temporel — c'est lui qui DECIDE
    la fermeture  suit `sess_id`            — elle ne decide de rien
                  (un UPDATE par `sess_id`, ou depuis le 25/12/2026 la fermeture
                  du CORE appelee ligne par ligne : voir plus bas)

Fermer par identifiants supprime la divergence PAR CONSTRUCTION : il n'y a plus
deux criteres a tenir d'accord, il n'y en a qu'un. Ce controle refuse qu'un
second reapparaisse.

── Depuis le 25/12/2026 : plus d'UPDATE, la fermeture du CORE ───────────────

Les deux portes ne posent plus d'UPDATE : chaque claim liste est ferme un par un
par la fonction de fermeture du CORE (`bsi.fermer`, `_fermer_par_le_core`). Le
controle exigeait « une lecture ET une ecriture SQL » et rougissait sur une forme
qui tient pourtant l'invariant. Il le lit maintenant sous les deux formes :

    un UPDATE      ferme par `sess_id`, sans horloge dans son WHERE   (inchange)
    le CORE        est appele par le `sess_id` d'une ligne listee, ET recoit
                   `si_expire_le` — l'echeance lue en listant : un claim qui a
                   donne signe de vie depuis n'est pas ferme

« Une ligne listee » se lit dans le code : l'appel est dans `for ligne in <liste>`,
ou `<liste>` recoit le resultat d'un `query(...)` par sa SEULE affectation, et `ligne`
n'y est pas reecrite.
L'echeance doit etre lue sur la MEME ligne que le `sess_id`. Une ecriture dont le
SQL n'est pas un litteral lisible est une faute. Des portes fabriquees l'eprouvent
a chaque passage, chacune avec la faute attendue.

Ce que ce controle NE sait PAS — c'est un controle de FORME sur deux fonctions connues,
pas une preuve : il tient le defaut du 15/09 et ses voisins immediats, rien de plus.

    il refuse des formes saines     `sid = c["sess_id"]` puis `fermer(sid, ...)`,
                                    `for sid, exp in stale`,
                                    `query(...) or []`, `for c in sorted(stale)` ; et une
                                    AUTRE liste lue par `query` sans `expires_at` dans la
                                    meme fonction fait rougir, meme si la liste parcourue
                                    est correcte (releve en relecture)
    il ne voit pas                  une fermeture par une fonction d'un autre nom que
                                    `fermer` / `_fermer_par_le_core`, passee a un fil, ou
                                    dans une comprehension qui masque le nom de la ligne ;
                                    `c.update(...)`, `stale.clear()` / `.extend(...)` : une
                                    methode qui modifie l'objet sans l'affecter
    il lit le SQL litteral          un UPDATE pose par `query(...)`, `executescript`, une
                                    interpolation dans le WHERE, une horloge hors de sa
                                    liste (`CURRENT_TIMESTAMP`) lui echappent
    il croit le SELECT sur deux     `expires_at` (ou `*`) rendu sous ce nom par la projection du
    mots                            SELECT qui nourrit la liste, et le mot `expires_at` apres son
                                    FROM : cela ne dit pas que la COMPARAISON au seuil porte sur
                                    lui (`WHERE opened_at < … AND expires_at IS NOT NULL` passe),
                                    ni qu'un `*` rend bien cette colonne (une vue, une jointure) ;
                                    la projection est decoupee aux virgules hors parentheses,
                                    pas analysee
    il refuse aussi, a tort         `SELECT c.EXPIRES_AT` sans alias, que SQLite rend sous la casse
                                    declaree (forme stricte : la cle telle qu'ecrite) ;
                                    `WITH v AS (…) SELECT …` ; une sous-requete dans la projection
                                    (son FROM coupe la liste des colonnes) ; un commentaire `--`
                                    en fin de ligne (le SQL est lu sur une seule ligne)

── Pourquoi l'AST, et sur du shell ──────────────────────────────────────────

`bsi-claim.sh` est un script shell qui passe un bloc Python a `python3` par un
heredoc. On extrait ce bloc et on le **parse**. Chercher `TIMESTAMPDIFF` dans le
texte du fichier compterait les occurrences des commentaires — dont ceux qui
racontent precisement ce defaut, et qui feraient rougir le controle pour la
raison inverse de celle qu'il surveille.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from pathlib import Path

# La regle vit desormais a DEUX endroits, depuis que `close-stale` est passe
# par le moteur : la route decide, le repli local prend la
# suite quand le moteur ne repond pas. Les deux ferment des claims, donc les
# deux doivent tenir l invariant — et surtout, ils doivent le tenir PAREIL.
#
# C est le motif de toute une serie de defauts : une bonne regle appliquee
# d un cote et pas de son voisin. Ce controle la cherche aux deux.
PORTES = (
    ("scripts/bsi-claim.sh", "_fermer_stale_en_repli", "le repli local"),
    ("brain-engine/server.py", "bsi_claims_close_stale", "la route du moteur"),
)
# `cmd_close_stale` ne porte plus de SQL depuis la bascule : elle appelle le
# moteur et se replie. Son absence de requete est donc NORMALE — mais elle
# doit etre verifiee, pas supposee : si elle se remettait a ecrire, la bascule
# serait defaite.
COMMANDE = ("scripts/bsi-claim.sh", "cmd_close_stale")
HORLOGES = ("TIMESTAMPDIFF", "UTC_TIMESTAMP", "DATE_ADD", "NOW(")


def bloc_python(source_shell: str) -> str | None:
    """Le heredoc Python de `bsi-claim.sh`, sans le shell autour."""
    m = re.search(r"<<'PYEOF'\n(.*?)\nPYEOF", source_shell, re.S)
    return m.group(1) if m else None


def texte_sql(noeud: ast.AST) -> str:
    """Le litteral d'une chaine, f-string comprise.

    Une f-string est un `JoinedStr` : ses parties constantes portent le SQL, ses
    `FormattedValue` portent les interpolations. On garde les premieres et on
    marque les secondes — une interpolation peut cacher n'importe quoi, et le
    controle doit le dire plutot que de l'ignorer.
    """
    if isinstance(noeud, ast.Constant) and isinstance(noeud.value, str):
        return noeud.value
    if isinstance(noeud, ast.JoinedStr):
        bouts = []
        for part in noeud.values:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                bouts.append(part.value)
            else:
                bouts.append(" <interpolation> ")
        return "".join(bouts)
    return ""


def requetes(fonction: ast.AST) -> tuple[list[str], list[str]]:
    """(SELECT, ecritures) — le SQL passe a `db.query` et `db.execute`."""
    lectures, ecritures = [], []
    for n in ast.walk(fonction):
        if not isinstance(n, ast.Call) or not n.args:
            continue
        cible = n.func
        nom = cible.attr if isinstance(cible, ast.Attribute) else getattr(cible, "id", "")
        if nom not in ("query", "execute", "executemany", "query_one"):
            continue
        sql = texte_sql(n.args[0])
        if not sql.strip():
            continue
        (ecritures if nom in ("execute", "executemany") else lectures).append(" ".join(sql.split()))
    return lectures, ecritures


# Depuis le 25/12/2026 aucune des deux portes n'ecrit plus de SQL : chaque claim liste est
# ferme UN PAR UN par la fonction de fermeture du CORE. Ces noms sont ceux par lesquels une
# porte l'appelle. Un autre nom n'est PAS vu : s'il est seul, la porte rougit (« plus de
# fermeture ») ; a cote d'une bonne fermeture, il passe — limite dite dans l'en-tete.
FERMETURES_DU_CORE = ("fermer", "_fermer_par_le_core")


def _noms_ecrits(cible: ast.AST) -> list[str]:
    """Les noms qu'une cible d'affectation ECRIT : `x`, `x, y`, et la base de `x[k]` ou `x.a`.

    Un nom seulement LU dans l'indice — `res[c["sess_id"]] = ...`, `stats[len(stale)] = 1` —
    n'est pas ecrit : le compter accusait du code sain (sous-agent de relecture).
    """
    if isinstance(cible, ast.Name):
        return [cible.id]
    if isinstance(cible, (ast.Tuple, ast.List)):
        return [n for e in cible.elts for n in _noms_ecrits(e)]
    if isinstance(cible, ast.Starred):
        return _noms_ecrits(cible.value)
    if isinstance(cible, (ast.Subscript, ast.Attribute)):
        return _noms_ecrits(cible.value)
    return []


def _cibles(n: ast.AST) -> list[ast.AST]:
    if isinstance(n, ast.Assign):
        return list(n.targets)
    if isinstance(n, (ast.AugAssign, ast.AnnAssign, ast.NamedExpr, ast.For, ast.AsyncFor)):
        return [n.target]
    if isinstance(n, (ast.With, ast.AsyncWith)):
        return [i.optional_vars for i in n.items if i.optional_vars is not None]
    return []


def _noms_affectes(fonction: ast.AST) -> list[str]:
    """Chaque ecriture d'un nom dans la fonction, une entree par ecriture."""
    return [nom for n in ast.walk(fonction) for c in _cibles(n) for nom in _noms_ecrits(c)]


def listes_lues(fonction: ast.AST) -> dict[str, str]:
    """Les variables qui recoivent le resultat d'un `query(...)` — et RIEN d'autre, jamais.

    Rend `{nom: le SQL de sa requete}`. Une seule ecriture du nom dans toute la fonction, et
    c'est celle-la : `stale = []`, `stale = autres` ou `stale += autres` glisse avant la boucle
    fait fermer autre chose que la liste lue, sous le meme nom (releve en relecture).
    """
    affectes = _noms_affectes(fonction)
    noms = {}
    for n in ast.walk(fonction):
        if isinstance(n, ast.Assign) and len(n.targets) == 1:
            cible, valeur = n.targets[0], n.value
        elif isinstance(n, ast.AnnAssign):
            cible, valeur = n.target, n.value
        else:
            continue
        if not (isinstance(cible, ast.Name) and isinstance(valeur, ast.Call) and valeur.args):
            continue
        f = valeur.func
        if ((f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")) == "query"
                and affectes.count(cible.id) == 1):
            noms[cible.id] = " ".join(texte_sql(valeur.args[0]).split())
    return noms


def _reecrit(corps: list[ast.AST], nom: str) -> bool:
    """`nom` est-il reaffecte, ou l'une de ses cles reecrite, dans ce corps de boucle ?"""
    return any(nom in _noms_ecrits(c) for racine in corps for n in ast.walk(racine) for c in _cibles(n))


def fermetures_par_le_core(fonction: ast.AST) -> list[tuple[bool, bool]]:
    """Chaque appel a la fermeture du CORE : (ferme une ligne DE LA LISTE, porte SON echeance).

    « Une ligne de la liste » : l'appel est dans `for ligne in <liste lue par query>`, son
    premier argument est `ligne["sess_id"]`, et `ligne` n'est ni reaffectee ni reecrite dans la
    boucle. Une boucle sur une autre liste, ou une ligne relue juste avant, portent les bons
    mots et ne ferment pas ce qui a ete liste (releve par un sous-agent de relecture).
    « Son echeance » : `si_expire_le=` vaut `ligne["expires_at"]` ou `ligne.get("expires_at")`
    de la MEME ligne — `autre.get("expires_at")`, `c.get("opened_at")` ou `None` portent le bon
    mot-cle et ne protegent de rien (releve en relecture).
    """
    listes = listes_lues(fonction)
    sures: dict[int, str] = {}          # id(appel) -> nom de la ligne, pour les appels bien places
    for b in ast.walk(fonction):
        if not (isinstance(b, ast.For) and isinstance(b.target, ast.Name)
                and isinstance(b.iter, ast.Name) and b.iter.id in listes):
            continue
        if _reecrit(b.body, b.target.id):
            continue
        for racine in b.body:
            for n in ast.walk(racine):
                if isinstance(n, ast.Call):
                    sures[id(n)] = b.target.id
    vus = []
    for n in ast.walk(fonction):
        if not isinstance(n, ast.Call):
            continue
        nom = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        if nom not in FERMETURES_DU_CORE:
            continue
        # Le `sess_id` : premier argument, ou `sess_id=` (une forme saine que ce controle refusait).
        par_nom = [k.value for k in n.keywords if k.arg == "sess_id"]
        ligne = _ligne_lue(n.args[0] if n.args else (par_nom[0] if len(par_nom) == 1 else None), "sess_id")
        de_la_liste = ligne is not None and sures.get(id(n)) == ligne
        echeances = [_ligne_lue(k.value, "expires_at") for k in n.keywords if k.arg == "si_expire_le"]
        vus.append((de_la_liste, de_la_liste and echeances == [ligne]))
    return vus


def ecritures_illisibles(fonction: ast.AST) -> int:
    """Les `execute`/`executemany` dont le SQL n'est pas un litteral que ce controle sait lire.

    `db.execute(q)` ou `db.execute("UPDATE ... WHERE " + where)` peuvent cacher l'UPDATE par
    horloge que ce controle surveille : ne pas pouvoir le lire est une faute, pas un silence.
    """
    n_ill = 0
    for n in ast.walk(fonction):
        if not isinstance(n, ast.Call):
            continue
        nom = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        if nom in ("execute", "executemany") and not (n.args and texte_sql(n.args[0]).strip()):
            n_ill += 1
    return n_ill


def _ligne_lue(noeud: ast.AST | None, cle: str) -> str | None:
    """Le nom de la variable dont on lit `cle` — `c["cle"]` ou `c.get("cle")` —, sinon None."""
    if (isinstance(noeud, ast.Subscript) and isinstance(noeud.value, ast.Name)
            and isinstance(noeud.slice, ast.Constant) and noeud.slice.value == cle):
        return noeud.value.id
    if (isinstance(noeud, ast.Call) and isinstance(noeud.func, ast.Attribute) and noeud.func.attr == "get"
            and isinstance(noeud.func.value, ast.Name) and len(noeud.args) == 1 and not noeud.keywords
            and isinstance(noeud.args[0], ast.Constant) and noeud.args[0].value == cle):
        return noeud.func.value.id
    return None


def porte_l_echeance(sql: str) -> bool:
    """Le SELECT qui nourrit la liste LIT-il `expires_at`, et mesure-t-il depuis lui ?

    Le mot seul ne suffit pas : `SELECT sess_id FROM claims WHERE expires_at < …` mesure bien
    depuis l'echeance mais ne la REND pas — `ligne.get("expires_at")` vaut alors toujours
    None, et `si_expire_le=None` ne protege de rien. Et `SELECT sess_id, expires_at … WHERE
    opened_at < …` la rend sans mesurer depuis elle. Il faut les deux : `expires_at` (ou `*`)
    dans la projection, sous le nom que la ligne lira, ET `expires_at` apres le FROM (sondes
    du juge de Myeline, 25/12/2026).
    """
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)           # un commentaire en bloc ne dit rien
    m = re.match(r"\s*SELECT\s+(?:DISTINCT\s+)?(.*?)\s+FROM\s+(.*)", sql, re.I | re.S)
    if not m:
        return False
    projection, suite = m.groups()
    # La cle que la ligne portera : `expires_at`, `c.expires_at`, `… AS expires_at`,
    # `nom expires_at` ou `f(…) expires_at` (un alias sans AS), `*`, `c.*`, accents graves ou non.
    # `ancien_expires_at` et `expires_at AS echeance` portent le mot sans rendre la cle
    # (releve en relecture). Les colonnes se decoupent aux virgules HORS parentheses :
    # dans `COALESCE(touched_at, expires_at, opened_at)` le mot est un argument, pas une
    # colonne rendue (sonde d'un sous-agent de relecture).
    def rend_la_cle(colonne: str) -> bool:
        c = colonne.strip().replace("`", "")
        # La CLE se lit telle qu'ecrite : `EXPIRES_AT` rend une ligne dont la cle n'est pas
        # `expires_at` (mesure d'une relecture sur SQLite, pour un alias). Forme STRICTE, et
        # voulue : sans alias, SQLite rend la casse DECLAREE (`SELECT c.EXPIRES_AT` y porte
        # bien `expires_at`) — ce controle le refuse quand meme, faute de savoir ce que rend
        # chaque base ; non mesure sur Dolt. Seuls les mots du SQL — SELECT, FROM, AS,
        # DISTINCT — se lisent sans egard a la casse.
        return (re.fullmatch(r"(\w+\.)?(\*|expires_at)", c) is not None
                # Un alias, avec ou sans AS, suit un nom ou une parenthese fermante — pas un operateur :
                # dans `c.opened_at + expires_at` le mot termine une EXPRESSION, et la ligne
                # ne porte pas la cle (releve en relecture, mesure sur SQLite).
                or re.search(r"[\w)]\s+expires_at$", c) is not None)
    return (any(rend_la_cle(c) for c in _colonnes(projection))
            # Apres le FROM la casse ne change pas la cle : `WHERE c.EXPIRES_AT < …` mesure bien.
            and re.search(r"\bexpires_at\b", suite, re.I) is not None)


def _colonnes(projection: str) -> list[str]:
    """Les colonnes d'une projection, coupees aux virgules qui ne sont pas entre parentheses."""
    colonnes, debut, niveau = [], 0, 0
    for i, c in enumerate(projection):
        niveau += (c == "(") - (c == ")")
        if c == "," and niveau == 0:
            colonnes.append(projection[debut:i])
            debut = i + 1
    return colonnes + [projection[debut:]]


def source_de(brain: Path, fichier: str) -> str | None:
    """Le Python d'un fichier du brain — heredoc extrait si c'est un shell."""
    chemin = brain / fichier
    if not chemin.is_file():
        return None
    brut = chemin.read_text(encoding="utf-8")
    return bloc_python(brut) if fichier.endswith(".sh") else brut


def fonction_de(source: str, nom: str):
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == nom:
            return n
    return None


def examine(nom: str, role: str, fonction) -> list[str]:
    """L'invariant, sur une porte. Rend la liste de ses ecarts."""
    lectures, ecritures = requetes(fonction)
    print(f"  {role} — `{nom}` : {len(lectures)} lecture(s), {len(ecritures)} ecriture(s)")

    par_le_core = fermetures_par_le_core(fonction)
    if not lectures or not (ecritures or par_le_core):
        return [f"{nom} ne fait plus une lecture ET une fermeture — "
                f"l'invariant n'a plus de sens sous cette forme"]

    fautes = []
    illisibles = ecritures_illisibles(fonction)
    if illisibles:
        fautes.append(f"{nom} : {illisibles} ecriture(s) dont le SQL n'est pas un litteral lisible — "
                      "ce controle ne peut pas dire ce qu'elles ferment")
    # Quand le CORE ferme, c'est le SELECT qui NOURRIT la liste parcourue qui doit porter
    # `expires_at` — pas un autre SELECT de la fonction (sous-agent de relecture).
    # Sans liste reconnue, la faute est deja dite par la fermeture : on retombe sur les lectures.
    nourrissent = list(listes_lues(fonction).values()) if par_le_core else []
    if not (all(porte_l_echeance(sql) for sql in nourrissent) if nourrissent
            else any("expires_at" in sql for sql in lectures)):
        fautes.append(f"{nom} : le SELECT ne mesure plus depuis `expires_at`, ou ne le rend pas a la "
                      "ligne listee — la correction du 04/09 a disparu")
    for par_id, echeance in par_le_core:
        print(f"     {'✅' if (par_id and echeance) else '❌'} CORE    "
              f"par sess_id de la liste: {par_id}  ·  echeance lue passee a l'ecriture: {echeance}")
        if not par_id:
            fautes.append(f"{nom} : la fermeture du CORE n'est pas appelee, dans la boucle sur la liste lue, par le `sess_id` de sa ligne")
        elif not echeance:
            fautes.append(f"{nom} : la fermeture du CORE ne recoit plus dans `si_expire_le` l'echeance "
                          "de la ligne listee — un claim ranime entre la liste et l'ecriture serait ferme")
    for sql in ecritures:
        where = sql.split(" WHERE ", 1)[1] if " WHERE " in sql else sql
        horloges = [h for h in HORLOGES if h in where]
        par_id = "sess_id IN" in where or "sess_id =" in where
        print(f"     {'✅' if (par_id and not horloges) else '❌'} UPDATE  "
              f"par sess_id: {par_id}  ·  horloge(s) dans le WHERE: "
              f"{', '.join(horloges) or 'aucune'}")
        if horloges:
            fautes.append(f"{nom} : l'UPDATE decide lui-meme par "
                          f"{', '.join(horloges)} — deux criteres, deux ensembles")
        elif not par_id:
            fautes.append(f"{nom} : l'UPDATE ne ferme pas par `sess_id`")
    return fautes


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brain", default=str(Path.home() / "Dev/Brain"))
    args = ap.parse_args()
    brain = Path(args.brain).expanduser()

    print("CLOSE-STALE — la meme regle aux deux portes\n")

    # ── Les temoins ─────────────────────────────────────────────────────
    # Ce controle sait-il encore accuser, et pour la BONNE raison ? Des portes fabriquees :
    # les formes saines (aucune faute) et chaque defaut, avec le fragment de la faute attendue.
    liste = ('    stale = db.query("SELECT sess_id, expires_at FROM claims WHERE '
             'TIMESTAMPDIFF(HOUR, expires_at, UTC_TIMESTAMP()) > 4")\n')
    boucle = "    for c in stale:\n        "
    temoins = (
        ("la forme d'aujourd'hui", None, boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("la meme, par la route", None, boucle + "_fermer_par_le_core(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("l'echeance lue par indice, meme ligne", None, boucle + "bsi.fermer(c['sess_id'], si_expire_le=c['expires_at'])\n"),
        ("le sess_id passe par son nom", None, boucle + "bsi.fermer(sess_id=c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("le sess_id d'une autre ligne, passe par son nom", "de sa ligne",
         boucle + "bsi.fermer(sess_id=autre['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("un UPDATE qui ferme par sess_id", None,
         '    db.execute("UPDATE claims SET status=1 WHERE sess_id IN (%s)", ids)\n'),
        ("le defaut d'origine", "decide lui-meme",
         '    db.execute("UPDATE claims SET status=1 WHERE TIMESTAMPDIFF(HOUR, opened_at, UTC_TIMESTAMP()) > 4")\n'),
        ("un UPDATE sans sess_id", "ne ferme pas par `sess_id`", '    db.execute("UPDATE claims SET status=1 WHERE status=0")\n'),
        ("une fermeture qui ne vient pas de la liste", "de sa ligne", boucle + "bsi.fermer(autre, si_expire_le=c.get('expires_at'))\n"),
        ("une boucle sur une autre liste", "de sa ligne",
         "    for c in autres:\n        bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("une ligne relue avant de fermer", "de sa ligne",
         boucle + "c = db.query_one('SELECT 1')\n        bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("la liste videe avant la boucle", "de sa ligne",
         "    stale = []\n" + boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("la liste remplacee avant la boucle", "de sa ligne",
         "    stale = autres\n" + boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("un autre nom reaffecte, la liste intacte", None,
         "    fermes = []\n" + boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n    fermes = [1]\n"),
        ("la liste allongee avant la boucle", "de sa ligne",
         "    stale += autres\n" + boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("une cle de la ligne reecrite", "de sa ligne",
         boucle + "c['expires_at'] = None\n        bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("la ligne d'une boucle interne sur autre chose", "de sa ligne",
         boucle + "for d in autres:\n            bsi.fermer(d['sess_id'], si_expire_le=d.get('expires_at'))\n"),
        ("le resultat range sous l'identifiant de la ligne", None,
         boucle + "res[c['sess_id']] = bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("un compteur indexe par la liste", None,
         boucle + "stats[len(stale)] = 1\n        bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("une fermeture hors de la boucle", "de sa ligne", "    bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"),
        ("l'echeance d'une autre colonne", "l'echeance", boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('opened_at'))\n"),
        ("l'echeance d'une autre ligne", "l'echeance", boucle + "bsi.fermer(c['sess_id'], si_expire_le=autre.get('expires_at'))\n"),
        ("une echeance vide", "l'echeance", boucle + "bsi.fermer(c['sess_id'], si_expire_le=None)\n"),
        ("une fermeture sans l'echeance lue", "l'echeance", boucle + "bsi.fermer(c['sess_id'])\n"),
        ("une ecriture illisible a cote d'une bonne fermeture", "litteral lisible",
         boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n    db.execute(q)\n"),
        ("un UPDATE concatene a cote d'une bonne fermeture", "litteral lisible",
         boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"
         "    db.execute('UPDATE claims SET status=1 WHERE ' + where)\n"),
        ("une liste que rien ne ferme", "une lecture ET une fermeture", "    return stale\n"),
    )
    import contextlib
    import io
    for titre, attendu, corps in temoins:
        f = fonction_de("def porte():\n" + liste + corps, "porte")
        with contextlib.redirect_stdout(io.StringIO()):
            trouvees = examine("porte", "temoin", f)
        # La faute ATTENDUE, pas seulement « une faute » : un temoin qui compte sans lire
        # reste vert quand le controle rougit pour une autre raison (sous-agent de relecture).
        juste = (trouvees == []) if attendu is None else (len(trouvees) == 1 and attendu in trouvees[0])
        if not juste:
            print(f"❌ temoin « {titre} » : {trouvees or 'aucune faute'} — attendu : "
                  f"{attendu or 'aucune faute'}. Ce controle ne mesure plus ce qu'il annonce.")
            return 1
    # Le SELECT degrade : la liste ne mesure plus depuis `expires_at`, la fermeture est saine.
    f = fonction_de('def porte():\n    stale = db.query("SELECT sess_id FROM claims WHERE '
                    'TIMESTAMPDIFF(HOUR, opened_at, UTC_TIMESTAMP()) > 4")\n'
                    + boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n", "porte")
    with contextlib.redirect_stdout(io.StringIO()):
        trouvees = examine("porte", "temoin", f)
    if not (len(trouvees) == 1 and "ne mesure plus depuis `expires_at`" in trouvees[0]):
        print(f"❌ temoin « le SELECT degrade » : {trouvees or 'aucune faute'} — "
              "ce controle ne voit plus la liste qui mesure depuis l'ouverture.")
        return 1
    # Et le SELECT qui nourrit la liste sans `expires_at`, pendant qu'un AUTRE le porte.
    f = fonction_de('def porte():\n    stale = db.query("SELECT sess_id FROM claims WHERE '
                    'TIMESTAMPDIFF(HOUR, opened_at, UTC_TIMESTAMP()) > 4")\n'
                    '    autre = db.query_one("SELECT expires_at FROM claims LIMIT 1")\n'
                    + boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n", "porte")
    with contextlib.redirect_stdout(io.StringIO()):
        trouvees = examine("porte", "temoin", f)
    if not (len(trouvees) == 1 and "ne mesure plus depuis `expires_at`" in trouvees[0]):
        print(f"❌ temoin « un autre SELECT porte l'echeance » : {trouvees or 'aucune faute'} — "
              "ce controle croit n'importe quel SELECT de la fonction.")
        return 1
    # L'echeance mesuree mais pas RENDUE, rendue mais pas mesuree, et `SELECT *` qui la rend.
    ferme = boucle + "bsi.fermer(c['sess_id'], si_expire_le=c.get('expires_at'))\n"
    for titre, sql, saine in (
            ("l'echeance dans le WHERE seulement", "SELECT sess_id FROM claims WHERE expires_at < UTC_TIMESTAMP()", False),
            ("l'echeance dans la projection seulement",
             "SELECT sess_id, expires_at FROM claims WHERE opened_at < UTC_TIMESTAMP()", False),
            ("toutes les colonnes", "SELECT * FROM claims WHERE expires_at < UTC_TIMESTAMP()", True),
            ("toutes les colonnes d'une table nommee", "SELECT c.* FROM claims c WHERE c.expires_at < UTC_TIMESTAMP()", True),
            ("l'echeance sous son nom, par un alias",
             "SELECT sess_id, COALESCE(expires_at, opened_at) AS expires_at FROM claims WHERE expires_at < UTC_TIMESTAMP()", True),
            ("une colonne voisine qui porte le mot",
             "SELECT sess_id, ancien_expires_at FROM claims WHERE expires_at < UTC_TIMESTAMP()", False),
            ("l'echeance rendue sous un autre nom",
             "SELECT sess_id, expires_at AS echeance FROM claims WHERE expires_at < UTC_TIMESTAMP()", False),
            ("la mesure depuis une colonne voisine",
             "SELECT sess_id, expires_at FROM claims WHERE ancien_expires_at < UTC_TIMESTAMP()", False),
            ("l'echeance en argument d'une fonction, sans alias",
             "SELECT sess_id, COALESCE(touched_at, expires_at, opened_at) FROM claims WHERE expires_at < UTC_TIMESTAMP()", False),
            ("l'echeance en argument, rendue sous un autre nom",
             "SELECT sess_id, GREATEST(a, expires_at, b) AS echeance FROM claims WHERE expires_at < UTC_TIMESTAMP()", False),
            ("une fonction rendue sous le nom de l'echeance",
             "SELECT sess_id, COALESCE(expires_at, opened_at) expires_at FROM claims WHERE expires_at < UTC_TIMESTAMP()", True),
            ("l'echeance au bout d'une expression",
             "SELECT c.sess_id, c.opened_at + expires_at FROM claims c WHERE c.expires_at < UTC_TIMESTAMP()", False),
            ("des lignes distinctes", "SELECT DISTINCT * FROM claims WHERE expires_at < UTC_TIMESTAMP()", True),
            ("la cle entre accents graves", "SELECT sess_id, `expires_at` FROM claims WHERE `expires_at` < UTC_TIMESTAMP()", True),
            ("un alias sans AS", "SELECT sess_id, c.expires_at expires_at FROM claims c WHERE c.expires_at < UTC_TIMESTAMP()", True),
            ("un commentaire en tete", "/* stale */ SELECT sess_id, expires_at FROM claims WHERE expires_at < UTC_TIMESTAMP()", True),
            ("les mots du SQL en minuscules", "select distinct sess_id, expires_at from claims where expires_at < UTC_TIMESTAMP()", True),
            ("la mesure ecrite en majuscules", "SELECT sess_id, expires_at FROM claims c WHERE c.EXPIRES_AT < UTC_TIMESTAMP()", True),
            ("la cle en majuscules", "SELECT sess_id, EXPIRES_AT FROM claims WHERE expires_at < UTC_TIMESTAMP()", False),
            ("un alias en majuscules", "SELECT sess_id, expires_at AS EXPIRES_AT FROM claims WHERE expires_at < UTC_TIMESTAMP()", False)):
        f = fonction_de(f'def porte():\n    stale = db.query("{sql}")\n' + ferme, "porte")
        with contextlib.redirect_stdout(io.StringIO()):
            trouvees = examine("porte", "temoin", f)
        if (trouvees == []) != saine or (not saine and not (len(trouvees) == 1 and "ne le rend pas" in trouvees[0])):
            print(f"❌ temoin « {titre} » : {trouvees or 'aucune faute'} — attendu : "
                  f"{'aucune faute' if saine else 'le SELECT ne rend pas ou ne mesure pas l echeance'}.")
            return 1
    # Deux listes lues par `query` : celle qu'on parcourt est saine, l'AUTRE ne rend pas
    # l'echeance. Une forme saine que ce controle refuse, et le dit dans son en-tete — mais
    # elle tient la regle « TOUTES les listes lues » : avec « l'une d'elles », une liste
    # fautive passerait derriere une bonne (mutation d'un sous-agent de relecture).
    f = fonction_de('def porte():\n' + liste
                    + '    autres = db.query("SELECT sess_id FROM claims WHERE opened_at < UTC_TIMESTAMP()")\n'
                    + ferme, "porte")
    with contextlib.redirect_stdout(io.StringIO()):
        trouvees = examine("porte", "temoin", f)
    if not (len(trouvees) == 1 and "ne le rend pas" in trouvees[0]):
        print(f"❌ temoin « une autre liste lue sans echeance » : {trouvees or 'aucune faute'} — "
              "ce controle ne regarde plus toutes les listes lues.")
        return 1
    # Le heredoc : la porte du repli vit dans un script shell, et c'est CE bloc qui est lu.
    coquille = "#!/bin/bash\npython3 - <<'PYEOF'\ndef porte():\n    return 1\nPYEOF\necho fin\n"
    if bloc_python(coquille) != "def porte():\n    return 1" or bloc_python("echo rien") is not None:
        print("❌ temoin : le bloc Python d'un script shell n'est plus extrait comme attendu.")
        return 1
    temoins += (("le SELECT degrade", "", ""), ("un autre SELECT porte l'echeance", "", ""),
                ("l'echeance dans le WHERE seulement", "", ""), ("l'echeance dans la projection seulement", "", ""),
                ("toutes les colonnes", "", ""), ("le heredoc d'un script shell", "", ""),
                ("toutes les colonnes d'une table nommee", "", ""), ("l'echeance sous son nom, par un alias", "", ""),
                ("une colonne voisine qui porte le mot", "", ""), ("l'echeance rendue sous un autre nom", "", ""),
                ("la mesure depuis une colonne voisine", "", ""),
                ("l'echeance en argument d'une fonction, sans alias", "", ""),
                ("l'echeance en argument, rendue sous un autre nom", "", ""),
                ("une fonction rendue sous le nom de l'echeance", "", ""), ("des lignes distinctes", "", ""),
                ("la cle entre accents graves", "", ""), ("un alias sans AS", "", ""),
                ("un commentaire en tete", "", ""), ("les mots du SQL en minuscules", "", ""),
                ("la cle en majuscules", "", ""), ("un alias en majuscules", "", ""),
                ("la mesure ecrite en majuscules", "", ""),
                ("une autre liste lue sans echeance", "", ""), ("l'echeance au bout d'une expression", "", ""))
    print(f"  ✅ témoins — {len(temoins)} portes fabriquées, chacune jugée comme attendu\n")

    fautes, vues = [], 0
    for fichier, nom, role in PORTES:
        source = source_de(brain, fichier)
        if source is None:
            fautes.append(f"{fichier} introuvable ou illisible — "
                          f"ce controle ne peut pas mesurer `{nom}`")
            continue
        f = fonction_de(source, nom)
        if f is None:
            fautes.append(f"`{nom}()` n'existe plus dans {fichier} — "
                          "renommee, retiree, ou la bascule a change de forme")
            continue
        vues += 1
        fautes += examine(nom, role, f)

    # 🔴 La commande ne doit PLUS ecrire : elle appelle le moteur et se replie.
    # Si elle s'y remettait, la bascule serait defaite — et aucune des
    # verifications ci-dessus ne le dirait, puisqu'elles portent ailleurs.
    src_cmd = source_de(brain, COMMANDE[0])
    f_cmd = fonction_de(src_cmd, COMMANDE[1]) if src_cmd else None
    if f_cmd is None:
        fautes.append(f"`{COMMANDE[1]}()` introuvable — la commande a disparu")
    else:
        lec, ecr = requetes(f_cmd)
        print(f"\n  la commande — `{COMMANDE[1]}` : {len(lec)} lecture(s), "
              f"{len(ecr)} ecriture(s)  (0 et 0 attendus depuis la bascule)")
        if lec or ecr or ecritures_illisibles(f_cmd) or fermetures_par_le_core(f_cmd):
            fautes.append(f"{COMMANDE[1]} ecrit ou lit en direct — "
                          "la bascule vers le moteur est defaite")

    if vues < len(PORTES):
        fautes.append(f"{vues} porte(s) sur {len(PORTES)} mesuree(s) — "
                      "un controle qui ne trouve plus ce qu'il mesure ne vaut rien")

    print()
    if fautes:
        print(f"  ❌ {len(fautes)} ecart(s) :")
        for f in fautes:
            print(f"       {f}")
        print()
        print("     Une commande qui LISTE selon un critere et FERME selon un autre")
        print("     annonce ce qu'elle a liste, et ferme autre chose. Rien ne leve.")
        return 1

    print(f"  ✅ les {len(PORTES)} portes tiennent le meme invariant — "
          f"le SELECT decide, la fermeture suit sa liste")
    return 0


if __name__ == "__main__":
    sys.exit(main())
