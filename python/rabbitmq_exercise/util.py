from __future__ import annotations

import pika


def close_connection(connection: pika.BlockingConnection | None) -> None:
    if connection is not None and connection.is_open:
        connection.close()
