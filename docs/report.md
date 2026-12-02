# aid-distribution

A Distributed System That Keeps Working

Technical report and evaluation

Team members: باسل جبر | عبدالله أبو قريبة | ياسر شقفة

Prototype scope: synthetic aid distribution across disconnected points

Artifacts: source, reproducible experiments, API contract, recorded demo, and live presentation.

---

# 1 / Problem and requirements

## The operational problem

Distribution points need a shared record of whether a family received its entitlement in a distribution round. A worker can hand out supplies at a local site while a different worker sees an older view of the family elsewhere. Paper and disconnected spreadsheets are practical during a link outage, but coordination is delayed and duplicate distributions only surface after manual reconciliation.

The prototype models three users. A registration officer creates synthetic family records and assigns them to sites. A point worker looks up cached records and records what was issued. A coordinator checks current stock, accepted counts and conflicts for review. The demonstration uses two sites, A and B, and one open round.

The real problem includes interruptions to the internet and power. During a network outage, the point must retain enough data to record a handout. Following a process restart, it must recover the same UUID, payload and sequence. The central service can then accept a recovered record or return a durable conflict without treating a retry as a new handout.

## Scope

The implementation models entitlement and the recording workflow. Authentication, staff roles and a real beneficiary registry are outside the prototype. The point application is a command-line tool designed for a local computer. All submissions, records, examples and measurements use synthetic identifiers and quantities. The demo makes no claims about local population counts or recipient demand.

---

# 1 / Functional and non-functional requirements

## Functional requirements

- Register and retrieve a synthetic family. Download only a selected point's list as pages.
- Record an issue against a family and a round. Keep the local record during outages and recover it across process restart.
- Synchronize up to 25 queued handouts at a time. Reuse each original UUID and return an outcome for each input.
- Accept a single central handout per family and round. Preserve offline conflicts for coordinator review.
- Show per-point inventory, round totals and a reconciliation list. Recover report updates after temporary relay, broker or consumer failure.

## Workload assumptions and targets

The project plan assumes 20 points and 50,000 synthetic families. At 500 handouts per point per day, the planning load is about 10,000 handouts per day. A peak of roughly 10 requests per second is an assumption about synchronized activity after recovery. The 50-user stress test is a separate, deliberately heavier configuration and is not a demand forecast.

The target for POST /handouts under the normal test is p95 below 500 ms. A handout event should fit under 1 KB. The acceptance test sends one event for each accepted write, preserves replay safety and checks that reports consume retries once. The system should return an explicit conflict or keep the operation pending when a temporary failure prevents progress.

The most important integrity target is zero duplicate central acceptance per family and round. A disconnected site has deliberately limited knowledge, so the result is pending until the center responds.

---

# 2 / Architecture

## Components and network paths

[[ARCHITECTURE]]

Registry, Distribution and Report are independent FastAPI services. nginx forwards REST requests and directs Distribution traffic to either of two copies. They share PostgreSQL as the authoritative store. Registry reads optionally from Redis. Local point databases hold previously downloaded families, the active round and unsent submissions.

A Distribution transaction writes an outbox event with the business record. A relay sends events to RabbitMQ, and a separate report worker applies them. The reporting API reads the resulting projections. The broker is out of the synchronous handout path.

---

# 2 / Design alternatives and trade-offs

## Central client–server and asynchronous reporting

The architecture combines a central client–server system, small stateless services and event-driven reporting. Picking the style follows from three different workloads. Registering is a straightforward shared write. Accepting a handout needs a centrally enforced invariant. Rebuilding counts and stock can lag and therefore fits an asynchronous consumer. The database constraint acts across the two Distribution instances.

Keeping the point app independent of the WAN lets the operator record and recover operations from SQLite. The short request format and paginated family download limit network usage. The separate relay and worker establish a failure boundary so that a dead broker or slow report service does not become a prerequisite for recording.

## Alternatives evaluated

A single process would simplify local deployment, but gives the demonstration fewer opportunities to isolate failures, independently operate the reporting consumer and verify a stateless failover. A peer-to-peer design could continue without a central site, but convergence and conflicting offline entitlements would still need a domain policy. A strongly coordinated online-only design would prevent conflicting physical handouts when reachable, at the price of halting work on every partition.

On balance, the prototype chooses a central acceptance invariant and local availability. The coordinator gets an explicit conflict after reconnection. The assignment of a primary point reduces the chance of duplicate physical delivery without requiring connected enforcement at each site.

---

# 3 / Services and REST contracts

## Registry

POST /families takes the synthetic ID, point ID and household size. It returns 201 with Location, 409 if the ID already exists, 422 for invalid data or point, and 503 if the database is unavailable. GET /families/{id} returns 200 or 404. GET /families requires point_id and supports limit and offset. A null next_offset ends the download. The service verifies queries with Pydantic and parameterized SQL.

## Distribution

POST /handouts needs the UUID Idempotency-Key header. The body contains the family, point, round, item quantities, local timestamp and sequence. A newly accepted submission returns 201. A replay returns 200 with the same handout ID. A business conflict or changed payload using the same UUID returns 409 with a distinct reason. Validation failures return 422. A temporary database failure can return 503.

POST /sync processes ordered key/handout pairs. A valid envelope returns 200 with one result per item: created, replayed, conflict or invalid. A 503 can follow an earlier commit within the same batch. A retry therefore resends the original keys. GET /rounds/current returns the open round or 404. GET /handouts?round_id lists centrally accepted handouts.

---

# 3 / Reporting and event contracts

## Report API

GET /stock/{point_id} returns the quantities initially stocked, issued, remaining and in shortage. It returns 404 for a point without a stock projection. GET /reports/round/{round_id} returns accepted totals by point and conflicts for the selected round, or 404 for an unknown round. All three services provide /health, /docs and /openapi.json. The gateway prefixes are documented in the standalone API table.

## Event envelope

The relay publishes into a durable queue. The AMQP type is handout.recorded for an accepted handout and handout.conflict for an offline reconciliation record. The JSON body carries event_id, handout_id, family_id, point_id, round_id, items and ts. Acceptance increments the report totals and issues stock at the source point. A conflict adds a review record and does not issue stock.

The relay publishes persistent messages and checks the broker confirm. The consumer acknowledges only once the reporting transaction has committed. An invalid event is dead-lettered so later messages can still proceed. JSON size is tested at the input limits of eight items and the longest allowed identifiers.

The SQL-backed read models answer the specific report queries. A negative remaining quantity and a separate shortage quantity make a shortage visible instead of silently hiding the discrepancy.

---

# 4 / Processes and deployment

## Docker Compose layout

The default stack starts PostgreSQL, Redis, RabbitMQ, Toxiproxy, nginx, a migration job, Registry, two Distribution copies, the Report API, the outbox relay and the report worker. The worker and API use the same Report image with separate commands. The relay reuses the Distribution image. The three HTTP services wait for the migration job and use readiness checks. Broker startup is separate from API readiness. Compose attaches named volumes to PostgreSQL, RabbitMQ and Redis.

The gateway is bound to loopback for the course demo. The point client runs separately with a file dedicated to that point. Database and broker ports stay on the internal Compose network. The experiment override publishes the Toxiproxy control and reply-test ports to loopback and routes Distribution database traffic through the proxy.

Each Distribution process uses a bounded PostgreSQL connection pool with at most four connections. The reporting workers reuse their connections between transactions. nginx keeps HTTP connections open to the Distribution upstreams to reduce setup work during bursts.

## Recovery and responsibilities

PostgreSQL owns durable application state. Containers do not own request outcomes and can be replaced without copying an API filesystem. Redis contains reconstructible pages. RabbitMQ has its own persistent volume for queued messages. SQLite data persists across invocations of the client. Bootstrap records applied migration files and can run again without reseeding already-applied migrations.

The first benchmark used native Windows processes. Docker Engine 27.5.1 and Compose 2.32.4 later verified bootstrap, all three APIs and both Distribution replicas behind nginx. With Redis stopped, bounding Registry DNS retries reduced the PostgreSQL fallback request from 16.14 s to 2.07 s. Distribution stayed ready with one replica stopped. With RabbitMQ stopped, a handout returned 201, its replay returned 200 and a duplicate returned 409. Stock changed by one unit after RabbitMQ restarted.

---

# 5 / Communication and coordination

## Synchronous request path

A point writes a handout to SQLite before trying the network. Its generated UUID and timestamp are kept with the payload. The direct HTTP submission returns immediate acknowledgement or a business conflict. For an unavailable gateway, the stored row stays pending. A point can later send multiple rows to /sync, in the local sequence order, and store each result against the original UUID.

The point uses a two-second HTTPX timeout and up to three attempts for connection failures and selected temporary response codes. The exponential randomized delay reduces synchronized retry bursts. A 409 is an application outcome. If the response is malformed or a result has an unexpected UUID, the point keeps the local record for reconciliation. The retry envelope can be built again from the persisted payload.

## Central coordination

The entitlement uniqueness constraint is part of the PostgreSQL schema. Two simultaneous inserts with different UUIDs compete on the same family and round pair. The first successful central insertion wins. The other request observes the existing handout and can return its ID with the conflict reason. The timestamp on a point records what the operator observed and does not choose the central winner.

A transaction-scoped advisory lock coordinates retries with the same UUID across replicas. The Python service calls a PostgreSQL function in one statement. The function keeps the receipt, handout and outbox write atomic and reads the committed receipt after waiting for the key lock.

---

# 5 / Asynchronous processing and ordering

## Two reliability boundaries

The outbox avoids splitting a successful handout commit from the recording of its event. The relay claims an unpublished row in PostgreSQL, publishes it to RabbitMQ and records published_at after confirmation. If the relay crashes after the confirm and before its database update, it can deliver the same event again. The event ID remains unchanged.

On the consumer side, the event ID is inserted with a uniqueness constraint in the same transaction as the projection. A repeated event arrives at an existing ID and skips effects. A database error aborts the transaction and leaves delivery unacknowledged. When the connection closes, the broker can make the event available again. A later consumer can finish processing and acknowledge after commit.

## Ordering policy

Point submission uses a local sequence. The database transaction defines whether a handout wins. The relay selects pending events by creation time and ID. Delivery may still be delayed or repeated. The projection does not need global ordering for stock counts, since it adds each accepted event exactly once. Reporting collisions are therefore managed through idempotency and atomic increments rather than assumptions about packet order.

The registry cache uses a per-point revision that changes in the same transaction as new registrations. A recovering Redis process may still contain an old page, but a live registry read selects the new revision key.

---

# 6 / Replication and consistency

## Authoritative state

PostgreSQL is the authoritative system for registration, entitlement acceptance and stock projections. Both Distribution copies use the same database. Application replication demonstrates service-level failover, but the prototype does not replicate the central database. Redis is a cache, RabbitMQ buffers event delivery, and SQLite owns local records waiting for reconciliation.

The central handout invariant is enforced by a unique family/round key under PostgreSQL's normal Read Committed transaction behavior. Advisory locking for the idempotency key serves a different scope, which is the serialization of the same request. The body fingerprint detects a request that reuses its UUID for different content. This prevents the mistaken reuse from mutating previous acceptance.

SQLite remains available independently of the gateway. View and report convergence are eventual. Each SQLite device prevents local duplicates on that file. Two offline locations may temporarily perform conflicting physical actions, and the reconciliation outcome makes that fact visible. The project prioritizes availability at the point and consistency at central acceptance. There is no way for a disconnected point to observe newly accepted writes from another location.

Report stock is based on initial allocations and the accepted central handouts. Physical stock reconciliation after an offline conflict is an explicit limitation of the model and requires a human review step.

---

# 7 / Fault tolerance

| Failure | Observed or designed reaction | Recovery mechanism |
|---|---|---|
| WAN unavailable | Point records pending entries | SQLite commit and later sync with same keys |
| One Distribution replica stops | The second instance can continue accepting | nginx upstream selection and safe client retries |
| PostgreSQL latency rises | Operations can time out or respond with 503 | Bounded request and database waits |
| HTTP reply lost after commit | Client may see transport failure | Retry returns original handout ID |
| RabbitMQ stops | Handouts can commit and the report lags | PostgreSQL outbox retains unpublished events |
| Report worker stops | The queue can accumulate while requests continue | Durable queue and worker reconnect |
| Redis unavailable | Point-list reads use PostgreSQL | Cache failure is optional |
| Process restarts at the point | Pending state and original UUID survive | SQLite file stored on the point machine |

## Failure domains

The table describes the intended behavior and the powered-off or disconnected components exercised in the evidence. The actual evaluation distinguishes timed application-level and native process failures from the container integration commands. Database downtime affects all central writes because the databases serving that responsibility are not replicated.

---

# 7 / Failure execution and recovery

## When the outcome is unknown

If a point loses the reply, it retains the original UUID and payload. The server compares the fingerprint to its stored result. E4 blocks the downstream reply in Toxiproxy, polls for the committed receipt, then cuts the TCP connection. A retry must return HTTP 200 with that receipt and leave one central row.

## When the broker is unavailable

The prototype was exercised with an actual RabbitMQ instance and PostgreSQL. The relay and worker were started with the broker unavailable, and a handout was accepted and remained unpublished. When the broker became available, the report caught up. A second event accumulated while the reporting worker was off. The event stayed queued across a RabbitMQ restart and was applied when the worker came back. An extra duplicate publication did not increase the stock deduction.

This sequence separates ingestion, delivery and projection. Each boundary has its own acknowledgement. It also reveals the period during which the central register and the report legitimately show different amounts. A separate automated test forces a rollback after starting the reporting changes and verifies that no ACK is sent, and that applying the event again succeeds.

---

# 8 / Evaluation method

## Instrumentation and workload

The load runner uses HTTPX async clients and records each attempt with a monotonic clock, its duration in milliseconds, HTTP or transport outcome, experiment phase and attempt number. Percentiles are computed by linear interpolation over the recorded samples. p95 is the latency at or below which approximately 95% of attempts fell. Percentiles cover all attempts. The data file also records successful-only p95 so errors or timeouts can be interpreted in context.

E1 sends unique handouts for 120 seconds using 50 concurrent clients. E2 adds 500 ms latency with 100 ms jitter in the downstream PostgreSQL proxy stream. PostgreSQL startup and message exchange can incur the configured delay multiple times. E3 stops one Distribution process mid-load and measures the fault interval. The first-success measurement is relative to the stop request and is an application observation, not a protocol-level failure detector measurement.

E4 drops the first HTTP response after acceptance. In three dedicated Toxiproxy trials, every retry returned the committed receipt with HTTP 200 and one central row. E5 records the same family in two offline SQLite files and reconciles them.

The benchmark ran in native Windows and in Docker Compose on Linux with two vCPUs and 2 GB RAM. The generators shared the respective app host and used loopback. The Locust FastHttpUser run used the base Compose database route. The HTTPX Docker suite used the experiment override and Toxiproxy. Each run has its own CSV.

The optimized Docker HTTPX run completed 7,776 E1 requests without errors, with p95 1,216.58 ms versus the original Docker run's 1,721.15 ms. E2 recorded 360 failures in 716 attempts, including 71 timeouts. E3 recorded one timeout in 682 fault-phase attempts and first observed success 113.23 ms after initiating the stop.

---

# 8 / Results and interpretation

[[RESULTS]]

[[CHART]]

The 50-client workload forces contention beyond the assumed 10 requests per second. Read percentiles alongside the errors and successful-only p95.

The table shows Windows results. After the database changes, Docker returned p95 34.54 ms at 10 requests/s with 300 successes. Locust at 50 concurrent clients recorded p50 383.00 ms, p95 903.46 ms and four failed attempts out of 14,154. This run exceeded the 500 ms target.

The correctness checks use actual persisted outcomes: E4 leaves one central handout with a replayed receipt. E5 leaves one central handout and a conflict at the second point. These outcomes demonstrate idempotency and reconciliation under the stated synthetic scenario.

---

# 9 / Limitations and future work

The prototype supports one centrally open round at a time. It uses one PostgreSQL instance, test credentials, synthetic records, a trusted network boundary, and a local CLI. A real deployment would need authentication, role-based authorization, encrypted transport, protected local storage, a supported data retention policy, audit tooling and a recovery strategy for loss of the central database or of a point device.

The device suppresses a duplicate on its own SQLite file. Multiple disconnected devices serving the same family can still hand out twice. Operational measures such as keeping primary point assignments, issuing signed allocation tokens and reconciling actual inventory might reduce this problem. Each alternative changes the coordination and availability trade-off and would need testing with field workers.

The evaluation uses synthetic families and loopback load. Long outages, field hardware, actual mobile links, power loss, sustained resource contention, database restore, and reconciliation under backlog are further tests. The Docker timings describe one server and depend on its capacity and concurrent workload. The point model exposes all pending and exceptional records locally so they can be reviewed.

A deployable service should train operators on the difference between a pending local entry and a centrally accepted record. A pending entry remains valuable evidence even when it later conflicts.

---

# References

1. Course project brief, A Distributed System That Keeps Working. Assignment provided in Markdown and PDF.
2. خطة مشروع توزيع المساعدات. Provided project planning notes for the workload and demonstrations.
3. FastAPI documentation, fastapi.tiangolo.com/advanced/behind-a-proxy/
4. Docker Compose startup order, docs.docker.com/compose/how-tos/startup-order/
5. PostgreSQL transaction isolation and locking, postgresql.org/docs/current/transaction-iso.html and postgresql.org/docs/current/explicit-locking.html
6. PostgreSQL INSERT, postgresql.org/docs/current/sql-insert.html
7. RabbitMQ publisher confirms and consumer acknowledgements, rabbitmq.com/docs/confirms
8. redis-py connections, redis.readthedocs.io/en/stable/connections.html
9. nginx upstream module, nginx.org/en/docs/http/ngx_http_upstream_module.html
10. HTTPX timeouts, python-httpx.org/advanced/timeouts/
11. Tenacity API, tenacity.readthedocs.io/en/stable/api.html
12. Python sqlite3, docs.python.org/3/library/sqlite3.html
13. Toxiproxy 2.12.0, github.com/Shopify/toxiproxy/releases/tag/v2.12.0
14. Experiment inputs are generated by this repository. No external beneficiary dataset was used.
15. Psycopg connection pools, psycopg.org/psycopg3/docs/advanced/pool.html
16. Pydantic validation, docs.pydantic.dev/
17. Pika AMQP adapters, pika.readthedocs.io/en/stable/modules/adapters/blocking.html
18. Uvicorn settings and proxy behavior, uvicorn.org/settings/
19. Artifact production uses ReportLab, python-reportlab.readthedocs.io, and FFmpeg, ffmpeg.org/documentation.html.
20. Locust FastHttpUser, docs.locust.io/en/stable/increase-performance.html

Team members should record any additional sources used in their final submission and be prepared to explain the implementation.
