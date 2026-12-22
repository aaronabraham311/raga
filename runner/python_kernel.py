import os
import socket
import sys
import traceback


def serve(address: str, workspace: str) -> None:
    # This script and the client both run inside the untrusted, per-clip sandbox.
    # The controller handles deadlines, bounded reads, validation and teardown.
    namespace = {"__name__": "__main__"}
    sys.path.insert(0, workspace)
    with socket.socket(socket.AF_UNIX) as server, open(os.devnull, "wb") as null:
        server.bind(address)
        server.listen(1)
        while True:
            connection, _ = server.accept()
            with connection:
                with connection.makefile("rb") as source:
                    code = source.read(128 * 1024 + 1)
                if len(code) > 128 * 1024:
                    raise ValueError("Cell exceeds input limit")
                os.chdir(workspace)
                for fd in (1, 2):
                    os.dup2(connection.fileno(), fd)
                status = b"0"
                try:
                    exec(compile(code, "<cell>", "exec"), namespace)
                except BaseException:
                    traceback.print_exc()
                    status = b"1"
                finally:
                    sys.stdout.flush()
                    sys.stderr.flush()
                    for fd in (1, 2):
                        os.dup2(null.fileno(), fd)
                connection.sendall(status)


if __name__ == "__main__":
    serve(sys.argv[1], sys.argv[2])
