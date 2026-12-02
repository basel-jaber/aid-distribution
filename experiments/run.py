import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
from random import SystemRandom
import socket
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from uuid import UUID, uuid4

import httpx

from point_client.client import Central, CentralUnavailable
from point_client.store import Store


COMPOSE = ["docker", "compose", "-f", "docker-compose.yml", "-f", "experiments/docker-compose.experiments.yml"]
RETRYABLE = {408, 429, 500, 502, 503, 504}


class Database:
    def __init__(self, dsn=None):
        self.dsn = dsn

    def scalar(self, sql, convert=int):
        if self.dsn:
            import psycopg

            with psycopg.connect(self.dsn, connect_timeout=3) as connection:
                return convert(connection.execute(sql).fetchone()[0])
        output = subprocess.check_output(
            [*COMPOSE, "exec", "-T", "postgres", "psql", "-U", "aid", "-d", "aid",
             "--tuples-only", "--no-align", "--set", "ON_ERROR_STOP=1", "-c", sql],
            text=True,
        )
        return convert(output.strip())

    def reserve_families(self, size):
        start = SystemRandom().randint(10000000, 99999999 - size)
        inserted = self.scalar(f"""
            WITH seeded AS (
                INSERT INTO families (id, point_id, household_size)
                SELECT 'F' || id::text, 'A', 3
                FROM generate_series({start}, {start + size - 1}) AS id
                ON CONFLICT DO NOTHING
                RETURNING id
            )
            SELECT count(*) FROM seeded
        """)
        if inserted != size:
            raise RuntimeError("Synthetic family range overlaps a previous run. Run again on demo data.")
        return iter(range(start, start + size))

    def count_handouts(self, family_id):
        suffix = int(family_id[1:])
        return self.scalar(f"SELECT count(*) FROM handouts WHERE family_id = 'F{suffix:08d}' AND round_id = 'R001'")

    def accepted_receipt(self, key: UUID):
        return self.scalar(f"""
            SELECT coalesce((
                SELECT response_body->>'handout_id' FROM idempotency_keys
                WHERE key = '{key.hex}'::uuid AND status_code = 201
            ), '')
        """, str)


def payload(index, *, point="A"):
    return {
        "family_id": f"F{index:08d}", "point_id": point, "round_id": "R001",
        "items": [{"code": "FOOD", "quantity": 1}],
        "ts": datetime.now(timezone.utc).isoformat(), "local_seq": 1,
    }


def percentile(samples, percent):
    if not samples:
        return None
    ordered = sorted(samples)
    position = (len(ordered) - 1) * percent
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower), 2)


def summarize(rows):
    latencies = [row["ms"] for row in rows]
    successful = [row["ms"] for row in rows if row["outcome"] in {200, 201}]
    return {
        "attempts": len(rows),
        "p50_ms": percentile(latencies, 0.50),
        "p95_ms": percentile(latencies, 0.95),
        "successful_p95_ms": percentile(successful, 0.95),
        "errors": len(rows) - len(successful),
        "timeouts": sum(row["outcome"] == "timeout" for row in rows),
        "retries": sum(row["attempt"] > 1 for row in rows),
    }


async def load(base_url, experiment, seconds, users, ids, rows, action=None, *, requests_per_second=None):
    started = perf_counter()
    deadline = started + seconds
    fault_time = None
    recovered_time = None
    next_slot = started

    async def interrupt():
        nonlocal fault_time
        await asyncio.sleep(seconds / 2)
        fault_time = perf_counter()
        await asyncio.to_thread(action)

    async def worker(http):
        nonlocal next_slot, recovered_time
        while perf_counter() < deadline:
            if requests_per_second is not None:
                slot = max(next_slot, perf_counter())
                if slot >= deadline:
                    break
                next_slot = slot + 1 / requests_per_second
                await asyncio.sleep(max(0, slot - perf_counter()))
            body = payload(next(ids))
            headers = {"Idempotency-Key": str(uuid4())}
            for attempt in range(1, 3):
                before = perf_counter()
                try:
                    response = await http.post("/distribution/handouts", json=body, headers=headers)
                    outcome = response.status_code
                except httpx.TimeoutException:
                    outcome = "timeout"
                except httpx.TransportError:
                    outcome = "transport"
                after = perf_counter()
                phase = "fault" if fault_time is not None and after >= fault_time else "normal"
                rows.append({"experiment": experiment, "phase": phase, "elapsed_s": round(after - started, 4),
                             "ms": round((after - before) * 1000, 3), "outcome": outcome, "attempt": attempt})
                if phase == "fault" and outcome in {200, 201} and recovered_time is None:
                    recovered_time = after
                if outcome not in RETRYABLE and outcome not in {"timeout", "transport"}:
                    break
                if attempt == 1:
                    await asyncio.sleep(0.1)

    async with httpx.AsyncClient(base_url=base_url, timeout=2.0, trust_env=False) as http:
        tasks = [worker(http) for _ in range(users)]
        if action:
            tasks.append(interrupt())
        await asyncio.gather(*tasks)
    if fault_time is not None and recovered_time is not None:
        return round((recovered_time - fault_time) * 1000, 2)
    return None


def change_latency(toxiproxy, latency=True):
    url = f"{toxiproxy.rstrip('/')}/proxies/aid-db/toxics"
    with httpx.Client(timeout=5, trust_env=False) as http:
        if latency:
            http.post(url, json={"name": "aid-delay", "type": "latency", "stream": "downstream",
                                 "attributes": {"latency": 500, "jitter": 100}}).raise_for_status()
        else:
            response = http.delete(f"{url}/aid-delay")
            if response.status_code != 404:
                response.raise_for_status()


def lost_reply(base_url, toxiproxy, reply_proxy, ids, database):
    body = payload(next(ids))
    key = uuid4()
    headers = {"Idempotency-Key": str(key)}
    proxy = f"{toxiproxy.rstrip('/')}/proxies/aid-reply"
    toxic = f"{proxy}/toxics/hold-reply"
    path = "/distribution/handouts"

    def send():
        with httpx.Client(timeout=20, trust_env=False) as client:
            started = perf_counter()
            try:
                client.post(f"{reply_proxy.rstrip('/')}{path}", headers=headers, json=body)
            except (httpx.ReadError, httpx.RemoteProtocolError):
                return round((perf_counter() - started) * 1000, 2)
        raise AssertionError("The first HTTP reply reached the client")

    with httpx.Client(timeout=5, trust_env=False) as http, ThreadPoolExecutor(max_workers=1) as executor:
        def remove_toxic():
            response = http.delete(toxic)
            if response.status_code != 404:
                response.raise_for_status()

        remove_toxic()
        http.patch(proxy, json={"enabled": True}).raise_for_status()
        http.post(f"{proxy}/toxics", json={
            "name": "hold-reply", "type": "timeout", "stream": "downstream", "attributes": {"timeout": 0},
        }).raise_for_status()
        try:
            first = executor.submit(send)
            deadline = perf_counter() + 10
            while perf_counter() < deadline:
                if first.done():
                    raise AssertionError("The connection closed before PostgreSQL confirmed the write")
                receipt = database.accepted_receipt(key)
                if receipt:
                    break
                sleep(0.05)
            else:
                raise AssertionError("PostgreSQL did not confirm a handout before the cutoff")
            http.patch(proxy, json={"enabled": False}).raise_for_status()
            dropped_ms = first.result(timeout=5)
        finally:
            remove_toxic()
            http.patch(proxy, json={"enabled": True}).raise_for_status()
        started = perf_counter()
        retry = http.post(f"{base_url}{path}", headers=headers, json=body)
        replay_ms = round((perf_counter() - started) * 1000, 2)
    central_count = database.count_handouts(body["family_id"])
    assert retry.status_code == 200 and retry.json()["handout_id"] == receipt and central_count == 1, (
        retry.status_code, retry.text, receipt, central_count,
    )
    return {"first_status": 201, "retry_status": 200, "central_handouts": central_count,
            "lost_reply_ms": dropped_ms, "replay_ms": replay_ms}


def offline(base_url, ids, database):
    family_id = payload(next(ids))["family_id"]
    items = [{"code": "FOOD", "quantity": 1}]
    with TemporaryDirectory() as directory, httpx.Client(
        base_url=base_url, timeout=2.0, trust_env=False,
    ) as online:
        root = Path(directory)
        central = Central(online)
        round_id = online.get("/distribution/rounds/current").json()["id"]
        with socket.socket() as disconnected:
            disconnected.bind(("127.0.0.1", 0))
            offline_port = disconnected.getsockname()[1]
            with httpx.Client(base_url=f"http://127.0.0.1:{offline_port}", timeout=2.0,
                              trust_env=False) as unreachable:
                for point in ("A", "B"):
                    with Store(root / f"{point}.sqlite3", point) as store:
                        store.refresh(round_id, [])
                        central.fetch_family(store, family_id)
                        entry = store.record(family_id, items)
                        try:
                            Central(unreachable).submit(store, entry)
                            raise AssertionError("Central is expected to be unreachable")
                        except CentralUnavailable:
                            assert store.pending() == [entry]

        outcomes = []
        sync_ms = []
        for point in ("A", "B"):
            with Store(root / f"{point}.sqlite3", point) as store:
                started = perf_counter()
                assert central.sync(store) == 1
                sync_ms.append(round((perf_counter() - started) * 1000, 2))
                outcomes.append(store.records()[0].status)
    count = database.count_handouts(family_id)
    assert outcomes == ["synced", "conflict"] and count == 1
    return {"point_a": outcomes[0], "point_b": outcomes[1], "central_handouts": count,
            "sync_a_ms": sync_ms[0], "sync_b_ms": sync_ms[1]}


async def run_suite(args, failover, restore):
    database = Database(args.dsn)
    ids = database.reserve_families(args.seed_size)
    rows = []
    base_url = args.base_url.rstrip("/")
    await load(base_url, "E1", args.duration, args.users, ids, rows)
    print("E1 complete", flush=True)
    change_latency(args.toxiproxy, False)
    change_latency(args.toxiproxy)
    try:
        await load(base_url, "E2", args.fault_duration, args.users, ids, rows)
    finally:
        change_latency(args.toxiproxy, False)
    print("E2 complete", flush=True)
    try:
        recovery = await load(base_url, "E3", args.fault_duration, args.users, ids, rows, failover)
    finally:
        restore()
    print("E3 complete", flush=True)
    summary = {
        "environment": args.environment,
        "users": args.users,
        "duration_s": args.duration,
        "fault_duration_s": args.fault_duration,
        "seeded_families": args.seed_size,
        "stock_warning": "Synthetic benchmark run generates real demo database handouts.",
        "E1": summarize([row for row in rows if row["experiment"] == "E1"]),
        "E2": summarize([row for row in rows if row["experiment"] == "E2"]),
        "E3": {
            **summarize([row for row in rows if row["experiment"] == "E3" and row["phase"] == "fault"]),
            "first_success_after_stop_ms": recovery,
        },
        "E4": await asyncio.to_thread(lost_reply, base_url, args.toxiproxy, args.reply_proxy, ids, database),
        "E5": await asyncio.to_thread(offline, base_url, ids, database),
    }
    save_results(args.output, "requests.csv", "summary.json", rows, summary)
    return summary


def save_results(folder, csv_name, summary_name, rows, summary):
    output = Path(folder)
    output.mkdir(parents=True, exist_ok=True)
    with (output / csv_name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["experiment", "phase", "elapsed_s", "ms", "outcome", "attempt"])
        writer.writeheader()
        writer.writerows(rows)
    (output / summary_name).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)


async def run_planning_load(args):
    database = Database(args.dsn)
    rows = []
    ids = database.reserve_families(args.duration * 10 + 100)
    await load(
        args.base_url.rstrip("/"), "E1P", args.duration, args.users, ids, rows,
        requests_per_second=10,
    )
    result = {
        "environment": args.environment, "target_requests_per_second": 10,
        "duration_s": args.duration, **summarize(rows),
    }
    save_results(args.output, "planning_requests.csv", "planning.json", rows, result)
    return result


async def run_compose(args):
    async with httpx.AsyncClient(timeout=2.0, trust_env=False) as http:
        for attempt in range(40):
            try:
                ready = await http.get(f"{args.base_url.rstrip('/')}/distribution/health")
                proxy_api = f"{args.toxiproxy.rstrip('/')}/proxies"
                database_proxy = await http.get(f"{proxy_api}/aid-db")
                if database_proxy.status_code == 200 and not args.planning_only:
                    reply_proxy = await http.get(f"{proxy_api}/aid-reply")
                    if reply_proxy.status_code != 200:
                        raise RuntimeError("The aid-reply proxy is missing. Start the updated experiment stack.")
                if ready.status_code == 200 and database_proxy.status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if attempt == 39:
                raise RuntimeError("Distribution or Toxiproxy is unavailable. Start the experiment Compose stack.")
            await asyncio.sleep(1)
    if args.planning_only:
        return await run_planning_load(args)
    return await run_suite(
        args,
        lambda: subprocess.run([*COMPOSE, "stop", "distribution-a"], check=True),
        lambda: subprocess.run([*COMPOSE, "start", "distribution-a"], check=True),
    )


def main():
    parser = argparse.ArgumentParser(description="Run five experiments against the synthetic aid demo.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--toxiproxy", default="http://127.0.0.1:8474")
    parser.add_argument("--reply-proxy", default="http://127.0.0.1:8475")
    parser.add_argument("--duration", type=int, default=120)
    parser.add_argument("--fault-duration", type=int, default=25)
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--seed-size", type=int, default=200000)
    parser.add_argument("--output", default="experiments/results")
    parser.add_argument("--planning-only", action="store_true", help="Measure the assumed 10 requests/second load.")
    args = parser.parse_args()
    if min(args.duration, args.fault_duration, args.users, args.seed_size) < 1:
        parser.error("Durations, users, and seed size must be positive.")
    args.environment = "Docker Compose"
    args.dsn = None
    asyncio.run(run_compose(args))


if __name__ == "__main__":
    main()
