"""
Télécharge les recettes du carnet HelloFresh (cookbook : recettes importées
depuis Facebook, Marmiton, ...) au format de la collection locale :

    recettes/cookbook/<plateforme>/<id>-<slug>/recette.md
                                              images/hero.jpg
                                              images/ingredient-<slug>.png

Même format de `recette.md` que les recettes HelloFresh (voir CLAUDE.md),
avec en plus `plateforme` (facebook, marmiton...) et `maj_carnet` (updatedAt
de l'entrée du carnet, sert à la re-synchronisation).

Lancement :
    pip install -r requirements.txt
    # .env : mêmes HF_BEARER_TOKEN / HF_PUBLIC_ID que import_recettes.py
    python telecharger_recettes.py             # nouvelles + modifiées
    python telecharger_recettes.py --simuler   # affiche ce qui serait fait
    python telecharger_recettes.py --force     # re-télécharge tout

Mémoire du script : aucun registre séparé. Les `recette.md` déjà présents sous
recettes/cookbook/ font foi (champs `url`, `id`, `maj_carnet`). Supprimer un
dossier => la recette est re-téléchargée au run suivant.

Synchronisation, par recette :
    absente en local                       -> téléchargée
    présente, carnet modifié depuis        -> re-téléchargée (écrase le dossier)
    présente, inchangée                    -> sautée
    présente en local, plus dans le carnet -> conservée, signalée

Doublons du carnet : importer deux fois la même URL crée deux entrées (ids
différents). La clé d'une recette est donc son URL source normalisée
(url_source.normaliser_url), pas l'id ni le titre (deux posts différents
peuvent porter le même titre). Une seule entrée par URL est téléchargée : celle
déjà présente en local, sinon la plus récemment modifiée. Les doublons sont
listés en fin de run pour être supprimés à la main dans le carnet.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import sys
import time
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import frontmatter
import requests
from dotenv import load_dotenv

from url_source import nom_domaine, normaliser_url

RACINE = Path(__file__).resolve().parent
DOSSIER_COOKBOOK = RACINE.parent / "recettes" / "cookbook"
URL_API_LISTE = "https://www.hellofresh.fr/gw/cookbook/v1/external-recipes"
URL_API_DETAIL = "https://www.hellofresh.fr/gw/cookbook/v2/recipes/{id}"
URL_MEDIA = "https://media.hellofresh.com/w_{largeur},q_auto,f_auto,c_limit,fl_lossy/hellofresh_s3{chemin}"
LARGEUR_IMAGE_INGREDIENT = 200
LIMITE_PAGE = 20
LOT = 3
TIMEOUT_S = 60
PORTIONS_CIBLE = 2
PREFIXE_TMP = ".tmp-"

# Le nom du paramètre de pagination n'a pas été capturé (seule la 1re page est
# dans le HAR) : on essaie ces noms dans l'ordre, jusqu'à obtenir une page neuve.
NOMS_PARAM_CURSEUR = ("cursor", "next_cursor", "after", "page_token")

# source_platform sans valeur utile -> on déduit la plateforme du domaine de l'URL.
PLATEFORMES_GENERIQUES = {"", "web", "website", "url", "other", "unknown", "manual", "link"}

# Allergènes : slugs alignés sur ceux des recettes HelloFresh (`peanuts`,
# `cashew_nuts`, `traces-of-milk`...). Clé = nom normalisé (_clef_allergene).
ALLERGENES = {
    "peanut": "peanuts", "peanuts": "peanuts", "arachide": "peanuts", "arachides": "peanuts",
    "egg": "egg", "eggs": "egg", "oeuf": "egg", "oeufs": "egg",
    "milk": "milk", "dairy": "milk", "lactose": "milk", "lait": "milk",
    "soy": "soya", "soya": "soya", "soja": "soya",
    "tree_nuts": "nuts", "nuts": "nuts", "nut": "nuts", "fruits_a_coque": "nuts",
    "walnut": "walnuts", "walnuts": "walnuts", "noix": "walnuts",
    "almond": "almonds", "almonds": "almonds", "amande": "almonds", "amandes": "almonds",
    "hazelnut": "hazelnuts", "hazelnuts": "hazelnuts", "noisette": "hazelnuts", "noisettes": "hazelnuts",
    "cashew": "cashew_nuts", "cashews": "cashew_nuts", "cashew_nuts": "cashew_nuts",
    "pistachio": "pistachio", "pistachios": "pistachio",
    "sesame": "sesame", "sesame_seeds": "sesame",
    "mustard": "mustard", "moutarde": "mustard",
    "celery": "celery", "celeri": "celery",
    "fish": "fish", "poisson": "fish",
    "shellfish": "crustaceans", "crustacean": "crustaceans", "crustaceans": "crustaceans", "crustaces": "crustaceans",
    "mollusc": "molluscs", "molluscs": "molluscs", "mollusks": "molluscs", "mollusques": "molluscs",
    "sulfites": "sulphites", "sulphites": "sulphites", "sulfite": "sulphites",
    "gluten": "gluten", "wheat": "wheat", "ble": "wheat", "lupin": "lupin",
}

# YAML 1.1 (PyYAML) : ces mots non quotés deviendraient des booléens / null.
_MOTS_YAML_RESERVES = {"y", "n", "yes", "no", "on", "off", "true", "false", "null", "~"}


def _print(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- #
# Utilitaires texte / YAML                                                     #
# --------------------------------------------------------------------------- #
def slugify(texte) -> str:
    """Même règle que slugify() de hellofresh_menu_extract/script.js."""
    s = unicodedata.normalize("NFD", str(texte or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def texte(valeur) -> str:
    """L'API renvoie parfois des entités HTML (`Plat d&#39;Orzo`)."""
    return html.unescape(str(valeur or "")).strip()


def yaml_str(valeur) -> str:
    """Chaîne YAML entre guillemets doubles. Une chaîne JSON est une chaîne YAML valide."""
    return json.dumps(str(valeur), ensure_ascii=False)


def yaml_slug(valeur: str) -> str:
    """Slug non quoté (comme script.js), sauf s'il serait mal typé par PyYAML."""
    if re.fullmatch(r"[a-z][a-z0-9_-]*", valeur) and valeur not in _MOTS_YAML_RESERVES:
        return valeur
    return yaml_str(valeur)


def nombre(valeur):
    """amount de l'API -> int/float, ou None. Accepte `"0,5"`, `"1/2"`."""
    if isinstance(valeur, bool):
        return None
    if isinstance(valeur, (int, float)):
        n = float(valeur)
    else:
        s = str(valeur or "").strip().replace(",", ".")
        m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", s)
        try:
            n = int(m[1]) / int(m[2]) if m else float(s)
        except (ValueError, ZeroDivisionError):
            return None
    if n <= 0:
        return None
    return int(n) if n.is_integer() else round(n, 3)


def duree_min(iso) -> int | None:
    """`PT1H15M` -> 75. Même regex que parseDureeISO() de script.js."""
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?", str(iso or ""))
    if not m or not (m[1] or m[2]):
        return None
    return int(m[1] or 0) * 60 + int(m[2] or 0)


def parse_date(valeur) -> datetime | None:
    """ISO de l'API (`...Z`) ou datetime relu par PyYAML (si retapé sans guillemets)."""
    if isinstance(valeur, datetime):
        d = valeur
    else:
        try:
            d = datetime.fromisoformat(str(valeur or "").strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _clef_allergene(nom: str) -> str:
    return slugify(nom).replace("-", "_")


def slug_allergene(allergene: dict) -> str:
    base = _clef_allergene(texte(allergene.get("name")))
    if not base:
        return ""
    slug = ALLERGENES.get(base, base)
    return f"traces-of-{slug}" if allergene.get("tracesOf") else slug


# --------------------------------------------------------------------------- #
# Conversion détail cookbook -> recette.md                                     #
# --------------------------------------------------------------------------- #
def plateforme_de(entree: dict) -> str:
    """Nom du sous-dossier : source_platform, sinon domaine de l'URL, sinon `autre`."""
    p = slugify(entree.get("source_platform") or (entree.get("source") or {}).get("sourcePlatform"))
    if p not in PLATEFORMES_GENERIQUES:
        return p
    return slugify(nom_domaine(entree.get("url") or entree.get("websiteUrl"))) or "autre"


def nom_dossier(recette_id: str, titre: str) -> str:
    """`<id>-<slug>` comme script.js : deux recettes du carnet peuvent avoir le même titre."""
    slug = slugify(titre)
    return f"{recette_id}-{slug}" if slug else recette_id


def url_image_ingredient(chemin) -> str | None:
    """
    Vignette d'ingrédient. `/ingredient/<id>-<hash>.png` = catalogue HelloFresh,
    servi par media.hellofresh.com comme dans script.js. `/image/...` = visuel
    générique partagé par tous les ingrédients inconnus du catalogue : ignoré.
    """
    chemin = str(chemin or "")
    if chemin.startswith("/ingredient/"):
        return URL_MEDIA.format(largeur=LARGEUR_IMAGE_INGREDIENT, chemin=chemin)
    return None


def choisir_yield(detail: dict) -> dict | None:
    yields = [y for y in detail.get("yields") or [] if isinstance(y, dict)]
    if not yields:
        return None
    return next((y for y in yields if y.get("yields") == PORTIONS_CIBLE), yields[-1])


@dataclass
class Ingredient:
    nom: str
    quantite: str
    qte: float | int | None
    unite: str | None
    url_image: str | None
    fichier_image: str | None = None  # renseigné si la vignette a été téléchargée


def construire_ingredients(detail: dict, yield_choisi: dict | None) -> list[Ingredient]:
    """
    Ordre = liste `ingredients` du détail (ordre de la recette d'origine), quantités
    prises dans le yield choisi. Un ingrédient absent du yield reste listé sans
    quantité ; un id présent seulement dans le yield est ajouté à la fin.
    """
    quantites = {q.get("id"): q for q in (yield_choisi or {}).get("ingredients") or [] if isinstance(q, dict)}
    metas = [m for m in detail.get("ingredients") or [] if isinstance(m, dict)]
    ids_metas = {m.get("id") for m in metas}
    metas += [{"id": i} for i in quantites if i not in ids_metas]

    resultat = []
    for meta in metas:
        q = quantites.get(meta.get("id"), {})
        qte = nombre(q.get("amount"))
        unite = texte(q.get("unit"))
        quantite = f"{'' if qte is None else qte} {unite}".strip()
        resultat.append(Ingredient(
            nom=texte(meta.get("name")) or str(meta.get("id") or "?"),
            quantite=quantite,
            qte=qte,
            unite=unite if qte is not None else None,
            url_image=url_image_ingredient(meta.get("imagePath")),
        ))
    return resultat


def _nutriment(detail: dict, *noms: str):
    for n in detail.get("nutrition") or []:
        if isinstance(n, dict) and texte(n.get("name")).lower() in noms:
            return nombre(n.get("amount"))
    return None


def construire_frontmatter(detail: dict, entree: dict, plateforme: str,
                           ingredients: list[Ingredient], yield_choisi: dict | None, hero: bool) -> str:
    lignes = ["---", "source: cookbook", f"plateforme: {yaml_slug(plateforme)}", f"id: {detail['id']}"]

    def champ(cle: str, valeur, brut: bool = False) -> None:
        if valeur is None or valeur == "":
            return
        lignes.append(f"{cle}: {valeur if brut else yaml_str(valeur)}")

    champ("titre", texte(detail.get("name")) or texte(entree.get("title")))
    champ("sous_titre", texte(detail.get("headline") or entree.get("headline")))
    champ("temps_total_min", duree_min(detail.get("totalTime") or entree.get("total_time")), brut=True)
    champ("temps_prepa_min", duree_min(detail.get("prepTime") or entree.get("prep_time")), brut=True)
    kcal = next((nombre(n.get("amount")) for n in detail.get("nutrition") or []
                 if isinstance(n, dict) and n.get("unit") == "kcal"), None)
    champ("calories_kcal", kcal, brut=True)
    champ("proteines_g", _nutriment(detail, "protéines", "protein", "proteins"), brut=True)
    champ("glucides_g", _nutriment(detail, "glucides", "carbohydrate", "carbohydrates"), brut=True)
    champ("lipides_g", _nutriment(detail, "matières grasses", "fat"), brut=True)
    champ("difficulte", nombre(detail.get("difficulty")), brut=True)
    champ("portions", (yield_choisi or {}).get("yields"), brut=True)
    if hero:
        lignes.append("image_principale: images/hero.jpg")
    champ("url", texte(detail.get("websiteUrl") or (detail.get("source") or {}).get("url") or entree.get("url")))
    champ("maj_carnet", detail.get("updatedAt") or entree.get("updated_at"))

    def bloc(cle: str, elements: list[str]) -> None:
        # `cle: []` sur une ligne quand vide (cf. blocListe de script.js).
        lignes.extend([f"{cle}:", *elements] if elements else [f"{cle}: []"])

    tags = []
    for t in detail.get("tags") or []:
        nom = texte((t or {}).get("name"))
        if nom and slugify(nom):
            tags.append(f"  - {{ nom: {yaml_str(nom)}, type: {yaml_slug(slugify(nom))} }}")
    bloc("tags", tags)

    allergenes = list(dict.fromkeys(filter(None, (slug_allergene(a) for a in detail.get("allergens") or []
                                                 if isinstance(a, dict)))))
    bloc("allergenes", [f"  - {yaml_slug(a)}" for a in allergenes])

    lignes_ing = []
    for ing in ingredients:
        champs = [f"nom: {yaml_str(ing.nom)}", f"quantite: {yaml_str(ing.quantite)}"]
        if ing.qte is not None:
            champs += [f"qte: {ing.qte}", f"unite: {yaml_str(ing.unite or '')}"]
        if ing.fichier_image:
            champs.append(f"image: images/{ing.fichier_image}")
        lignes_ing.append(f"  - {{ {', '.join(champs)} }}")
    bloc("ingredients", lignes_ing)

    lignes += ["---", ""]
    return "\n".join(lignes)


def construire_corps(detail: dict) -> str:
    """Description en intro, puis le même format d'étapes que construireCorps() de script.js."""
    corps = ""
    description = texte(detail.get("description"))
    if description:
        corps += description + "\n\n"
    corps += "## Instructions\n\n"
    etapes = sorted((s for s in detail.get("steps") or [] if isinstance(s, dict)), key=lambda s: s.get("index") or 0)
    for numero, etape in enumerate(etapes, start=1):
        index = etape.get("index") or numero
        corps += f"### {index}. Étape {index}\n\n"
        for ligne in texte(etape.get("instructions")).splitlines():
            if ligne.strip():
                corps += f"- {ligne.strip()}\n"
        corps += "\n"
    return corps


# --------------------------------------------------------------------------- #
# API HelloFresh                                                               #
# --------------------------------------------------------------------------- #
class TokenExpire(Exception):
    pass


@dataclass
class Api:
    session: requests.Session
    token: str
    public_id: str
    country: str
    locale: str

    def _get(self, url: str, **params) -> dict:
        reponse = self.session.get(
            url,
            params={"country": self.country, "hf_public_id": self.public_id, "locale": self.locale, **params},
            headers={"authorization": f"Bearer {self.token}", "x-requested-by": "inspire"},
            timeout=TIMEOUT_S,
        )
        if reponse.status_code == 401:
            raise TokenExpire()
        reponse.raise_for_status()
        return reponse.json()

    def lister(self) -> tuple[list[dict], int | None]:
        """Toutes les entrées du carnet (pagination par curseur). Retourne (entrées, total annoncé)."""
        page = self._get(URL_API_LISTE, limit=LIMITE_PAGE)
        entrees = list(page.get("data") or [])
        vus = {e.get("id") for e in entrees}
        pagination = page.get("pagination") or {}
        total = pagination.get("total_count")
        noms_a_essayer = list(NOMS_PARAM_CURSEUR)

        while pagination.get("has_more") and pagination.get("next_cursor") and noms_a_essayer:
            curseur = pagination["next_cursor"]
            page = self._get(URL_API_LISTE, limit=LIMITE_PAGE, **{noms_a_essayer[0]: curseur})
            nouvelles = [e for e in page.get("data") or [] if e.get("id") not in vus]
            if not nouvelles:
                # L'API a ignoré le paramètre (elle renvoie une page déjà vue) : nom suivant.
                noms_a_essayer.pop(0)
                continue
            noms_a_essayer = noms_a_essayer[:1]  # le bon nom est trouvé, on s'y tient
            entrees += nouvelles
            vus.update(e.get("id") for e in nouvelles)
            pagination = page.get("pagination") or {}
            if pagination.get("next_cursor") == curseur:
                break

        return entrees, total

    def detail(self, recette_id: str) -> dict:
        return self._get(URL_API_DETAIL.format(id=recette_id))

    def telecharger(self, url: str) -> bytes:
        """Image : pas d'en-tête d'auth (URL S3 présignée ou CDN public)."""
        reponse = self.session.get(url, timeout=TIMEOUT_S)
        reponse.raise_for_status()
        if not reponse.content:
            raise ValueError("réponse vide")
        return reponse.content


# --------------------------------------------------------------------------- #
# Index local                                                                  #
# --------------------------------------------------------------------------- #
@dataclass
class RecetteLocale:
    dossier: Path
    id: str
    url: str
    maj_carnet: datetime | None


def indexer_local(racine: Path) -> tuple[dict[str, RecetteLocale], list[str]]:
    """recettes/cookbook/<plateforme>/<dossier>/recette.md -> {clé URL (ou `id:<id>`) : recette}."""
    index: dict[str, RecetteLocale] = {}
    erreurs: list[str] = []
    if not racine.is_dir():
        return index, erreurs
    for fichier in sorted(racine.glob("*/*/recette.md")):
        if fichier.parent.name.startswith(PREFIXE_TMP):
            continue
        try:
            meta = frontmatter.load(str(fichier), encoding="utf-8").metadata
        except Exception as e:
            erreurs.append(f"{fichier.parent.relative_to(racine)} : {str(e).strip()}")
            continue
        locale = RecetteLocale(
            dossier=fichier.parent,
            id=str(meta.get("id") or ""),
            url=str(meta.get("url") or ""),
            maj_carnet=parse_date(meta.get("maj_carnet")),
        )
        index[cle_recette(locale.url, locale.id)] = locale
    return index, erreurs


def cle_recette(url: str, recette_id: str) -> str:
    return normaliser_url(url) or f"id:{recette_id}"


# --------------------------------------------------------------------------- #
# Téléchargement d'une recette                                                 #
# --------------------------------------------------------------------------- #
def ecrire_recette(api: Api, entree: dict, racine: Path, ancienne: RecetteLocale | None) -> dict:
    """
    Détail + images -> dossier temporaire, puis remplacement de l'ancien dossier
    et renommage : jamais de recette à moitié écrite. Ne lève pas (sauf token
    expiré) : le résultat porte l'erreur.
    """
    recette_id = entree["id"]
    tmp = None
    try:
        detail = api.detail(recette_id)
        detail.setdefault("id", recette_id)
        plateforme = plateforme_de({**detail, **entree})
        titre = texte(detail.get("name")) or texte(entree.get("title"))
        dossier_plateforme = racine / plateforme
        dossier_plateforme.mkdir(parents=True, exist_ok=True)
        cible = dossier_plateforme / nom_dossier(recette_id, titre)

        tmp = dossier_plateforme / f"{PREFIXE_TMP}{recette_id}"
        if tmp.exists():
            shutil.rmtree(tmp)
        (tmp / "images").mkdir(parents=True)

        # Hero : URL S3 présignée valable 15 min, fournie par le détail qu'on vient
        # de lire -> téléchargée tout de suite. Échec = échec de la recette
        # (retentée au run suivant), comme dans script.js.
        hero = False
        url_hero = detail.get("imagePath") or entree.get("thumbnail_url")
        if url_hero:
            (tmp / "images" / "hero.jpg").write_bytes(api.telecharger(url_hero))
            hero = True

        yield_choisi = choisir_yield(detail)
        ingredients = construire_ingredients(detail, yield_choisi)
        avertissements = []
        faits: dict[str, bool] = {}
        for ing in ingredients:
            if not ing.url_image:
                continue
            fichier = f"ingredient-{slugify(ing.nom) or 'x'}.png"
            if fichier not in faits:  # deux ingrédients peuvent se réduire au même slug
                try:
                    (tmp / "images" / fichier).write_bytes(api.telecharger(ing.url_image))
                    faits[fichier] = True
                except (requests.RequestException, ValueError) as e:
                    faits[fichier] = False
                    avertissements.append(f"vignette ignorée ({ing.nom}) : {e}")
            if faits[fichier]:
                ing.fichier_image = fichier

        markdown = construire_frontmatter(detail, entree, plateforme, ingredients, yield_choisi, hero) + construire_corps(detail)
        (tmp / "recette.md").write_text(markdown, encoding="utf-8")

        if ancienne and ancienne.dossier.exists():
            shutil.rmtree(ancienne.dossier)
        if cible.exists():
            shutil.rmtree(cible)
        tmp.rename(cible)
        return {"ok": True, "titre": titre, "dossier": cible, "avertissements": avertissements}
    except TokenExpire:
        raise
    except Exception as e:
        if tmp is not None and tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        return {"ok": False, "titre": texte(entree.get("title")), "erreur": f"{type(e).__name__}: {e}"}


# --------------------------------------------------------------------------- #
# Plan de synchronisation                                                      #
# --------------------------------------------------------------------------- #
def planifier(entrees: list[dict], index: dict[str, RecetteLocale], force: bool):
    """
    -> (actions, doublons, homonymes, orphelines, non_extraites)
    actions : [(motif, entrée, recette locale ou None)] ; motif ∈ nouvelle / mise à jour / forcée.
    """
    non_extraites = [e for e in entrees if not e.get("has_recipe_extracted")]
    groupes: dict[str, list[dict]] = defaultdict(list)
    for e in entrees:
        if e.get("has_recipe_extracted"):
            groupes[cle_recette(e.get("url"), e.get("id"))].append(e)

    ids_locaux = {r.id for r in index.values()}
    actions, doublons, retenues = [], [], []
    for cle, groupe in groupes.items():
        # Entrée retenue : celle déjà en local, sinon la plus récemment modifiée.
        groupe.sort(key=lambda e: (e.get("id") in ids_locaux, parse_date(e.get("updated_at")) or datetime.min.replace(tzinfo=timezone.utc)),
                    reverse=True)
        entree = groupe[0]
        retenues.append(entree)
        if len(groupe) > 1:
            doublons.append((cle, groupe))

        locale = index.get(cle)
        maj = parse_date(entree.get("updated_at"))
        if force:
            actions.append(("forcée", entree, locale))
        elif locale is None:
            actions.append(("nouvelle", entree, None))
        elif locale.id != entree.get("id"):
            actions.append(("mise à jour (entrée remplacée dans le carnet)", entree, locale))
        elif maj and (locale.maj_carnet is None or maj > locale.maj_carnet):
            actions.append(("mise à jour", entree, locale))

    par_titre: dict[str, list[dict]] = defaultdict(list)
    for e in retenues:
        par_titre[slugify(texte(e.get("title")))].append(e)
    homonymes = [g for t, g in par_titre.items() if t and len(g) > 1]

    orphelines = [r for cle, r in index.items() if cle not in groupes]
    return actions, doublons, homonymes, orphelines, non_extraites


# --------------------------------------------------------------------------- #
# Point d'entrée                                                               #
# --------------------------------------------------------------------------- #
def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--force", action="store_true", help="re-télécharger toutes les recettes du carnet")
    parser.add_argument("--simuler", action="store_true", help="afficher le plan sans rien télécharger")
    parser.add_argument("--dossier", type=Path, default=DOSSIER_COOKBOOK,
                        help=f"dossier cible (défaut : {DOSSIER_COOKBOOK})")
    args = parser.parse_args()
    racine = args.dossier.resolve()

    load_dotenv(RACINE / ".env")
    token = os.environ.get("HF_BEARER_TOKEN", "").strip()
    public_id = os.environ.get("HF_PUBLIC_ID", "").strip()
    if not token or not public_id:
        sys.exit(f"HF_BEARER_TOKEN et HF_PUBLIC_ID doivent être renseignés dans {RACINE / '.env'} (voir .env.example).")

    index, erreurs_locales = indexer_local(racine)
    for err in erreurs_locales:
        _print(f"[local illisible] {err}")
    _print(f"{len(index)} recette(s) cookbook déjà en local ({racine}).")

    with requests.Session() as session:
        api = Api(session, token, public_id, os.environ.get("HF_COUNTRY", "FR"), os.environ.get("HF_LOCALE", "fr-FR"))
        try:
            entrees, total = api.lister()
        except TokenExpire:
            sys.exit("Token expiré (401) — renseigne un token frais dans .env.")
        except (requests.RequestException, ValueError) as e:
            sys.exit(f"Impossible de lire la liste du carnet : {e}")

        _print(f"Carnet : {len(entrees)} entrée(s) lue(s)" + (f" sur {total} annoncée(s)." if total is not None else "."))
        if total is not None and len(entrees) < total:
            _print("ATTENTION : pagination incomplète (paramètre de curseur non reconnu ?). "
                   "Les recettes manquantes ne sont ni téléchargées ni signalées comme orphelines.")

        actions, doublons, homonymes, orphelines, non_extraites = planifier(entrees, index, args.force)
        pagination_complete = total is None or len(entrees) >= total
        a_jour = len(entrees) - len(non_extraites) - sum(len(g) - 1 for _, g in doublons) - len(actions)

        _print(f"À faire : {len(actions)} recette(s), {a_jour} déjà à jour.")
        for motif, entree, _ in actions:
            _print(f"  [{motif}] {texte(entree.get('title'))} ({plateforme_de(entree)}, id={entree.get('id')})")

        succes, echecs, token_expire = 0, 0, False
        if actions and not args.simuler:
            fait = 0
            with ThreadPoolExecutor(max_workers=LOT) as executor:
                for i in range(0, len(actions), LOT):
                    if token_expire:
                        break
                    futures = {executor.submit(ecrire_recette, api, e, racine, loc): e for _, e, loc in actions[i:i + LOT]}
                    for future in as_completed(futures):
                        fait += 1
                        prefixe = f"[{fait}/{len(actions)}]"
                        try:
                            res = future.result()
                        except TokenExpire:
                            token_expire = True
                            echecs += 1
                            _print(f"{prefixe} [ERREUR 401] {texte(futures[future].get('title'))}")
                            continue
                        if res["ok"]:
                            succes += 1
                            _print(f"{prefixe} [OK] {res['titre']} -> {res['dossier'].relative_to(racine)}")
                            for avert in res["avertissements"]:
                                _print(f"      {avert}")
                        else:
                            echecs += 1
                            _print(f"{prefixe} [ERREUR] {res['titre']} — {res['erreur']}")
                    time.sleep(0.05)

    if doublons:
        _print(f"\n=== {len(doublons)} recette(s) en double dans le carnet (même URL source) ===")
        _print("Une seule entrée est téléchargée ; supprime les autres dans le carnet HelloFresh.")
        for cle, groupe in doublons:
            _print(f"  {cle}")
            for n, e in enumerate(groupe):
                etat = "gardée   " if n == 0 else "en double"
                _print(f"    {etat} id={e.get('id')}  maj={e.get('updated_at')}  « {texte(e.get('title'))} »")
    if homonymes:
        _print(f"\n=== {len(homonymes)} titre(s) partagé(s) par des URLs différentes (vérifier, rien n'est fusionné) ===")
        for groupe in homonymes:
            _print(f"  « {texte(groupe[0].get('title'))} »")
            for e in groupe:
                _print(f"    id={e.get('id')}  {e.get('url')}")
    if non_extraites:
        _print(f"\n{len(non_extraites)} entrée(s) du carnet sans recette extraite (ignorées) :")
        for e in non_extraites:
            _print(f"  id={e.get('id')}  {e.get('url')}")
    if orphelines and pagination_complete:
        _print(f"\n{len(orphelines)} recette(s) en local absente(s) du carnet (conservées) :")
        for r in orphelines:
            _print(f"  {r.dossier.relative_to(racine)}")

    if args.simuler:
        _print("\n(Simulation : rien n'a été téléchargé.)")
        return
    _print(f"\nTerminé : {succes} téléchargée(s), {echecs} échec(s), {a_jour} déjà à jour.")
    if token_expire:
        sys.exit("Token expiré (401) en cours de run — relance avec un token frais pour les recettes restantes.")


if __name__ == "__main__":
    main()
