import logging

from pydantic import ValidationError

from common.broker import REPORT_QUEUE, run_worker
from common.database import connect
from common.events import HandoutEvent


LOGGER = logging.getLogger(__name__)
EVENT_TYPES = {"handout.recorded", "handout.conflict"}


def consume_delivery(channel, method, properties, body: bytes) -> None:
    try:
        event = HandoutEvent.model_validate_json(body)
    except ValidationError:
        LOGGER.warning("Rejecting invalid handout event")
        channel.basic_reject(delivery_tag=method.delivery_tag, requeue=False)
        return

    if properties.type not in EVENT_TYPES:
        LOGGER.warning("Rejecting unsupported handout event type")
        channel.basic_reject(delivery_tag=method.delivery_tag, requeue=False)
        return

    with connect() as connection:
        apply_event(connection, properties.type, event)
    channel.basic_ack(delivery_tag=method.delivery_tag)


def apply_event(connection, event_type: str, event: HandoutEvent) -> None:
    inserted = connection.execute(
        """
        INSERT INTO processed_events (event_id)
        VALUES (%s)
        ON CONFLICT (event_id) DO NOTHING
        RETURNING event_id
        """,
        (event.event_id,),
    ).fetchone()
    if inserted is None:
        return

    if event_type == "handout.conflict":
        connection.execute(
            """
            INSERT INTO report_conflicts (event_id, family_id, point_id, round_id, recorded_at)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (event.event_id, event.family_id, event.point_id, event.round_id, event.ts),
        )
        return

    for item in sorted(event.items, key=lambda item: item.code):
        connection.execute(
            """
            INSERT INTO stock (point_id, item_code, initial_quantity, issued_quantity)
            VALUES (%s, %s, 0, %s)
            ON CONFLICT (point_id, item_code) DO UPDATE
            SET issued_quantity = stock.issued_quantity + excluded.issued_quantity
            """,
            (event.point_id, item.code, item.quantity),
        )

    connection.execute(
        """
        INSERT INTO round_report_totals (round_id, point_id, accepted_count)
        VALUES (%s, %s, 1)
        ON CONFLICT (round_id, point_id) DO UPDATE
        SET accepted_count = round_report_totals.accepted_count + 1
        """,
        (event.round_id, event.point_id),
    )


def consume_events(_broker, channel) -> None:
    channel.basic_qos(prefetch_count=1)
    channel.basic_consume(queue=REPORT_QUEUE, on_message_callback=consume_delivery, auto_ack=False)
    channel.start_consuming()


if __name__ == "__main__":
    run_worker(consume_events)
