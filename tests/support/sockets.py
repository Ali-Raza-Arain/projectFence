"""Stopping test listeners (found in the M3 review).

A thread blocked in ``accept()`` holds a reserved descriptor number, and ``close()`` alone does not
wake it: each such thread keeps one number taken for the rest of the run, which made a later test
with a tight descriptor limit fail with EMFILE. ``shutdown`` wakes ``accept()`` first.
"""

import contextlib
import socket


def stop_listener(sock: socket.socket) -> None:
    with contextlib.suppress(OSError):
        sock.shutdown(socket.SHUT_RDWR)
    sock.close()
