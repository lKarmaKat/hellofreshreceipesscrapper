"""
Supprime du carnet HelloFresh les recettes d'une liste (a_supprimer.md par défaut).

    python supprimer_recettes.py               # plan seulement, rien n'est supprimé
    python supprimer_recettes.py --confirmer   # suppression (DÉFINITIVE)

De chaque ligne de la liste sont lus le nom de dossier `<id>-<slug>` et le lien
`[source](url)` (sans ce lien : seule l'entrée de cet id est supprimée). Sont supprimées l'entrée portant cet id et toutes celles du carnet
qui ont la même URL normalisée (doublons). Une entrée encore présente dans
recettes/cookbook/ n'est jamais supprimée.

Même .env que l'import. Référence de l'appel : delete_from_cookbook/.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

import telecharger_recettes
from telecharger_recettes import (DOSSIER_COOKBOOK, TIMEOUT_S, URL_API_LISTE, Api,
                                  TokenExpire, indexer_local, texte)
from url_source import normaliser_url

# Avec des pages de 20, l'API saute une entrée à la jointure de deux pages.
telecharger_recettes.LIMITE_PAGE = 50

RACINE = Path(__file__).resolve().parent
ID = re.compile(r"`([0-9a-f]{24})[a-z0-9-]*`\s*$")
SOURCE = re.compile(r"\[source\]\((\S+)\)")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("liste", nargs="?", type=Path, default=RACINE / "a_supprimer.md")
    parser.add_argument("--confirmer", action="store_true", help="supprimer réellement")
    args = parser.parse_args()

    demandes = {}  # id -> URL normalisée
    for ligne in args.liste.read_text(encoding="utf-8").splitlines():
        trouve = ID.search(ligne)
        if trouve:
            source = SOURCE.search(ligne)
            demandes[trouve[1]] = normaliser_url(source[1]) if source else ""
    if not demandes:
        sys.exit(f"Aucune recette reconnue dans {args.liste}.")

    load_dotenv(RACINE / ".env")
    token = os.environ.get("HF_BEARER_TOKEN", "").strip()
    public_id = os.environ.get("HF_PUBLIC_ID", "").strip()
    if not token or not public_id:
        sys.exit("HF_BEARER_TOKEN et HF_PUBLIC_ID doivent être renseignés dans .env.")
    country = os.environ.get("HF_COUNTRY", "FR")
    locale = os.environ.get("HF_LOCALE", "fr-FR")

    index, erreurs = indexer_local(DOSSIER_COOKBOOK)
    if erreurs:
        sys.exit("Recettes locales illisibles, impossible de les protéger :\n" + "\n".join(erreurs))
    ids_gardes = {r.id for r in index.values()}

    with requests.Session() as session:
        api = Api(session, token, public_id, country, locale)
        try:
            entrees, total = api.lister()
        except TokenExpire:
            sys.exit("Token expiré (401) — renseigne un token frais dans .env.")

        print(f"Liste : {len(demandes)} recette(s). Carnet : {len(entrees)} entrée(s) lue(s) sur {total}.")
        if total is not None and len(entrees) < total:
            sys.exit("Pagination incomplète : les doublons ne peuvent pas tous être repérés. Rien n'est supprimé.")

        urls = set(demandes.values()) - {""}
        cibles = [e for e in entrees
                  if (e.get("id") in demandes or normaliser_url(e.get("url")) in urls)
                  and e.get("id") not in ids_gardes]
        absentes = set(demandes) - {e.get("id") for e in entrees}
        doublons = sum(e.get("id") not in demandes for e in cibles)

        for e in cibles:
            marque = "" if e.get("id") in demandes else "  (doublon)"
            print(f"  {e.get('id')}  {texte(e.get('title'))}{marque}")
        print(f"\nÀ supprimer : {len(cibles)} entrée(s), dont {doublons} doublon(s). "
              f"Déjà absentes du carnet : {len(absentes)}.")

        if not args.confirmer:
            print("(Simulation : rien n'a été supprimé. Relancer avec --confirmer.)")
            return

        succes, echecs = 0, 0
        for n, e in enumerate(cibles, 1):
            reponse = session.delete(
                f"{URL_API_LISTE}/{e['id']}",
                params={"country": country, "hf_public_id": public_id, "locale": locale},
                headers={"authorization": f"Bearer {token}", "x-requested-by": "inspire"},
                timeout=TIMEOUT_S,
            )
            if reponse.status_code == 401:
                sys.exit(f"Token expiré (401) après {succes} suppression(s) — relancer avec un token frais.")
            if reponse.ok:
                succes += 1
                print(f"[{n}/{len(cibles)}] [OK] {texte(e.get('title'))}")
            else:
                echecs += 1
                print(f"[{n}/{len(cibles)}] [ERREUR {reponse.status_code}] {texte(e.get('title'))}")
                if succes == 0 and echecs >= 3:
                    sys.exit("3 échecs d'entrée de jeu : arrêt.")
            time.sleep(0.2)

        _, total_apres = api.lister()
        print(f"\nTerminé : {succes} supprimée(s), {echecs} échec(s). Carnet : {total} -> {total_apres}.")


if __name__ == "__main__":
    main()
