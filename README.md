# HelloFresh Recipe Scraper

Scraper les recettes HelloFresh et les rendre consultables hors-ligne, dans une
collection qui accepte aussi des recettes ajoutées à la main.

## Composants

| | Rôle |
|---|---|
| `hellofresh_menu_extract/script.js` | Userscript (Tampermonkey) : intercepte les recettes sur hellofresh.fr, appelle l'API interne, exporte un zip `recette.md` + images par recette. |
| `outside_receipe_import/import_recettes.py` | Importe des recettes externes (Facebook, Marmiton…) dans le carnet HelloFresh. |
| `outside_receipe_import/telecharger_recettes.py` | Télécharge le carnet HelloFresh vers `recettes/cookbook/<plateforme>/`. |
| `serveur/` | Serveur Flask local : lit `recettes/`, normalise, expose une API JSON + les images + le viewer. |
| `viewer/` | Page web (servie par le serveur sur `/`) : grille, recherche, filtres provenance / tags / cuisine / durée / saison, modale par recette. Vanilla JS + `marked`. |
| `export_recettes.py` | Sauvegarde zip de `recettes/` (tout, ou une collection) dans `dist/`. |

Le format des `recette.md` et les détails d'architecture sont dans [CLAUDE.md](CLAUDE.md).

## Lancer le serveur

### Prérequis

Python 3.10+ (`python --version`).

### Installation (une seule fois)

**Windows (PowerShell)** — depuis la racine du projet :

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r serveur\requirements.txt
```

**macOS / Linux / Raspberry Pi :**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r serveur/requirements.txt
```

> On appelle le Python du venv directement (`.venv\Scripts\python`), pas besoin
> d'« activer » le venv ni de toucher à l'execution policy PowerShell.

### Démarrer

**Windows :**

```powershell
.venv\Scripts\python serveur\app.py
```

**macOS / Linux :**

```bash
.venv/bin/python serveur/app.py
```

Puis ouvrir <http://127.0.0.1:8000> dans un navigateur — c'est le viewer.

`Ctrl+C` pour arrêter. En local, le serveur redémarre tout seul quand on modifie `app.py`.

### Configuration (variables d'environnement, toutes optionnelles)

| Variable | Défaut | Rôle |
|---|---|---|
| `RECETTES_DIR` | `./recettes` | dossier des recettes |
| `VIEWER_DIR` | `./viewer` | dossier du viewer |
| `HOST` | `127.0.0.1` | interface d'écoute |
| `PORT` | `8000` | port TCP |

Exemple pour exposer sur le réseau local (Raspberry Pi) :

```bash
HOST=0.0.0.0 PORT=8000 .venv/bin/python serveur/app.py
```

Le serveur Flask intégré suffit pour un usage perso local. Pour une machine
allumée en permanence (Raspberry Pi), passer plus tard par `waitress` ou
`gunicorn`.

## Ajouter des recettes

Les recettes sont rangées par provenance :

```
recettes/
  hellofresh/<id>-<slug>/            userscript HelloFresh
  cookbook/<plateforme>/<id>-<slug>/ carnet HelloFresh (facebook, marmiton…)
  manuel/<slug>/                     recettes saisies à la main
```

- **Depuis le userscript** : dézipper le contenu d'un export dans `recettes/hellofresh/`, de façon à obtenir `recettes/hellofresh/<slug>/recette.md` (+ `images/`).
- **Depuis le carnet HelloFresh** : avec un token frais dans `outside_receipe_import/.env` (voir `.env.example`) :

  ```powershell
  .venv\Scripts\python -m pip install -r outside_receipe_import\requirements.txt
  .venv\Scripts\python outside_receipe_import\telecharger_recettes.py --simuler   # voir ce qui serait fait
  .venv\Scripts\python outside_receipe_import\telecharger_recettes.py
  ```

  Relançable à volonté : seules les recettes nouvelles ou modifiées dans le carnet sont (re)téléchargées. Les doublons du carnet (même URL importée deux fois) sont listés en fin de run.
- **À la main** : créer `recettes/manuel/<mon-slug>/recette.md`. Seul le champ `titre` est obligatoire — voir le format dans [CLAUDE.md](CLAUDE.md).

Le nom du dossier de chaque recette doit être unique dans toute la collection.

### Sauvegarde

```powershell
.venv\Scripts\python export_recettes.py                          # tout -> dist\recettes-HH-MM-JJ-MM-AAAA.zip
.venv\Scripts\python export_recettes.py --collection cookbook    # une partie seulement (répétable)
```

Le serveur re-scanne `recettes/` à chaque requête : il suffit de rafraîchir la page, pas besoin de le redémarrer.

Le contenu de `recettes/` n'est **pas** versionné (voir `.gitignore`).

## API

| Route | Réponse |
|---|---|
| `GET /api/recettes` | liste (tous les champs sauf le corps) + erreurs de lecture |
| `GET /api/recettes/<slug>` | une recette complète, corps markdown inclus |
| `GET /recettes/<chemin>/images/<fichier>` | image d'une recette (`<chemin>` = `hellofresh/<slug>`, `cookbook/facebook/<slug>`…) |
| `GET /` | le viewer (page de repli tant que `viewer/` est vide) |
