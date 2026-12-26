"""An end to the patience with another computer.

The timeout of a connection is only the wait for its next byte. A server that sends one byte after the other, by mistake or on
purpose, could keep NetMedic busy for hours that way. Here a whole exchange has to be over in time.
"""
import http.client
import smtplib
import socket
import threading


class Whole:
    """with Whole(con, 30): ... - the connection is closed at the end, or after so many seconds. Then socket.timeout is raised."""

    def __init__(self, con, seconds):
        self.con, self.late = con, False
        self.guard = threading.Timer(seconds, self._hang_up)
        self.guard.daemon = True

    def _hang_up(self):
        self.late = True
        try:
            self.con.sock.shutdown(socket.SHUT_RDWR)       # wakes the thread that waits for it
        except (OSError, AttributeError):
            pass

    def __enter__(self):
        self.guard.start()
        return self.con

    def __exit__(self, kind, e, trace):
        self.guard.cancel()
        self.con.close()
        if self.late and (e is None or isinstance(e, (OSError, http.client.HTTPException, smtplib.SMTPException))):
            raise socket.timeout("timed out") from None
        return False
