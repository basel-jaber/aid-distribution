# aid-distribution

Project proposal

Team members: باسل جبر | عبدالله أبو قريبة | ياسر شقفة

## Problem and scope

Distribution points need a shared record of whether a family has received supplies during the current round. A point worker must be able to record a handout during a network interruption, then sync it when the connection returns. The prototype uses synthetic families at two distribution points and a single open round. A registrar creates families, point workers record handouts, and a coordinator checks stock and conflicts.

## Requirements

- Download a point's family list and the current round for offline use.
- Record local handouts and persist the same UUID through a restart.
- Accept exactly one central handout for a family in a round.
- Send compact events for inventory and round reporting through RabbitMQ.
- Restart a failed component, replay work safely and measure p50 and p95.

The planning assumptions are 20 points, 50,000 synthetic family IDs and 500 handouts per point per day. The project targets p95 under 500 ms in a normal synthetic test and messages under 1 KB. A disconnected point can save a record. The center resolves competing claims when connectivity returns.

---

# Architecture and initial APIs

[[ARCHITECTURE]]

Registry exposes POST /families, GET /families/{id} and GET /families. Distribution exposes POST /handouts, POST /sync, GET /rounds/current and GET /handouts. Report exposes GET /stock/{point_id} and GET /reports/round/{round_id}. The HTTP services use FastAPI, Pydantic and /docs. PostgreSQL arbitrates acceptance and keeps the transaction outbox. SQLite persists pending work at each point.

For evaluation, use 50 concurrent workers, inject latency with Toxiproxy, stop a Distribution replica, drop a reply after commit and reconcile two offline points. Record p50, p95 and errors. Use a ten-minute team presentation with a live failure and a separate recorded demo.
