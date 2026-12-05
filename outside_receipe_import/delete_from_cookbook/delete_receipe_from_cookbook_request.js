// Suppression d'une entrée du carnet (capture DevTools « Copy as fetch »).
// Token et hf_public_id masqués : à renseigner depuis .env, ne pas les commiter.
fetch("https://www.hellofresh.fr/gw/cookbook/v1/external-recipes/6af744afced3ab075d518a74?country=FR&hf_public_id=<public_id>&locale=fr-FR", {
  "headers": {
    "accept": "*/*",
    "authorization": "Bearer <redacted>",
    "x-requested-by": "inspire"
  },
  "referrer": "https://www.hellofresh.fr/cookbook/import/6af744afced3ab075d518a74",
  "body": null,
  "method": "DELETE",
  "mode": "cors",
  "credentials": "include"
});
