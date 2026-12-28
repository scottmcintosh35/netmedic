"""Command line, interactive menu, cheat sheet and shell completion."""
import argparse
import io
import os
import shlex
import signal
import sys

from . import cmd_app, cmd_capture, cmd_history, cmd_link, cmd_path, cmd_transport, diagnose, guide, kernel, summaries, web, workflows
from .core import VERSION, UserError, dump_json, have, is_root, read_file, ui

GROUPS = [("Diagnose", "start here"), ("Link", "cable, switch, ARP, DHCP"), ("Path", "routing, latency, loss, MTU"),
          ("Transport", "ports, firewalls, TCP, throughput"), ("Application", "DNS, web, TLS, time, SNMP"),
          ("Packets", "capture and analysis"), ("Over time", "intermittent faults, changes, tickets"), ("Help", "")]

CHEAT = {
    "link": [("Interfaces, short", "ip -br link; ip -br addr"), ("Speed, duplex, link", "ethtool eth0"),
             ("NIC error counters", "ethtool -S eth0 | grep -iE 'err|drop|crc'"), ("Kernel link messages", "dmesg -T | grep -iE 'link is|eth|carrier'"),
             ("Watch link changes live", "ip monitor link"), ("Bond status", "cat /proc/net/bonding/bond0"),
             ("VLANs on a bridge", "bridge vlan show"), ("MAC table", "bridge fdb show"), ("Add a VLAN interface", "ip link add link eth0 name eth0.10 type vlan id 10")],
    "ip": [("Add an address", "ip addr add 192.0.2.10/24 dev eth0"), ("Set the default route", "ip route replace default via 192.0.2.1"),
           ("Which route is used?", "ip route get 8.8.8.8"), ("Policy routing", "ip rule; ip route show table all"),
           ("Clear one ARP entry", "ip neigh del 192.0.2.1 dev eth0"), ("Renew DHCP", "networkctl renew eth0   |   nmcli dev reapply eth0   |   dhclient -r && dhclient")],
    "dns": [("What is in use", "resolvectl status; cat /etc/resolv.conf"), ("Clear the cache", "resolvectl flush-caches"),
            ("Ask one server", "dig @1.1.1.1 example.com"), ("Follow the delegation", "dig +trace example.com"), ("As applications see it", "getent hosts example.com")],
    "sockets": [("Who listens", "ss -tulpn"), ("TCP details per connection", "ss -tin dst 192.0.2.1"), ("Count by state", "ss -s"), ("Which process", "lsof -i :443")],
    "capture": [("Everything but my SSH", "tcpdump -ni eth0 not port 22"), ("Save for Wireshark", "tcpdump -ni eth0 -w out.pcap -C 100 -W 5"),
                ("SYNs only", "tcpdump -ni any 'tcp[tcpflags] & tcp-syn != 0'"), ("VLAN tags", "tcpdump -nei eth0 vlan"), ("DHCP", "tcpdump -ni eth0 port 67 or port 68")],
    "firewall": [("nftables with counters", "nft list ruleset"), ("iptables with counters", "iptables -vnL --line-numbers; iptables -t nat -vnL"),
                 ("Trace a packet (nft)", "nft add rule inet filter input meta nftrace set 1; nft monitor trace"), ("Tracked connections", "conntrack -L; conntrack -S"),
                 ("firewalld / ufw", "firewall-cmd --list-all   |   ufw status verbose")],
    "wifi": [("Signal and rate", "iw dev wlan0 link"), ("Scan", "iw dev wlan0 scan | grep -E 'SSID|signal|freq'"), ("Channels in use", "nmcli dev wifi list")],
    "performance": [("Bandwidth", "iperf3 -s   |   iperf3 -c HOST -P 4 -R"), ("Simulate loss (lab only)", "tc qdisc add dev eth0 root netem delay 50ms loss 1%"),
                    ("Remove it", "tc qdisc del dev eth0 root"), ("Queue drops", "tc -s qdisc show dev eth0"), ("Interrupt/CPU limits", "mpstat -P ALL 1; cat /proc/net/softnet_stat")],
    "namespaces": [("List", "ip netns; lsns -t net"), ("Run inside one", "ip netns exec NAME ip addr"), ("Inside a container", "nsenter -t PID -n ip addr"), ("netmedic inside one", "netmedic --netns NAME doctor")],
}

TOOLS = [("ip", "iproute2", "iproute"), ("ethtool", "ethtool", "ethtool"), ("tcpdump", "tcpdump", "tcpdump"), ("tshark", "tshark", "wireshark-cli"),
         ("mtr", "mtr-tiny", "mtr"), ("dig", "bind9-dnsutils", "bind-utils"), ("nmap", "nmap", "nmap"), ("iperf3", "iperf3", "iperf3"),
         ("nft", "nftables", "nftables"), ("conntrack", "conntrack", "conntrack-tools"), ("lldpctl", "lldpd", "lldpd"), ("iw", "iw", "iw"),
         ("snmpwalk", "snmp", "net-snmp-utils"), ("socat", "socat", "socat"), ("lsof", "lsof", "lsof")]


def cmd_cheat(args):
    if args.topic and args.topic not in CHEAT:
        raise UserError("topics: " + " ".join(CHEAT))
    for topic in [args.topic] if args.topic else CHEAT:
        ui.head(topic)
        width = max(len(d) for d, _ in CHEAT[topic])
        for d, c in CHEAT[topic]:
            ui.raw("  %s  %s" % (ui.paint(d.ljust(width), "dim"), c))
    return {k: [{"purpose": d, "command": c} for d, c in v] for k, v in CHEAT.items() if not args.topic or k == args.topic}, 0


def cmd_tools(args):
    """netmedic needs none of these; they are what a specialist reaches for next."""
    release = read_file("/etc/os-release", "") or ""
    rpm = any(x in release.lower() for x in ("rhel", "fedora", "centos", "suse"))
    rows = [(t, have(t), r if rpm else d) for t, d, r in TOOLS]
    ui.head("Other tools on this host (netmedic itself needs none of them)")
    ui.table(["TOOL", "STATUS"], [[t, (p, "ok") if p else ("not installed", "dim")] for t, p, _ in rows])
    missing = [pkg for _, p, pkg in rows if not p]
    if missing:
        manager = "zypper install" if "suse" in release.lower() else "dnf install" if rpm else "apk add" if "alpine" in release.lower() else "pacman -S" if "arch" in release.lower().split("id=")[-1][:12] else "apt install"
        ui.item("info", "to install the rest: sudo %s %s" % (manager, " ".join(missing)), None)
    return [{"tool": t, "path": p, "package": pkg} for t, p, pkg in rows], 0


def cmd_completion(args):
    parser, commands = build_parser()
    ui.raw("# Load with:  source <(netmedic completion)")
    ui.raw("_netmedic() {\n  local cur=${COMP_WORDS[COMP_CWORD]} cmd= w\n  for w in \"${COMP_WORDS[@]:1:COMP_CWORD-1}\"; do\n"
           "    [[ $w != -* ]] && { cmd=$w; break; }\n  done\n  case $cmd in")
    for name, c in commands.items():
        opts = " ".join(o for a in c["parser"]._actions for o in a.option_strings if o.startswith("--"))
        ui.raw("    %s) COMPREPLY=($(compgen -W '%s' -- \"$cur\"));;" % (name, opts))
    ui.raw("    *) COMPREPLY=($(compgen -W '%s' -- \"$cur\"));;\n  esac\n  [[ ${#COMPREPLY[@]} -eq 0 ]] && COMPREPLY=($(compgen -f -- \"$cur\"))\n}\n"
           "complete -F _netmedic netmedic" % " ".join(commands))
    return {}, 0


class Formatter(guide.Formatter):
    def __init__(self, prog):
        super().__init__(prog, max_help_position=30, width=min(110, max(70, int(os.environ.get("COLUMNS") or 100))))


def build_parser():
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("-j", "--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output")
    shared.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS, help="plain text")
    shared.add_argument("--netns", metavar="NAME", default=argparse.SUPPRESS, help="run inside this network namespace (root)")
    parser = argparse.ArgumentParser(prog="netmedic", parents=[shared], formatter_class=Formatter, add_help=False)
    parser.add_argument("-h", "--help", action="store_true")
    parser.add_argument("-V", "--version", action="version", version="netmedic " + VERSION)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    commands = {}

    def add(name, group, text, func):
        p = sub.add_parser(name, help=text, description=text[0].upper() + text[1:] + ("" if text.endswith("?") else ".") + "\n\n" + guide.GUIDE[name]["about"],
                           epilog=guide.epilog(name), parents=[shared], formatter_class=Formatter)
        p.set_defaults(func=func)
        commands[name] = {"group": group, "help": text, "parser": p}
        return p
    for module in (diagnose, workflows, cmd_link, cmd_path, cmd_transport, cmd_app, cmd_capture, cmd_history, summaries):
        module.register(add)
    p = add("cheat", "Help", "the standard Linux commands for each topic", cmd_cheat)
    p.add_argument("topic", nargs="?", help=" ".join(CHEAT))
    web.register(add)
    add("tools", "Help", "which other network tools are installed here", cmd_tools)
    add("completion", "Help", "print bash completion", cmd_completion)
    for name, c in commands.items():
        guide.explain_options(name, c["parser"])
    return parser, commands


def show_help(commands):
    ui.raw("netmedic %s: Linux network troubleshooting in one file\n" % VERSION)
    ui.raw("Usage: netmedic COMMAND [options]      netmedic COMMAND -h for details")
    for group, note in GROUPS:
        ui.raw("\n%s%s" % (ui.paint(group, "bold"), ui.paint("  " + note, "dim") if note else ""))
        for name, c in commands.items():
            if c["group"] == group:
                ui.raw("  %-11s %s" % (name, c["help"]))
    ui.raw("\nEvery command takes --json. Exit codes: 0 fine, 1 problem found, 2 could not run.")
    ui.raw("Not sure where to begin?  netmedic doctor   or   netmedic check HOST:PORT")


MENU = [("My network is broken or slow", "doctor", None), ("Guided tests by problem", "solve", None), ("I can't reach a host, port or URL", "check", "Host, host:port or URL"),
        ("Name lookups fail", "dns", "Name to look up"), ("Find where loss or delay starts", "mtr", "Host"),
        ("Is a port open?", "port", "Host:port"), ("Who is on my subnet?", "sweep", None),
        ("Large transfers hang (MTU)", "mtu", "Host"), ("Check a certificate", "tls", "Host"),
        ("Interfaces and errors", "links", None), ("Listening services and connections", "sockets", None),
        ("Catch an intermittent fault", "monitor", None), ("What changed since my snapshot?", "diff", None),
        ("Make a report for a ticket", "report", None), ("Show every command", "help", None)]


def menu(commands):
    """Shown when netmedic is started with no arguments on a terminal."""
    while True:
        ui.head("netmedic %s: what is the problem?" % VERSION)
        for i, (label, cmd, _) in enumerate(MENU, 1):
            ui.raw("  %2d  %s  %s" % (i, label.ljust(36), ui.paint(cmd, "dim")))
        ui.raw("   q  Quit")
        try:
            choice = input("\nNumber, or a command with its options: ").strip()
            if choice in ("q", "quit", "exit"):
                return 0
            if choice.isdigit() and 1 <= int(choice) <= len(MENU):
                _, cmd, question = MENU[int(choice) - 1]
                argv = [cmd]
                if question:
                    answer = input(question + ": ").strip()
                    if not answer:
                        continue
                    argv += shlex.split(answer)
            elif choice:
                argv = shlex.split(choice)
            else:
                continue
        except (EOFError, KeyboardInterrupt):
            ui.raw()
            return 0
        except ValueError as e:
            ui.item("bad", str(e))
            continue
        if argv[0] == "help":
            show_help(commands)
        else:
            main(argv)


def normalise(argv):
    """Accept dig-style `@server` for the dns command."""
    if "dns" in argv:
        return ["--server=" + a[1:] if a.startswith("@") and len(a) > 1 else a for a in argv]
    return argv


def run_command(argv):
    """Run one command and return (its printed text, exit code, its data). Used by `report`."""
    parser, commands = build_parser()
    args = guide.parse(parser, argv, commands)
    args.json = False
    saved = (ui.stream, ui.color, ui.quiet)
    ui.stream, ui.color, ui.quiet = io.StringIO(), False, False
    try:
        try:
            data, code = args.func(args)
        except (UserError, OSError) as e:
            ui.line("not available: %s" % e)
            data, code = None, 2
        return ui.stream.getvalue(), code, data
    finally:
        ui.stream, ui.color, ui.quiet = saved


def main(argv=None):
    if argv is None and "NETMEDIC_ASKPASS" in os.environ:          # started by ssh, for a login of the Live Terminal
        from .sshclient import askpass
        return askpass(sys.argv)
    argv = normalise(sys.argv[1:] if argv is None else argv)
    parser, commands = build_parser()
    try:
        args = guide.parse(parser, argv, commands)
    except SystemExit as e:
        return e.code or 0
    args.json = getattr(args, "json", False)
    ui.setup(not getattr(args, "no_color", False), args.json)
    ui.events = os.environ.get("NETMEDIC_EVENTS") == "1" and not args.json
    if ui.events:                                    # a service manager may have left SIGINT ignored
        signal.signal(signal.SIGINT, signal.default_int_handler)
    netns = getattr(args, "netns", None)
    if netns and os.environ.get("_NETMEDIC_NETNS") != netns:
        return _enter_netns(netns, argv)
    if args.help or not args.command:
        if not args.help and sys.stdin.isatty() and sys.stdout.isatty():
            return menu(commands)
        show_help(commands)
        return 0
    try:
        data, code = args.func(args)
        if args.json:
            print(dump_json(data))
        return code
    except (UserError, PermissionError, kernel.Blocked) as e:
        text = "permission denied; re-run with sudo" if isinstance(e, PermissionError) else str(e)
        if args.json:
            print(dump_json({"error": text}))
        elif ui.events:
            ui.item("bad", text[:1].upper() + text[1:])
        else:
            sys.stderr.write("netmedic: %s\n" % text)
        return 2
    except KeyboardInterrupt:
        sys.stderr.write("\n")
        return 130
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
        return 0
    except OSError as e:
        sys.stderr.write("netmedic: %s\n" % (e.strerror or e))
        return 2


def _enter_netns(name, argv):
    ip = have("ip")
    if not is_root() or not ip:
        sys.stderr.write("netmedic: --netns needs root and the `ip` program\n")
        return 2
    script = [os.path.abspath(sys.argv[0])]
    if script[0].endswith("__main__.py"):          # started as python3 -m netmedic
        script = ["-m", "netmedic"]
    os.environ["_NETMEDIC_NETNS"] = name
    os.execv(ip, [ip, "netns", "exec", name, sys.executable] + script + argv)
