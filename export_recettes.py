"""
Archive le dossier `recettes/` dans un zip horodaté sous `dist/`.

Sert à sauvegarder la collection à part (le contenu de `recettes/` n'est pas
versionné, cf. .gitignore). Le zip contient un dossier `recettes/` à la racine
qui reproduit l'arborescence par provenance :

    recettes/hellofresh/<slug>/...
    recettes/cookbook/<plateforme>/<slug>/...
    recettes/manuel/<slug>/...

Lancement :
    python export_recettes.py                                  # tout
    python export_recettes.py --collection cookbook            # le carnet seulement
    python export_recettes.py --collection hellofresh --collection manuel

Nom produit : dist/recettes-HH-MM-DD-MM-YYYY.zip
              (heure-minute-jour-mois-annee, à l'instant de l'export)

Options :
    --collection    sous-dossier de recettes/ à inclure (répétable), ex.
                    `hellofresh`, `cookbook`, `cookbook/facebook`, `manuel`.
                    Défaut : tout.
    --recettes-dir  dossier source     (défaut : <racine>/recettes)
    --dist-dir      dossier de sortie  (défaut : <racine>/dist)

Les dossiers cachés (`.tmp-*` laissés par un téléchargement du carnet
interrompu) ne sont pas archivés.
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path

RACINE = Path(__file__).resolve().parent
NOM_FICHIER_RECETTE = "recette.md"


def _collection(rel: Path) -> str:
    """`cookbook/facebook/<slug>` -> `cookbook/facebook` ; `hellofresh/<slug>` -> `hellofresh`."""
    parents = rel.parts[:-1]
    if not parents:
        return "(racine)"
    return "/".join(parents[:2]) if parents[0] == "cookbook" else parents[0]


def exporter(recettes_dir: Path, dist_dir: Path, collections: list[str]) -> tuple[Path, Counter]:
    if not recettes_dir.is_dir():
        sys.exit(f"Dossier introuvable : {recettes_dir}")

    sources = [recettes_dir / c.strip("/\\") for c in collections] or [recettes_dir]
    for s in sources:
        if not s.is_dir():
            sys.exit(f"Collection introuvable : {s}")

    fichiers = sorted({
        p for s in sources for p in s.rglob("*")
        if p.is_file() and not any(part.startswith(".") for part in p.relative_to(recettes_dir).parts)
    })
    if not fichiers:
        sys.exit(f"Aucun fichier à archiver dans {', '.join(str(s) for s in sources)}")

    decompte = Counter(
        _collection(f.parent.relative_to(recettes_dir)) for f in fichiers if f.name == NOM_FICHIER_RECETTE
    )

    dist_dir.mkdir(parents=True, exist_ok=True)
    cible = dist_dir / datetime.now().strftime("recettes-%H-%M-%d-%m-%Y.zip")
    with zipfile.ZipFile(cible, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in fichiers:
            zf.write(f, Path("recettes") / f.relative_to(recettes_dir))

    return cible, decompte


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--collection", action="append", default=[],
                        help="sous-dossier de recettes/ à inclure (répétable) ; défaut : tout")
    parser.add_argument("--recettes-dir", type=Path, default=RACINE / "recettes")
    parser.add_argument("--dist-dir", type=Path, default=RACINE / "dist")
    args = parser.parse_args()

    cible, decompte = exporter(args.recettes_dir.resolve(), args.dist_dir.resolve(), args.collection)
    taille_mo = cible.stat().st_size / (1024 * 1024)
    print(f"Archive créée : {cible}  ({taille_mo:.1f} Mo)")
    for collection, n in sorted(decompte.items()):
        print(f"  {collection:24} {n} recette(s)")
    print(f"  {'total':24} {sum(decompte.values())} recette(s)")


if __name__ == "__main__":
    main()
