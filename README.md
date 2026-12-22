# PromoCheck — vérificateur de liens Discord

Application web FastAPI + interface responsive. Elle extrait les URL `https://promos.discord.gg/`, retire les doublons, limite chaque analyse à 1 000 liens, puis interroge le serveur Discord depuis le backend (pas depuis le navigateur, donc pas de problème CORS).

## Lancer en local

Python 3.10+ recommandé.

```bash
python -m venv .venv
# Windows : .venv\Scripts\activate
# macOS / Linux :
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --reload
```

Ouvre ensuite http://127.0.0.1:8000

## Avec Docker

```bash
docker build -t promocheck .
docker run --rm -p 8000:8000 promocheck
```

## Comment la vérification fonctionne

1. Le backend suit le lien `promos.discord.gg` et vérifie que la redirection aboutit bien sur un domaine Discord.
2. Il interroge ensuite l’endpoint public de résolution des codes cadeaux Discord : `/api/v10/entitlements/gift-codes/{code}`.
3. HTTP 404 = invalide ; HTTP 200 avec un objet code reconnu, non expiré et non épuisé = valide selon les informations publiques retournées ; HTTP 403/429, erreurs réseau, timeouts et réponses ambiguës = vérification impossible.
4. Le site ne fait **jamais** de requête de redemption et ne demande aucun token ni mot de passe Discord.

## Limites importantes

- Discord ne documente pas officiellement cet endpoint comme un validateur universel des promotions `promos.discord.gg`. Certaines promotions peuvent utiliser un mécanisme différent : elles seront alors en « Vérification impossible » ou pourront être rejetées comme introuvables par l’API des codes cadeaux.
- Le champ `redeemed` peut être relatif au compte qui consulte le code. Le site ne peut donc pas certifier l’éligibilité de tous les comptes.
- Une réponse « valide » veut dire que Discord a reconnu le code et n’a signalé ni expiration ni épuisement ; elle ne garantit pas que chaque utilisateur puisse réclamer la promotion.
- Discord peut limiter ou bloquer les requêtes automatisées. Les réponses 403/429 ne sont jamais classées valides.
- Pour une utilisation publique, ajoute une authentification, des limites par IP, une politique de confidentialité et une protection anti-abus. Ne publie pas un serveur de vérification ouvert sans limitation de débit.

## Sécurité / confidentialité

Les textes soumis sont traités en mémoire pour l’analyse et ne sont pas enregistrés dans une base de données. Les liens sont transmis aux serveurs Discord pour vérification.
