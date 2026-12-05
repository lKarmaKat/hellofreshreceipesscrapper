"""
Extrait les URLs d'un export « Télécharger vos informations » de Facebook
(format JSON) et les ajoute à la file d'attente to_import.txt de
import_recettes.py.

Aucun tri « recette / pas recette » ici : c'est HelloFresh qui refuse ce qui
n'en est pas une (error_code CONTENT_EMPTY -> rejected.txt, voir
import_recettes.py). On se contente de dédoublonner et d'ordonner pour que les
contenus les plus susceptibles d'être des recettes passent en premier.

Lancement :
    python extraire_facebook.py <dossier_export_ou_fichier.json> [...]
    python extraire_facebook.py <...> --simuler     # bilan sans écrire to_import.txt

`<dossier>` : racine de l'export (ou n'importe quel dossier au-dessus des
fichiers). Fichiers lus, trouvés récursivement :
    likes_and_reactions*.json   « J'aime » / réactions : chaque entrée du
                                fichier sans suffixe porte une URL (les
                                variantes _1, _2... sont l'ancien format, sans
                                URL : ignorées).
    your_saved_items.json       éléments enregistrés (liens externes).
    collections.json            collections d'éléments enregistrés.
D'autres fichiers peuvent être passés explicitement.

Ordre d'envoi (rang croissant, puis les plus récents d'abord) :
    reels, vidéos, posts, permaliens, photos, autres, liens externes.
Les stories (/stories/) sont écartées : elles expirent en 24 h.

Dédoublonnage (URLs normalisées, url_source.normaliser_url) contre
imported.txt, les journaux de rejets (rejected.txt, recipe_rejected.txt,
extraction_failed.txt), la file actuelle et l'export lui-même.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from import_recettes import (
    FICHIER_A_IMPORTER,
    charger_urls_importees,
    charger_urls_rejetees,
    extraire_urls,
    lire_lignes,
)
from url_source import normaliser_url

MOTIFS_FICHIERS = ("likes_and_reactions*.json", "your_saved_items.json", "collections.json")

# Rang d'envoi. Les liens externes passent en dernier : dans un export Facebook
# ce sont surtout d'anciens articles de presse enregistrés, rarement des recettes.
RANGS = {"reel": 0, "video": 1, "post": 2, "permalien": 3, "photo": 4, "autre": 5, "externe": 6}


def classer(url: str) -> str | None:
    """Type d'URL (clé de RANGS), ou None si à écarter (story, pas du http)."""
    parties = urlsplit(url)
    if parties.scheme not in ("http", "https") or not parties.netloc:
        return None
    hote = parties.netloc.lower()
    chemin = parties.path.lower()
    if hote == "fb.watch":
        return "video"
    if hote == "facebook.com" or hote.endswith(".facebook.com"):
        if "/stories/" in chemin:
            return None
        if "/reel/" in chemin or "/reels/" in chemin:
            return "reel"
        if "/videos/" in chemin or chemin.startswith("/watch") or "/share/v/" in chemin or "/share/r/" in chemin:
            return "video"
        if "/posts/" in chemin or "/share/p/" in chemin:
            return "post"
        if "permalink" in chemin:
            return "permalien"
        if "/photo" in chemin:
            return "photo"
        return "autre"
    return "externe"


def trouver_fichiers(chemins: list[Path]) -> list[Path]:
    fichiers: list[Path] = []
    for chemin in chemins:
        if chemin.is_file():
            fichiers.append(chemin)
        elif chemin.is_dir():
            for motif in MOTIFS_FICHIERS:
                fichiers.extend(sorted(chemin.rglob(motif)))
        else:
            sys.exit(f"Introuvable : {chemin}")
    uniques = list(dict.fromkeys(f.resolve() for f in fichiers))
    return uniques


def urls_de(noeud, trouvees: list[str]) -> None:
    """Collecte, à toute profondeur : valeur du label « URL » et `external_context.url`."""
    if isinstance(noeud, dict):
        if noeud.get("label") == "URL" and isinstance(noeud.get("value"), str):
            trouvees.append(noeud["value"])
        ctx = noeud.get("external_context")
        if isinstance(ctx, dict) and isinstance(ctx.get("url"), str):
            trouvees.append(ctx["url"])
        for valeur in noeud.values():
            urls_de(valeur, trouvees)
    elif isinstance(noeud, list):
        for element in noeud:
            urls_de(element, trouvees)


def entrees_de(donnees) -> list[dict]:
    """Liste des entrées d'un fichier : la liste racine, ou la (les) liste(s) d'un objet racine (`saves_v2`)."""
    if isinstance(donnees, list):
        return [e for e in donnees if isinstance(e, dict)]
    if isinstance(donnees, dict):
        listes = [v for v in donnees.values() if isinstance(v, list)]
        if listes:
            return [e for liste in listes for e in liste if isinstance(e, dict)]
        return [donnees]
    return []


def lire_export(fichier: Path) -> list[tuple[str, int]]:
    """[(url, timestamp)] d'un fichier d'export. L'horodatage de l'entrée sert au tri (0 si absent/invalide)."""
    import json

    donnees = json.loads(fichier.read_text(encoding="utf-8"))
    resultat = []
    for entree in entrees_de(donnees):
        trouvees: list[str] = []
        urls_de(entree, trouvees)
        horodatage = entree.get("timestamp")
        horodatage = horodatage if isinstance(horodatage, int) and horodatage > 86400 else 0
        resultat.extend((u.strip(), horodatage) for u in trouvees if u.strip())
    return resultat


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("chemins", nargs="+", type=Path, help="dossier de l'export Facebook, ou fichier(s) .json")
    parser.add_argument("--simuler", action="store_true", help="afficher le bilan sans écrire to_import.txt")
    args = parser.parse_args()

    fichiers = trouver_fichiers(args.chemins)
    if not fichiers:
        sys.exit("Aucun fichier d'export reconnu (likes_and_reactions*.json, your_saved_items.json, collections.json).")

    brutes: list[tuple[str, int]] = []
    for fichier in fichiers:
        trouvees = lire_export(fichier)
        print(f"{fichier.name} : {len(trouvees)} URL(s)")
        brutes.extend(trouvees)

    deja = charger_urls_importees() | charger_urls_rejetees()
    deja |= {normaliser_url(u) for u in extraire_urls(lire_lignes(FICHIER_A_IMPORTER))}

    candidates: dict[str, tuple[int, int, str, str]] = {}  # clé normalisée -> (rang, -horodatage, url, type)
    ecartees = Counter()
    for url, horodatage in brutes:
        genre = classer(url)
        if genre is None:
            ecartees["story / non http"] += 1
            continue
        cle = normaliser_url(url)
        if cle in deja:
            ecartees["déjà importée / rejetée / en file"] += 1
            continue
        if cle in candidates:
            ecartees["doublon dans l'export"] += 1
            continue
        candidates[cle] = (RANGS[genre], -horodatage, url, genre)

    ordonnees = sorted(candidates.values())
    par_genre = Counter(c[3] for c in ordonnees)

    print(f"\n{len(ordonnees)} nouvelle(s) URL(s) à ajouter à la file :")
    for genre in RANGS:
        if par_genre[genre]:
            print(f"  {genre:<10} {par_genre[genre]}")
    for motif, n in ecartees.items():
        print(f"écartées — {motif} : {n}")

    if not ordonnees:
        return
    if args.simuler:
        print("\n(--simuler : to_import.txt non modifié.)")
        return

    existantes = lire_lignes(FICHIER_A_IMPORTER)
    FICHIER_A_IMPORTER.write_text("\n".join(existantes + [c[2] for c in ordonnees]) + "\n", encoding="utf-8")
    print(f"\n{len(ordonnees)} URL(s) ajoutée(s) à {FICHIER_A_IMPORTER.name} (après les {len(extraire_urls(existantes))} déjà en file).")
    print("Étape suivante : python import_recettes.py --limite 30   (premier run de contrôle)")


if __name__ == "__main__":
    main()
