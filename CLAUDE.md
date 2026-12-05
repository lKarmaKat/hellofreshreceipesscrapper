# HelloFresh Recipe Scraper

## Objectif du projet

Scraper les recettes HelloFresh et les rendre consultables hors-ligne, dans une collection qui accepte aussi des recettes ajoutées à la main :

1. **`hellofresh_menu_extract/script.js`** — Userscript (Tampermonkey/Greasemonkey) qui s'exécute sur hellofresh.fr, intercepte les IDs de recettes via les réponses fetch du site, récupère le détail de chaque recette via l'API interne HelloFresh, puis exporte un zip contenant pour chaque recette un dossier avec un `recette.md` (frontmatter YAML + instructions) et les images (image principale, une image par étape, une vignette détourée par ingrédient). Les vignettes d'ingrédients sont téléchargées en *best effort* : un échec réseau est loggué (`console.warn`) sans faire échouer la recette. Format décrit dans **[Format des recettes : dossier `recettes/`](#format-des-recettes--dossier-recettes)** ci-dessous.
2. **`outside_receipe_import/import_recettes.py`** — Script Python (pas un userscript) qui importe des recettes trouvées ailleurs (Facebook, TikTok, Marmiton…) dans le **carnet HelloFresh du compte** (pas dans `recettes/`), en postant chaque URL à l'API interne du carnet, qui fait l'extraction elle-même. File d'attente + journal de dédoublonnage en fichiers texte locaux. Détail dans **[Import de recettes externes (`outside_receipe_import/`)](#import-de-recettes-externes-outside_receipe_import)** ci-dessous. Ne produit pas de `.md` local : c'est le rôle de `telecharger_recettes.py`.
   **`outside_receipe_import/telecharger_recettes.py`** — Pendant du précédent : rapatrie le carnet HelloFresh vers `recettes/cookbook/<plateforme>/` au même format `recette.md` que les recettes HelloFresh (re-synchronisation incrémentale, dédoublonnage par URL source). Détail dans la même section.
3. **Serveur Python** (`serveur/app.py`) — Petit serveur Flask local qui découvre les recettes sous `recettes/` (à toute profondeur, rangées par provenance), parse le frontmatter avec `python-frontmatter` (PyYAML), normalise, et expose une API JSON + les images + le viewer. Détail dans **[Serveur (`serveur/`)](#serveur-serveur)** ci-dessous.
4. **Viewer** (`viewer/` : `index.html`, `style.css`, `app.js`) — Page servie par le serveur : grille de cartes, recherche (titre / sous-titre / ingrédients / tag / cuisine), filtres provenance (OU : HelloFresh / Facebook / Marmiton / Manuel…), tags (ET) et cuisine (OU), slider durée max, filtre **« légumes de saison »** (mois de référence + seuil % ; les recettes sans légume identifié tombent dans une section « Hors catégorie »), modale par recette (méta, ingrédients, allergènes, instructions rendues avec `marked`). Consomme uniquement l'API JSON, ne parse aucun `.md`. Vanilla JS, seule dépendance `marked` via CDN.
5. **Front Raspberry Pi** *(objectif long terme)* — Front-end **séparé** de `viewer/` (dossier `rpi/`, à créer) pour un Raspberry Pi avec écran tactile, enceinte et micro : consultation des recettes au doigt ou à la voix, puis guidage pas à pas en synthèse vocale (« étape suivante », « répète », « répète la partie sur l'oignon », « combien de carotte ? »). Pipeline **100 % local et sans LLM** (briques légères : wake word, reconnaissance vocale à vocabulaire contraint, intentions, synthèse vocale). C'est la raison de garder les instructions en **Markdown lisible** plutôt qu'en structure rigide : bon pour la synthèse vocale, et les titres d'étapes `###` servent de points d'arrêt naturels. Détail dans **[Front Raspberry Pi](#front-raspberry-pi)** ci-dessous.

**Principe de conception** : la collection doit accepter des recettes qui ne viennent pas de HelloFresh (saisies à la main, souvent sans images, sans `cuisine`, sans `tags`, sans `allergenes`, sans valeurs nutritionnelles). Seul `titre` est réellement obligatoire ; tout champ absent = information inconnue, la recette reste valide et affichable.

## Organisation du dépôt

Le projet héberge plusieurs scripts d'extraction HelloFresh distincts (menu, et d'autres à venir — historique de commandes, etc.), en plus de l'infra partagée qui les consomme. Convention : **un sous-dossier complet par script** (le script + ses fixtures/état propres) ; des fixtures capturées pour un script pas encore écrit vivent en sous-dossier nommé dans le script existant le plus proche plutôt que de justifier leur propre dossier racine (ex. `hellofresh_past_deliveries/` sous `hellofresh_menu_extract/`) ; à la racine uniquement ce qui est partagé entre scripts ou consommé par eux :

- `hellofresh_menu_extract/` — `script.js` (extraction des recettes du menu) et ses fixtures : `menu.json`, `exported_receipes.json`, `receipe_detail/` (`receipe_request.js`, `receipe_response.json` — détail d'une recette du menu), `hellofresh_past_deliveries/` (`past_deliveries_fetch_request.js`, `past_deliveries_response.json` — historique de commandes, en vue d'un futur script distinct pas encore écrit).
- `outside_receipe_import/` — `import_recettes.py` (import de recettes externes dans le carnet HelloFresh via l'API cookbook), `telecharger_recettes.py` (carnet → `recettes/cookbook/`), `url_source.py` (normalisation d'URL partagée par les deux), `extraire_facebook.py` (export Facebook → `to_import.txt`), leurs fixtures (`import_from_url_in_cookbook/`, `get_all_receipe_summary/`, `download_from_cookbook/`, `www.hellofresh.fr.har`), `.env.example` / `requirements.txt`, et l'état local non versionné (`to_import.txt`, `imported.txt`, `rejected.txt`, `recipe_rejected.txt`, `extraction_failed.txt`, `.env`).
- Racine — infra partagée : `serveur/` (API + normalisation), `viewer/` (front desktop), `recettes/` (collection, non versionnée), `export_recettes.py` + `dist/` (sauvegarde zip de `recettes/`, indépendante de la source des recettes), `.venv/` (venv de `serveur/`).

## Règle de fonctionnement avec Claude

**Claude ne modifie pas le code de son propre chef.** Par défaut, Claude explore, explique, diagnostique et propose des changements, mais n'édite aucun fichier sans y avoir été explicitement invité.

Pour autoriser une modification, dire à Claude d'**"appliquer"** ou d'**"edit"** (ou formulation équivalente explicite). En dehors de ça, une demande d'aide, d'analyse ou de revue de code ne doit pas déclencher d'édition automatique.

## Notes techniques

- `hellofresh_menu_extract/script.js` dépend de JSZip (chargé via `@require` CDN) et des API `GM_*` (Tampermonkey/Violentmonkey).
- L'appel à l'API détail recette (`/gw/recipes/recipes/{id}`) nécessite un token Bearer valide (~30 min de durée de vie), à renseigner dans `ACCESS_TOKEN` en haut du fichier (jetable, ne pas commiter de vrai token).
- Les images sont reconstruites via `media.hellofresh.com` (préfixe `recipes` pour l'image principale, `hellofresh_s3` pour les étapes **et les vignettes d'ingrédients** — chemin `/ingredient/<id>-<hash>.png`) plutôt que via les URLs Cloudfront renvoyées par l'API, qui étaient peu fiables (502). Les vignettes d'ingrédients sont tirées en largeur 200 (`LARGEUR_IMAGE_INGREDIENT`) ; ce préfixe pour les ingrédients n'a pas été validé aussi longuement que pour hero/étapes — si l'export loggue beaucoup de `Vignette ingrédient ignorée`, c'est le premier suspect.
- **Cuisines** : le champ `cuisine` du frontmatter contient un ou plusieurs slugs anglais séparés par `, ` (ex. `cuisine: mexican, italian`). `construireCuisines()` (dans `hellofresh_menu_extract/script.js`) fusionne deux sources et déduplique via un `Set` :
  - réponse *menu* (`recipe.cuisines[]`, capturée dans `recettesInterceptees` dès l'interception) — forme `{ name, type }`, `{ name }` ou parfois `{ name, type }` avec `type` = copie du nom anglais ;
  - réponse *détail* (`cuisines[]`) — forme `{ id, type, name, slug, iconLink }`.
  - **Aucune valeur n'est un slug fiable telle quelle** : le `type` du menu est tantôt un vrai slug (`mexican`), tantôt le nom anglais capitalisé (`Moroccan`), tantôt absent (`American`, `Middle Eastern`). Tout passe donc par `slugify()`. Valeur retenue par entrée : `slug` (détail) > `type` > `name`.
  - Les données HelloFresh ont leurs propres incohérences qui ressortent telles quelles : `fusion` **et** `fusion-cuisine` coexistent, `vietnamise` (sic). À normaliser côté visualiseur si besoin, pas dans le scraper.
  - Le libellé FR localisé (« Mexicaine », « Japonaise ») n'existe que dans la réponse *menu* — non stocké dans le `.md`, mais récupérable si le visualiseur en a besoin.

## Import de recettes externes (`outside_receipe_import/`)

Script Python indépendant du userscript Tampermonkey — importe des recettes trouvées ailleurs (Facebook, TikTok, Marmiton...) dans le **carnet HelloFresh du compte connecté**, via l'API interne utilisée par `hellofresh.fr/cookbook/import`. **Ne touche pas à `recettes/`** : la recette atterrit côté serveur HelloFresh, pas en local. Le rapatriement en `recette.md` est fait ensuite par `telecharger_recettes.py` (voir plus bas).

- **Lancement** : `pip install -r outside_receipe_import/requirements.txt`, copier `.env.example` → `.env` (renseigner `HF_BEARER_TOKEN` et `HF_PUBLIC_ID`, récupérables depuis DevTools sur la page d'import du carnet — jetables, ~30 min de durée de vie comme le token du userscript), lister les URLs à importer dans `to_import.txt` (une par ligne, `#` = commentaire), puis `python import_recettes.py`.
- **Fonctionnement** : POST de chaque URL vers `gw/cookbook/v2/external-recipes` (l'API HelloFresh fait l'extraction elle-même) ; 3 imports en parallèle par lot, départs espacés de 50 ms. Dédoublonnage sur l'**URL normalisée** (`url_source.normaliser_url()` : `www.`/`m.` et slash final retirés, paramètres de partage jetés — `comment_id`, `mibextid`, `utm_*`… ; pour Facebook seuls `v`, `story_fbid`, `id`, `fbid` sont gardés) — pas sur l'id renvoyé : l'API n'est pas idempotente, réimporter une URL déjà traitée crée un doublon dans le carnet. Via `imported.txt` (journal des succès), et aussi entre les lignes de `to_import.txt` ; les URLs réussies sont retirées de `to_import.txt` à chaque run, celles en échec y restent pour être retentées au run suivant. Un `401` en cours de run arrête les lots restants (token expiré). **Rejets définitifs** : quand HelloFresh répond `422` avec un `error_code` de la table `FICHIERS_REJETS`, l'URL sort de `to_import.txt` et va dans le journal de son code (date + code + message), qui sert aussi au dédoublonnage. Corps d'erreur : `{ error, message, error_code }`.
  - `CONTENT_EMPTY` → `rejected.txt` : aucun contenu exploitable (post privé/supprimé/expiré, ou rien d'écrit — indistinguable).
  - `RECIPE_NOT_DETECTED` → `recipe_rejected.txt` : contenu lu, « AI model did not find a complete recipe ».
  - `EXTRACTION_FAILED` → `extraction_failed.txt` : « recipe is missing steps or ingredients » — recette trouvée mais incomplète, la plus susceptible de passer à un autre essai.
  - Toute autre erreur (réseau, 5xx, `error_code` inconnu — récapitulé en fin de run, à ajouter à `FICHIERS_REJETS` si définitif) laisse l'URL dans la file.
  - **Timeout** : `--timeout S` (défaut 60 s ; un import réussi prend ~25 s côté serveur, mais ça peut ralentir — `--timeout 180` si beaucoup d'« read timed out »). Un import en timeout a pu être créé côté HelloFresh malgré tout : le retenter peut créer un doublon (contrôler le delta avant/après de fin de run).
  - Options : `--limite N` (ne traiter que les N premières URLs ; le token ne dure que ~30 min), `--retenter-rejetes [CODE ...]` (remet les journaux dans la file : tous sans argument, sinon seulement les codes listés, ex. `--retenter-rejetes EXTRACTION_FAILED`).
- **Vérification** : compte les recettes du carnet (`GET .../v1/external-recipes`, `pagination.total_count`) avant/après le run et compare l'écart au nombre de succès comptabilisés.
- **Fichiers locaux non versionnés** (`.gitignore`) : `.env`, `to_import.txt`, `imported.txt`, `rejected.txt`, `recipe_rejected.txt`, `extraction_failed.txt`.

### Suppression dans le carnet (`supprimer_recettes.py`)

- **API** : `DELETE gw/cookbook/v1/external-recipes/<id>?country=FR&hf_public_id=…&locale=fr-FR` (headers `authorization`, `x-requested-by: inspire`, pas de corps). Capture : `outside_receipe_import/delete_from_cookbook/`.
- `python supprimer_recettes.py [liste]` (défaut `a_supprimer.md`) affiche le plan ; `--confirmer` supprime, définitivement. Supprime aussi les doublons de même URL, jamais une entrée présente dans `recettes/cookbook/`.
- Pagination de la liste : avec `limit=20`, une entrée est sautée entre deux pages (421 lues sur 422) ; `limit=50` les renvoie toutes.

### Export Facebook → file d'import (`extraire_facebook.py`)

`python extraire_facebook.py <dossier_export> [--simuler]` (venv `.venv/` : `requests`/`dotenv` y sont) : lit un export « Télécharger vos informations » de Facebook (**format JSON**) et ajoute les URLs à `to_import.txt`. **Aucun tri recette/pas recette** : c'est le refus `CONTENT_EMPTY` de HelloFresh qui trie. Dédoublonne (URLs normalisées) contre `imported.txt`, les journaux de rejets, la file et l'export ; ordre d'envoi reels → vidéos → posts → permaliens → photos → liens externes, plus récents d'abord ; stories écartées (expirent en 24 h).

- **Fichiers utiles de l'export** : `comments_and_reactions/likes_and_reactions.json` (réactions « J'aime » etc. : une URL par entrée — la meilleure source), `saved_items_and_collections/your_saved_items.json` (`attachments[].data[].external_context.url`) et `collections.json` (label `URL`). Les `likes_and_reactions_1.json`, `_2.json` sont l'ancien format, **sans URL**. Dans `your_saved_items.json`, les sauvegardes récentes (reels) n'ont **pas d'URL** (« a enregistré un reel de X ») : l'export ne les restitue pas.
- Les textes de l'export sont en mojibake (UTF-8 relu en latin-1) ; les URLs, en ASCII, ne sont pas touchées.
- L'export Facebook contient des données personnelles : le garder **hors du dépôt**.

### Téléchargement du carnet (`telecharger_recettes.py`)

Rapatrie les recettes du carnet vers `recettes/cookbook/<plateforme>/<id>-<slug>/` (`recette.md` + `images/hero.jpg` + vignettes d'ingrédients). Même `.env` que l'import. `python telecharger_recettes.py` (`--simuler` : plan sans téléchargement ; `--force` : tout re-télécharger ; `--dossier` : autre cible).

- **API** : liste `GET gw/cookbook/v1/external-recipes` (pagination par curseur : `pagination.next_cursor` / `has_more`). Le nom du paramètre de curseur n'a pas été capturé : le script essaie `cursor`, `next_cursor`, `after`, `page_token` et garde le premier qui renvoie une page neuve ; si la pagination reste incomplète (`len < total_count`), il le dit et ne signale pas d'orphelines. Détail `GET gw/cookbook/v2/recipes/<id>` (header `x-requested-by: inspire`).
- **Mémoire = les `.md` déjà écrits**, pas de registre : `url`, `id`, `maj_carnet` du frontmatter. Supprimer un dossier → re-téléchargé au run suivant.
- **Synchro** : clé = URL normalisée. Absente en local → téléchargée ; `updated_at` du carnet > `maj_carnet` (ou entrée retenue d'id différent) → dossier réécrit ; sinon sautée. Une recette locale disparue du carnet est conservée et listée. Écriture dans `.tmp-<id>/` puis renommage (le serveur et l'export ignorent les dossiers cachés).
- **Doublons du carnet** : l'id identifie une *entrée* du carnet, pas une recette (même URL importée deux fois = deux ids). Une entrée par URL normalisée : celle déjà en local, sinon la plus récemment modifiée ; les autres sont listées en fin de run (à supprimer à la main dans le carnet, le script ne supprime rien côté HelloFresh). Le titre n'est **pas** une clé (deux « Rougail Saucisses » de posts différents coexistent) : titres identiques + URLs différentes = simple avertissement.
- **Plateforme** (sous-dossier) : `slugify(source_platform)` ; si vide/générique (`web`, `other`…) → domaine de l'URL (`marmiton.org` → `marmiton`), sinon `autre`.
- **Conversion** (différences avec l'API recette du menu) : ingrédients **sans `type`** (la saisonnalité matche donc sur le `nom`, FR ou EN selon le post d'origine — compléter `legumes.json` via `/maj-legumes-saison`) ; vignette seulement si `imagePath` commence par `/ingredient/` (catalogue HF, servi par `media.hellofresh.com/.../hellofresh_s3`) — `/image/555432224dab71d8588b456f.png` est un placeholder générique ignoré ; étapes sans image ni légende (`### N. Étape N`) ; `description` en paragraphe d'intro avant `## Instructions` ; `headline` (toujours en anglais, généré par HF) → `sous_titre` ; tags → `{ nom, type: slugify(nom) }` ; allergènes EN → slugs HF (`Peanuts` → `peanuts`, `tracesOf` → `traces-of-…`, table `ALLERGENES`) ; entités HTML décodées (`d&#39;Orzo`) ; yield 2 portions ; `qte`/`unite` émis directement quand `amount` est numérique. `imagePath` du hero = URL S3 présignée valable 15 min → téléchargée juste après le détail ; échec du hero = échec de la recette (retentée au run suivant), vignettes en best effort.

## Serveur (`serveur/`)

Flask, un seul processus local. Sert de source de vérité : c'est lui (pas le viewer) qui lit et normalise les `.md`.

- **Lancement** : `pip install -r serveur/requirements.txt` puis `python serveur/app.py` → `http://127.0.0.1:8000`. Instructions détaillées (venv, Windows/RPi, config) dans [README.md](README.md).
- **Config** (variables d'env, optionnelles) : `RECETTES_DIR` (défaut `<racine>/recettes`), `VIEWER_DIR` (défaut `<racine>/viewer`), `HOST` (défaut `127.0.0.1`), `PORT` (défaut `8000`). `debug`/reloader actif seulement si `HOST` est local.
- **Découverte** : re-scan complet des `recette.md` sous `recettes/`, **à toute profondeur**, à chaque requête API (~850 recettes → ~1 s, surtout le parse YAML ; on ajoute/édite un `.md` et on rafraîchit). Dossiers cachés ignorés (`.tmp-*` du téléchargeur). Le slug = nom du **dossier feuille** (unique grâce au préfixe `<id>-`) ; deux dossiers de même nom → le second part dans `erreurs[]`. Le chemin relatif (`cookbook/facebook/<slug>`) sert à résoudre les images et la provenance.
- **Dépendances** : `Flask`, `python-frontmatter` (tire `PyYAML`). Venv dans `.venv/` (git-ignoré).

### Endpoints

| Route | Réponse |
|---|---|
| `GET /api/recettes` | `{ recettes: [...], erreurs: [...] }` — tous les champs **sauf `corps`**. Trié par `titre`. |
| `GET /api/recettes/<slug>` | une recette, tous les champs **+ `corps`** (markdown brut, liens images réécrits en absolu). `404` JSON si absente, `422` si `.md` illisible. |
| `GET /recettes/<chemin>/images/<fichier>` | image statique (`send_from_directory`, anti-traversal) ; `<chemin>` = chemin relatif du dossier (`hellofresh/<slug>`). |
| `GET /` , `GET /<fichier>` | sert `viewer/` ; page de repli si `viewer/` vide. |

### Normalisation (serveur → JSON)

- `cuisine` : `"a, b"` (string du frontmatter) → `["a", "b"]` ; absent/`""` → `[]`.
- `tags`, `ingredients` : listes d'objets ; absent → `[]` (on ne garde que les entrées qui sont des mappings).
- `provenance` : **déduite du chemin** (le dossier fait foi) — `hellofresh/…` → `hellofresh` ; `cookbook/<plateforme>/…` → `<plateforme>` (`facebook`, `marmiton`…) ; `manuel/…` → `manuel` ; tout autre dossier de 1er niveau → son nom ; recette posée à la racine → `plateforme`/`source` du frontmatter, sinon `manuel`. Exposés aussi : `plateforme` (frontmatter brut) et `chemin` (chemin relatif du dossier).
- `ingredients[].image` : `images/ingredient-<slug>.png` → URL absolue `/recettes/<chemin>/...`, ou `null` si le fichier n'est pas sur le disque (comme `image_principale`). Clé absente si l'ingrédient n'a pas de visuel (recette manuelle, ingrédient sans `imagePath`).
- `allergenes` : liste, chaque item forcé en `str` (garde-fou YAML 1.1 : `- no` non quoté serait parsé en `False` par PyYAML).
- `saison` : calculé (pas dans le frontmatter) par `saison.py` à partir des `ingredients` → `{ legumes_saisonniers: [{ nom, mois: [1..12] }], legumes_toute_annee: [nom], applicable: bool }`. Voir **[Saisonnalité](#saisonnalité-serveursaison)**.
- `titre` absent → repli sur le slug humanisé + entrée dans `erreurs[]` (la recette reste servie).
- `source` absent → `"manuel"` ; `id` absent → slug.
- `image_principale` → URL absolue `/recettes/<chemin>/...`, ou `null` si le fichier n'existe pas sur le disque.
- `corps` : `![x](images/step-1.jpg)` → `![x](/recettes/<chemin>/images/step-1.jpg)` (sinon le navigateur résout contre l'URL de la page). Rendu markdown → **client** (`marked`).
- nombres : PyYAML les type déjà ; `` (vide, écrit par le scraper) → `null`.
- un `.md` au frontmatter cassé → `erreurs[]`, n'interrompt pas la liste.

Le contenu de `recettes/` **n'est pas versionné** (`.gitignore` : `/recettes/*` sauf `.gitkeep`) — recettes et images restent locales.

### Saisonnalité (`serveur/saison/`)

Filtre « légumes de saison » du viewer. Le serveur fournit la matière, le viewer calcule le score (il bouge avec le curseur sans re-appel).

- **`serveur/saison/legumes.json`** — table `clef → valeur`. **Clef = slug `type` HelloFresh** de préférence (`bell-pepper` : stable, couvre toutes les variantes de nom), sinon un nom FR normalisé (repli pour les recettes **manuelles**, sans `type`). Valeur :
  - `[1..12]` : légume saisonnier, de saison ces mois-là (compte dans le score) ;
  - `"toute-annee"` : dispo/cultivé toute l'année (carotte, champignon de couche, pomme de terre…) — compte, toujours « de saison » ;
  - `"ignore"` : pas un légume porteur de saison (aromate, herbe, légumineuse sèche, fruit d'import, produit transformé) — ne compte pas.
  - `alias` : `clef → clef cible` ; vide depuis que les slugs sont keyés directement.
  - Établie **de mémoire** (pas ADEME/Interfel), `"_a_reviser": true`. Calendrier France métropolitaine, pleine terre.
- **`serveur/saison.py`** — `analyser(ingredients)` → `{ legumes_saisonniers, legumes_toute_annee, applicable }`. Matching sur le slug anglais `type` **en priorité** (`bell-pepper` couvre « Poivron » / « Poivron rouge » / « Mini-poivrons »), repli sur le `nom` FR normalisé (`_clef()` : minuscules, sans accents, parenthèses retirées) pour les recettes sans `type` (scrapées avant l'ajout du champ, ou manuelles). Table rechargée à chaud si le `.json` change. `python saison.py` = audit des ingrédients non couverts.
- **Score viewer** : `num / denom` où `denom` = nb légumes identifiés (saisonniers + toute-année), `num` = ceux de saison au mois choisi (+ tous les toute-année). En dessous du seuil → recette masquée ; `applicable: false` → section « Hors catégorie ».
- **Mettre à jour la table** : skill `/maj-legumes-saison` (`.claude/skills/`) — repère les ingrédients non classés dans les recettes, propose une classe, écrit après validation. N'invente jamais une saison seul.

### Doublons (`serveur/doublons.py`)

HelloFresh publie une même recette en plusieurs variantes (poulet Label Rouge ou non, pâtes complètes, un légume qui change) : `recettes/hellofresh/` en accumule à chaque extraction du menu. `doublons.py` les repère sans rien effacer ; skill **`/maj-doublons`** pour le flux complet.

- `python doublons.py analyser` → `dist/doublons/data.json` : familles `{ garder, membres[] }`, chaque doublon avec un **niveau** (1 mêmes ingrédients, 2 un ingrédient change, 3 même plat à ≥ 70 % d'ingrédients communs, 4 seule la viande/le poisson change — autre plat, laissé de côté par défaut). Comparaison sur le slug `type` des ingrédients ramené à une référence par `serveur/doublons/equivalences.json` (poulet Label Rouge = poulet, `chicken-breast-diced` = `chicken-fillet`, pâtes/riz/pain complets, types de salade ; sel/poivre/huile/beurre/sucre/farine ignorés) et sur les mots du titre. Version gardée : sans Label Rouge ni « complet », puis la plus récente.
- `python doublons.py retirer LISTE [--analyse data.json] [--confirmer]` : simulation par défaut ; refuse toute la liste si un dossier est introuvable ou est une version à garder. Déplace dans **`recettes/.corbeille/hellofresh/`** (dossier caché : ignoré par le serveur et par l'export ; restaurer = remettre le dossier dans `recettes/hellofresh/`).
- Ne compare que `recettes/hellofresh/` : les recettes du carnet n'ont pas de `type` sur leurs ingrédients.

### Ouvert / à décider

- `GET /api/recettes/<slug>/etapes` (corps découpé en `[{ numero, titre, image, instructions }]`) : à faire quand le front Raspberry Pi démarre.
- **Mise à l'échelle des quantités** : `qte`/`unite` émis par `hellofresh_menu_extract/script.js`, parseur de repli côté serveur, exposition `qte`/`unite`/`echelonnable`. Conçu, pas commencé — voir la section dédiée.
- `legumes.json` à relire contre une source officielle (fenêtres établies de mémoire). Points déjà identifiés comme fragiles : patate douce (souvent importée), poireau/épinards (fenêtres larges), « Salade » classée `toute-annee`, petits pois / edamame / maïs classés `ignore` (livrés surgelés/conserve → dispo toute l'année plutôt que « de saison »).

## Format des recettes : dossier `recettes/`

Le dossier `recettes/` contient **toutes** les recettes, rangées par provenance : celles exportées par `hellofresh_menu_extract/script.js`, celles du carnet téléchargées par `outside_receipe_import/telecharger_recettes.py`, **et** des recettes ajoutées à la main. Le serveur Python lit ce format ; le viewer ne lit que le JSON du serveur.

### Parser : une vraie lib, pas un parser maison

Le frontmatter est du **YAML standard**, lu **uniquement par le serveur Python** avec `python-frontmatter` + `PyYAML`. Le viewer ne parse rien : il consomme le JSON déjà normalisé du serveur. (Si un jour le viewer devait lire des `.md` en direct — hébergement statique sans serveur —, utiliser `gray-matter` / `js-yaml`, jamais un parser « ligne par ligne ».)

Pourquoi une vraie lib : une recette tapée à la main utilisera du YAML parfaitement valide que le scraper ne produit pas (listes inline `[a, b]`, chaînes multi-lignes, guillemets optionnels, objets sur plusieurs lignes, ordre des clés libre) ; un parser naïf casserait dessus. Avec `PyYAML`, le format produit par `hellofresh_menu_extract/script.js` reste valide **et** les recettes manuelles sont tolérées.

### Arborescence

Une recette = un dossier nommé par un slug (minuscules, tirets, sans accents), rangé dans le sous-dossier de sa provenance. `hellofresh_menu_extract/script.js` et `telecharger_recettes.py` préfixent ce slug par l'`id` (`<id>-<slug>`) : plusieurs variantes d'une même recette HelloFresh (un ingrédient qui change selon les préférences) sont publiées sous un nom identique, et le carnet peut contenir deux recettes de même titre — sans l'id, collision de dossier. Une recette manuelle peut se contenter d'un slug nu. Le nom du dossier feuille doit rester unique dans toute la collection (c'est le slug de l'API).

Le zip du userscript contient les dossiers de recettes à sa racine : le dézipper **dans `recettes/hellofresh/`**.

```
recettes/
  hellofresh/<id>-<slug>/           recettes HelloFresh (userscript)
  cookbook/<plateforme>/<id>-<slug>/ carnet HelloFresh (facebook, marmiton…)
  manuel/<slug>/                     recettes saisies à la main
```

Contenu d'un dossier de recette :

```
<slug-de-la-recette>/
    recette.md
    images/              (optionnel — absent pour une recette manuelle sans photos)
      hero.jpg
      step-1.jpg
      step-2.jpg
      ...
      ingredient-oignon.png
      ingredient-carotte.png
      ...
```

Le nom du dossier sert d'`id` de repli si le frontmatter n'en fournit pas.

### Frontmatter — champs

Seul **`titre`** est obligatoire. Tout le reste est optionnel : champ absent = information inconnue, `index.js` / le serveur affichent une valeur de repli ou masquent la ligne. Ne jamais supposer qu'un champ est présent.

| Champ | Oblig. | Type | Notes |
|---|:---:|---|---|
| `titre` | ✅ | texte | |
| `source` | — | `hellofresh` \| `cookbook` \| `manuel` | défaut `manuel` ; `hellofresh_menu_extract/script.js` le met à `hellofresh`, `telecharger_recettes.py` à `cookbook`. Informatif : la **provenance** affichée/filtrée se déduit du dossier |
| `plateforme` | — | slug | recettes du carnet : plateforme d'origine (`facebook`, `marmiton`…) |
| `maj_carnet` | — | date ISO (quotée) | recettes du carnet : `updatedAt` de l'entrée au moment du téléchargement ; sert à la re-synchronisation |
| `id` | — | texte | défaut = nom du dossier |
| `sous_titre` | — | texte | |
| `portions` | — | nombre | base pour la mise à l'échelle des quantités |
| `temps_total_min`, `temps_prepa_min` | — | entier (minutes) | |
| `calories_kcal`, `proteines_g`, `glucides_g`, `lipides_g` | — | nombre | par portion |
| `difficulte` | — | nombre | échelle HelloFresh 1–3 |
| `cuisine` | — | slug(s) anglais séparés par `, ` | ex. `mexican, italian` ; vide = pas de filtre cuisine. Voir note « Cuisines » plus haut |
| `image_principale` | — | chemin relatif | ex. `images/hero.jpg` ; absent = pas d'image principale |
| `url` | — | texte | source d'origine si applicable |
| `tags` | — | liste `{ nom, type }` | `type` = slug ; vide/absent = aucun tag |
| `allergenes` | — | liste de slugs | ex. `gluten`, `egg`, `milk` |
| `ingredients` | — | liste `{ nom, quantite, type?, image?, qte?, unite? }` | `quantite` = chaîne libre : « 500 g », « 1 sachet(s) », « selon le goût » ; `qte` (nombre) + `unite` (chaîne brute de l'API) = quantité structurée optionnelle pour la mise à l'échelle, voir **[Mise à l'échelle des quantités](#mise-à-léchelle-des-quantités)** ; `type` = slug anglais HelloFresh (`bell-pepper`), clé stable inter-recettes, absent si l'API ne le donne pas et sur les recettes manuelles ; `image` = chemin relatif `images/ingredient-<slug>.png`, absent si pas de visuel |

### Mise en forme produite par `hellofresh_menu_extract/script.js` (recettes HelloFresh)

Le scraper émet une sortie régulière — mais le parser **ne doit pas en dépendre**, il lit du YAML :

- textes libres entre guillemets doubles, `"` interne échappé `\"` ; nombres sans guillemets ;
- `cuisine` : slugs anglais séparés par `, ` (jamais une liste YAML) ;
- `tags` / `ingredients` : objets inline sur une ligne (`- { nom: "…", type: … }` pour les tags ; `- { nom: "…", quantite: "…", type: …, image: images/ingredient-….png }` pour les ingrédients, les clés `type` et `image` étant omises quand l'API ne fournit pas la donnée) ;
- `allergenes` : un slug par ligne ;
- listes vides : `hellofresh_menu_extract/script.js` écrit `tags: []` sur une seule ligne (helper `blocListe`). L'ancien sentinelle `  - []` se parsait comme « liste contenant une liste vide » avec un vrai parser YAML — ne pas le réintroduire.

### Recette manuelle — minimum viable

```yaml
---
titre: "Soupe de courge rôtie"
portions: 4
ingredients:
  - { nom: "Courge butternut", quantite: "1 (~1 kg)" }
  - { nom: "Bouillon de légumes", quantite: "75 cl" }
---

## Instructions

### 1. Préparation
- Préchauffez le four à 200 °C.
- Épluchez et coupez la courge en cubes.

### 2. Cuisson
- Enfournez 30 min, puis mixez avec le bouillon chaud.
```

Suffisant pour l'affichage et pour le guidage vocal. Le reste (`cuisine`, `tags`, macros, images) s'ajoute quand l'info est disponible.

### Corps (après le second `---`)

```markdown
## Instructions

### <numéro>. <légende de l'étape>

![<légende>](images/step-<numéro>.jpg)

- <instruction 1>
- <instruction 2>
```

- Une section `###` par étape, numérotée dans l'ordre — ces titres sont les points d'arrêt de la navigation vocale (« étape suivante », « reviens à l'étape 2 »).
- Ligne `![...]` **uniquement** si l'étape a une image associée.
- Instructions : puces Markdown simples (`- `), une action par ligne (préférable). Une recette manuelle peut utiliser des paragraphes — le rendu et le modèle vocal s'en accommodent.

### Quantités structurées (`qte` / `unite`)

Champs numériques optionnels par ingrédient (`- { nom: "Farine", quantite: "250 g", qte: 250, unite: "g" }`), ajoutables sans casser l'existant. Conception, contrat serveur et ordre de mise en œuvre dans **[Mise à l'échelle des quantités](#mise-à-léchelle-des-quantités)**.

## Mise à l'échelle des quantités

Recalculer les quantités d'une recette pour un autre nombre de portions, ou pour la quantité d'un **ingrédient limitant** dont on dispose (« il me reste 180 g de poulet, adapte le reste »). **Pas encore implémenté.** Aucun LLM : c'est de l'arithmétique sur des couples `(nombre, unité)`.

### La donnée structurée existe déjà à la source

L'API HelloFresh (`yields[].ingredients[]` dans `hellofresh_menu_extract/receipe_detail/receipe_response.json`) fournit `amount` (nombre) et `unit` (chaîne) **séparés**, par ingrédient et par nombre de portions. `hellofresh_menu_extract/script.js` les aplatit aujourd'hui dans la seule chaîne `quantite` (`` `${ing.amount} ${ing.unit}` ``, [script.js](hellofresh_menu_extract/script.js) `construireFrontmatter`). Il suffit de les émettre **aussi**, en clés optionnelles :

`- { nom: "Blanc de poulet", quantite: "250 g", qte: 250, unite: "g", type: chicken-breast-diced, image: ... }`

- `qte` : nombre, éventuellement fractionnaire — HelloFresh émet déjà `0.5 pièce(s)`.
- `unite` : chaîne brute de l'API (`g`, `cl`, `pièce(s)`, `cc`, `cs`, `sachet(s)`…).
- `amount: null` / `unit: "selon le goût"` → aucune des deux clés (ingrédient non échelonnable).
- `quantite` (chaîne libre) **reste** : c'est l'affichage, et la seule source pour les recettes manuelles.

### Repli serveur : parseur déterministe

Quand `qte`/`unite` sont absents (stock déjà scrapé, recettes manuelles), le serveur les dérive de `quantite` à la normalisation, par un simple découpage `^\s*(\d+(?:[.,]\d+)?)\s*(.*)$` :

| `quantite` | `qte` | `unite` | échelonnable |
|---|---|---|---|
| `"500 g"`, `"75 cl"` | 500 / 75 | `g` / `cl` | oui |
| `"2 cs"`, `"1 cc"` | 2 / 1 | `cs` / `cc` | oui |
| `"1 pièce(s)"`, `"0.5 sachet(s)"` | 1 / 0.5 | `pièce(s)` / `sachet(s)` | oui |
| `"selon le goût"`, `"1 (~1 kg)"`, `""` | — | — | non (affiché brut) |

Le serveur expose alors, par ingrédient : `qte` (nombre ou `null`), `unite` (str ou `null`), `echelonnable` (bool). Le viewer a toujours une donnée structurée + un drapeau, il ne re-parse jamais.

### Calcul : côté viewer

Comme le score de saison, ça bouge avec un contrôle UI sans re-appel serveur.

- **Mode portions** : `facteur = cible / portions`, appliqué à chaque `qte` échelonnable.
- **Mode ingrédient limitant** : l'utilisateur choisit un ingrédient *mesurable* (`g`, `ml`, `cl`, `pièce(s)`, `cc`, `cs` — pas `sachet(s)`/`paquet(s)`/`pot(s)` dont on ignore le poids) et saisit ce dont il dispose → `facteur = dispo / qte_recette`, appliqué au reste.
- Ingrédients non échelonnables (`selon le goût`, `1 pincée`) : inchangés, annotés « à ajuster ».
- **Arrondi** à l'affichage : masse/volume au multiple de 5 ; `cc`/`cs` au quart ; comptables en fractions lisibles (¼ ⅓ ½ ⅔ ¾).

### Ordre de mise en œuvre

1. `hellofresh_menu_extract/script.js` : émettre `qte`/`unite` depuis `ing.amount` / `ing.unit`.
2. Serveur : utiliser ces champs s'ils sont là, sinon parseur regex ; exposer `qte`/`unite`/`echelonnable`.
3. Viewer : curseur portions (immédiat), puis mode ingrédient limitant.

## Front Raspberry Pi

Front-end **distinct** de `viewer/` (dossier `rpi/`, à créer). Le viewer web reste pour le desktop ; le RPi a ses propres contraintes (écran tactile ~7", mains sales, commande vocale, pas de clavier, format paysage). Les deux consomment la **même API JSON** du serveur Flask — aucune logique de parsing `.md` ne redescend dans un front.

**Rien n'est encore commencé.** Conception retenue :

- **Pas de LLM.** Un modèle de langage local est trop lourd pour un Pi et inutile ici. On décompose en briques spécialisées, chacune légère et déjà résolue :

  | Brique | Rôle | Piste |
  |---|---|---|
  | Wake word | « Dis Chef… » | openWakeWord ou Porcupine (mot custom entraînable en minutes) |
  | STT | voix → texte | Vosk FR *small* + **grammaire contrainte** (commandes + noms d'ingrédients de la collection) |
  | Intentions | texte → action | templates de phrases (Rhasspy) ou matching regex maison |
  | TTS | texte → voix FR | Piper (voix `fr_FR-siwis-medium`) |
  | Écran | grille + modale tactile | page web dédiée en kiosk Chromium |

- **Navigation des étapes = déterministe, zéro ML.** Le corps est déjà découpé en `###`. « étape suivante / précédente / répète » = curseur sur la liste. « répète la partie sur l'oignon » = relire la puce de l'étape courante qui contient « oignon ». « combien de carotte ? » = lecture de `ingredients[].quantite`. Tout sort de l'API JSON existante + [`GET /api/recettes/<slug>/etapes`](#ouvert--à-décider) (à faire).
- **Ce qu'on "entraîne"** : le wake word, la grammaire d'intentions, le vocabulaire STT contraint. Rien de lourd, aucun jeu de données à constituer.
- **Substitutions / questions libres** : hors périmètre pour l'instant (ce serait le seul cas justifiant un LLM). Si besoin plus tard : déporté sur le PC via Ollama, jamais sur le Pi.
- **Matériel visé** : Raspberry Pi 5 (8 Go), micro USB ou HAT ReSpeaker, enceinte jack/USB, écran tactile officiel.
- **Prototype d'abord sur PC** (Piper + navigation clavier) pour valider l'ergonomie vocale avant d'acheter le matériel.

## Fichiers d'exemple (fixtures API HelloFresh)

Ces fichiers ne sont pas exécutés ; ce sont des captures servant de référence pour connaître la forme exacte des réponses de l'API HelloFresh et adapter le code de scraping/parsing en conséquence. Ceux liés au menu vivent avec `script.js` dans `hellofresh_menu_extract/`.

- **`hellofresh_menu_extract/menu.json`** — Exemple de réponse interceptée par `unsafeWindow.fetch` dans `hellofresh_menu_extract/script.js` (la requête "menu" identifiée par la présence d'un champ `meals[]`). Contient `id`, `week`, et `meals[]` où chaque meal a un `recipe` avec `id`, `name`, `headline`, `image`, `websiteURL`, `tags`, `nutrition`, `cuisines`, etc. C'est cette réponse qui alimente `recettesInterceptees` (id + nom + semaine + `cuisines`) avant l'appel détail. `recipe.cuisines[]` : au plus une entrée par recette dans l'échantillon, forme `{ name: "Mexicaine", type: "mexican" }` (nom FR localisé + slug) ou parfois `{ name: "American" }` seul (nom anglais, sans `type`).
- **`hellofresh_menu_extract/receipe_detail/receipe_request.js`** — Exemple de requête `fetch` construite manuellement (format DevTools "Copy as fetch") vers `/gw/recipes/recipes/{id}?country=FR&locale=fr-FR`, avec les headers nécessaires (notamment `authorization: Bearer ...` et `x-requested-by: shopping-experience-web`). Sert de référence pour `fetchDetailRecette()` dans `hellofresh_menu_extract/script.js`.
- **`hellofresh_menu_extract/receipe_detail/receipe_response.json`** — Exemple de réponse détail recette renvoyée par l'endpoint ci-dessus. Contient la structure complète utilisée par `construireFrontmatter()` / `construireCorps()` dans `hellofresh_menu_extract/script.js` : `ingredients[]` (chaque entrée a un `slug` propre + `imagePath` = vignette détourée `/ingredient/<id>-<hash>.png`), `yields[]` (quantités par nombre de portions), `steps[]` (instructions + `images[]` avec `path`/`caption`), `nutrition[]`, `tags[]`, `allergens[]`, `utensils[]`, `totalTime`/`prepTime` (format ISO 8601 `PTxxHxxM`), `cuisines[]` (forme `{ id, type, name, slug, iconLink }` — `slug` propre mais `name` souvent non localisé, ex. « Moroccan »), etc.
- **`exported_receipes.json`** (`hellofresh_menu_extract/`) — Dump manuel du registre de dédup `GM_setValue`/`GM_getValue` (`hf_recettes_exportees`) tenu par `script.js` : `{ [id]: "hh:mm-jj/mm/aaaa" }`, une entrée par recette déjà exportée. N'est pas lu par le script (le storage Tampermonkey fait foi) ; sert de trace/sauvegarde de ce registre.
- **`hellofresh_menu_extract/hellofresh_past_deliveries/past_deliveries_fetch_request.js`**, **`.../past_deliveries_response.json`** — Captures de l'endpoint `/gw/my-deliveries/past-deliveries` (historique de commandes + notes), rangées en sous-dossier de `hellofresh_menu_extract/` en attendant qu'un script distinct les consomme (pas encore écrit). Le token `authorization` dans le `.js` est redacté (`Bearer <redacted>`) — c'était un token expiré capturé par erreur ; à remplacer par un token frais (jetable, ne pas committer de vrai token) si ce fichier ressert de référence pour une requête.
- **`outside_receipe_import/import_from_url_in_cookbook/import_request_from_url_request.js`** — Requête `fetch` (format DevTools « Copy as fetch ») vers `gw/cookbook/v2/external-recipes`, capturée depuis `hellofresh.fr/cookbook/import`. Sert de référence pour `importer_url()` dans `outside_receipe_import/import_recettes.py` (headers `authorization`, `x-requested-by: inspire`, `x-import-source: web_manual_url_entry`).
- **`outside_receipe_import/import_from_url_in_cookbook/import_request_from_url_response.json`** — Exemple de réponse `201` de cet endpoint pour une recette Facebook : `id`, `url`, `title`, `ingredients[]` (`name`/`quantity`/`unit` en chaînes libres, pas structurées comme côté menu), `steps[]` (`index`/`instructions`), `source_platform`, etc. `importer_url()` n'y lit que `id` et `title`.
- **`outside_receipe_import/get_all_receipe_summary/`** (`get_all_receipe_cookbook_request.js`, `get_all_receipe_summary_response.json`) — Liste du carnet `GET gw/cookbook/v1/external-recipes?limit=6` : `data[]` (`id`, `url`, `title` avec entités HTML, `headline`, `thumbnail_url` S3 présignée 15 min, `source_platform`, `has_recipe_extracted`, `created_at`/`updated_at`, `total_time`/`prep_time`) + `pagination { next_cursor, has_more, limit, total_count }`. Référence pour `Api.lister()` de `telecharger_recettes.py`.
- **`outside_receipe_import/download_from_cookbook/`** (`download_receipe_from_cookbook_request.js`, `download_receipe_from_cookbook_answer.json`) — Détail `GET gw/cookbook/v2/recipes/<id>` : même forme que l'API recette du menu (`ingredients[]` sans `type`, `yields[]`, `steps[]` sans images, `tags[]` `{ name, displayLabel }`, `allergens[]` `{ name, tracesOf }`, `utensils[]`, `nutrition` vide) + `description`, `imagePath` (S3 présignée), `source { url, sourcePlatform }`, `updatedAt`. Référence pour la conversion de `telecharger_recettes.py`.
- **`outside_receipe_import/www.hellofresh.fr.har`** — Capture HAR complète de la session DevTools sur la page d'import du carnet ; référence plus large que les deux fichiers ci-dessus si le format de l'API évolue.
