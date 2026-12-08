# Architecture et décisions techniques

## Flux

```mermaid
flowchart LR
    User[Diaspora et audit régional] <-->|REST JWT / GraphQL / SSE| Web[Django 6 ASGI]
    Sim[Simulateur signé] -->|gRPC Protobuf| Ingest[gRPC Django]
    Ingest -->|Scoring et z-score| ML[Isolation Forest et prévision]
    Web -->|État et plan| Agent[LangGraph]
    Agent -->|MCP JSON-RPC| MCP[FastMCP et compétences]
    Web -->|Contrat et reçus| EVM[Web3.py et Anvil]
    Web --> DB[(PostgreSQL)]
    Agent --> DB
    MCP --> DB
    Ingest --> DB
    Ingest --> Redis[(Redis Channels)]
    Redis --> Web
    Web --> Outbox[Outbox transactionnelle]
    Ingest --> Outbox
    Outbox -->|HTTP asynchrone| N8n[n8n de bordure]
    N8n -->|Notifications et intention simulée| Web
```

## UML des classes du parcours

```mermaid
classDiagram
    StakeholderUser "1" -- "0..*" Remittance : owner
    StakeholderUser "1" -- "0..*" Passkey
    StakeholderUser "1" -- "0..1" SMSChallenge
    StakeholderUser "0..1" -- "0..*" Evidence : reviewer
    StakeholderUser "0..1" -- "0..*" Anomaly : acknowledged_by
    RegionalProject "0..1" -- "0..*" Remittance : project
    FXRoute "0..1" -- "0..*" Remittance : route
    FXRoute "1" -- "0..*" Reading
    Reading "1" -- "0..1" Anomaly
    Remittance "1" -- "0..1" AgentExecution
    Remittance "1" -- "0..2" Milestone
    Milestone "1" -- "0..*" Evidence
    Remittance "1" -- "0..3" OnChainReceipt
    Evidence "0..1" -- "0..1" OnChainReceipt
    OutboxEvent "1" -- "0..1" BoundaryNotification
```

`Milestone` et son ordre sont définitifs une fois le dépôt confirmé. L’unicité conditionnelle autorise un historique des justificatifs refusés et une seule pièce active par jalon. Les lectures sont indexées par route et date, les anomalies par sévérité et les dossiers par propriétaire, gouvernorat ou statut.

## UML de séquence

```mermaid
sequenceDiagram
    actor D as Diaspora
    participant W as Django REST
    participant L as LangGraph
    participant M as TuniSyndicateMCP
    participant A as Contrat Anvil
    actor R as Audit régional
    D->>W: Intention EUR en darja/français
    W->>L: Démarrer le thread
    L->>M: Lire catalogue et politique
    loop Routes éligibles
        L->>M: Comparer frais et liquidité
        M-->>L: Devis et score
        L->>L: Écarter la route si critique
    end
    L-->>W: Checkpoint et attente du titulaire
    W-->>D: Devis affiché
    D->>W: Confirmer le dépôt
    W->>W: Autoriser sous verrou et contrôler le plafond quotidien
    W->>L: Reprendre le checkpoint
    W->>A: fund(escrowId, bénéficiaire, tranches)
    A-->>W: Événement Funded
    D->>W: Déposer un justificatif
    R->>W: Examiner dans le gouvernorat
    alt Justificatif invalide
        W-->>R: Refus et notification
    else Justificatif valide
        W->>A: approve(escrowId, jalon, engagement)
        W->>A: release(escrowId, jalon, engagement)
        A-->>W: Événement Released
        W-->>D: Reçu, bloc et engagement
    end
```

## Protocoles et responsabilités

| Protocole | Données | Granularité | Raison de l’emploi |
|---|---|---|---|
| REST | JSON | Ressource ou commande | Validation DRF, droits et codes HTTP, entrée webhooks |
| GraphQL | Graphe JSON | Déclarée par le client | Portefeuille, impact, traces et reçus imbriqués avec DataLoader |
| gRPC | Protobuf binaire | Client-stream et appel unaire | Contrat typé et lot de lectures signées HMAC |
| SSE | Événements texte | Canal serveur vers navigateur | Avertir le navigateur après écriture sans transporter l’historique |
| MCP | JSON-RPC | Outil, ressource ou prompt | Interface stable entre l’agent et les compétences du domaine |
| Web3 RPC | JSON-RPC EVM | Appel et transaction | État du contrat, transfert en wei et reçus vérifiables |

LangGraph conserve les checkpoints, applique la politique et peut revenir à la comparaison des routes. n8n consomme les événements en bordure et relaie les messages de simulation. Le noyau gRPC et le règlement Web3 ne dépendent pas du délai de réponse d’un webhook.

## Garanties d’intégrité

La clé de requête est unique par investisseur. Le dépôt et la pièce approuvée sont autorisés en base avant tout paiement externe. Si une réponse Anvil se perd après confirmation, le réessai retrouve exactement un événement par séquestre et jalon et compare le montant, le bénéficiaire et l’engagement. Le contrat impose le plafond, l’ordre, la séparation opérateur/auditeur et l’usage unique de l’engagement.

Le score de risque du catalogue est un score métier de simulation, distinct du score Isolation Forest. La validation d’une pièce compare sa référence au registre fournisseur synthétique. Le reçu engage les valeurs du dossier, du jalon et du montant ainsi que le condensat de la référence avec un sel de 32 octets. L’auditeur reste responsable de l’attestation.

## Sources

- Cahier des charges DS2 2026–2027 de Chaouki Bayoudhi, ISG Tunis, Track 3 et sections 4 à 7.
- Frontières administratives · [geoBoundaries Tunisie ADM1](https://www.geoboundaries.org/api/current/gbOpen/TUN/ADM1/), © contributeurs OpenStreetMap, source Wambacher, licence [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Le fichier local dérive de la géométrie simplifiée, avec coordonnées arrondies et noms conservés.
- Icônes · [Tabler Icons](https://tabler.io/icons), licence MIT.
- Police · [Manrope](https://github.com/sharanda/manrope), licence SIL OFL 1.1.
