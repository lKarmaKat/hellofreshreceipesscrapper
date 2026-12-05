---
name: maj-quantites-vagues
description: Estime les quantités vagues des recettes HelloFresh (« 1 paquet(s) », « 2 pièce(s) » de viande, « 1 pot(s) » de crème…) en g/ml via la table serveur/quantites/estimations.json, et écrit qte/unite/estime dans les recette.md. À lancer après une nouvelle extraction du menu, ou pour compléter la table. N'invente jamais un poids en silence : propose, puis attends validation avant d'écrire.
---

# Quantités vagues HelloFresh

L'API HelloFresh donne « 1 paquet(s) » de crème, « 2 pièce(s) » de filet de poulet, sans poids. On estime un poids/volume **pour 2 portions** (toutes les recettes HelloFresh sont à 2 portions).

## Fichiers

- `serveur/quantites/estimations.json` — la table. Clef = `nom|unité d'origine` (ex. `Crème liquide|paquet(s)`), valeur = `{ par, unite, confiance }` où `par` = quantité pour **une** unité d'origine. Établie de mémoire des formats HelloFresh, **jamais vérifiée sur emballage** (`_a_reviser`).
- `serveur/quantites.py` — applique la table (édition textuelle, idempotente) :
  - `python serveur/quantites.py` : plan, sans écriture + liste des vagues non couverts ;
  - `--appliquer` : écrit `qte: <n>, unite: "g", estime: true` après `quantite` (qui n'est jamais modifié) ;
  - `--annuler` : retire tous les champs ajoutés (`estime: true`) ;
  - `--audit` : n'affiche que les non couverts.
  Lancer avec `.venv/Scripts/python.exe -I`.
- Les fractions (0,5 / 0,66 paquet) sont proportionnelles ; résultat arrondi au multiple de 5 (≥ 20).

## Procédure

1. `python serveur/quantites.py` → lire le plan et les ingrédients non couverts (`paquet(s)`, `pot(s)`, `boîte(s)`, `botte(s)`).
2. Pour chaque ingrédient non couvert important, **proposer** une entrée (poids/volume pour 2 portions, confiance) à l'utilisateur. Ne pas traiter épices, herbes, assaisonnements, ni légumes en pièces (un poids n'y apporte rien). Ne jamais inventer en silence.
3. Après validation, ajouter les entrées au JSON, puis `--appliquer`.
4. Corriger une valeur déjà posée : `--annuler`, modifier la table, `--appliquer` (les `.md` ne sont pas versionnés : exporter avant si besoin).

## État initial

3477 lignes dans 1543 recettes. Restent volontairement non couverts : tomates semi-séchées, avoine cuisine, olives Kalamata, beurre de cacahuètes, radis/asperges (bottes), harissa, huile truffée, fromage bleu, poivrons grillés, feta, houmous, marrons, haché végétal, produits préparés (samossas, nems, falafels…).

## Lien avec la mise à l'échelle

`qte`/`unite` suivent le contrat de la section « Mise à l'échelle des quantités » du CLAUDE.md. `estime: true` permet au viewer de signaler une quantité approximative (« ~250 g »).
