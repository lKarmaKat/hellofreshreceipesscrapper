"""
Normalisation des URLs de recettes externes, partagée par import_recettes.py
(dédoublonnage de la file d'import) et telecharger_recettes.py (dédoublonnage
des entrées du carnet).

Deux écritures d'une même recette doivent donner la même clé :
    https://www.facebook.com/groups/1/posts/2/?comment_id=3
    https://m.facebook.com/groups/1/posts/2
    -> https://facebook.com/groups/1/posts/2

Le chemin et les valeurs de paramètres ne sont PAS passés en minuscules :
les identifiants Facebook (`pfbid…`) sont sensibles à la casse.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_PREFIXES_HOTE = ("www.", "m.", "mobile.", "web.")

# Facebook : seuls ces paramètres identifient le contenu (`v` pour /watch/,
# `story_fbid` + `id` pour permalink.php, `fbid` pour photo.php). Tout le reste
# (comment_id, mibextid, rdid, __cft__...) est du contexte de partage.
_PARAMS_FACEBOOK = {"v", "story_fbid", "id", "fbid"}

# Autres sites : on garde la query (YouTube /watch?v=, sites à ?id=...) sauf
# les paramètres de suivi connus.
_PARAMS_SUIVI = {
    "fbclid", "gclid", "igsh", "igshid", "mibextid", "si", "ref", "ref_src",
    "share", "share_id", "_r", "_t", "is_from_webapp", "sender_device",
}


def _hote(netloc: str) -> str:
    hote = netloc.lower().split("@")[-1].split(":")[0]
    for prefixe in _PREFIXES_HOTE:
        if hote.startswith(prefixe):
            return hote[len(prefixe):]
    return hote


def normaliser_url(url: str | None) -> str:
    """URL -> clé de dédoublonnage. Chaîne vide si `url` est vide."""
    url = (url or "").strip()
    if not url:
        return ""
    parties = urlsplit(url)
    hote = _hote(parties.netloc)
    chemin = parties.path.rstrip("/")
    params = parse_qsl(parties.query, keep_blank_values=False)
    if hote == "facebook.com" or hote.endswith(".facebook.com"):
        params = [(k, v) for k, v in params if k in _PARAMS_FACEBOOK]
    else:
        params = [(k, v) for k, v in params if k not in _PARAMS_SUIVI and not k.startswith("utm_")]
    return urlunsplit(("https", hote, chemin, urlencode(sorted(params)), ""))


def nom_domaine(url: str | None) -> str:
    """`https://www.marmiton.org/recettes/x` -> `marmiton` ; "" si indéterminable."""
    hote = _hote(urlsplit((url or "").strip()).netloc)
    morceaux = [m for m in hote.split(".") if m]
    if len(morceaux) >= 2:
        return morceaux[-2]
    return morceaux[0] if morceaux else ""
