from __future__ import annotations

from argparse import ArgumentParser
from pathlib import Path

import pika

from rabbitmq_exercise.consumer import RabbitMQConsumer
from rabbitmq_exercise.producer import RabbitMQProducer
from rabbitmq_exercise.util import close_connection

DEFAULT_QUEUE = "sample-numbers"
DEFAULT_MESSAGES = ["1", "2", "oops", "3", "4"]
DEFAULT_FAILED_MESSAGES_FILE = Path("failed_messages.txt")
DEFAULT_USERNAME = "guest"
DEFAULT_PASSWORD = "guest"
DEFAULT_VIRTUAL_HOST = "/"
DEFAULT_PORT = 5672


def build_connection_parameters(
    *,
    host: str,
    port: int = DEFAULT_PORT,
    username: str = DEFAULT_USERNAME,
    password: str = DEFAULT_PASSWORD,
    virtual_host: str = DEFAULT_VIRTUAL_HOST,
) -> pika.ConnectionParameters:
    return pika.ConnectionParameters(
        host=host,
        port=port,
        virtual_host=virtual_host,
        credentials=pika.PlainCredentials(username, password),
    )


def ensure_queue(connection_parameters: pika.ConnectionParameters, queue: str) -> None:
    connection = None
    try:
        connection = pika.BlockingConnection(connection_parameters)

        channel = connection.channel()
        channel.queue_declare(queue=queue, durable=True)
    finally:
        if connection is not None:
            close_connection(connection)


def run_demo(
    connection_parameters: pika.ConnectionParameters,
    *,
    queue: str = DEFAULT_QUEUE,
    failed_messages_path: Path = DEFAULT_FAILED_MESSAGES_FILE,
) -> list[int]:
    ensure_queue(connection_parameters, queue)

    producer = RabbitMQProducer(connection_parameters, queue)
    producer.send_messages(DEFAULT_MESSAGES)

    consumer = RabbitMQConsumer(connection_parameters, queue)
    return consumer.consume_and_double_messages(
        failed_messages_path=failed_messages_path,
        expected_messages=len(DEFAULT_MESSAGES),
    )


def main() -> None:
    parser = ArgumentParser(description="Run the RabbitMQ number-doubling demo.")
    parser.add_argument("--host", default="localhost", help="RabbitMQ host")
    parser.add_argument("--port", default=DEFAULT_PORT, type=int, help="RabbitMQ port")
    parser.add_argument(
        "--username",
        default=DEFAULT_USERNAME,
        help="RabbitMQ username",
    )
    parser.add_argument(
        "--password",
        default=DEFAULT_PASSWORD,
        help="RabbitMQ password",
    )
    parser.add_argument(
        "--virtual-host",
        default=DEFAULT_VIRTUAL_HOST,
        help="RabbitMQ virtual host",
    )
    parser.add_argument(
        "--queue",
        default=DEFAULT_QUEUE,
        help=f"RabbitMQ queue to use (default: {DEFAULT_QUEUE})",
    )
    parser.add_argument(
        "--failed-messages-path",
        default=str(DEFAULT_FAILED_MESSAGES_FILE),
        help=f"Path to the DLQ log file (default: {DEFAULT_FAILED_MESSAGES_FILE})",
    )
    args = parser.parse_args()

    connection_parameters = build_connection_parameters(
        host=args.host,
        port=args.port,
        username=args.username,
        password=args.password,
        virtual_host=args.virtual_host,
    )

    doubled_numbers = run_demo(
        connection_parameters,
        queue=args.queue,
        failed_messages_path=Path(args.failed_messages_path),
    )
    print(doubled_numbers)


if __name__ == "__main__":
    main()
