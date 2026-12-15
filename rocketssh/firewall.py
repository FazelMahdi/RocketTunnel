#!/usr/bin/env python3
"""Root helper: redirect this machine's TCP through RocketSSH, except root's own sockets.

Started with pkexec. Prints READY and stays up until it is signalled.
"""

import argparse
import os
import select
import signal
import socket
import subprocess
import sys
import threading

CHAIN = "ROCKETSSH"
_CLEANUP = []


def run(cmd):
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def stop_rules():
    while _CLEANUP:
        run(_CLEANUP.pop())
    run(["iptables", "-t", "nat", "-D", "OUTPUT", "-p", "tcp", "-j", CHAIN])
    run(["iptables", "-t", "nat", "-F", CHAIN])
    run(["iptables", "-t", "nat", "-X", CHAIN])
    run(["ip6tables", "-D", "OUTPUT", "-p", "tcp", "-j", CHAIN])
    run(["ip6tables", "-F", CHAIN])
    run(["ip6tables", "-X", CHAIN])


def start_rules(tproxy_port, server_ip, redirect_ip):
    stop_rules()
    subprocess.check_call(["iptables", "-t", "nat", "-N", CHAIN])
    subprocess.check_call(["iptables", "-t", "nat", "-A", CHAIN, "-d", server_ip, "-j", "RETURN"])
    subprocess.check_call(["iptables", "-t", "nat", "-A", CHAIN, "-d", "127.0.0.0/8", "-j", "RETURN"])
    subprocess.check_call(["iptables", "-t", "nat", "-A", CHAIN, "-d", redirect_ip, "-j", "RETURN"])
    subprocess.check_call(["iptables", "-t", "nat", "-A", CHAIN, "-m", "owner", "--uid-owner", "0", "-j", "RETURN"])
    # REDIRECT rewrites the destination to 127.0.0.1. On this machine outbound
    # traffic uses a tunnel address, and the handshake back from 127.0.0.1
    # never completes. Send it to that local address instead.
    if redirect_ip == "127.0.0.1":
        subprocess.check_call([
            "iptables", "-t", "nat", "-A", CHAIN, "-p", "tcp",
            "-j", "REDIRECT", "--to-ports", str(tproxy_port),
        ])
    else:
        subprocess.check_call([
            "iptables", "-t", "nat", "-A", CHAIN, "-p", "tcp",
            "-j", "DNAT", "--to-destination", f"{redirect_ip}:{tproxy_port}",
        ])
        guard = [
            "iptables", "-I", "INPUT", "1", "-p", "tcp",
            "--dport", str(tproxy_port), "!", "-i", "lo", "-j", "DROP",
        ]
        subprocess.check_call(guard)
        _CLEANUP.append(["iptables", "-D", "INPUT", "-p", "tcp", "--dport", str(tproxy_port), "!", "-i", "lo", "-j", "DROP"])
    subprocess.check_call(["iptables", "-t", "nat", "-I", "OUTPUT", "1", "-p", "tcp", "-j", CHAIN])
    subprocess.check_call(["ip6tables", "-N", CHAIN])
    subprocess.check_call(["ip6tables", "-A", CHAIN, "-o", "lo", "-j", "RETURN"])
    subprocess.check_call(["ip6tables", "-A", CHAIN, "-p", "tcp", "-j", "REJECT", "--reject-with", "tcp-reset"])
    subprocess.check_call(["ip6tables", "-I", "OUTPUT", "1", "-p", "tcp", "-j", CHAIN])


def splice(left, right):
    pair = [left, right]
    try:
        while True:
            readable, _, _ = select.select(pair, [], [], 120)
            if not readable:
                return
            for sock in readable:
                other = right if sock is left else left
                try:
                    chunk = sock.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                try:
                    other.sendall(chunk)
                except OSError:
                    return
    finally:
        for sock in (left, right):
            try:
                sock.close()
            except OSError:
                pass


def handle_direct(client):
    remote = None
    try:
        client.settimeout(10)
        line = b""
        while b"\n" not in line and len(line) < 80:
            chunk = client.recv(80 - len(line))
            if not chunk:
                return
            line += chunk
        ip, port_s = line.split(b"\n", 1)[0].decode("ascii").split()
        socket.inet_aton(ip)
        port = int(port_s)
        if not (1 <= port <= 65535):
            raise ValueError("port")
        remote = socket.create_connection((ip, port), timeout=20)
        client.sendall(b"OK\n")
        client.settimeout(None)
        remote.settimeout(None)
        splice(client, remote)
        remote = None
    except Exception:
        try:
            client.sendall(b"ERR\n")
        except OSError:
            pass
    finally:
        for sock in (client, remote):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass


def serve_control(port, stop_event):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    sock.listen(1)
    sock.settimeout(0.4)
    try:
        while not stop_event.is_set():
            try:
                client, _addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                data = client.recv(16)
            finally:
                client.close()
            if data.startswith(b"STOP"):
                stop_event.set()
                return
    finally:
        sock.close()


def serve_direct(port, stop_event):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    sock.listen(64)
    sock.settimeout(0.4)
    try:
        while not stop_event.is_set():
            try:
                client, _addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=handle_direct, args=(client,), daemon=True).start()
    finally:
        sock.close()


def main():
    if os.geteuid() != 0:
        print("RocketSSH routing must run as root.", file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser()
    parser.add_argument("--tproxy", type=int, required=True)
    parser.add_argument("--direct", type=int, required=True)
    parser.add_argument("--control", type=int, required=True)
    parser.add_argument("--server", required=True)
    parser.add_argument("--redirect-ip", required=True)
    args = parser.parse_args()
    socket.inet_aton(args.server)
    socket.inet_aton(args.redirect_ip)
    stop_event = threading.Event()

    def shutdown(signum, _frame):
        stop_event.set()
        stop_rules()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        start_rules(args.tproxy, args.server, args.redirect_ip)
    except subprocess.CalledProcessError as exc:
        stop_rules()
        print(f"Could not install firewall rules: {exc}", file=sys.stderr)
        return 1
    threading.Thread(target=serve_direct, args=(args.direct, stop_event), daemon=True).start()
    threading.Thread(target=serve_control, args=(args.control, stop_event), daemon=True).start()
    print("READY", flush=True)
    stop_event.wait()
    stop_rules()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        stop_rules()
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
