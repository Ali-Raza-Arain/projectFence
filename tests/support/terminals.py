"""Talk to ProjectFence on a pseudo-terminal: type an answer only once it has asked (M5 review)."""

import os
import pty
import select
import subprocess
import time
from collections.abc import Callable


def converse(
    start: Callable[[int], "subprocess.Popen[bytes]"],
    *,
    early: str = "",
    answer: str = "y\n",
    seconds: float = 30,
) -> tuple[int, bytes]:
    """``start`` gets the terminal and starts the program on it. ``early`` is typed at once,
    ``answer`` at the first question. Returns the exit code and all the terminal got."""
    main_fd, side_fd = pty.openpty()
    try:
        process = start(side_fd)
    except BaseException:
        os.close(main_fd)
        raise
    finally:
        os.close(side_fd)
    os.write(main_fd, early.encode())
    seen = b""
    asked = False
    deadline = time.monotonic() + seconds
    try:
        while time.monotonic() < deadline:
            if select.select([main_fd], [], [], 0.2)[0]:
                try:
                    data = os.read(main_fd, 65536)
                except OSError:  # EIO: the other side is closed
                    break
                if not data:
                    break
                seen += data
                if not asked and b"[y/N] " in seen:
                    asked = True
                    os.write(main_fd, answer.encode())
        return process.wait(timeout=5), seen.replace(b"\r\n", b"\n")
    finally:
        process.kill()
        process.wait()
        os.close(main_fd)
