---
name: maj-doublons
description: >-
  Repère les recettes HelloFresh en double (même plat, variantes Label Rouge /
  complet / un légume qui change) dans recettes/hellofresh/, les montre sur une
  page de contrôle, puis déplace celles que l'utilisateur valide dans
  recettes/.corbeille/. À lancer après une nouvelle extraction du menu. Ne
  déplace jamais rien sans la liste validée par l'utilisateur.
---

# Retirer les recettes en double

HelloFresh publie la même recette sous plusieurs variantes. `serveur/doublons.py`
les repère en comparant les **ingrédients** (slug `type`, ramené à une référence
par `serveur/doublons/equivalences.json`) et les **titres**. Rien n'est effacé :
les doublons vont dans `recettes/.corbeille/<source>/`, ignoré par le serveur et
par `export_recettes.py`.

## Rôle de Claude ici

Ce skill **autorise** : lancer `serveur/doublons.py`, publier la page de contrôle,
et déplacer des dossiers vers la corbeille **après une liste validée par
l'utilisateur**. Il autorise aussi l'édition de `serveur/doublons/equivalences.json`
(et de lui seul) quand l'utilisateur signale un doublon manqué. Aucun autre fichier.

## Procédure

### 1. Analyser

```
cd serveur && ../.venv/Scripts/python.exe doublons.py analyser      # Windows
cd serveur && ../.venv/bin/python doublons.py analyser              # Linux / RPi
```

Écrit `dist/doublons/data.json` (git-ignoré) et résume par niveau :

| Niveau | Sens | Coché par défaut |
|---|---|---|
| 1 | mêmes ingrédients (après équivalences) | oui |
| 2 | un ingrédient change (légume, féculent, sauce), titres proches | oui |
| 3 | même plat, ≥ 70 % d'ingrédients communs, titres très proches | oui, à relire |
| 4 | seule la viande / le poisson / la protéine change (autre plat) | **non** |

Chaque famille a une version à **garder** (sans Label Rouge ni « complet », puis
la plus récente) et des doublons. Si les niveaux 1 à 3 sont à 0 : **stop**, il
n'y a rien à retirer, le dire (ne parler du niveau 4 que pour le signaler).

### 2. Publier la page de contrôle

Appeler `guide` (outil artifacts) avant le premier publish de la session, puis
publier deux fichiers avec `publish_files` (titre « Doublons HelloFresh »,
icône `list`) :

- `index.html` ← `.claude/skills/maj-doublons/page.html` (ne pas la réécrire)
- `data.json` ← `dist/doublons/data.json`

Si un artefact « Doublons HelloFresh » existe déjà (`list_artifacts`), le
republier (`slug` + `base_version`) plutôt qu'en créer un nouveau.

Donner le lien et résumer : nombre à retirer (niveaux 1-3), recettes restantes,
niveau 4 laissé de côté. Dire qu'il décoche ce qu'il veut garder, puis clique
« Copier les dossiers à retirer » et colle la liste.

### 3. Retirer, après la liste collée

Enregistrer la liste dans un fichier temporaire, **simuler d'abord** :

```
cd serveur && ../.venv/Scripts/python.exe doublons.py retirer LISTE.txt --analyse ../dist/doublons/data.json
```

Le script refuse toute la liste (rien n'est déplacé) si un dossier est introuvable,
déjà en corbeille, en double dans la liste, ou s'il est la version à garder d'une
famille. Si la simulation passe, relancer avec `--confirmer`.

### 4. Rendre compte

Dire combien ont été déplacés et combien il reste, rappeler que c'est réversible
(remettre le dossier dans `recettes/hellofresh/`) et que `recettes/.corbeille/`
peut être supprimé pour libérer de la place. Rafraîchir le viewer pour voir le résultat.

## Quand l'utilisateur voit un doublon qui a survécu

Comparer les deux recettes (`ingredients` du frontmatter) pour trouver pourquoi
elles ne sont pas rapprochées. Causes habituelles :

- **Deux slugs `type` pour le même ingrédient** (ex. `chicken-breast-diced` /
  `chicken-fillet`) → ajouter dans `equivalences` de `serveur/doublons/equivalences.json`.
- **Un mot de titre parasite** → l'ajouter à `mots_vides`.
- **Une viande qui change** → c'est le niveau 4, volontairement à part.

Proposer l'ajout, l'écrire après accord, relancer `analyser`.

## Notes

- Seuls les dossiers de `recettes/hellofresh/` sont comparés par défaut
  (`--source` pour un autre). Les recettes du carnet (`recettes/cookbook/`) n'ont
  pas de `type` sur les ingrédients : la comparaison y serait peu fiable.
- Les recettes de moins de 3 ingrédients (hors sel, poivre, huile, beurre, sucre,
  farine) sont ignorées : trop peu d'information.
- Une recette retirée n'est pas ré-exportée par le userscript tant que son id est
  dans le registre `hf_recettes_exportees`.
