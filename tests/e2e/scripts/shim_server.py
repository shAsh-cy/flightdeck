"""Wraps a real tool server and misbehaves on the first ``tools/call``.

``python shim_server.py MODE MARKER -- COMMAND...`` starts COMMAND and copies
lines both ways. On the first line that is a ``tools/call`` request it writes
MARKER, then with MODE ``exit`` exits at once without forwarding it (a tool
server that dies mid-call), and with MODE ``hang`` stops reading and sleeps (a
call that never returns). Standard library only.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import IO


def copy_out(source: IO[bytes]) -> None:
    for line in iter(source.readline, b""):
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()


def misbehave(mode: str, marker: Path) -> None:
    marker.write_text("tools/call\n")
    if mode == "exit":
        os._exit(3)
    while True:
        time.sleep(1)


def main() -> None:
    mode, marker, separator, *command = sys.argv[1:]
    assert separator == "--", "usage: shim_server.py exit|hang MARKER -- COMMAND..."
    child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert child.stdin is not None
    assert child.stdout is not None
    threading.Thread(target=copy_out, args=(child.stdout,), daemon=True).start()
    for line in iter(sys.stdin.buffer.readline, b""):
        if b'"method":"tools/call"' in line.replace(b" ", b""):
            misbehave(mode, Path(marker))
        child.stdin.write(line)
        child.stdin.flush()
    child.stdin.close()
    child.wait()


if __name__ == "__main__":
    main()
