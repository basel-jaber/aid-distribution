import logging
import os
import time

import pika
import psycopg


REPORT_QUEUE = "aid.handout.reports"
INVALID_QUEUE = "aid.handout.reports.invalid"
LOGGER = logging.getLogger(__name__)


def run_worker(work) -> None:
    logging.basicConfig(level=logging.INFO)
    parameters = pika.URLParameters(os.environ["AMQP_URL"])
    parameters.heartbeat = 15
    parameters.socket_timeout = 2
    parameters.stack_timeout = 5
    parameters.blocked_connection_timeout = 5

    while True:
        try:
            with pika.BlockingConnection(parameters) as broker:
                channel = broker.channel()
                channel.queue_declare(queue=INVALID_QUEUE, durable=True)
                channel.queue_declare(
                    queue=REPORT_QUEUE,
                    durable=True,
                    arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": INVALID_QUEUE},
                )
                work(broker, channel)
        except (pika.exceptions.AMQPError, psycopg.OperationalError) as error:
            LOGGER.warning("Worker connection interrupted (%s). Retrying in 2 seconds.", type(error).__name__)
            time.sleep(2)
