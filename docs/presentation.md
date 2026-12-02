# Ten-minute presentation and live demo

Team members: باسل جبر | عبدالله أبو قريبة | ياسر شقفة

| Time | Presenter | Content and cue |
|---|---|---|
| 0:00–1:00 | Member 1 | Introduce the problem, the three user roles and the Gaza connectivity assumptions |
| 1:00–2:20 | Member 1 | Show the architecture. Point out the three APIs, nginx, PostgreSQL, the two distribution instances and the SQLite boundary |
| 2:20–3:50 | Member 2 | Show accepted and replayed handouts. Explain the distinction between the entitlement uniqueness constraint and the request UUID |
| 3:50–5:10 | Member 2 | Explain offline conflict resolution and RabbitMQ projection. Show the report changing once even if an event is delivered twice |
| 5:10–8:15 | Member 3 | Run the live outage demo below and show the two local outcomes |
| 8:15–9:30 | Member 3 | Present p50, p95 and errors from the actual run. Explain the measured environment and what the Docker run will recheck |
| 9:30–10:00 | All | State one limitation each and invite questions |

## Live outage

1. Start the Compose stack before presenting. Check the three Swagger pages and select a synthetic family unused in the current round.
2. Refresh A and B and fetch the common test family on B. Use separate SQLite paths. Show the current round.
3. Disconnect the client using an unreachable local gateway address or by stopping nginx. Record the same family in A and B and show both `pending` screens.
4. Reconnect and sync A, then B. Show `synced`, `conflict` and the single central handout. The first centrally accepted transaction decides the result.
5. If time permits, stop `report-worker`, accept another unused family, show the queue count, then restart the worker and show the new total.
6. If a live dependency fails, show the recorded demo and measured evidence, and explain which command could not run.

## Rehearsal questions

- Why can a point save a record while the center is unreachable?
- What happens if two replicas receive the same UUID at the same moment?
- What happens if a publisher confirm or a consumer ACK is lost?
- What does p95 measure, and how can an error distribution affect it?
- How would stronger prevention of a physical duplicate affect availability?
