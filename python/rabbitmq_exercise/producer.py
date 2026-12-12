from __future__ import annotations

from typing import Iterable

import pika

from rabbitmq_exercise.util import close_connection


class RabbitMQProducer:
    def __init__(self, connection_parameters: pika.ConnectionParameters, queue: str) -> None:
        self._connection_parameters = connection_parameters
        self.queue = queue

    @staticmethod
    def _encode(value: str) -> bytes:
        return value.encode("utf-8")

    def send_messages(self, messages: Iterable[str]) -> None:
        connection = None
        try:
            connection = pika.BlockingConnection(self._connection_parameters)

            channel = connection.channel()
            channel.queue_declare(queue=self.queue, durable=True)

            for message in messages:
                channel.basic_publish(
                    exchange="",
                    routing_key=self.queue,
                    body=self._encode(message),
                )
        finally:
            if connection is not None:
                close_connection(connection)
