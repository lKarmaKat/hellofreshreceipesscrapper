"""
Importe des recettes externes (Facebook, TikTok, Marmiton, ...) dans le carnet
HelloFresh, via l'API interne utilisée par la page hellofresh.fr/cookbook/import.

Chaque URL est simplement postée à l'API, qui extrait la recette et l'ajoute
directement au carnet du compte connecté — pas d'étape de sauvegarde séparée
(voir la fixture import_request_from_url_response.json).

Lancement :
    pip install -r requirements.txt
    cp .env.example .env   # puis renseigner HF_BEARER_TOKEN et HF_PUBLIC_ID
    # ajouter les URLs à importer dans to_import.txt (une par ligne, # = commentaire)
    python import_recettes.py

Fonctionnement en file d'attente :
    to_import.txt  — URLs en attente. Une par ligne, lignes vides et lignes
                     commençant par "#" ignorées.
    imported.txt   — journal des imports réussis (une ligne par URL, avec
                     titre + date en commentaire). Sert au dédoublonnage :
                     une URL qui y figure déjà est sautée au run suivant.

    À chaque run, les URLs importées avec succès sont retirées de
    to_import.txt et ajoutées à imported.txt. Une URL en échec reste dans
    to_import.txt et sera retentée au prochain run.

    Le dédoublonnage se fait sur l'URL, jamais sur l'id renvoyé par
    HelloFresh : l'API n'est pas idempotente (réimporter deux fois la même
    URL crée deux recettes avec des id différents dans le carnet). Les URLs
    sont comparées normalisées (url_source.normaliser_url) : la même recette
    partagée avec un autre `comment_id` / `mibextid` n'est pas réimportée.

Concurrence : 3 imports en parallèle par lot (le serveur HelloFresh met environ
20-30s par recette), départs espacés de 50ms pour ne pas envoyer les 3
requêtes du lot pile au même instant. La progression (lancement/résultat de
chaque URL) s'affiche au fil de l'eau, pas seulement à la fin.

Vérification : le script compte les recettes du carnet HelloFresh avant et
après le run (GET external-recipes, pagination.total_count) et compare
l'écart au nombre de succès qu'il a lui-même comptabilisé.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

from url_source import normaliser_url

RACINE = Path(__file__).resolve().parent
FICHIER_A_IMPORTER = RACINE / "to_import.txt"
FICHIER_IMPORTEES = RACINE / "imported.txt"
URL_API_CREATION = "https://www.hellofresh.fr/gw/cookbook/v2/external-recipes"
URL_API_LISTE = "https://www.hellofresh.fr/gw/cookbook/v1/external-recipes"
LOT = 3
DELAI_ENTRE_DEPARTS_S = 0.05
TIMEOUT_S = 60


def _print(msg: str) -> None:
    print(msg, flush=True)


def lire_lignes(chemin: Path) -> list[str]:
    if not chemin.is_file():
        return []
    return chemin.read_text(encoding="utf-8").splitlines()


def extraire_urls(lignes: list[str]) -> list[str]:
    return [l.strip() for l in lignes if l.strip() and not l.strip().startswith("#")]


def charger_urls_importees() -> set[str]:
    """URLs déjà importées, normalisées."""
    urls = set()
    for ligne in extraire_urls(lire_lignes(FICHIER_IMPORTEES)):
        urls.add(normaliser_url(ligne.split()[0]))
    return urls


def ajouter_importee(url: str, titre: str | None, date: str) -> None:
    with FICHIER_IMPORTEES.open("a", encoding="utf-8") as f:
        f.write(f"{url}  # {date} — {titre or '(titre inconnu)'}\n")


def retirer_de_la_file(urls_a_retirer: set[str]) -> None:
    """`urls_a_retirer` : URLs normalisées."""
    lignes = lire_lignes(FICHIER_A_IMPORTER)
    restantes = [l for l in lignes if not l.strip() or l.strip().startswith("#") or normaliser_url(l) not in urls_a_retirer]
    contenu = "\n".join(restantes)
    FICHIER_A_IMPORTER.write_text(contenu + "\n" if contenu else "", encoding="utf-8")


def decouper(urls: list[str], taille: int) -> list[list[str]]:
    return [urls[i : i + taille] for i in range(0, len(urls), taille)]


def compter_recettes_carnet(session: requests.Session, token: str, public_id: str, country: str, locale: str) -> int | None:
    """Nombre total de recettes externes dans le carnet (pagination.total_count). None si indisponible."""
    try:
        reponse = session.get(
            URL_API_LISTE,
            params={"country": country, "hf_public_id": public_id, "locale": locale, "limit": 1},
            headers={"authorization": f"Bearer {token}", "x-requested-by": "inspire"},
            timeout=TIMEOUT_S,
        )
        reponse.raise_for_status()
        return reponse.json()["pagination"]["total_count"]
    except (requests.RequestException, ValueError, KeyError):
        return None


def importer_url(session: requests.Session, url: str, token: str, public_id: str, country: str, locale: str) -> dict:
    """POST une recette externe. Ne lève jamais pour une erreur HTTP : le résultat porte le statut."""
    debut = time.perf_counter()
    try:
        reponse = session.post(
            URL_API_CREATION,
            params={"country": country, "hf_public_id": public_id, "locale": locale},
            json={"url": url},
            headers={
                "authorization": f"Bearer {token}",
                "x-requested-by": "inspire",
                "x-import-source": "web_manual_url_entry",
            },
            timeout=TIMEOUT_S,
        )
    except requests.RequestException as exc:
        return {"url": url, "ok": False, "status": None, "erreur": str(exc), "duree_s": time.perf_counter() - debut}

    duree_s = time.perf_counter() - debut
    if reponse.status_code == 201:
        try:
            corps = reponse.json()
        except ValueError:
            return {"url": url, "ok": False, "status": 201, "erreur": "réponse 201 mais JSON illisible", "duree_s": duree_s}
        return {"url": url, "ok": True, "status": 201, "id": corps.get("id"), "titre": corps.get("title"), "duree_s": duree_s}

    return {"url": url, "ok": False, "status": reponse.status_code, "erreur": reponse.text[:500], "duree_s": duree_s}


def main() -> None:
    # Console Windows par défaut en cp1252 : forcer utf-8 pour ne pas planter sur "→"/"—".
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()

    load_dotenv(RACINE / ".env")
    token = os.environ.get("HF_BEARER_TOKEN", "").strip()
    public_id = os.environ.get("HF_PUBLIC_ID", "").strip()
    country = os.environ.get("HF_COUNTRY", "FR")
    locale = os.environ.get("HF_LOCALE", "fr-FR")
    if not token or not public_id:
        sys.exit(f"HF_BEARER_TOKEN et HF_PUBLIC_ID doivent être renseignés dans {RACINE / '.env'} (voir .env.example).")

    if not FICHIER_A_IMPORTER.is_file():
        sys.exit(f"Fichier introuvable : {FICHIER_A_IMPORTER} (une URL par ligne, # = commentaire).")

    urls_en_attente = extraire_urls(lire_lignes(FICHIER_A_IMPORTER))
    if not urls_en_attente:
        sys.exit(f"Aucune URL dans {FICHIER_A_IMPORTER}.")

    deja_importees = charger_urls_importees()
    a_traiter = []
    vues: set[str] = set()
    for u in urls_en_attente:
        cle = normaliser_url(u)
        if cle in deja_importees or cle in vues:
            continue
        vues.add(cle)
        a_traiter.append(u)
    ignorees = len(urls_en_attente) - len(a_traiter)
    if ignorees:
        _print(f"{ignorees} URL(s) déjà dans {FICHIER_IMPORTEES.name} ou en double dans la file, ignorée(s).")
    if not a_traiter:
        # Fichier d'attente pas encore nettoyé (run précédent interrompu, ou doublon ajouté à la main).
        retirer_de_la_file(deja_importees)
        _print("Rien à importer.")
        return

    total = len(a_traiter)
    succes = 0
    echecs = 0
    fait = 0
    token_expire = False
    importees_ce_run: set[str] = set()

    with requests.Session() as session:
        avant = compter_recettes_carnet(session, token, public_id, country, locale)
        if avant is not None:
            _print(f"Carnet HelloFresh avant import : {avant} recette(s).")
        else:
            _print("Impossible de lire le nombre de recettes du carnet avant import (on continue quand même).")

        _print(f"Import de {total} recette(s), {LOT} en parallèle par lot...")

        with ThreadPoolExecutor(max_workers=LOT) as executor:
            for lot in decouper(a_traiter, LOT):
                if token_expire:
                    break

                futures = {}
                for url in lot:
                    _print(f"  → lancement : {url}")
                    futures[executor.submit(importer_url, session, url, token, public_id, country, locale)] = url
                    time.sleep(DELAI_ENTRE_DEPARTS_S)

                for future in as_completed(futures):
                    resultat = future.result()
                    fait += 1
                    date = datetime.now().strftime("%H:%M-%d/%m/%Y")
                    prefixe = f"[{fait}/{total}]"

                    if resultat["ok"]:
                        succes += 1
                        importees_ce_run.add(normaliser_url(resultat["url"]))
                        ajouter_importee(resultat["url"], resultat["titre"], date)
                        _print(f"{prefixe} [OK] {resultat['titre']} (id={resultat['id']}, {resultat['duree_s']:.1f}s)")
                    else:
                        echecs += 1
                        _print(f"{prefixe} [ERREUR {resultat['status']}] {resultat['url']} — {resultat['erreur']} ({resultat['duree_s']:.1f}s)")
                        if resultat["status"] == 401:
                            token_expire = True

        retirer_de_la_file(deja_importees | importees_ce_run)

        apres = compter_recettes_carnet(session, token, public_id, country, locale)

    if avant is not None and apres is not None:
        delta = apres - avant
        _print(f"\nCarnet HelloFresh : {avant} → {apres} recette(s) (delta {delta:+d}).")
        if delta != succes:
            _print(f"ATTENTION : l'écart observé ({delta:+d}) ne correspond pas aux {succes} succès comptabilisés — vérifie le carnet.")
    else:
        _print("\n(Comparaison avant/après carnet indisponible.)")

    _print(f"Terminé : {succes} succès, {echecs} échec(s), {ignorees} déjà importée(s) avant ce run.")
    if token_expire:
        sys.exit("Token expiré (401) en cours de run — relance avec un token frais pour les URLs restantes.")


if __name__ == "__main__":
    main()
