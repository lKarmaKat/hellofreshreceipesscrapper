"""
Doublons de recettes.

HelloFresh publie la meme recette sous plusieurs variantes (poulet Label Rouge
ou non, pates completes ou non, un legume qui change selon la semaine...). Ce
module les repere en comparant les INGREDIENTS (slug `type`, ramene a une
reference via doublons/equivalences.json) et les titres, puis range les
doublons dans `recettes/.corbeille/` sans rien effacer.

    python doublons.py analyser [--source DOSSIER] [--sortie FICHIER]
    python doublons.py retirer LISTE [--source DOSSIER] [--analyse FICHIER] [--confirmer]

`analyser` ecrit un JSON de familles (une version a garder + ses doublons, avec
un niveau par doublon). `retirer` lit une liste de dossiers (un par ligne) et
affiche le plan ; `--confirmer` les deplace. Les dossiers caches sont ignores
par le serveur et par export_recettes.py : la corbeille est donc invisible, et
restaurer = remettre le dossier dans `recettes/<source>/`.

Niveaux (du plus sur au moins sur) :
  1  memes ingredients (apres equivalences)
  2  un ingredient change (hors viande/poisson), titres proches
  3  meme plat : >= 70 % d'ingredients communs, titres tres proches
  4  seule la viande / le poisson / la proteine change (autre plat : a part)

Le skill /maj-doublons pilote tout ca.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import unicodedata
from pathlib import Path

import frontmatter

RACINE = Path(__file__).resolve().parent.parent
_FICHIER_TABLE = Path(__file__).resolve().parent / "doublons" / "equivalences.json"

SEUIL_TITRE_N2 = 0.4       # titres proches (Jaccard sur les mots)
SEUIL_TITRE_N3 = 0.6
SEUIL_TITRE_N4 = 0.3
SEUIL_INGREDIENTS_N3 = 0.7
MIN_INGREDIENTS = 3        # en dessous, trop peu d'information pour comparer


def _config() -> dict:
    data = json.loads(_FICHIER_TABLE.read_text(encoding="utf-8"))
    return {
        "eq": data.get("equivalences", {}),
        "placard": re.compile(data.get("placard", r"$^")),
        "proteine": re.compile(data.get("proteine", r"$^")),
        "vides": set(data.get("mots_vides", [])),
    }


def _sans_accents(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def _clef_ingredient(ing: dict, cfg: dict) -> str | None:
    """Slug de comparaison d'un ingredient, ou None s'il fait partie du placard."""
    t = ing.get("type") or re.sub(r"[^a-z0-9]+", "-", _sans_accents(str(ing.get("nom", ""))))
    if cfg["placard"].match(t):
        return None
    if t.startswith("vinaigre-"):
        return "vinaigre"
    m = re.match(r"(?:cube-de-)?bouillon-(?:cube-)?(?:de-)?(\w+?)-(?:ml|pc)$", t)
    if m:
        return "bouillon-" + m[1]
    t = re.sub(r"-(cc|cs|ml|filet)$", "", t)
    return cfg["eq"].get(t, t)


def _mots(titre: str, cfg: dict) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", _sans_accents(titre)) if w not in cfg["vides"]}


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def charger(source: Path, cfg: dict) -> list[dict]:
    """Recettes de `source` utilisables pour la comparaison, la version a garder en premier."""
    recettes = []
    for chemin in source.rglob("recette.md"):
        if any(p.startswith(".") for p in chemin.relative_to(source).parts):
            continue
        try:
            meta = frontmatter.load(chemin).metadata
        except Exception:
            continue
        noms = {}
        for ing in meta.get("ingredients") or []:
            if isinstance(ing, dict):
                clef = _clef_ingredient(ing, cfg)
                if clef:
                    noms[clef] = str(ing.get("nom", clef))
        if len(noms) < MIN_INGREDIENTS:
            continue
        titre = str(meta.get("titre", chemin.parent.name))
        brut = _sans_accents(titre + " " + " ".join(noms.values()))
        recettes.append({
            "dossier": chemin.parent.name,
            "titre": titre,
            "ings": frozenset(noms),
            "noms": noms,
            "mots": _mots(titre, cfg),
            "rang": ("label rouge" in brut, "complet" in brut),
        })
    # A garder en priorite : sans Label Rouge ni "complet", puis la plus recente (id Mongo croissant).
    recettes.sort(key=lambda r: r["dossier"], reverse=True)
    recettes.sort(key=lambda r: r["rang"])
    return recettes


def _niveau(r: dict, k: dict, cfg: dict) -> tuple[int, float] | None:
    a, b = r["ings"], k["ings"]
    titres = _jaccard(r["mots"], k["mots"])
    if a == b:
        return 1, titres
    ecart = max(len(a - b), len(b - a))
    proteine = any(cfg["proteine"].search(c) for c in a ^ b)
    if ecart == 1 and not proteine and titres >= SEUIL_TITRE_N2:
        return 2, titres
    if _jaccard(a, b) >= SEUIL_INGREDIENTS_N3 and titres >= SEUIL_TITRE_N3 and not proteine:
        return 3, titres
    if ecart == 1 and proteine and titres >= SEUIL_TITRE_N4:
        return 4, titres
    return None


def analyser(source: Path) -> dict:
    cfg = _config()
    recettes = charger(source, cfg)
    reps: list[dict] = []
    membres: list[list] = []
    for r in recettes:
        meilleur = None
        for n, k in enumerate(reps):
            v = _niveau(r, k, cfg)
            if v and (meilleur is None or (v[0], -v[1]) < (meilleur[0], -meilleur[1])):
                meilleur = (v[0], v[1], n)
        if meilleur:
            membres[meilleur[2]].append((meilleur[0], r))
        else:
            reps.append(r)
            membres.append([])

    def diff(k, r):
        return {
            "absent": [k["noms"][c] for c in sorted(k["ings"] - r["ings"])],
            "en_plus": [r["noms"][c] for c in sorted(r["ings"] - k["ings"])],
        }

    familles = [
        {
            "garder": {"titre": k["titre"], "dossier": k["dossier"]},
            "membres": [
                {"niveau": n, "titre": r["titre"], "dossier": r["dossier"], **diff(k, r)}
                for n, r in sorted(mem, key=lambda x: x[0])
            ],
        }
        for k, mem in zip(reps, membres) if mem
    ]
    familles.sort(key=lambda f: (-len(f["membres"]), f["garder"]["titre"]))
    compte = {n: sum(1 for f in familles for m in f["membres"] if m["niveau"] == n) for n in (1, 2, 3, 4)}
    return {"total": len(recettes), "familles": familles, "compte": compte}


def _cmd_analyser(args) -> int:
    source = Path(args.source).resolve()
    data = analyser(source)
    sortie = Path(args.sortie)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    sortie.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    c = data["compte"]
    print(f"{data['total']} recettes comparees dans {source}, {len(data['familles'])} familles.")
    print(f"  niveau 1 (memes ingredients)      : {c[1]}")
    print(f"  niveau 2 (un ingredient change)   : {c[2]}")
    print(f"  niveau 3 (meme plat, 2-3 change)  : {c[3]}")
    print(f"  niveau 4 (autre viande/poisson)   : {c[4]}  (a part, decoche par defaut)")
    print(f"Ecrit : {sortie}")
    return 0


def _cmd_retirer(args) -> int:
    source = Path(args.source).resolve()
    corbeille = source.parent / ".corbeille" / source.name
    lignes = sys.stdin.read() if args.liste == "-" else Path(args.liste).read_text(encoding="utf-8")
    dossiers = [l.strip() for l in lignes.splitlines() if l.strip()]
    gardes: set[str] = set()
    if args.analyse:
        data = json.loads(Path(args.analyse).read_text(encoding="utf-8"))
        gardes = {f["garder"]["dossier"] for f in data["familles"]}

    erreurs = []
    if len(set(dossiers)) != len(dossiers):
        erreurs.append("la liste contient des doublons")
    for d in dossiers:
        if "/" in d or "\\" in d or d.startswith("."):
            erreurs.append(f"nom invalide : {d}")
        elif not (source / d / "recette.md").is_file():
            erreurs.append(f"introuvable dans {source.name}/ : {d}")
        elif (corbeille / d).exists():
            erreurs.append(f"deja dans la corbeille : {d}")
        elif d in gardes:
            erreurs.append(f"c'est la version a GARDER d'une famille : {d}")
    if erreurs:
        print("Liste refusee, rien n'a ete deplace :")
        for e in erreurs[:20]:
            print("  -", e)
        if len(erreurs) > 20:
            print(f"  ... et {len(erreurs) - 20} autres")
        return 1

    print(f"{len(dossiers)} dossiers de {source} -> {corbeille}")
    if not args.confirmer:
        print("Simulation. Relancer avec --confirmer pour deplacer.")
        return 0
    corbeille.mkdir(parents=True, exist_ok=True)
    for d in dossiers:
        shutil.move(str(source / d), str(corbeille / d))
    restant = sum(1 for _ in source.rglob("recette.md"))
    print(f"Deplaces. Il reste {restant} recettes dans {source.name}/.")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    defaut = str(RACINE / "recettes" / "hellofresh")
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sp = p.add_subparsers(dest="cmd", required=True)

    a = sp.add_parser("analyser", help="ecrit le JSON des familles de doublons")
    a.add_argument("--source", default=defaut)
    a.add_argument("--sortie", default=str(RACINE / "dist" / "doublons" / "data.json"))
    a.set_defaults(fn=_cmd_analyser)

    r = sp.add_parser("retirer", help="deplace des dossiers dans recettes/.corbeille/")
    r.add_argument("liste", help="fichier (un dossier par ligne) ou - pour stdin")
    r.add_argument("--source", default=defaut)
    r.add_argument("--analyse", help="JSON de `analyser` : refuse de retirer une version a garder")
    r.add_argument("--confirmer", action="store_true", help="deplacer pour de bon (sinon simulation)")
    r.set_defaults(fn=_cmd_retirer)

    args = p.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
