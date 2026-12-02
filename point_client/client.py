import re
from typing import TypeVar
from uuid import UUID

import httpx
from pydantic import BaseModel, ValidationError
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_random_exponential

from common.families import FAMILY_PATTERN, Family, FamilyPage
from distribution.models import HandoutReceipt, Round, SyncReply
from point_client.store import Entry, Resolution, Store


Model = TypeVar("Model", bound=BaseModel)
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


class CentralError(Exception):
    pass


class CentralUnavailable(CentralError):
    pass


class Central:
    def __init__(self, http: httpx.Client):
        self.http = http

    def request(self, method: str, path: str, *, expected: set[int], **options) -> httpx.Response:
        retry = Retrying(
            stop=stop_after_attempt(3),
            wait=wait_random_exponential(multiplier=0.2, max=1),
            retry=retry_if_exception_type((httpx.TransportError, CentralUnavailable)),
            reraise=True,
        )

        def send():
            response = self.http.request(method, path, **options)
            if response.status_code in RETRYABLE_STATUS:
                raise CentralUnavailable(f"Central service returned HTTP {response.status_code}.")
            return response

        try:
            response = retry(send)
        except httpx.TransportError as error:
            raise CentralUnavailable("Unable to reach central service.") from error

        if response.status_code not in expected:
            raise CentralError(f"Central service returned HTTP {response.status_code} for {path}.")
        return response

    def refresh(self, store: Store) -> tuple[int, str | None]:
        families = []
        offset = 0
        while True:
            response = self.request("GET", "/registry/families", expected={200},
                                    params={"point_id": store.point_id, "limit": 100, "offset": offset})
            page = parse_model(response, FamilyPage)
            if any(family.point_id != store.point_id for family in page.families):
                raise CentralError("Central family page contains another point.")
            families.extend(page.families)
            if page.next_offset is None:
                break
            if page.next_offset <= offset:
                raise CentralError("Central family page returned an invalid next offset.")
            offset = page.next_offset

        response = self.request("GET", "/distribution/rounds/current", expected={200, 404})
        round_id = parse_model(response, Round).id if response.status_code == 200 else None
        store.refresh(round_id, families)
        return len(families), round_id

    def fetch_family(self, store: Store, family_id: str) -> Family:
        if not re.fullmatch(FAMILY_PATTERN, family_id):
            raise CentralError("Invalid family ID.")
        response = self.request("GET", f"/registry/families/{family_id}", expected={200, 404})
        if response.status_code == 404:
            raise CentralError("Family not found at the central registry.")
        family = parse_model(response, Family)
        if family.id != family_id:
            raise CentralError("Central registry returned a different family.")
        store.cache_family(family)
        return family

    def submit(self, store: Store, entry: Entry) -> Entry:
        response = self.request(
            "POST", "/distribution/handouts", expected={200, 201, 409, 422},
            headers={"Idempotency-Key": entry.key},
            json=entry.handout.model_dump(mode="json"),
        )
        if response.status_code in {200, 201}:
            receipt = parse_model(response, HandoutReceipt)
            resolution = Resolution(entry.key, "synced", str(receipt.handout_id))
        else:
            status = "conflict" if response.status_code == 409 else "invalid"
            try:
                detail = response.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            detail = detail if isinstance(detail, dict) else {}
            if detail.get("reason") == "round_closed":
                raise CentralError("Cached round is closed. Run refresh and sync when connected.")
            try:
                handout_id = str(UUID(str(detail.get("handout_id"))))
            except ValueError:
                handout_id = None
            reason = detail.get("reason")
            resolution = Resolution(entry.key, status, handout_id,
                                    reason if isinstance(reason, str) else status)
        store.resolve([resolution])
        return store.entry(entry.key)

    def sync(self, store: Store) -> int:
        processed = 0
        while batch := store.pending():
            response = self.request(
                "POST", "/distribution/sync", expected={200},
                json={"items": [
                    {"key": entry.key, "handout": entry.handout.model_dump(mode="json")}
                    for entry in batch
                ]},
            )
            reply = parse_model(response, SyncReply)
            if len(reply.results) != len(batch):
                raise CentralError("Central sync response does not cover every item.")

            outcomes = []
            for index, (result, entry) in enumerate(zip(reply.results, batch)):
                if result.index != index or str(result.key) != entry.key:
                    raise CentralError("Central sync response does not match the submitted keys.")
                status = "synced" if result.status in {"created", "replayed"} else result.status
                if status == "synced" and result.handout_id is None:
                    raise CentralError("An accepted sync result is missing the handout ID.")
                handout_id = str(result.handout_id) if result.handout_id else None
                outcomes.append(Resolution(entry.key, status, handout_id, result.reason))

            store.resolve(outcomes)
            processed += len(outcomes)
        return processed


def parse_model(response: httpx.Response, model: type[Model]) -> Model:
    try:
        return model.model_validate_json(response.content)
    except ValidationError as error:
        raise CentralError("Central service returned an invalid response.") from error
