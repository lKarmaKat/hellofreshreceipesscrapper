"""Estime les quantités vagues (« 1 paquet(s) », « 2 pièce(s) »…) des recettes HelloFresh.

Ajoute `qte`, `unite` et `estime: true` aux lignes d'ingrédients listées dans
quantites/estimations.json ; `quantite` (affichage d'origine) n'est jamais modifié.
Idempotent. Édition textuelle (le reste du fichier reste identique).

    python quantites.py                # plan (aucune écriture)
    python quantites.py --appliquer    # écrit
    python quantites.py --annuler      # retire les champs ajoutés (estime: true)
    python quantites.py --audit        # ingrédients vagues non couverts par la table
"""
import argparse, collections, json, re, sys
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
TABLE = Path(__file__).resolve().parent / "quantites" / "estimations.json"
LIGNE = re.compile(r'^(\s*- \{ nom: "(?P<nom>(?:[^"\\]|\\.)*)", quantite: "(?P<n>\d+(?:[.,]\d+)?) (?P<u>[^"]*)")(?P<reste>.*)$')
AJOUT = re.compile(r', qte: [\d.]+, unite: "[^"]*", estime: true')
FRACTIONS = {0.66: 2 / 3, 0.666: 2 / 3, 0.67: 2 / 3, 0.33: 1 / 3, 0.334: 1 / 3, 0.75: 0.75}


def calculer(n, par):
    n = FRACTIONS.get(n, n)
    v = n * par
    v = round(v / 5) * 5 if v >= 20 else round(v, 1)
    return int(v) if v == int(v) else v


def traiter(chemin, table, ecrire, annuler, audit):
    brut = chemin.read_bytes().decode("utf-8")
    lignes = brut.split("\n")
    n_mod = 0
    manquants = collections.Counter()
    for i, l in enumerate(lignes):
        if annuler:
            nouv = AJOUT.sub("", l)
            if nouv != l:
                lignes[i] = nouv; n_mod += 1
            continue
        m = LIGNE.match(l.rstrip("\r"))
        if not m or "qte:" in m["reste"]:
            continue
        cle = f'{m["nom"]}|{m["u"]}'
        e = table.get(cle)
        if not e:
            if m["u"] in ("paquet(s)", "pot(s)", "boîte(s)", "botte(s)"):
                manquants[cle] += 1
            continue
        qte = calculer(float(m["n"].replace(",", ".")), e["par"])
        cr = "\r" if l.endswith("\r") else ""
        lignes[i] = f'{m[1]}, qte: {qte}, unite: "{e["unite"]}", estime: true{m["reste"]}{cr}'
        n_mod += 1
    if ecrire and n_mod:
        chemin.write_bytes("\n".join(lignes).encode("utf-8"))
    return n_mod, manquants


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--appliquer", action="store_true")
    ap.add_argument("--annuler", action="store_true")
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--dossier", default=str(RACINE / "recettes" / "hellofresh"))
    a = ap.parse_args()
    table = json.loads(TABLE.read_text(encoding="utf-8"))["entrees"]
    ecrire = a.appliquer or a.annuler
    fichiers = sorted(Path(a.dossier).glob("*/recette.md"))
    tot_l = tot_r = 0
    manq = collections.Counter()
    for f in fichiers:
        n, m = traiter(f, table, ecrire, a.annuler, a.audit)
        tot_l += n; tot_r += bool(n); manq.update(m)
    verbe = "retirées" if a.annuler else ("ajoutées" if a.appliquer else "à ajouter (plan)")
    print(f"{tot_l} lignes {verbe} dans {tot_r} recettes sur {len(fichiers)}.")
    if (a.audit or not ecrire) and manq:
        print("Vagues non couverts par la table :")
        for k, c in manq.most_common(40):
            print(f"  {c:4d}  {k}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
