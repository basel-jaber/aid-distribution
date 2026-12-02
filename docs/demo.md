# Recorded demo

The recording uses real outputs from the prototype and a measured local run. Commands are shortened on-screen by omitting the repeated database and address options. Every family shown is synthetic.

| Scene | What to show |
|---|---|
| Opening | Aid distribution points, users and offline problem |
| Setup | Refresh A and B, fetch the shared family B will test, complete one online handout |
| Outage | Stop the HTTP server and show both point databases saving the same family as pending |
| Pending survives restart | Run the CLI again and show the same keys still waiting in SQLite |
| Recovery | Restart HTTP, sync A and B, show synced and conflict with the same central ID |
| Fault results | Show the dropped reply, safe replay, one PostgreSQL row and measured p50/p95 |
| Closing | Explain the physical duplicate limitation and report recovery via RabbitMQ |

The live container rehearsal uses `docs/presentation.md`. The recorded process uses native services because the verification machine did not expose a Docker engine.
