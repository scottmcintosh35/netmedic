"""Container-only PTY provider. No network listener, command protocol or host mounts."""
import array
import os
import pwd
import resource
import select
import signal
import shutil
import socket
import struct
import time
from pathlib import Path

DIRECTORY = Path("/netmedic-shell")
CONTROL = DIRECTORY / "control"


def interactive(uid):
    user = pwd.getpwuid(uid)
    os.fchown(0, uid, user.pw_gid)
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(uid)
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_NPROC, (48, 48))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    os.chdir(user.pw_dir)
    os.execve("/bin/bash", ["bash", "--noprofile", "--norc", "-i"],
              dict(HOME=user.pw_dir, TMPDIR=user.pw_dir, USER=user.pw_name, LOGNAME=user.pw_name,
                   PATH="/usr/local/bin:/usr/bin:/bin", TERM="xterm-256color", LANG="C.UTF-8",
                   SHELL="/bin/bash", HISTFILE="/dev/null", PS1=r"\u@terminal:\w\$ "))


def cleanup(uid):
    # Include detached jobs. Never reassign an account while it has processes.
    for _ in range(20):
        found = False
        for proc in Path("/proc").glob("[0-9]*"):
            try:
                status = (proc / "status").read_text(errors="replace")
                if int(status.split("\nUid:", 1)[1].split()[0]) == uid:
                    os.kill(int(proc.name), signal.SIGKILL)
                    found = True
            except ProcessLookupError:
                pass
            except FileNotFoundError:
                pass
        if not found:
            return
        time.sleep(.05)
    raise RuntimeError("shell account did not drain")


def session(conn, uid):
    home = pwd.getpwuid(uid).pw_dir
    os.mkdir(home, 0o700)
    os.chown(home, uid, uid)
    pid, master = os.forkpty()
    if not pid:
        try:
            conn.close()
            interactive(uid)
        finally:
            os._exit(1)
    try:
        conn.sendmsg([b"T"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [master]))])
        os.close(master)
        while not select.select([conn], [], [], .25)[0]:
            if os.waitpid(pid, os.WNOHANG)[0]:
                pid = None
                return
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        conn.close()
        try:
            if pid:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
        cleanup(uid)
        # The parent directory is root-owned. Drop to the account to clean its files.
        cleaner = os.fork()
        if not cleaner:
            os.setgroups([])
            os.setgid(uid)
            os.setuid(uid)
            os.chmod(home, 0o700)
            for path in Path(home).iterdir():
                if path.is_symlink() or not path.is_dir():
                    path.unlink()
                else:
                    shutil.rmtree(path)
            os._exit(0)
        if os.waitpid(cleaner, 0)[1]:
            raise RuntimeError("Could not clear shell home")
        os.rmdir(home)


def serve():
    mounts = {line.split()[4] for line in Path("/proc/self/mountinfo").read_text().splitlines()}
    if os.geteuid() or not Path("/.dockerenv").exists() or str(DIRECTORY) not in mounts or "/home" not in mounts:
        raise SystemExit("Start only as the dedicated shell container with its private volume.")
    os.umask(0o077)
    DIRECTORY.chmod(0o700)
    CONTROL.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(CONTROL))
    server.listen(16)
    free = set(range(22001, 22017))
    running = {}
    while True:
        for pid, uid in list(running.items()):
            finished, status = os.waitpid(pid, os.WNOHANG)
            if finished:
                del running[pid]
                if status == 0:
                    free.add(uid)
        if not select.select([server], [], [], .5)[0]:
            continue
        conn, _ = server.accept()
        with conn:
            if not free or struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]:
                continue
            uid = free.pop()
            pid = os.fork()
            if not pid:
                server.close()
                session(conn, uid)
                os._exit(0)
            running[pid] = uid


if __name__ == "__main__":
    serve()
