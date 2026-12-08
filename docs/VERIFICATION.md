# Vérification de TuniRemit-DAO

**BI1 · G12 · DS2 Track 3 · 3 décembre 2026**

Les essais fonctionnels ont exécuté le logiciel avec Django 6, PostgreSQL 16, Redis 7, FastMCP, gRPC et un nœud Foundry Anvil local. Des lectures, des profils et des fonds de test ont été utilisés.

| Partie | Ce qui a été vérifié | Résultat |
|---|---|---|
| Django et DRF | Migrations sans différences, API de création, validation, consultation et filtrage | Réussi |
| Comptes, JWT et RBAC | Inscription depuis le navigateur et REST avec rôle diaspora, déconnexion et reconnexion, refus des doublons, protection CSRF, quatre rôles, refus hors région, SMS à usage unique | Réussi |
| WebAuthn | Enregistrement et connexion dans Chromium avec authentificateur CTAP2 virtuel. Contrôle en largeur mobile de 390 px | Réussi |
| GraphQL | Portefeuille et projets imbriqués avec reçu, trace et jalons. Le test confirme un nombre constant de requêtes quand le nombre de dossiers augmente | Réussi |
| gRPC et SSE | Flux signé, refus de signature invalide, rejeu sans doublon, conflit d’identifiant, appel unaire et actualisation via Redis dans un deuxième navigateur | Réussi |
| ML | Isolation Forest, score et anomalie persistés, z-score, prévision 24 h et jeu d’évaluation à part | Réussi |
| LangGraph et FastMCP | Ressources et outils MCP réels, exclusion d’une route critique, replanification, reprise du checkpoint PostgreSQL depuis un second processus | Réussi |
| Séquestre Solidity et Web3.py | Dépôt, contrôle régional, refus d’une pièce inconnue, deux paiements, trois reçus, bloc et engagement vérifiés | Réussi |
| Intégrité financière | Montants en millimes, deux confirmations concurrentes produisent un seul dépôt, rejeux sans paiement supplémentaire, solde bénéficiaire contrôlé | Réussi |
| Docker Compose | Configuration validée. Après correction des droits sur `/app/public`, le script de démarrage de `web` a été exécuté sous l’UID 1000 dans un conteneur isolé associé à PostgreSQL, Redis et Anvil. | Démarrage, `/healthz/` et test de bout en bout réussis dans ce conteneur. La reconstruction complète des images Compose reste à valider sur le poste cible. |
| n8n | Import et activation dans n8n 2.20.0, entrée webhook et deux notifications de paiement du même dossier réellement remises à la boîte d’audit | Réussi |
| LLM | LangGraph a utilisé Ollama 0.9.6 avec qwen2.5:0.5b pour extraire puis tracer le devis de 500 € | Réussi avec Ollama |

Onze tests Django passent avec la base SQLite de développement et avec PostgreSQL. Le parcours de création de compte, d’accès au profil, de déconnexion et de reconnexion a aussi été rejoué dans Chromium. Le formulaire a été vérifié en largeur mobile de 390 px. Les scripts `smoke.py`, `check_contract.py`, `check_telemetry.py` et `check_boundary.py` vérifient les services en exécution. [Exemple de reçus et métriques du test de bout en bout](preuve-e2e.json)

Le correctif Docker crée `/app/public` avec le compte `app` lors de la construction de l’image. Le démarrage du conteneur de vérification a appliqué les migrations, déployé le contrat, copié 164 fichiers statiques et lancé Django, gRPC et FastMCP. Le test de bout en bout du conteneur a exécuté le dépôt, refusé un justificatif invalide et vérifié les reçus des deux tranches.

## Évaluation du machine learning

| Indicateur | Valeur |
|---|---:|
| Entraînement, lectures normales | 1 440 |
| Calibration indépendante | 504 |
| Jeu de test étiqueté | 720 |
| Seuil du score | 0,571712 |
| Vrais positifs | 85 |
| Faux positifs | 35 |
| Faux négatifs | 37 |
| Vrais négatifs | 563 |
| Précision | 70,83 % |
| Rappel | 69,67 % |
| Score F1 | 0,7025 |
| MAE de la prévision de spread à 24 h | 3,83 points de base, 159 prévisions |

Isolation Forest détecte 28 pics de spread sur 28, 25 chutes de liquidité sur 29, 15 retards sur 15 et 16 dérives sur 26. Il ne détecte qu’un tirage fournisseur non vérifié sur 24 dans ce jeu. Une règle métier indépendante rend chacune de ces demandes critique. Ces mesures caractérisent le simulateur et son jeu d’essai.

## Vérifications Solidity directes

Les appels au contrat ont confirmé les refus attendus pour un opérateur non autorisé, un montant absent ou hors plafond, une approbation par un autre compte, un paiement sans approbation, un jalon joué dans le mauvais ordre et un engagement réutilisé. Après deux paiements d’un séquestre distinct, le solde du bénéficiaire correspond au net attendu et le séquestre a un solde restant nul.

Le résultat de paiement associe un hash de transaction, un numéro de bloc, l’adresse du contrat, la chaîne 31337 et un engagement SHA-256 salé. Les reçus sont vérifiables sur l’instance Anvil qui les a produits. Une nouvelle instance locale crée de nouveaux reçus pour la même simulation.

## Supports

La présentation comporte 13 diapositives en PDF et PowerPoint. Elle suit le scénario de 500 € vers Kasserine puis présente les preuves du prototype, les diagrammes UML, l’architecture et les résultats du modèle. La vidéo de démonstration montre le parcours dans le navigateur, sans piste audio.
