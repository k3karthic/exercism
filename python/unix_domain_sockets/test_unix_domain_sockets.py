from __future__ import annotations

import asyncio
import socket
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from test_util import load_module

UDS_DIR = Path(__file__).resolve().parent

server: Any = load_module("uds_server_test", UDS_DIR / "server.py")
client: Any = load_module("uds_client_test", UDS_DIR / "client.py")


@asynccontextmanager
async def listening_socket(
    socket_path: Path,
    handler: Callable[[asyncio.StreamReader, asyncio.StreamWriter], Coroutine[Any, Any, None]],
) -> AsyncGenerator[None]:
    uds_server = await asyncio.start_unix_server(handler, path=socket_path)
    socket_path.chmod(0o600)
    try:
        yield
    finally:
        uds_server.close()
        await uds_server.wait_closed()


@pytest.fixture
async def running_service(tmp_path: Path) -> AsyncIterator[tuple[Any, Path]]:
    socket_path = tmp_path / "service.sock"
    service = server.AsyncIdempotentServer(str(socket_path))
    task = asyncio.create_task(service.start())
    try:
        async with asyncio.timeout(3):
            while not socket_path.exists():
                if task.done():
                    await task
                    raise RuntimeError("Server stopped before opening its socket")
                await asyncio.sleep(0.01)
        yield service, socket_path
    finally:
        task.cancel()
        await task


async def send_raw_request(socket_path: Path, payload: bytes) -> bytes:
    reader, writer = await asyncio.open_unix_connection(socket_path)
    try:
        writer.write(payload)
        await writer.drain()
        writer.write_eof()
        return await reader.read()
    finally:
        writer.close()
        await writer.wait_closed()


class TestAsyncIdempotentServer:
    def test_secure_cleanup_existing_removes_owned_path(self, tmp_path: Path) -> None:
        socket_path = tmp_path / "service.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as bound_socket:
            bound_socket.bind(str(socket_path))
            service = server.AsyncIdempotentServer(str(socket_path))
            service._secure_cleanup_existing()

        assert not socket_path.exists()

    @pytest.mark.asyncio
    async def test_handle_client_caches_results(self, running_service: tuple[Any, Path]) -> None:
        service, socket_path = running_service

        assert await send_raw_request(socket_path, b"req-1:5") == b"req-1:10"
        assert await send_raw_request(socket_path, b"req-1:99") == b"req-1:10"
        assert len(service.processed_requests) == 1

    @pytest.mark.asyncio
    async def test_handle_client_reads_all_chunks(self, running_service: tuple[Any, Path]) -> None:
        _, socket_path = running_service
        request_id = "r" * 2048

        response = await send_raw_request(socket_path, f"{request_id}:5".encode())

        assert response == f"{request_id}:10".encode()

    @pytest.mark.asyncio
    async def test_handle_client_ignores_invalid_request_payload(self, running_service: tuple[Any, Path]) -> None:
        service, socket_path = running_service

        assert await send_raw_request(socket_path, b"not-a-number:invalid") == b""
        assert not service.processed_requests


class TestSecureValidatingClient:
    @pytest.mark.parametrize("max_retries", [0, -1])
    def test_send_request_with_retry_rejects_nonpositive_retry_count(self, max_retries: int) -> None:
        service = client.SecureValidatingClient("/unused.sock")

        with pytest.raises(ValueError, match="max_retries must be greater than zero"):
            service.send_request_with_retry(7, max_retries=max_retries)

    @pytest.mark.asyncio
    async def test_verify_socket_permissions_rejects_loose_permissions(self, running_service: tuple[Any, Path]) -> None:
        _, socket_path = running_service
        socket_path.chmod(0o644)

        with pytest.raises(PermissionError, match="too open"):
            client.SecureValidatingClient(str(socket_path)).verify_socket_permissions()

    @pytest.mark.asyncio
    async def test_send_request_with_retry_returns_int_result(self, running_service: tuple[Any, Path]) -> None:
        service, socket_path = running_service
        client_instance = client.SecureValidatingClient(str(socket_path))

        result = await asyncio.to_thread(
            lambda: client_instance.send_request_with_retry(7, req_id="req-7", max_retries=1)
        )

        assert result == 14
        assert service.processed_requests["req-7"][0] == 14

    @pytest.mark.asyncio
    async def test_send_request_with_retry_reads_all_chunks(self, running_service: tuple[Any, Path]) -> None:
        _, socket_path = running_service
        client_instance = client.SecureValidatingClient(str(socket_path))
        request_id = "r" * 2048

        result = await asyncio.to_thread(
            lambda: client_instance.send_request_with_retry(7, req_id=request_id, max_retries=1)
        )

        assert result == 14

    @pytest.mark.asyncio
    @pytest.mark.parametrize("request_id", ["req-7", None])
    async def test_client_class_reuses_request_id_and_payload_when_retrying(
        self, tmp_path: Path, request_id: str | None
    ) -> None:
        socket_path = tmp_path / "service.sock"
        requests: list[bytes] = []

        async def handle_request(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                requests.append(await reader.read())
                if len(requests) == 2:
                    _received_id = requests[-1].split(b":", 1)[0]
                    writer.write(_received_id + b":14")
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async with listening_socket(socket_path, handle_request):
            service = client.SecureValidatingClient(str(socket_path))
            result = await asyncio.to_thread(
                lambda: service.send_request_with_retry(7, req_id=request_id, max_retries=2, initial_backoff=0)
            )

        assert result == 14
        assert len(requests) == 2
        assert requests[0] == requests[1]
        received_id, number = requests[0].split(b":", 1)
        assert received_id
        assert number == b"7"
        if request_id is not None:
            assert received_id == request_id.encode()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("response", "exception", "message"),
        [
            (b"other-id:14", ValueError, "Request ID mismatch"),
            (b"", OSError, "Empty response received"),
            (b"req-7:not-an-integer", ValueError, "invalid literal"),
        ],
    )
    async def test_client_class_rejects_invalid_responses(
        self, tmp_path: Path, response: bytes, exception: type[Exception], message: str
    ) -> None:
        socket_path = tmp_path / "service.sock"

        async def handle_request(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                await reader.read()
                writer.write(response)
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async with listening_socket(socket_path, handle_request):
            service = client.SecureValidatingClient(str(socket_path))
            with pytest.raises(exception, match=message):
                await asyncio.to_thread(lambda: service.send_request_with_retry(7, req_id="req-7", max_retries=1))

    @pytest.mark.asyncio
    async def test_client_class_interacts_with_unix_socket_server(self, running_service: tuple[Any, Path]) -> None:
        service, socket_path = running_service
        client_instance = client.SecureValidatingClient(str(socket_path))

        assert socket_path.stat().st_mode & 0o777 == 0o600
        result = await asyncio.to_thread(
            lambda: client_instance.send_request_with_retry(21, req_id="integration-1", max_retries=1)
        )
        cached = await asyncio.to_thread(
            lambda: client_instance.send_request_with_retry(99, req_id="integration-1", max_retries=1)
        )

        assert result == 42
        assert cached == 42
        assert len(service.processed_requests) == 1
