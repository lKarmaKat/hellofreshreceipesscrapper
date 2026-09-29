"""
Serveur local de la collection de recettes.

Rôle :
  - découvre les  recette.md  à toute profondeur sous recettes/ :
        recettes/hellofresh/<slug>/            recettes HelloFresh
        recettes/cookbook/<plateforme>/<slug>/ carnet HelloFresh (Facebook, Marmiton...)
        recettes/manuel/<slug>/                recettes saisies à la main
    le slug (nom du dossier feuille) identifie la recette dans l'API ; la
    provenance se déduit du chemin
  - parse le frontmatter YAML avec python-frontmatter (PyYAML)
  - normalise (cuisine "a, b" -> ["a", "b"], champs absents -> valeurs sûres)
  - calcule la saisonnalité des légumes (saison.py + saison/legumes.json)
  - expose une API JSON, sert les images, sert le viewer (même origine -> pas de CORS)

Lancement :
    pip install -r requirements.txt
    python app.py                      # -> http://127.0.0.1:8000

Config (variables d'environnement, toutes optionnelles) :
    RECETTES_DIR   dossier des recettes   (défaut : <racine repo>/recettes)
    VIEWER_DIR     dossier du viewer      (défaut : <racine repo>/viewer)
    HOST           interface d'écoute     (défaut : 127.0.0.1)
    PORT           port TCP               (défaut : 8000)
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import frontmatter
from flask import Flask, abort, jsonify, send_from_directory
from werkzeug.exceptions import NotFound

import saison

# --------------------------------------------------------------------------- #
# Config                                                                       #
# --------------------------------------------------------------------------- #
RACINE = Path(__file__).resolve().parent.parent
RECETTES_DIR = Path(os.environ.get("RECETTES_DIR", RACINE / "recettes")).resolve()
VIEWER_DIR = Path(os.environ.get("VIEWER_DIR", RACINE / "viewer")).resolve()
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))

NOM_FICHIER_RECETTE = "recette.md"

app = Flask(__name__, static_folder=None)  # on gère nos routes statiques nous-mêmes
app.json.ensure_ascii = False   # accents lisibles dans les réponses JSON
app.json.sort_keys = False      # garde l'ordre des clés qu'on construit


# --------------------------------------------------------------------------- #
# Normalisation du frontmatter                                                 #
# --------------------------------------------------------------------------- #
def _humaniser_slug(slug: str) -> str:
    return slug.replace("-", " ").replace("_", " ").strip().capitalize()


def _liste_cuisines(valeur) -> list[str]:
    """`"mexican, italian"` -> `["mexican", "italian"]`. None / "" -> []."""
    if not valeur:
        return []
    elements = valeur if isinstance(valeur, list) else str(valeur).split(",")
    return [str(c).strip() for c in elements if str(c).strip()]


def _liste_objets(valeur) -> list[dict]:
    """tags / ingredients : ne garde que les entrées qui sont des mappings."""
    if not isinstance(valeur, list):
        return []
    return [dict(x) for x in valeur if isinstance(x, dict)]


def _liste_slugs(valeur) -> list[str]:
    """
    allergenes : force chaque item en str.
    Garde-fou YAML 1.1 (PyYAML) : `- no` / `- on` non quotés seraient parsés en bool.
    """
    if not isinstance(valeur, list):
        return []
    return [str(x).strip() for x in valeur if str(x).strip()]


def _resoudre_image(chemin: str, chemin_relatif) -> str | None:
    """
    Chemin relatif du frontmatter -> URL absolue, ou None si le fichier manque.
    `chemin` = dossier de la recette relatif à RECETTES_DIR (`hellofresh/<slug>`).
    """
    if not chemin_relatif:
        return None
    rel = str(chemin_relatif).lstrip("/")
    if not (RECETTES_DIR / chemin / rel).is_file():
        return None
    return f"/recettes/{chemin}/{rel}"


def _liste_ingredients(valeur, chemin: str) -> list[dict]:
    """
    Comme _liste_objets, mais la clé `image` de chaque ingrédient (chemin relatif
    `images/ingredient-*.png` écrit par le scraper) est résolue en URL absolue,
    ou None si le fichier n'est pas sur le disque (download best effort côté
    scraper). Clé laissée telle quelle si l'ingrédient n'a pas de visuel.
    """
    ingredients = _liste_objets(valeur)
    for ing in ingredients:
        if "image" in ing:
            ing["image"] = _resoudre_image(chemin, ing.get("image"))
    return ingredients


_RE_IMG_CORPS = re.compile(r"!\[([^\]]*)\]\(\s*(?:\./)?images/")


def _absolutiser_images_corps(corps: str, chemin: str) -> str:
    """`![x](images/step-1.jpg)` -> `![x](/recettes/<chemin>/images/step-1.jpg)`."""
    return _RE_IMG_CORPS.sub(lambda m: f"![{m[1]}](/recettes/{chemin}/images/", corps or "")


def _provenance(chemin: str, meta: dict) -> str:
    """
    Déduite du chemin (le dossier fait foi) :
      hellofresh/<slug>             -> hellofresh
      cookbook/<plateforme>/<slug>  -> <plateforme>   (facebook, marmiton...)
      manuel/<slug>, <autre>/<slug> -> manuel, <autre>
      <slug> (à la racine)          -> plateforme / source du frontmatter, sinon manuel
    """
    parents = chemin.split("/")[:-1]
    if parents and parents[0] == "cookbook":
        return parents[1] if len(parents) > 1 else str(meta.get("plateforme") or "cookbook")
    if parents:
        return parents[0]
    return str(meta.get("plateforme") or meta.get("source") or "manuel")


def normaliser(slug: str, chemin: str, post: "frontmatter.Post") -> tuple[dict, str | None]:
    """(frontmatter + contenu) -> dict prêt pour l'API. Retourne (recette, avertissement)."""
    meta = post.metadata if isinstance(post.metadata, dict) else {}
    avertissement = None

    titre = meta.get("titre")
    if not titre:
        titre = _humaniser_slug(slug)
        avertissement = "titre manquant dans le frontmatter"

    ingredients = _liste_ingredients(meta.get("ingredients"), chemin)

    recette = {
        "slug": slug,
        "id": meta.get("id") or slug,
        "source": meta.get("source") or "manuel",
        "provenance": _provenance(chemin, meta),
        "plateforme": meta.get("plateforme"),
        "chemin": chemin,
        "titre": titre,
        "sous_titre": meta.get("sous_titre"),
        "temps_total_min": meta.get("temps_total_min"),
        "temps_prepa_min": meta.get("temps_prepa_min"),
        "calories_kcal": meta.get("calories_kcal"),
        "proteines_g": meta.get("proteines_g"),
        "glucides_g": meta.get("glucides_g"),
        "lipides_g": meta.get("lipides_g"),
        "difficulte": meta.get("difficulte"),
        "portions": meta.get("portions"),
        "cuisine": _liste_cuisines(meta.get("cuisine")),
        "tags": _liste_objets(meta.get("tags")),
        "allergenes": _liste_slugs(meta.get("allergenes")),
        "ingredients": ingredients,
        "saison": saison.analyser(ingredients),
        "image_principale": _resoudre_image(chemin, meta.get("image_principale")),
        "url": meta.get("url"),
    }
    return recette, avertissement


# --------------------------------------------------------------------------- #
# Découverte / lecture des fichiers                                            #
# --------------------------------------------------------------------------- #
def _lire_post(fichier: Path) -> "frontmatter.Post":
    """Lecture UTF-8 explicite (l'encodage locale par défaut est peu fiable sous Windows)."""
    return frontmatter.load(str(fichier), encoding="utf-8")


def _scanner() -> tuple[dict[str, str], list[dict]]:
    """
    Tous les dossiers de recettes, à toute profondeur : {slug: chemin relatif}.
    Slug = nom du dossier feuille (unique en pratique : préfixé par l'id pour
    HelloFresh et le carnet). Deux dossiers de même nom -> le second en erreur.
    Dossiers cachés ignorés (`.tmp-*` du téléchargeur du carnet en cours d'écriture).
    """
    chemins: dict[str, str] = {}
    erreurs: list[dict] = []
    if not RECETTES_DIR.is_dir():
        return chemins, erreurs
    for fichier in sorted(RECETTES_DIR.rglob(NOM_FICHIER_RECETTE)):
        rel = fichier.parent.relative_to(RECETTES_DIR)
        if not rel.parts or any(p.startswith(".") for p in rel.parts):
            continue
        slug, chemin = rel.name, rel.as_posix()
        if slug in chemins:
            erreurs.append({"slug": slug, "message": f"nom de dossier en double : {chemins[slug]} et {chemin} (ignoré)"})
            continue
        chemins[slug] = chemin
    return chemins, erreurs


def charger_recettes() -> tuple[list[dict], list[dict]]:
    """Re-scanne RECETTES_DIR à chaque appel. Retourne (recettes, erreurs)."""
    recettes: list[dict] = []

    if not RECETTES_DIR.is_dir():
        return recettes, [{"slug": None, "message": f"dossier introuvable : {RECETTES_DIR}"}]

    chemins, erreurs = _scanner()
    for slug, chemin in chemins.items():
        fichier = RECETTES_DIR / chemin / NOM_FICHIER_RECETTE
        try:
            post = _lire_post(fichier)
        except Exception as e:  # un .md cassé ne doit pas casser toute la liste
            erreurs.append({"slug": slug, "message": str(e).strip()})
            continue

        recette, avertissement = normaliser(slug, chemin, post)
        recette["_corps"] = post.content
        recettes.append(recette)
        if avertissement:
            erreurs.append({"slug": slug, "message": avertissement})

    recettes.sort(key=lambda r: (r["titre"] or "").lower())
    return recettes, erreurs


def _sans_corps(recette: dict) -> dict:
    return {k: v for k, v in recette.items() if k != "_corps"}


# --------------------------------------------------------------------------- #
# Routes API                                                                   #
# --------------------------------------------------------------------------- #
@app.get("/api/recettes")
def api_liste():
    recettes, erreurs = charger_recettes()
    reponse = jsonify({"recettes": [_sans_corps(r) for r in recettes], "erreurs": erreurs})
    reponse.headers["Cache-Control"] = "no-store"
    return reponse


@app.get("/api/recettes/<slug>")
def api_detail(slug: str):
    chemin = _scanner()[0].get(slug)
    if not chemin:
        return jsonify({"erreur": "recette introuvable", "slug": slug}), 404
    fichier = RECETTES_DIR / chemin / NOM_FICHIER_RECETTE

    try:
        post = _lire_post(fichier)
    except Exception as e:
        return jsonify({"erreur": "recette illisible", "slug": slug, "message": str(e).strip()}), 422

    recette, _ = normaliser(slug, chemin, post)
    recette["corps"] = _absolutiser_images_corps(post.content, chemin)
    reponse = jsonify(recette)
    reponse.headers["Cache-Control"] = "no-store"
    return reponse


# --------------------------------------------------------------------------- #
# Routes statiques : images des recettes + viewer                              #
# --------------------------------------------------------------------------- #
@app.get("/recettes/<path:chemin>")
def media_recette(chemin: str):
    if not RECETTES_DIR.is_dir():
        abort(404)
    return send_from_directory(RECETTES_DIR, chemin)  # rejette les ".." lui-même


@app.get("/")
def viewer_index():
    return _servir_viewer("index.html")


@app.get("/<path:fichier>")
def viewer_statique(fichier: str):
    return _servir_viewer(fichier)


def _servir_viewer(fichier: str):
    try:
        return send_from_directory(VIEWER_DIR, fichier)
    except NotFound:
        if fichier == "index.html":
            return _page_viewer_absent(), 200, {"Content-Type": "text/html; charset=utf-8"}
        raise


def _page_viewer_absent() -> str:
    return (
        "<h1>Viewer pas encore en place</h1>"
        f"<p>Dépose <code>index.html</code>, <code>style.css</code> et <code>app.js</code> "
        f"dans <code>{VIEWER_DIR}</code>.</p>"
        "<p>L'API tourne déjà : <a href='/api/recettes'>/api/recettes</a></p>"
    )


# --------------------------------------------------------------------------- #
# Point d'entrée                                                               #
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    # debug/reloader seulement en local ; jamais quand on expose sur le réseau (Pi)
    debug = HOST in ("127.0.0.1", "localhost", "::1")
    # ASCII uniquement : la console Windows (cp1252) casse les accents dans stdout
    print(f"recettes : {RECETTES_DIR}")
    print(f"viewer   : {VIEWER_DIR}")
    print(f"url      : http://{HOST}:{PORT}  (debug={debug})")
    app.run(host=HOST, port=PORT, debug=debug)
