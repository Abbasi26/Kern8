"""Optional systemd notification (READY, WATCHDOG, STOPPING). No-op outside systemd."""
import os
import socket
import time


class Notifier:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        self.address = env.get("NOTIFY_SOCKET", "")
        usec = env.get("WATCHDOG_USEC", "")
        pid = env.get("WATCHDOG_PID", "")
        self.interval = None
        if usec.isdigit() and int(usec) > 0 and (not pid or pid == str(os.getpid())):
            self.interval = int(usec) / 2e6
        self.last = 0.0

    def send(self, message):
        if not self.address or not hasattr(socket, "AF_UNIX"):
            return False
        address = self.address
        if address.startswith("@"):
            address = "\0" + address[1:]
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
                s.connect(address)
                s.sendall(message.encode())
            return True
        except OSError:
            return False

    def ready(self):
        return self.send("READY=1")

    def tick(self):
        if self.interval is None:
            return False
        now = time.monotonic()
        if now - self.last < self.interval:
            return False
        self.last = now
        return self.send("WATCHDOG=1")

    def stopping(self):
        return self.send("STOPPING=1")
