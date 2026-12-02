# Architecture

The prototype uses a central client–server architecture with three stateless FastAPI services and offline-first point clients. Distribution runs in two interchangeable instances. PostgreSQL owns the shared state. Reporting is updated asynchronously through RabbitMQ.

```mermaid
flowchart LR
    A["Point A / Python CLI + SQLite"] -->|REST| N["nginx"]
    B["Point B / Python CLI + SQLite"] -->|REST| N
    U["Registrar / coordinator"] -->|REST| N
    N --> R[Registry]
    N --> D1["Distribution A"]
    N --> D2["Distribution B"]
    N --> P["Report API"]
    R --> C[("Redis cache")]
    R --> DB[("PostgreSQL")]
    D1 --> DB
    D2 --> DB
    DB -->|Pending outbox| W["Outbox relay"]
    W -->|Persistent publish| Q[RabbitMQ]
    Q -->|Deliver and ACK| C1["Report worker"]
    C1 -->|Project stock and totals| DB
    P -->|Read projections| DB
    D1 -. "Experiment database route" .-> T[Toxiproxy]
    D2 -. "Experiment database route" .-> T
    T -.-> DB
    T -. "E4 reply route" .-> N
```

## Delivery sequence

```mermaid
sequenceDiagram
    participant C as Point client
    participant D as Distribution
    participant P as PostgreSQL
    participant R as Outbox relay
    participant Q as RabbitMQ
    participant W as Report worker
    C->>C: Commit handout and UUID in SQLite
    C->>D: POST /handouts with UUID
    D->>P: Commit handout, receipt and outbox
    P-->>D: Committed
    D--xC: First response lost
    C->>D: Retry with the same UUID and payload
    D-->>C: 200 with the original handout ID
    R->>Q: Publish persistent event
    Q-->>R: Publisher confirm
    Q->>W: Deliver event
    W->>P: Commit projection and processed event ID
    W-->>Q: ACK
```

## State and failure boundaries

| Component | State | Principal failure behavior |
|---|---|---|
| Registry | Family records in PostgreSQL, optional Redis cache | Client can use the downloaded family list |
| Distribution | Handouts, rounds, keys and outbox in PostgreSQL | Another replica can accept requests, or the point saves locally |
| Outbox relay | Pending publication in PostgreSQL | Stops publishing while RabbitMQ is unavailable |
| Report API and worker | Event projections and deduplication in PostgreSQL | Reads can remain available while the projections catch up |
| RabbitMQ | Persistent report queue and dead-letter queue | Confirmed queued events can outlive a broker restart |
| Point CLI | Family cache, round, keys and handouts in its SQLite file | Records remain available across CLI restarts |

The central uniqueness rule applies per family and round. A second physical handout can happen across disconnected sites. Reconciliation records it as a conflict when the points synchronize. The point assignment helps reduce this risk.
