import argparse
import json
from pathlib import Path
import sqlite3
import sys

import httpx
from pydantic import ValidationError

from point_client.client import Central, CentralError
from point_client.store import Entry, Store, StoreError


def parse_item(value: str) -> dict:
    code, separator, quantity = value.partition("=")
    if not separator:
        raise argparse.ArgumentTypeError("Use CODE=QUANTITY, for example FOOD=2.")
    try:
        return {"code": code, "quantity": int(quantity)}
    except ValueError as error:
        raise argparse.ArgumentTypeError("Item quantity must be an integer.") from error


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Offline-first aid distribution point")
    parser.add_argument("--point", required=True, help="Distribution point ID, for example A")
    parser.add_argument("--db", type=Path, help="Path to this point's local SQLite database")
    parser.add_argument("--base-url", default="http://127.0.0.1:8080", help="Central gateway URL")

    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("refresh", help="Download this point's family list and the current round")
    commands.add_parser("fetch-family", help="Download one family by ID").add_argument("family_id")
    commands.add_parser("find", help="Find a family in the local cache").add_argument("family_id")
    record = commands.add_parser("record", help="Save a handout locally and try to submit it")
    record.add_argument("family_id")
    record.add_argument("--item", required=True, action="append", type=parse_item)
    record.add_argument("--offline", action="store_true", help="Save locally without trying to contact the center")
    commands.add_parser("pending", help="Show handouts awaiting sync")
    commands.add_parser("status", help="Show all local handouts and their outcomes")
    commands.add_parser("sync", help="Submit all pending handouts in order")
    return parser.parse_args(argv)


def entry_data(entry: Entry) -> dict:
    return {
        "key": entry.key,
        "handout": entry.handout.model_dump(mode="json"),
        "status": entry.status,
        "handout_id": entry.handout_id,
        "reason": entry.reason,
    }


def execute(args, store: Store):
    if args.command == "find":
        family = store.find_family(args.family_id)
        if family is None:
            raise StoreError("Family is unavailable locally.")
        return family.model_dump(mode="json")
    if args.command in {"status", "pending"}:
        return [entry_data(entry) for entry in store.records(pending_only=args.command == "pending")]

    if args.command == "record":
        entry = store.record(args.family_id, args.item)
        if args.offline:
            return entry_data(entry)

    try:
        with httpx.Client(base_url=args.base_url, timeout=2.0) as http:
            central = Central(http)
            if args.command == "record":
                return entry_data(central.submit(store, entry))
            if args.command == "refresh":
                count, round_id = central.refresh(store)
                return {"families_cached": count, "round_id": round_id}
            if args.command == "fetch-family":
                return central.fetch_family(store, args.family_id).model_dump(mode="json")
            return {"processed": central.sync(store)}
    except (CentralError, httpx.InvalidURL) as error:
        if args.command != "record":
            raise
        print(f"Saved locally. {error}", file=sys.stderr)
        return entry_data(entry)


def main(argv=None) -> int:
    args = parse_args(argv)
    path = args.db if args.db else Path(f"point-{args.point}.sqlite3")
    try:
        with Store(path, args.point) as store:
            result = execute(args, store)
    except (StoreError, CentralError, ValidationError, sqlite3.Error, httpx.InvalidURL) as error:
        print(error, file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
