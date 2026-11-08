"""The relay (T3.3, ADR-0011): maps ``127.0.0.1:18080`` inside the sandbox's pod to the gateway's
Unix socket.

It runs in its own container, from ProjectFence's image, in the same ``--network=none`` pod as the
agent's container. Only the relay container has the socket folder mounted; the agent's container
reaches the gateway only through this listener. The relay decides nothing: every connection
still passes the gateway's checks.

This file is mounted read-only and run as ``python3 -I -S relay.py <socket>``. It uses only the
standard library and never imports ``projectfence``.
"""

import contextlib
import socket
import sys
import threading

HOST = "127.0.0.1"
PORT = 18080
MAX_CONNECTIONS = 64  # the gateway's own tunnel limit (T3.2)
_CHUNK = 64 * 1024


def _pump(source: socket.socket, target: socket.socket) -> None:
    """Copy bytes until ``source`` ends, then pass the end on as a half-close."""
    try:
        while data := source.recv(_CHUNK):
            target.sendall(data)
        target.shutdown(socket.SHUT_WR)
    except OSError:
        # One side failed: end both directions, so the other pump stops too.
        for side in (source, target):
            with contextlib.suppress(OSError):
                side.shutdown(socket.SHUT_RDWR)


def _serve_one(client: socket.socket, path: str, slots: threading.BoundedSemaphore) -> None:
    try:
        with client, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as upstream:
            try:
                upstream.connect(path)
            except OSError:
                return  # the gateway is gone: the client sees the connection close
            back = threading.Thread(target=_pump, args=(upstream, client), daemon=True)
            back.start()
            _pump(client, upstream)
            back.join()
    finally:
        slots.release()


def serve(listener: socket.socket, path: str, limit: int = MAX_CONNECTIONS) -> None:
    """Accept connections on ``listener`` for ever; forward each one to the socket at ``path``.

    Over ``limit`` connections at once, a new one is closed at once (the gateway would refuse it
    anyway)."""
    slots = threading.BoundedSemaphore(limit)
    while True:
        try:
            client, _ = listener.accept()
        except ConnectionError:
            continue  # the client gave up before it was accepted
        if not slots.acquire(blocking=False):
            client.close()
            continue
        try:
            threading.Thread(target=_serve_one, args=(client, path, slots), daemon=True).start()
        except RuntimeError:
            client.close()
            slots.release()


def listen(host: str = HOST, port: int = PORT) -> socket.socket:
    """A TCP listener on loopback only."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((host, port))
    listener.listen(MAX_CONNECTIONS)
    return listener


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: relay.py <gateway socket>", file=sys.stderr)
        return 2
    try:
        listener = listen()
    except OSError as error:
        print(f"relay: cannot listen on {HOST}:{PORT}: {error.strerror}", file=sys.stderr)
        return 1
    print("relay: ready", flush=True)  # ProjectFence starts the agent only after this line
    serve(listener, argv[0])
    return 0  # pragma: no cover - serve never returns


if __name__ == "__main__":  # pragma: no cover - runs inside the relay container
    sys.exit(main(sys.argv[1:]))
