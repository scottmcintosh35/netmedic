"""A pretended device for tests/test_ssh.py: it speaks SSH, but has no real shell and no accounts of the system.

python3 ssh_device.py ADDRESS HOST_KEY AUTHORIZED_KEYS PASSWORD
"""
import asyncio
import sys

import asyncssh


class Door(asyncssh.SSHServer):
    def begin_auth(self, name):
        return True

    def password_auth_supported(self):
        return True

    def validate_password(self, name, password):
        return name == "diag" and password == sys.argv[4]

    def public_key_auth_supported(self):
        return True

    def validate_public_key(self, name, key):
        with open(sys.argv[3]) as f:
            known = [line.split()[1] for line in f if line.strip()]
        return name == "diag" and key.export_public_key().decode().split()[1] in known


async def shell(p):
    """Understands only: size, term, say WORDS, seq N, sleep, stall, exit."""
    p.stdout.write("Lab switch\r\n$ ")
    while True:
        try:
            line = await p.stdin.readline()
            if not line:
                break
            word, _, rest = line.strip().partition(" ")
            if word == "size":
                cols, rows = p.get_terminal_size()[:2]
                p.stdout.write("[%d x %d]\n" % (rows, cols))
            elif word == "term":
                p.stdout.write("[%s]\n" % p.term_type)
            elif word == "say":
                p.stdout.write("[%s]\n" % rest)
            elif word == "seq":
                for i in range(1, int(rest) + 1, 500):     # in blocks: asyncio becomes very slow with many thousand small packets in its queue
                    p.stdout.write("".join("%d\n" % x for x in range(i, min(i + 500, int(rest) + 1))))
                    await p.stdout.drain()
                p.stdout.write("[end]\n")
            elif word == "sleep":
                await p.stdin.read(100)          # until Ctrl+C
            elif word == "stall":                          # reads nothing, but goes on talking
                p.channel.pause_reading()
                for i in range(1, 9):
                    await asyncio.sleep(0.2)
                    p.stdout.write("[still %d]\n" % i)
                p.channel.resume_reading()
            elif word == "exit":
                break
            p.stdout.write("$ ")
        except asyncssh.BreakReceived:
            p.stdout.write("[interrupted]\n$ ")
        except asyncssh.TerminalSizeChanged:
            continue
    p.exit(0)


async def main():
    await asyncssh.create_server(Door, sys.argv[1], 22, server_host_keys=[sys.argv[2]], process_factory=shell)
    print("ready", flush=True)
    await asyncio.Event().wait()

asyncio.run(main())
