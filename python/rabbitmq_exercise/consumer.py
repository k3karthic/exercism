from __future__ import annotations

from pathlib import Path

import pika
from pika import BasicProperties
from pika.adapters.blocking_connection import BlockingChannel
from pika.spec import Basic

from rabbitmq_exercise.util import close_connection


class RabbitMQConsumer:
    def __init__(self, connection_parameters: pika.ConnectionParameters, queue: str) -> None:
        self._connection_parameters = connection_parameters
        self.queue = queue

    @staticmethod
    def _decode(value: bytes) -> str:
        return value.decode("utf-8")

    def consume_and_double_messages(
        self,
        *,
        failed_messages_path: Path,
        expected_messages: int,
    ) -> list[int]:
        doubled_numbers: list[int] = []
        seen_messages = 0

        connection = None
        try:
            connection = pika.BlockingConnection(self._connection_parameters)

            channel = connection.channel()
            channel.queue_declare(queue=self.queue, durable=True)
            channel.basic_qos(prefetch_count=1)

            def on_message(
                ch: BlockingChannel,
                method: Basic.Deliver,
                _properties: BasicProperties,
                body: bytes,
            ) -> None:
                nonlocal seen_messages

                seen_messages += 1

                delivery_tag = method.delivery_tag
                if delivery_tag is None:
                    raise ValueError("RabbitMQ delivery tag is missing")

                raw_value = self._decode(body)

                try:
                    doubled_numbers.append(int(raw_value) * 2)
                    ch.basic_ack(delivery_tag=delivery_tag)
                except ValueError as error:
                    self._append_failed_message(
                        failed_messages_path=failed_messages_path,
                        raw_value=raw_value,
                        error=error,
                        delivery_tag=delivery_tag,
                    )
                    ch.basic_nack(delivery_tag=delivery_tag, requeue=False)

                if seen_messages >= expected_messages:
                    ch.stop_consuming()

            channel.basic_consume(
                queue=self.queue,
                auto_ack=False,
                on_message_callback=on_message,
            )
            channel.start_consuming()
        finally:
            if connection is not None:
                close_connection(connection)

        return doubled_numbers

    @staticmethod
    def _append_failed_message(
        *,
        failed_messages_path: Path,
        raw_value: str,
        error: Exception,
        delivery_tag: int,
    ) -> None:
        failed_messages_path.parent.mkdir(parents=True, exist_ok=True)
        line = f"delivery_tag={delivery_tag} value={raw_value!r} error={error}\n"
        with failed_messages_path.open("a", encoding="utf-8") as file:
            file.write(line)
