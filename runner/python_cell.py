import socket
import sys
import time


def run(address: str, code: str, output: str, limit: int) -> int:
    # Drain the worker even after the preview is full. The final byte is
    # the cell status, so keep a single trailing byte across chunk boundaries.
    with socket.socket(socket.AF_UNIX) as client:
        deadline = time.monotonic() + 5
        while True:
            try:
                client.connect(address)
                break
            except FileNotFoundError, ConnectionRefusedError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        client.sendall(code.encode())
        client.shutdown(socket.SHUT_WR)
        tail = b""
        with open(output, "wb") as out:
            while chunk := client.recv(8192):
                data = tail + chunk
                out.write(data[:-1][:limit])
                limit = max(0, limit - len(data) + 1)
                tail = data[-1:]
    if tail not in (b"0", b"1"):
        raise RuntimeError("Interpreter closed without a status")
    return int(tail)


if __name__ == "__main__":
    try:
        status = run(sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]))
    except Exception:
        sys.exit(125)
    sys.exit(status)
