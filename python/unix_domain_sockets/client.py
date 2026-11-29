import argparse
import os
import socket
import stat
import time
import uuid


class SecureValidatingClient:
    def __init__(self, socket_path):
        self.socket_path = socket_path

    def verify_socket_permissions(self):
        if not os.path.exists(self.socket_path):
            return

        file_stat = os.stat(self.socket_path)
        if file_stat.st_uid != os.getuid():
            raise PermissionError("Security Violation: Socket file is owned by another user.")

        unwanted_permissions = file_stat.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
        if unwanted_permissions != 0:
            raise PermissionError("Security Violation: Socket permissions are too open (must be 0600).")

    @staticmethod
    def _receive_response(socket_client, req_id):
        response_chunks = []
        while True:
            chunk = socket_client.recv(1024)
            if not chunk:
                break
            response_chunks.append(chunk)

        response_data = b"".join(response_chunks).decode("utf-8")
        if not response_data:
            raise OSError("Empty response received from server")

        received_id, result_str = response_data.split(":", 1)
        if received_id != req_id:
            raise ValueError(
                f"Security/Integrity Fault! Request ID mismatch. Expected '{req_id}', received '{received_id}'"
            )

        print(f"Success! [Validated ID: {received_id}] Result: {result_str}")
        return int(result_str)

    def _execute_request(self, payload, req_id, attempt):
        try:
            self.verify_socket_permissions()
        except PermissionError as error:
            print(f"[FATAL SECURITY ERROR]: {error}")
            raise

        socket_client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            print(f"Attempt {attempt}: Connecting to server...")
            socket_client.connect(self.socket_path)
            socket_client.sendall(payload)
            if hasattr(socket_client, "shutdown"):
                socket_client.shutdown(socket.SHUT_WR)
            return self._receive_response(socket_client, req_id)
        finally:
            socket_client.close()

    def send_request_with_retry(self, number, req_id=None, max_retries=5, initial_backoff=0.5):
        if max_retries < 1:
            raise ValueError("max_retries must be greater than zero")

        if req_id is None:
            req_id = str(uuid.uuid4())[:8]

        payload = f"{req_id}:{number}".encode()
        backoff = initial_backoff

        for attempt in range(1, max_retries + 1):
            try:
                return self._execute_request(payload, req_id, attempt)
            except (OSError, ConnectionRefusedError, FileNotFoundError) as e:
                print(f"  Attempt {attempt} failed: {e}")
                if attempt == max_retries:
                    print("Max retries reached. Failing.")
                    raise e

                print(f"  Retrying in {backoff} seconds...")
                time.sleep(backoff)
                backoff *= 2
            except ValueError as val_err:
                # Drop the connection immediately if data integrity fails
                print(f"  [CRITICAL DATA FAILURE]: {val_err}")
                raise val_err

        raise RuntimeError("Retry loop exited without a response")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Secure Validating UDS IPC Client")
    parser.add_argument(
        "-s",
        "--socket",
        required=True,
        help="The file path to the target Unix Domain Socket",
    )
    args = parser.parse_args()

    print("--- Running Secure Validating Client ---")
    try:
        client = SecureValidatingClient(args.socket)
        client.send_request_with_retry(number=55)
    except (OSError, ValueError, RuntimeError) as ex:
        print(f"Execution terminated: {ex}")
