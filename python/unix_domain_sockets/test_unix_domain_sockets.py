from __future__ import annotations

import asyncio
import importlib.util
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

UDS_DIR = Path(__file__).resolve().parent


def load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


server: Any = load_module("uds_server_test", UDS_DIR / "server.py")
client: Any = load_module("uds_client_test", UDS_DIR / "client.py")


@pytest.mark.parametrize("max_retries", [0, -1])
def test_send_request_with_retry_rejects_nonpositive_retry_count(
    max_retries: int,
) -> None:
    service = client.SecureValidatingClient("/unused.sock")

    with pytest.raises(ValueError, match="max_retries must be greater than zero"):
        service.send_request_with_retry(7, max_retries=max_retries)


class FakeReader:
    def __init__(self, *chunks: bytes) -> None:
        self.chunks = list(chunks)

    async def read(self, _n: int) -> bytes:
        if self.chunks:
            return self.chunks.pop(0)
        return b""


class FakeWriter:
    def __init__(self) -> None:
        self.buffer = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        self.buffer.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


def test_secure_cleanup_existing_removes_owned_path(tmp_path: Path) -> None:
    socket_path = tmp_path / "service.sock"
    socket_path.write_text("placeholder")

    service = server.AsyncIdempotentServer(str(socket_path))
    service._secure_cleanup_existing()

    assert not socket_path.exists()


@pytest.mark.asyncio
async def test_handle_client_caches_results() -> None:
    service = server.AsyncIdempotentServer("/tmp/unused.sock")

    first_writer = FakeWriter()
    await service._handle_client(FakeReader(b"req-1:5"), first_writer)

    second_writer = FakeWriter()
    await service._handle_client(FakeReader(b"req-1:99"), second_writer)

    assert first_writer.buffer.decode("utf-8") == "req-1:10"
    assert second_writer.buffer.decode("utf-8") == "req-1:10"
    assert len(service.processed_requests) == 1


@pytest.mark.asyncio
async def test_handle_client_reads_all_chunks() -> None:
    service = server.AsyncIdempotentServer("/tmp/unused.sock")

    writer = FakeWriter()
    await service._handle_client(FakeReader(b"req-2:", b"5"), writer)

    assert writer.buffer.decode("utf-8") == "req-2:10"


@pytest.mark.asyncio
async def test_handle_client_ignores_invalid_request_payload() -> None:
    service = server.AsyncIdempotentServer("/tmp/unused.sock")
    writer = FakeWriter()

    await service._handle_client(FakeReader(b"not-a-number:invalid"), writer)

    assert writer.buffer == b""
    assert writer.closed


def test_verify_socket_permissions_rejects_loose_permissions(tmp_path: Path) -> None:
    socket_path = tmp_path / "service.sock"
    socket_path.write_text("placeholder")
    socket_path.chmod(0o644)

    with pytest.raises(PermissionError, match="too open"):
        client.SecureValidatingClient(str(socket_path)).verify_socket_permissions()


def test_send_request_with_retry_returns_int_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSocket:
        def __init__(self, response: bytes) -> None:
            self.response = response
            self.connected_to: str | None = None
            self.sent: bytes | None = None
            self.closed = False
            self._recv_calls = 0

        def connect(self, socket_path: str) -> None:
            self.connected_to = socket_path

        def sendall(self, payload: bytes) -> None:
            self.sent = payload

        def shutdown(self, _how: int) -> None:
            return None

        def recv(self, _size: int) -> bytes:
            self._recv_calls += 1
            if self._recv_calls == 1:
                return self.response
            return b""

        def close(self) -> None:
            self.closed = True

    with tempfile.TemporaryDirectory() as temp_dir:
        socket_path = Path(temp_dir) / "service.sock"
        socket_path.write_text("placeholder")
        socket_path.chmod(0o600)

        fake_socket = FakeSocket(b"req-7:14")
        monkeypatch.setattr(
            client.socket,
            "socket",
            lambda _family, _kind: fake_socket,
        )
        monkeypatch.setattr(client.time, "sleep", lambda _: None)

        service = client.SecureValidatingClient(str(socket_path))
        result = service.send_request_with_retry(7, req_id="req-7", max_retries=1)

    assert result == 14
    assert fake_socket.connected_to == str(socket_path)
    assert fake_socket.sent == b"req-7:7"
    assert fake_socket.closed


def test_send_request_with_retry_reads_all_chunks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSocket:
        def __init__(self, *chunks: bytes) -> None:
            self.chunks = list(chunks)
            self.connected_to: str | None = None
            self.sent: bytes | None = None
            self.closed = False

        def connect(self, socket_path: str) -> None:
            self.connected_to = socket_path

        def sendall(self, payload: bytes) -> None:
            self.sent = payload

        def shutdown(self, _how: int) -> None:
            return None

        def recv(self, _size: int) -> bytes:
            if self.chunks:
                return self.chunks.pop(0)
            return b""

        def close(self) -> None:
            self.closed = True

    with tempfile.TemporaryDirectory() as temp_dir:
        socket_path = Path(temp_dir) / "service.sock"
        socket_path.write_text("placeholder")
        socket_path.chmod(0o600)

        fake_socket = FakeSocket(b"req-7:", b"14")
        monkeypatch.setattr(
            client.socket,
            "socket",
            lambda _family, _kind: fake_socket,
        )
        monkeypatch.setattr(client.time, "sleep", lambda _: None)

        service = client.SecureValidatingClient(str(socket_path))
        result = service.send_request_with_retry(7, req_id="req-7", max_retries=1)

    assert result == 14


def test_client_class_rejects_nonpositive_retry_count() -> None:
    service = client.SecureValidatingClient("/unused.sock")

    with pytest.raises(ValueError, match="max_retries must be greater than zero"):
        service.send_request_with_retry(7, max_retries=0)


def test_client_class_reuses_request_id_and_payload_when_retrying(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FakeSocket:
        def __init__(self, response: bytes | None) -> None:
            self.response = response
            self.sent: bytes | None = None
            self.closed = False
            self.recv_calls = 0

        def connect(self, _socket_path: str) -> None:
            return None

        def sendall(self, payload: bytes) -> None:
            self.sent = payload

        def shutdown(self, _how: int) -> None:
            return None

        def recv(self, _size: int) -> bytes:
            self.recv_calls += 1
            if self.response is None:
                raise OSError("temporary receive failure")
            if self.recv_calls == 1:
                return self.response
            return b""

        def close(self) -> None:
            self.closed = True

    socket_path = tmp_path / "service.sock"
    socket_path.write_text("placeholder")
    socket_path.chmod(0o600)

    fake_sockets = [FakeSocket(None), FakeSocket(b"req-7:14")]
    created_sockets: list[FakeSocket] = []

    def create_socket(_family: int, _kind: int) -> FakeSocket:
        fake_socket = fake_sockets.pop(0)
        created_sockets.append(fake_socket)
        return fake_socket

    monkeypatch.setattr(client.socket, "socket", create_socket)
    monkeypatch.setattr(client.time, "sleep", lambda _delay: None)

    service = client.SecureValidatingClient(str(socket_path))
    result = service.send_request_with_retry(7, req_id="req-7", max_retries=2)

    assert result == 14
    assert [fake_socket.sent for fake_socket in created_sockets] == [b"req-7:7", b"req-7:7"]
    assert all(fake_socket.closed for fake_socket in created_sockets)


@pytest.mark.parametrize(
    ("response", "exception", "message"),
    [
        (b"other-id:14", ValueError, "Request ID mismatch"),
        (b"", OSError, "Empty response received"),
        (b"req-7:not-an-integer", ValueError, "invalid literal"),
    ],
)
def test_client_class_rejects_invalid_responses(
    response: bytes,
    exception: type[Exception],
    message: str,
) -> None:
    class FakeSocket:
        def __init__(self) -> None:
            self.response = [response, b""]

        def recv(self, _size: int) -> bytes:
            return self.response.pop(0)

    service = client.SecureValidatingClient("/unused.sock")

    with pytest.raises(exception, match=message):
        service._receive_response(FakeSocket(), "req-7")


@pytest.mark.asyncio
async def test_client_class_interacts_with_unix_socket_server(tmp_path: Path) -> None:
    socket_path = tmp_path / "service.sock"
    service = server.AsyncIdempotentServer(str(socket_path))
    uds_server = await asyncio.start_unix_server(service._handle_client, path=socket_path)
    socket_path.chmod(0o600)

    try:
        client_instance = client.SecureValidatingClient(str(socket_path))
        result = await asyncio.to_thread(
            client_instance.send_request_with_retry,
            21,
            req_id="integration-1",
            max_retries=1,
        )
    finally:
        uds_server.close()
        await uds_server.wait_closed()

    assert result == 42
