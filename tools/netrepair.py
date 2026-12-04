#!/usr/bin/env python3
"""Client: netrepair.py <verb> (run `netrepair.py help`). Talks to host netrepaird."""
import os
import socket
import sys

SOCK = os.environ.get("MALYUTKA_NETREPAIR_SOCK", "/run/netrepair/netrepair.sock")
verb = sys.argv[1] if len(sys.argv) > 1 else "help"

s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(150)
try:
    s.connect(SOCK)
except OSError as e:
    sys.exit(f"cannot reach netrepaird ({SOCK}): {e}")

try:
    s.sendall(verb.encode())
    s.shutdown(socket.SHUT_WR)
    while True:
        chunk = s.recv(4096)
        if not chunk:
            break
        sys.stdout.write(chunk.decode(errors="replace"))
finally:
    s.close()
