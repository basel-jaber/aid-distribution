import json

import pika

from common.broker import REPORT_QUEUE, run_worker
from common.database import connect


def encode_event(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def publish_next(channel) -> bool:
    with connect() as connection:
        pending = connection.execute(
            """
            SELECT event_id, event_type, payload
            FROM outbox
            WHERE published_at IS NULL
            ORDER BY created_at, event_id
            LIMIT 1
            FOR UPDATE SKIP LOCKED
            """
        ).fetchone()
        if pending is None:
            return False

        event_id, event_type, payload = pending
        channel.basic_publish(
            exchange="",
            routing_key=REPORT_QUEUE,
            body=encode_event(payload),
            properties=pika.BasicProperties(
                content_type="application/json",
                delivery_mode=2,
                message_id=str(event_id),
                type=event_type,
            ),
            mandatory=True,
        )
        connection.execute(
            "UPDATE outbox SET published_at = clock_timestamp() WHERE event_id = %s",
            (event_id,),
        )
    return True


def publish_pending(broker, channel) -> None:
    channel.confirm_delivery()
    while channel.is_open:
        if not publish_next(channel):
            broker.sleep(0.25)


if __name__ == "__main__":
    run_worker(publish_pending)
