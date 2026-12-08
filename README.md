# TuniRemit-DAO

**DS2 2026–2027 · Track 3 · BI1 · G12 · ISG Tunis**

Simulation d’un transfert de la diaspora vers un projet régional tunisien. Un agent compare les frais et les risques, le titulaire confirme un dépôt de test, puis un auditeur du gouvernorat contrôle chaque jalon avant son paiement par le contrat Solidity.

## Démarrer

Docker Engine et le plugin Docker Compose sont requis. Le premier démarrage télécharge les images et construit l’image Python 3.12. Le backend utilise Django 6.

```sh
docker compose up --build -d --wait
```

Ouvrir **http://localhost:3000**. L’initialisation applique les migrations, déploie le contrat sur Anvil, prépare les checkpoints LangGraph dans PostgreSQL, charge le catalogue et envoie l’historique par gRPC. Les données PostgreSQL et Anvil résident dans des volumes Compose. Redis relaie les événements SSE.

Si la simulation a été lancée dans le projet Docker `tuniremit-demo`, utilisez le même nom lors d’une mise à jour pour reprendre ses volumes. Depuis le dossier de la nouvelle version, exécutez `docker compose -p tuniremit-demo up --build -d --wait`.

Les fonctions d’audit via n8n s’activent avec le profil suivant. Le workflow entrant transforme un message de simulation en intention. Le workflow sortant transmet les alertes critiques et les paiements à la boîte d’audit.

```sh
docker compose --profile automation up --build -d --wait
```

L’éditeur n8n écoute localement sur le port 5678. Les workflows sont dans [automation/](automation/) et le compose démarre leur import. Le code traite les envois réseau en arrière-plan via une outbox. En l’absence de n8n, les événements restent en attente et sont réessayés.

### Parcours de démo

1. Choisir **Espace diaspora**. Dans **Télémétrie & ML**, publier des lectures normales si les dernières ont plus de 30 minutes.
2. Sélectionner **Tirage fournisseur non vérifié**, cibler **Corridor Coopératif** et publier sur gRPC. Vérifier l’alerte critique.
3. Dans **Transferts**, cliquer sur **Exemple darja** puis **Analyser l’intention**. Pour 500 € à Kasserine, comparer le devis, le projet et la replanification vers une route saine.
4. Confirmer le dépôt. Observer le reçu **Dépôt** et les deux jalons.
5. Déposer `FAC-INCONNUE-01` pour le premier jalon. Basculer vers **Audit · Kasserine** avec le menu de rôle. Cliquer sur **Vérifier et libérer**. Le registre de test refuse le justificatif et le nombre de reçus reste à un.
6. Revenir en diaspora. Utiliser la référence de test proposée par le formulaire et déposer le justificatif. Revenir à l’audit et valider. Vérifier le reçu et l’engagement dans **Registre blockchain**.
7. Répéter pour le second jalon. Le dossier passe à **Terminé** avec exactement trois reçus. Le montant total des décaissements correspond aux millimes du devis.

Le catalogue couvre Kasserine, Sidi Bouzid, Gafsa, Kairouan, Jendouba et Le Kef. Les corridors pris en charge sont France, Allemagne et Italie vers la Tunisie, en EUR.

### Comptes de laboratoire

| Identifiant | Rôle Django | Périmètre |
|---|---|---|
| `diaspora` | `INVESTOR` | Ses dossiers |
| `audit-kasserine` | `AUDITOR` | Kasserine |
| `audit-sidi-bouzid` | `AUDITOR` | Sidi Bouzid |
| `admin-demo` | `ADMIN` | Dossiers nationaux et acquittement |
| `service-demo` | `SERVICE` | Télémétrie et traitement des alertes |

Mot de passe de ces comptes fictifs · `TuniRemit-Labo-2026`. Pour créer votre propre espace diaspora, cliquez sur **Créer un compte** à l’accueil. L’inscription ouvre une session et vos dossiers sont accessibles avec le même identifiant lors des connexions suivantes. Les inscriptions sur le site et via REST attribuent le rôle diaspora. Les autorisations opérationnelles sont vérifiées d’après le rôle en base.

Dans **Compte & accès**, le code SMS de simulation expire après cinq minutes et est consommé après vérification. Une passkey peut être créée et utilisée sur `http://localhost:3000` ou une origine HTTPS configurée. `WEBAUTHN_RP_ID` et `WEBAUTHN_ORIGIN` doivent correspondre au nom d’hôte et à l’origine effectivement utilisés.

### LLM optionnel

Le parseur local Darja/FR s’exécute sans dépendance externe et permet de reproduire la démo. Pour utiliser Ollama avec le compose, démarrer le profil puis récupérer son modèle.

```sh
docker compose --profile llm up -d ollama
docker compose exec ollama ollama pull qwen2.5:1.5b
OLLAMA_URL=http://ollama:11434 docker compose --profile llm up -d --wait web
```

Une clé `GROQ_API_KEY` active le fournisseur Groq si `OLLAMA_URL` est vide. Le modèle propose une extraction structurée, contrôlée par les valeurs réellement présentes dans le texte. Le code de politique, les droits et le contrat contrôlent tous les mouvements. La trace du dossier indique le parseur utilisé. Le parcours a aussi été validé avec Ollama 0.9.6 et `qwen2.5:0.5b` en ciblant ce modèle avec `OLLAMA_MODEL`.

## Interfaces

| Interface | Point d’entrée | Usage |
|---|---|---|
| REST JWT | `POST /api/auth/register/`, `login/`, `refresh/` | Créer un compte, obtenir et renouveler les jetons |
| REST métier | `POST /api/v1/darja-intent/` | Préparer le devis et attendre l’autorisation |
| REST jalons | `POST /api/v1/remittances/<id>/confirm/`, `evidence/` | Déposer les fonds de test et les justificatifs |
| REST auditeur | `POST /api/v1/evidence/<id>/review/` | Examiner et libérer dans son gouvernorat |
| REST vérification | `GET /api/v1/receipts/<id>/verify/` | Relire l’événement et contrôler l’ouverture privée |
| REST ML | `GET /api/v1/ml/metrics/` | Récupérer la matrice de confusion et les scores |
| GraphQL | `POST /graphql/` | Interroger portefeuille, projets, trace, jalons et reçus |
| gRPC | `StreamTelemetry`, `EvaluateNodeAnomaly` | Transporter les lectures signées et lire une évaluation |
| SSE | `GET /events/` | Signaler une écriture de télémétrie au navigateur |

Exemple de requête GraphQL avec un JWT ou une session du laboratoire.

```graphql
query {
  projects(governorate: "Kasserine") {
    name
    investments {
      status
      milestones { sequence amountMillimes }
      receipts { txHash blockNumber }
      trace { step summary }
    }
  }
  impact { name verifiedProjects averageProjectImpact fundedPlansVisible }
}
```

## Reproduire les vérifications

```sh
docker compose exec web python manage.py check
docker compose exec web python manage.py makemigrations --check --dry-run
docker compose exec web python manage.py test
docker compose exec web python manage.py evaluate_ml
docker compose exec web python scripts/check_telemetry.py
docker compose exec web python scripts/smoke.py --url http://localhost:3000
docker compose exec -e PYTHONPATH=/app web python scripts/check_contract.py
```

Avec le profil n8n, ajouter `--n8n http://automation:5678` à la commande `smoke.py` dans le conteneur. Le test crée un investisseur de test, vérifie les refus puis exécute les deux paiements. La validation Solidity directe utilise un séquestre de test distinct. Pour régénérer les stubs Protobuf ou l’artefact Solidity depuis la racine du dépôt.

```sh
python -m grpc_tools.protoc -I. --python_out=. --grpc_python_out=. remit/telemetry/telemetry.proto
npm ci
npm run compile:contract
```

Les stubs et l’ABI compilée sont fournis. Les images de la démo les utilisent directement.

## Périmètre du laboratoire

- Les projets, cotations, justificatifs et profils KYC sont synthétiques. Le contrôle AML applique un montant maximum de 3 000 € par dossier, un plafond journalier de 4 000 €, le statut de simulation, le risque régional, le spread et la liquidité. Les montants sont stockés en centimes et millimes.
- Le modèle Isolation Forest est entraîné et calibré sur des périodes synthétiques distinctes puis mesuré sur 720 lectures ultérieures. La règle fournisseur est indépendante du modèle. La prévision saisonnière à 24 h est mesurée en points de base.
- Le contrat Anvil utilise des ETH de test. Un millime du devis correspond à `10**10` wei de test. L’auditeur ancre un engagement SHA-256 salé, puis le contrat vérifie l’empreinte et l’ordre des jalons au paiement. Les références, le sel et l’identité restent dans Django. La confiance KYC repose ici sur l’audit simulé et le mécanisme emploie un engagement cryptographique, l’option prévue par le sujet.
- Le service gère les comptes Anvil de test et leur gaz. La solution illustre le principe d’abstraction de compte par un opérateur applicatif. Le prototype s’appuie sur deux comptes Anvil distincts pour les opérations et l’audit.
- La simulation SMS, les comptes de test et le transport interne sont conçus pour le laboratoire. Les sources, le code et les supports de soutenance s’examinent dans [docs/](docs/).
