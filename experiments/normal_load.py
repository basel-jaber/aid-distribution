import argparse
from time import perf_counter
from uuid import uuid4

import gevent
from locust import FastHttpUser, task
from locust.env import Environment
from locust.exception import StopUser

from experiments.run import Database, RETRYABLE, payload, save_results, summarize


def main():
    parser = argparse.ArgumentParser(description="Run the normal handout workload with Locust")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--duration", type=int, default=120)
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--seed-size", type=int, default=200000)
    parser.add_argument("--output", default="experiments/results/docker-locust")
    args = parser.parse_args()
    if min(args.duration, args.users, args.seed_size) < 1:
        parser.error("duration, users and seed size must be positive")
    ids = Database().reserve_families(args.seed_size)
    rows = []
    started = 0
    ready = gevent.event.Event()

    class HandoutUser(FastHttpUser):
        connection_timeout = 2.0
        network_timeout = 2.0
        concurrency = 1

        @task
        def submit(self):
            ready.wait()
            if perf_counter() >= started + args.duration:
                raise StopUser()
            index = next(ids, None)
            if index is None:
                raise RuntimeError("The synthetic family range is exhausted")
            body = payload(index)
            headers = {"Idempotency-Key": str(uuid4())}
            for attempt in range(1, 3):
                before = perf_counter()
                response = self.client.post("/distribution/handouts", json=body, headers=headers)
                after = perf_counter()
                outcome = response.status_code
                if not outcome:
                    error = getattr(response, "error", None)
                    outcome = "timeout" if "timed out" in str(error).lower() else "transport"
                rows.append({
                    "experiment": "E1", "phase": "normal", "elapsed_s": round(after - started, 4),
                    "ms": round((after - before) * 1000, 3), "outcome": outcome, "attempt": attempt,
                })
                if outcome not in RETRYABLE and outcome not in {"timeout", "transport"}:
                    break
                if attempt == 1:
                    gevent.sleep(0.1)

    environment = Environment(user_classes=[HandoutUser], host=args.base_url, stop_timeout=5)
    runner = environment.create_local_runner()
    try:
        runner.start(args.users, spawn_rate=args.users)
        runner.spawning_greenlet.join()
        if runner.user_count != args.users:
            raise RuntimeError("Locust did not start every requested worker")
        started = perf_counter()
        ready.set()
        gevent.sleep(args.duration)
        runner.stop()
        if runner.exceptions:
            raise RuntimeError(f"Load worker failed: {runner.exceptions}")
    finally:
        runner.quit()

    summary = {
        "environment": "Docker Compose, Locust FastHttpUser",
        "users": args.users,
        "duration_s": args.duration,
        "seeded_families": args.seed_size,
        "E1": summarize(rows),
    }
    save_results(args.output, "requests.csv", "summary.json", rows, summary)


if __name__ == "__main__":
    main()
