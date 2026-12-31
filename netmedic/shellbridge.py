"""Local Shell client. Only accept a terminal from the dedicated companion."""
import array
import os
import socket
import struct
from pathlib import Path

from .core import UserError

BROKER_UID = 0
SOCKET = Path("/netmedic-shell/control")


def available():
    return SOCKET.is_socket()


def acquire():
    # One PTY master per connection. The control socket is the session lease.
    control = socket.socket(socket.AF_UNIX)
    fds = array.array("i")
    handed = False
    try:
        control.settimeout(4)
        control.connect(str(SOCKET))
        if struct.unpack("3i", control.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] != BROKER_UID:
            raise UserError("Untrusted shell companion.")
        data, messages, flags, _ = control.recvmsg(1, socket.CMSG_SPACE(fds.itemsize), socket.MSG_CMSG_CLOEXEC)
        for level, kind, payload in messages:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                fds.frombytes(payload)
        if data != b"T" or flags & socket.MSG_CTRUNC or len(fds) != 1 or not os.isatty(fds[0]):
            raise UserError("Local Shell unavailable. Check the companion and its session limit.")
        handed = True
        return fds.pop(), control
    except OSError:
        raise UserError("Cannot reach Local Shell. Check the shell companion in Portainer.") from None
    finally:
        if fds:
            for fd in fds:
                os.close(fd)
        if not handed:
            control.close()
