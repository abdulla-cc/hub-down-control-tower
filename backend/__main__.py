"""One-command start:  python -m backend   → API on http://localhost:8000 (docs at /docs).

Listens on this machine only: 127.0.0.1 and, where the machine has IPv6, ::1 as well. Windows
resolves "localhost" to ::1 first, so without the IPv6 socket every request from a script or
tool that uses "localhost" waits for the IPv6 attempt to time out (about 2 s) before IPv4.
"""

import os
import socket

import uvicorn

PORT = int(os.environ.get("BACKEND_PORT", "8000"))  # 8000 unless set (tests, a second copy)


def _sockets() -> list[socket.socket]:
    v4 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":  # on Windows SO_REUSEADDR would let two servers share the port
        v4.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    v4.bind(("127.0.0.1", PORT))
    out = [v4]
    if socket.has_ipv6:
        try:
            v6 = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            v6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            v6.bind(("::1", PORT))
            out.append(v6)
        except OSError:  # no IPv6 loopback on this machine: IPv4 only
            v6.close()
    return out


def main() -> None:
    config = uvicorn.Config("backend.api.app:create_app", factory=True, host="127.0.0.1", port=PORT)
    uvicorn.Server(config).run(sockets=_sockets())


if __name__ == "__main__":
    main()
