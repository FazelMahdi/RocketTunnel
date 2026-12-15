#!/usr/bin/env python3
"""RocketSSH — glass-style tray switch for an SSH internet proxy."""

import base64
import fcntl
import json
import os
import re
import select
import signal
import socket
import struct
import subprocess
import threading
import urllib.parse
import zlib
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import AyatanaAppIndicator3, GLib, Gtk

APP_DIR = Path.home() / ".config" / "rocketssh"
SETTINGS = APP_DIR / "settings.json"
PROFILE = APP_DIR / "profile.json"
PROXY_BACKUP = APP_DIR / "proxy-backup.json"
CURSOR_SETTINGS = Path.home() / ".config" / "Cursor" / "User" / "settings.json"
CURSOR_BACKUP = APP_DIR / "cursor-backup.json"
PROXY_ENV = APP_DIR / "proxy.env"
SHELL_MARK = "# rocketssh-proxy"
SECRET = APP_DIR / "secret"
ASKPASS = APP_DIR / "askpass.py"
SSH_LOG = APP_DIR / "ssh.log"
BASE = Path(__file__).resolve().parent
ICON_OFF = BASE / "icons" / "rocketssh-off.png"
ICON_ON = BASE / "icons" / "rocketssh-on.png"
SOCKS_PORT_START = 1080
HTTP_PORT_START = 8123
TPROXY_PORT_START = 21580
DIRECT_PORT_START = 21680
DEFAULT_BYPASS = """^localhost$
^127\\.
^10\\.
^192\\.168\\.
^172\\.(1[6-9]|2[0-9]|3[0-1])\\.
"""

PROXY_KEYS = (
    ("org.gnome.system.proxy", "mode"),
    ("org.gnome.system.proxy", "use-same-proxy"),
    ("org.gnome.system.proxy.http", "host"),
    ("org.gnome.system.proxy.http", "port"),
    ("org.gnome.system.proxy.https", "host"),
    ("org.gnome.system.proxy.https", "port"),
    ("org.gnome.system.proxy.ftp", "host"),
    ("org.gnome.system.proxy.ftp", "port"),
    ("org.gnome.system.proxy.socks", "host"),
    ("org.gnome.system.proxy.socks", "port"),
)

ASKPASS_SRC = """#!/usr/bin/env python3
import pathlib, sys
sys.stdout.write(pathlib.Path.home().joinpath(".config", "rocketssh", "secret").read_text())
"""

CSS = b"""
.rocket-window {
  background-color: #e7e7ec;
}
.rocket-glass {
  background-color: rgba(255, 255, 255, 0.88);
  border-radius: 30px;
  border: 1px solid rgba(255, 255, 255, 0.98);
  margin: 14px;
  box-shadow: 0 18px 40px rgba(0, 0, 0, 0.08);
}
label.rocket-title {
  color: #1d1d1f;
  font-size: 20px;
  font-weight: 700;
}
label.rocket-muted {
  color: rgba(60, 60, 67, 0.72);
  font-size: 13px;
}
label.rocket-ping {
  color: #1d1d1f;
  font-size: 28px;
  font-weight: 700;
}
label.rocket-error {
  color: #b42318;
  font-size: 12px;
}
button.rocket-power {
  border-radius: 999px;
  padding: 0;
  margin: 0;
  font-size: 34px;
  font-weight: 700;
  color: #1d1d1f;
  background-image: none;
  background-color: rgba(255, 255, 255, 0.88);
  border: 1px solid rgba(255, 255, 255, 0.98);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 1),
              0 0 0 10px rgba(255, 255, 255, 0.28),
              0 16px 40px rgba(0, 0, 0, 0.10);
}
button.rocket-power:hover {
  background-color: rgba(255, 255, 255, 0.98);
}
button.rocket-power.on {
  color: white;
  background-color: #30d158;
  border-color: rgba(255, 255, 255, 0.7);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.55),
              0 0 0 10px rgba(48, 209, 88, 0.18),
              0 0 42px rgba(48, 209, 88, 0.45);
}
.rocket-track {
  background-color: rgba(120, 120, 128, 0.16);
  border-radius: 16px;
  padding: 3px;
}
button.rocket-seg {
  background-image: none;
  background-color: transparent;
  border: none;
  box-shadow: none;
  color: rgba(60, 60, 67, 0.78);
  border-radius: 13px;
  padding: 8px 10px;
  font-size: 13px;
  font-weight: 600;
}
button.rocket-seg:hover {
  background-color: rgba(255, 255, 255, 0.35);
}
button.rocket-seg.on {
  background-color: rgba(255, 255, 255, 0.92);
  color: #1d1d1f;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08), inset 0 1px 0 white;
}
button.rocket-text {
  background-image: none;
  background-color: transparent;
  border: none;
  box-shadow: none;
  color: rgba(60, 60, 67, 0.7);
  font-size: 12px;
  padding: 4px 8px;
}
button.rocket-text:hover {
  color: #1d1d1f;
}
entry.rocket-link {
  background-image: none;
  background-color: rgba(255, 255, 255, 0.72);
  color: #1d1d1f;
  border-radius: 12px;
  border: 1px solid rgba(0, 0, 0, 0.06);
  padding: 8px 10px;
  caret-color: #1d1d1f;
}
textview.rocket-bypass,
textview.rocket-bypass text {
  background-color: #f3f3f5;
  color: #1d1d1f;
  caret-color: #1d1d1f;
}
button.rocket-save {
  background-image: none;
  background-color: #1d1d1f;
  color: white;
  border: none;
  border-radius: 12px;
  padding: 8px 14px;
  font-weight: 600;
}
"""

_lock_fp = None


def port_is_free(port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False


def pick_port(start, avoid=()):
    for port in range(start, start + 30):
        if port not in avoid and port_is_free(port):
            return port
    return None


def _read_exact(sock, size):
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise OSError("short read")
        data += chunk
    return data


class LocalGateway:
    """HTTP proxy in front of the SSH SOCKS port.

    Browsers send the site name here. The name is forwarded through SSH,
    so DNS happens on the server. That is what lets sites such as YouTube open.
    """

    def __init__(self, socks_port, http_port):
        self.socks_port = socks_port
        self.http_port = http_port
        self.stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", http_port))
        self.sock.listen(64)
        self.sock.settimeout(0.4)
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        try:
            self.sock.close()
        except OSError:
            pass

    def _accept_loop(self):
        while not self.stop.is_set():
            try:
                client, _addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _socks_connect(self, host, port):
        remote = socket.create_connection(("127.0.0.1", self.socks_port), timeout=20)
        remote.sendall(b"\x05\x01\x00")
        if _read_exact(remote, 2) != b"\x05\x00":
            remote.close()
            raise OSError("SOCKS authentication was refused")
        host_bytes = host.encode("idna")
        if len(host_bytes) > 255:
            remote.close()
            raise OSError("host name is too long")
        request = b"\x05\x01\x00\x03" + bytes([len(host_bytes)]) + host_bytes + int(port).to_bytes(2, "big")
        remote.sendall(request)
        header = _read_exact(remote, 4)
        if header[1] != 0:
            remote.close()
            raise OSError(f"SOCKS connect failed ({header[1]})")
        atyp = header[3]
        if atyp == 1:
            _read_exact(remote, 4)
        elif atyp == 3:
            _read_exact(remote, _read_exact(remote, 1)[0])
        elif atyp == 4:
            _read_exact(remote, 16)
        _read_exact(remote, 2)
        return remote

    def _handle(self, client):
        remote = None
        try:
            client.settimeout(20)
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 65536:
                chunk = client.recv(4096)
                if not chunk:
                    return
                data += chunk
            head, rest = data.split(b"\r\n\r\n", 1)
            lines = head.split(b"\r\n")
            method, target, version = lines[0].decode("latin1", "replace").split(" ", 2)
            if method.upper() == "CONNECT":
                host, port = self._split_host_port(target, 443)
                remote = self._socks_connect(host, port)
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if rest:
                    remote.sendall(rest)
            else:
                host, port, path = self._parse_http_target(target, lines)
                remote = self._socks_connect(host, port)
                rebuilt = f"{method} {path} {version}\r\n".encode("latin1")
                rebuilt += b"\r\n".join(lines[1:]) + b"\r\n\r\n" + rest
                remote.sendall(rebuilt)
            client.settimeout(None)
            remote.settimeout(None)
            self._relay(client, remote)
            remote = None
        except Exception:
            pass
        finally:
            for sock in (client, remote):
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

    def _split_host_port(self, target, default_port):
        if target.startswith("["):
            host, _, port = target[1:].rpartition("]:")
            return host, int(port or default_port)
        if ":" in target:
            host, port = target.rsplit(":", 1)
            return host, int(port)
        return target, default_port

    def _parse_http_target(self, target, lines):
        parsed = urllib.parse.urlsplit(target)
        host = parsed.hostname
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        if not host:
            for line in lines[1:]:
                if line.lower().startswith(b"host:"):
                    host, port = self._split_host_port(line.split(b":", 1)[1].strip().decode("latin1"), 80)
                    break
        if not host:
            raise OSError("HTTP request has no host")
        return host, port, path

    def _relay(self, left, right):
        pair = [left, right]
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


def unpack(buf):
    i = 0

    def read(n):
        nonlocal i
        part = buf[i : i + n]
        if len(part) != n:
            raise ValueError("Profile is incomplete")
        i += n
        return part

    def one():
        nonlocal i
        b = buf[i]
        i += 1
        if b <= 0x7F:
            return b
        if b >= 0xE0:
            return b - 256
        if 0xA0 <= b <= 0xBF:
            return read(b & 0x1F).decode()
        if 0x80 <= b <= 0x8F:
            return {one(): one() for _ in range(b & 0x0F)}
        if 0x90 <= b <= 0x9F:
            return [one() for _ in range(b & 0x0F)]
        if b == 0xC0:
            return None
        if b == 0xC2:
            return False
        if b == 0xC3:
            return True
        if b == 0xCC:
            return read(1)[0]
        if b == 0xCD:
            return int.from_bytes(read(2), "big")
        if b == 0xCE:
            return int.from_bytes(read(4), "big")
        if b == 0xCF:
            return int.from_bytes(read(8), "big")
        if b == 0xD0:
            return int.from_bytes(read(1), "big", signed=True)
        if b == 0xD1:
            return int.from_bytes(read(2), "big", signed=True)
        if b == 0xD2:
            return int.from_bytes(read(4), "big", signed=True)
        if b == 0xD3:
            return int.from_bytes(read(8), "big", signed=True)
        if b == 0xD9:
            return read(read(1)[0]).decode()
        if b == 0xDA:
            return read(int.from_bytes(read(2), "big")).decode()
        if b == 0xDB:
            return read(int.from_bytes(read(4), "big")).decode()
        if b == 0xDC:
            return [one() for _ in range(int.from_bytes(read(2), "big"))]
        if b == 0xDD:
            return [one() for _ in range(int.from_bytes(read(4), "big"))]
        if b == 0xDE:
            return {one(): one() for _ in range(int.from_bytes(read(2), "big"))}
        if b == 0xDF:
            return {one(): one() for _ in range(int.from_bytes(read(4), "big"))}
        raise ValueError("Unrecognized link format")

    value = one()
    if i != len(buf):
        raise ValueError("Unexpected extra data in profile")
    return value


def decode_link(url):
    token = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1])
    raw = base64.b64decode(token)
    payload = zlib.decompress(raw[2:] if raw.startswith(b"\x05\x00") else raw)
    data = unpack(payload)
    if isinstance(data, list):
        if len(data) != 1:
            raise ValueError("Profile is empty")
        data = data[0]
    profile = {
        "proto": str(data["0"]),
        "name": str(data["1"]),
        "host": str(data["2"]),
        "port": int(data["3"]),
        "username": str(data["4"]),
        "password": str(data["5"]),
    }
    if profile["proto"] != "ssh_direct":
        raise ValueError("This link is not an SSH profile")
    if not profile["host"] or not profile["username"] or not profile["password"]:
        raise ValueError("Server details are incomplete")
    if not (1 <= profile["port"] <= 65535):
        raise ValueError("Invalid server port")
    return profile


def load_profile():
    try:
        data = json.loads(PROFILE.read_text())
    except Exception:
        return None
    try:
        port = int(data.get("port", 0))
    except (TypeError, ValueError):
        return None
    host = str(data.get("host", "")).strip()
    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    if not host or not username or not password or not (1 <= port <= 65535):
        return None
    return {
        "name": str(data.get("name") or username),
        "host": host,
        "port": port,
        "username": username,
        "password": password,
    }


def save_profile(profile):
    APP_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(APP_DIR, 0o700)
    stored = {
        "name": profile["name"],
        "host": profile["host"],
        "port": profile["port"],
        "username": profile["username"],
        "password": profile["password"],
    }
    PROFILE.write_text(json.dumps(stored, indent=2) + "\n")
    os.chmod(PROFILE, 0o600)


def gget(schema, key):
    out = subprocess.run(
        ["gsettings", "get", schema, key],
        check=True,
        capture_output=True,
        text=True,
    )
    return out.stdout.strip()


def gset(schema, key, value):
    subprocess.run(["gsettings", "set", schema, key, value], check=True)


def acquire_lock():
    global _lock_fp
    APP_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(APP_DIR, 0o700)
    _lock_fp = open(APP_DIR / "app.lock", "a+")
    try:
        fcntl.flock(_lock_fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    _lock_fp.seek(0)
    _lock_fp.truncate()
    _lock_fp.write(str(os.getpid()))
    _lock_fp.flush()
    return True


def compile_bypass(text):
    patterns = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            patterns.append(re.compile(line, re.IGNORECASE))
        except re.error as exc:
            return None, f"Bypass line {number}: {exc}"
    return patterns, None


class PatternBox:
    def __init__(self):
        self._lock = threading.Lock()
        self._patterns = []

    def set(self, patterns):
        with self._lock:
            self._patterns = list(patterns)

    def hit(self, *names):
        with self._lock:
            patterns = list(self._patterns)
        for name in names:
            if not name:
                continue
            for pattern in patterns:
                if pattern.search(name):
                    return True
        return False


def parse_sni(data):
    if len(data) < 43 or data[0] != 22 or data[5] != 1:
        return None
    pos = 43
    if pos >= len(data):
        return None
    pos += 1 + data[pos]
    if pos + 2 > len(data):
        return None
    pos += 2 + int.from_bytes(data[pos:pos + 2], "big")
    if pos >= len(data):
        return None
    pos += 1 + data[pos]
    if pos + 2 > len(data):
        return None
    ext_len = int.from_bytes(data[pos:pos + 2], "big")
    pos += 2
    end = min(len(data), pos + ext_len)
    while pos + 4 <= end:
        etype = int.from_bytes(data[pos:pos + 2], "big")
        elen = int.from_bytes(data[pos + 2:pos + 4], "big")
        pos += 4
        if pos + elen > len(data):
            return None
        if etype == 0 and elen >= 5:
            name_len = int.from_bytes(data[pos + 3:pos + 5], "big")
            name = data[pos + 5:pos + 5 + name_len]
            if name:
                return name.decode("ascii", "ignore")
        pos += elen
    return None


def parse_http_host(data):
    method = data.split(b" ", 1)[0]
    if method not in (b"GET", b"POST", b"HEAD", b"PUT", b"DELETE", b"PATCH", b"OPTIONS", b"CONNECT"):
        return None
    head = data.split(b"\r\n\r\n", 1)[0]
    for line in head.split(b"\r\n")[1:]:
        if line.lower().startswith(b"host:"):
            value = line.split(b":", 1)[1].strip().decode("latin1", "ignore")
            return value.split(":")[0].strip("[]")
    return None


def outbound_ip():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("1.1.1.1", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def original_destination(conn):
    data = conn.getsockopt(socket.SOL_IP, 80, 16)
    _family, port, raw_ip = struct.unpack("!HH4s", data[:8])
    return socket.inet_ntoa(raw_ip), port


def open_direct(direct_port, ip, dest_port):
    sock = socket.create_connection(("127.0.0.1", direct_port), timeout=20)
    sock.sendall(f"{ip} {dest_port}\n".encode("ascii"))
    reply = b""
    while b"\n" not in reply and len(reply) < 8:
        chunk = sock.recv(8 - len(reply))
        if not chunk:
            break
        reply += chunk
    if reply.startswith(b"OK"):
        return sock
    sock.close()
    raise OSError("direct connection was refused")


def open_socks(socks_port, host, port, use_ip=False):
    remote = socket.create_connection(("127.0.0.1", socks_port), timeout=20)
    remote.sendall(b"\x05\x01\x00")
    if _read_exact(remote, 2) != b"\x05\x00":
        remote.close()
        raise OSError("SOCKS authentication was refused")
    if use_ip:
        request = b"\x05\x01\x00\x01" + socket.inet_aton(host) + int(port).to_bytes(2, "big")
    else:
        host_bytes = host.encode("idna")
        request = b"\x05\x01\x00\x03" + bytes([len(host_bytes)]) + host_bytes + int(port).to_bytes(2, "big")
    remote.sendall(request)
    header = _read_exact(remote, 4)
    if header[1] != 0:
        remote.close()
        raise OSError(f"SOCKS connect failed ({header[1]})")
    atyp = header[3]
    if atyp == 1:
        _read_exact(remote, 4)
    elif atyp == 3:
        _read_exact(remote, _read_exact(remote, 1)[0])
    elif atyp == 4:
        _read_exact(remote, 16)
    _read_exact(remote, 2)
    return remote


class SystemCapture:
    """Accepts TCP that iptables redirected from the whole machine."""

    def __init__(self, listen_port, socks_port, direct_port, patterns, bind_host):
        self.listen_port = listen_port
        self.socks_port = socks_port
        self.direct_port = direct_port
        self.patterns = patterns
        self.stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((bind_host, listen_port))
        self.sock.listen(128)
        self.sock.settimeout(0.4)
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        try:
            self.sock.close()
        except OSError:
            pass

    def _accept_loop(self):
        while not self.stop.is_set():
            try:
                client, _addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _handle(self, client):
        remote = None
        try:
            client.settimeout(2)
            data = b""
            while len(data) < 8192:
                try:
                    chunk = client.recv(8192 - len(data))
                except socket.timeout:
                    break
                if not chunk:
                    break
                data += chunk
                if parse_sni(data) or parse_http_host(data):
                    break
            ip, port = original_destination(client)
            host = parse_sni(data) or parse_http_host(data)
            if self.patterns.hit(host, ip):
                remote = open_direct(self.direct_port, ip, port)
            elif host:
                remote = open_socks(self.socks_port, host, port, use_ip=False)
            else:
                remote = open_socks(self.socks_port, ip, port, use_ip=True)
            if data:
                remote.sendall(data)
            client.settimeout(None)
            remote.settimeout(None)
            pair = [client, remote]
            while True:
                readable, _, _ = select.select(pair, [], [], 120)
                if not readable:
                    break
                for sock in readable:
                    other = remote if sock is client else client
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
        except Exception:
            pass
        finally:
            for sock in (client, remote):
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass


class RocketSSH:
    def __init__(self):
        self.proc = None
        self.logf = None
        self.ready = False
        self.error = ""
        self.notice = ""
        self._updating = False
        self._wait_ticks = 0
        self._ping_busy = False
        self.ping_ms = None
        self.socks_port = SOCKS_PORT_START
        self.http_port = HTTP_PORT_START
        self.tproxy_port = None
        self.direct_port = None
        self.control_port = None
        self.gateway = None
        self.capture = None
        self.firewall = None
        self.firewall_pid = None
        self._awaiting_root = False
        self.pattern_box = PatternBox()
        self.window = None
        self.profile = load_profile()
        self.mode, self.bypass_text = self._load_settings()
        self._recover_proxy()
        GLib.set_prgname("rocketssh")
        GLib.set_application_name("RocketSSH")
        self.ind = AyatanaAppIndicator3.Indicator.new(
            "rocketssh",
            str(ICON_OFF),
            AyatanaAppIndicator3.IndicatorCategory.APPLICATION_STATUS,
        )
        self.ind.set_icon_full(str(ICON_OFF), "RocketSSH")
        self.ind.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
        self.ind.set_title("RocketSSH")
        self.refresh_menu()
        self._build_window()
        GLib.timeout_add_seconds(1, self._watch_process)
        GLib.timeout_add_seconds(2, self._ping_tick)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, self._signal_quit)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self._signal_quit)
        if os.environ.get("ROCKETSSH_AUTOCONNECT") == "1" and self.profile:
            GLib.idle_add(self.connect)

    def _load_settings(self):
        mode = "system"
        bypass = DEFAULT_BYPASS
        try:
            saved = json.loads(SETTINGS.read_text())
            if saved.get("mode") in ("system", "empty"):
                mode = saved["mode"]
            if isinstance(saved.get("bypass"), str) and saved["bypass"].strip():
                bypass = saved["bypass"]
        except Exception:
            pass
        return mode, bypass

    def _save_mode(self):
        if hasattr(self, "bypass_buffer"):
            self.bypass_text = self._bypass_text()
        SETTINGS.write_text(json.dumps({"mode": self.mode, "bypass": self.bypass_text}, indent=2) + "\n")
        os.chmod(SETTINGS, 0o600)

    def _bypass_text(self):
        if not hasattr(self, "bypass_buffer"):
            return self.bypass_text
        return self.bypass_buffer.get_text(
            self.bypass_buffer.get_start_iter(),
            self.bypass_buffer.get_end_iter(),
            True,
        )

    def _compiled_bypass(self):
        patterns, error = compile_bypass(self._bypass_text())
        if error:
            return None, error
        self._save_mode()
        self.pattern_box.set(patterns)
        return patterns, None

    def _recover_proxy(self):
        if self.proc is not None:
            return
        if PROXY_BACKUP.exists():
            self.restore_system_proxy()
        self.restore_cursor_proxy()
        self._clear_shell_proxy()

    def _route_active(self):
        return (
            self.firewall is not None
            and self.firewall.poll() is None
            and not self._awaiting_root
        )

    def socks_url(self):
        if self.ready and self._route_active():
            return "System-wide, including the terminal"
        if self.ready and self.gateway is not None and self.mode == "system":
            return f"Chrome and Cursor via http://127.0.0.1:{self.http_port}"
        if self.ready and self.gateway is not None:
            return f"http://127.0.0.1:{self.http_port}    socks5://127.0.0.1:{self.socks_port}"
        return "Turn on for the terminal, Cursor, and other apps"

    def _set_tray_icon(self, on):
        path = ICON_ON if on else ICON_OFF
        self.ind.set_icon_full(str(path), "RocketSSH on" if on else "RocketSSH off")

    def _set_tray_ping(self):
        try:
            if self.ready and self.ping_ms is not None:
                self.ind.set_label(f"{self.ping_ms} ms", "999 ms")
            else:
                self.ind.set_label("", "")
        except Exception:
            pass

    def refresh_menu(self):
        menu = Gtk.Menu()
        running = self._running()
        if self.ready and self.ping_ms is not None:
            status_text = f"On · {self.ping_ms} ms"
        elif self.ready:
            status_text = "On"
        elif running:
            status_text = "Connecting"
        else:
            status_text = "Off"
        status = Gtk.MenuItem(label=f"RocketSSH — {status_text}")
        status.set_sensitive(False)
        menu.append(status)
        menu.append(Gtk.SeparatorMenuItem())

        toggle = Gtk.MenuItem(label="Turn off" if running else "Turn on")
        toggle.connect("activate", lambda *_: self.disconnect() if self._running() else self.connect())
        menu.append(toggle)
        menu.append(Gtk.SeparatorMenuItem())

        system_item = Gtk.RadioMenuItem(label="System-wide")
        empty_item = Gtk.RadioMenuItem(label="Local only", group=system_item)
        system_item.set_active(self.mode == "system")
        empty_item.set_active(self.mode == "empty")
        system_item.connect("toggled", self._on_menu_mode, "system")
        empty_item.connect("toggled", self._on_menu_mode, "empty")
        menu.append(system_item)
        menu.append(empty_item)
        menu.append(Gtk.SeparatorMenuItem())

        show = Gtk.MenuItem(label="Open window")
        show.connect("activate", lambda *_: self.present())
        menu.append(show)
        quit_item = Gtk.MenuItem(label="Quit")
        quit_item.connect("activate", lambda *_: self.quit())
        menu.append(quit_item)
        menu.show_all()
        self.ind.set_menu(menu)

    def _on_menu_mode(self, item, mode):
        if not item.get_active() or mode == self.mode:
            return
        GLib.idle_add(self.set_mode, mode)

    def _apply_css(self, win):
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(
            win.get_screen(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _drag(self, _widget, event):
        if event.button == 1 and self.window is not None:
            self.window.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
        return False

    def _build_window(self):
        win = Gtk.Window(title="RocketSSH")
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_default_size(400, 780)
        win.set_size_request(400, 780)
        win.set_position(Gtk.WindowPosition.CENTER)
        win.get_style_context().add_class("rocket-window")
        if ICON_ON.exists():
            win.set_icon_from_file(str(ICON_ON))
        win.connect("delete-event", self._hide)
        self._apply_css(win)

        glass = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        glass.get_style_context().add_class("rocket-glass")
        glass.set_border_width(26)
        win.add(glass)

        top = Gtk.EventBox()
        top.set_visible_window(False)
        top.connect("button-press-event", self._drag)
        top_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        top.add(top_box)
        title = Gtk.Label(label="RocketSSH")
        title.set_halign(Gtk.Align.CENTER)
        title.set_hexpand(True)
        title.get_style_context().add_class("rocket-title")
        top_box.pack_start(title, True, True, 0)
        close = Gtk.Button(label="Close")
        close.set_relief(Gtk.ReliefStyle.NONE)
        close.get_style_context().add_class("rocket-text")
        close.connect("clicked", lambda *_: self._hide())
        top_box.pack_end(close, False, False, 0)
        glass.pack_start(top, False, False, 0)

        subtitle = Gtk.Label(label="Connect to the internet")
        subtitle.set_halign(Gtk.Align.CENTER)
        subtitle.get_style_context().add_class("rocket-muted")
        glass.pack_start(subtitle, False, False, 6)

        mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        mid.set_valign(Gtk.Align.CENTER)
        mid.set_vexpand(True)
        glass.pack_start(mid, True, True, 0)

        self.button = Gtk.Button(label="Off")
        self.button.set_relief(Gtk.ReliefStyle.NONE)
        self.button.set_size_request(210, 210)
        self.button.set_halign(Gtk.Align.CENTER)
        self.button.get_style_context().add_class("rocket-power")
        self.button.connect("clicked", lambda *_: self.toggle())
        mid.pack_start(self.button, False, False, 0)

        self.ping_label = Gtk.Label(label="")
        self.ping_label.set_halign(Gtk.Align.CENTER)
        self.ping_label.set_size_request(-1, 36)
        self.ping_label.get_style_context().add_class("rocket-ping")
        mid.pack_start(self.ping_label, False, False, 4)

        self.status = Gtk.Label(label="")
        self.status.set_halign(Gtk.Align.CENTER)
        self.status.set_justify(Gtk.Justification.CENTER)
        self.status.set_line_wrap(True)
        self.status.set_max_width_chars(32)
        self.status.get_style_context().add_class("rocket-muted")
        mid.pack_start(self.status, False, False, 0)

        track = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        track.get_style_context().add_class("rocket-track")
        track.set_homogeneous(True)
        self.mode_system = Gtk.Button(label="System-wide")
        self.mode_empty = Gtk.Button(label="Local only")
        for btn in (self.mode_system, self.mode_empty):
            btn.set_relief(Gtk.ReliefStyle.NONE)
            btn.get_style_context().add_class("rocket-seg")
            track.pack_start(btn, True, True, 0)
        self.mode_system.connect("clicked", lambda *_: self.set_mode("system"))
        self.mode_empty.connect("clicked", lambda *_: self.set_mode("empty"))
        glass.pack_start(track, False, False, 8)

        bypass_title = Gtk.Label(label="Skip these addresses — one regex per line")
        bypass_title.set_halign(Gtk.Align.START)
        bypass_title.set_margin_top(8)
        bypass_title.get_style_context().add_class("rocket-muted")
        glass.pack_start(bypass_title, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_size_request(-1, 96)
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.set_shadow_type(Gtk.ShadowType.IN)
        self.bypass_buffer = Gtk.TextBuffer()
        self.bypass_buffer.set_text(self.bypass_text)
        bypass_view = Gtk.TextView.new_with_buffer(self.bypass_buffer)
        bypass_view.set_monospace(True)
        bypass_view.set_wrap_mode(Gtk.WrapMode.NONE)
        bypass_view.set_left_margin(8)
        bypass_view.set_right_margin(8)
        bypass_view.set_top_margin(6)
        bypass_view.get_style_context().add_class("rocket-bypass")
        scroll.add(bypass_view)
        glass.pack_start(scroll, False, False, 4)

        self.profile_label = Gtk.Label(label="")
        self.profile_label.set_halign(Gtk.Align.CENTER)
        self.profile_label.get_style_context().add_class("rocket-muted")
        glass.pack_start(self.profile_label, False, False, 8)

        self.socks_label = Gtk.Label(label=self.socks_url())
        self.socks_label.set_halign(Gtk.Align.CENTER)
        self.socks_label.set_selectable(True)
        self.socks_label.set_direction(Gtk.TextDirection.LTR)
        self.socks_label.get_style_context().add_class("rocket-muted")
        glass.pack_start(self.socks_label, False, False, 0)

        self.link_button = Gtk.Button(label="Add link")
        self.link_button.set_relief(Gtk.ReliefStyle.NONE)
        self.link_button.set_halign(Gtk.Align.CENTER)
        self.link_button.get_style_context().add_class("rocket-text")
        self.link_button.connect("clicked", lambda *_: self.link_reveal.set_reveal_child(not self.link_reveal.get_reveal_child()))
        glass.pack_start(self.link_button, False, False, 2)

        self.link_reveal = Gtk.Revealer()
        self.link_reveal.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        link_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        link_row.set_margin_top(8)
        self.link_entry = Gtk.Entry()
        self.link_entry.set_placeholder_text("Proxy link")
        self.link_entry.set_hexpand(True)
        self.link_entry.get_style_context().add_class("rocket-link")
        self.link_entry.connect("activate", lambda *_: self._import_link())
        save = Gtk.Button(label="Save")
        save.get_style_context().add_class("rocket-save")
        save.connect("clicked", lambda *_: self._import_link())
        link_row.pack_start(self.link_entry, True, True, 0)
        link_row.pack_start(save, False, False, 0)
        self.link_reveal.add(link_row)
        glass.pack_start(self.link_reveal, False, False, 0)

        self.window = win
        self._update_ui()
        win.show_all()

    def _import_link(self):
        text = self.link_entry.get_text().strip()
        if not text:
            return
        if self._running():
            self.error = "Turn the connection off before replacing the link"
            self._update_ui()
            return
        try:
            profile = decode_link(text)
        except Exception as exc:
            self.error = str(exc)
            self._update_ui()
            return
        save_profile(profile)
        self.profile = profile
        self.link_entry.set_text("")
        self.link_reveal.set_reveal_child(False)
        self.error = ""
        self._update_ui()

    def set_mode(self, mode, update_window=True):
        if mode not in ("system", "empty"):
            return False
        if mode == self.mode:
            if update_window:
                self._sync_mode_buttons()
            return False
        self.mode = mode
        self._save_mode()
        if update_window:
            self._sync_mode_buttons()
        if self._running() and self.ready:
            if self.mode == "system":
                try:
                    self.apply_desktop_proxy()
                except Exception as exc:
                    self.notice = f"Tunnel is on, but the desktop proxy could not be set: {exc}"
            else:
                self._stop_system_route()
                try:
                    self.restore_system_proxy()
                except Exception:
                    pass
                try:
                    self.restore_cursor_proxy()
                except Exception:
                    pass
                self._clear_shell_proxy()
                self.notice = ""
        self._update_ui()
        return False

    def _sync_mode_buttons(self):
        if not hasattr(self, "mode_system"):
            return
        for button, mode in ((self.mode_system, "system"), (self.mode_empty, "empty")):
            ctx = button.get_style_context()
            if self.mode == mode:
                ctx.add_class("on")
            else:
                ctx.remove_class("on")

    def present(self):
        if self.window:
            self.window.show_all()
            self.window.present()

    def _hide(self, *_):
        self.window.hide()
        return True

    def _running(self):
        return self.proc is not None and self.proc.poll() is None

    def _update_ui(self):
        running = self._running()
        ctx = self.button.get_style_context()
        if self.ready and running:
            self.button.set_label("On")
            ctx.add_class("on")
        elif running:
            self.button.set_label("…")
            ctx.remove_class("on")
        else:
            self.button.set_label("Off")
            ctx.remove_class("on")
        self.button.set_sensitive(True)
        self._sync_mode_buttons()
        if self.profile:
            self.profile_label.set_text(self.profile["name"])
            self.link_button.set_label("Replace link")
        else:
            self.profile_label.set_text("No link saved")
            self.link_button.set_label("Add link")
        if self.error:
            self.status.set_text(self.error)
            self.status.get_style_context().add_class("rocket-error")
        elif self.notice and not self._awaiting_root and self.ready:
            self.status.set_text(self.notice)
            self.status.get_style_context().remove_class("rocket-error")
        else:
            if self._awaiting_root:
                mode_name = "Approve the system prompt"
            elif running and not self.ready:
                mode_name = "Connecting"
            elif self.mode == "system" and self.ready and not self._route_active():
                mode_name = "Chrome, Cursor, and new terminals"
            elif self.mode == "system":
                mode_name = "System-wide"
            else:
                mode_name = "Local only"
            self.status.set_text(mode_name)
            self.status.get_style_context().remove_class("rocket-error")
        self._show_ping()
        if hasattr(self, "socks_label"):
            self.socks_label.set_text(self.socks_url())
        self._set_tray_icon(self.ready and running)
        self.refresh_menu()

    def _show_ping(self):
        if not hasattr(self, "ping_label"):
            return
        if self.ready and self.ping_ms is not None:
            self.ping_label.set_text(f"{self.ping_ms} ms")
        elif self.ready:
            self.ping_label.set_text("Ping …")
        else:
            self.ping_label.set_text("")
        self._set_tray_ping()

    def _ping_tick(self):
        if self.ready and self.profile and not self._ping_busy:
            self._ping_busy = True
            host = self.profile["host"]
            threading.Thread(target=self._ping_worker, args=(host,), daemon=True).start()
        elif not self.ready and self.ping_ms is not None:
            self.ping_ms = None
            self._show_ping()
        return True

    def _ping_worker(self, host):
        ms = None
        try:
            result = subprocess.run(
                ["ping", "-n", "-c", "1", "-W", "1", host],
                capture_output=True,
                text=True,
                timeout=3,
            )
            match = re.search(r"time[=<]([0-9.]+)\s*ms", result.stdout)
            if match:
                ms = int(round(float(match.group(1))))
        except Exception:
            ms = None
        GLib.idle_add(self._set_ping, ms)

    def _set_ping(self, ms):
        self._ping_busy = False
        if not self.ready:
            return False
        self.ping_ms = ms
        self._show_ping()
        return False

    def toggle(self):
        if self._running():
            self.disconnect()
            return
        if not self.profile:
            self.link_reveal.set_reveal_child(True)
            self.error = "Add a proxy link first"
            self._update_ui()
            self.link_entry.grab_focus()
            return
        self.connect()

    def _begin_system_route(self):
        patterns, error = self._compiled_bypass()
        if error:
            self.notice = error
            self._update_ui()
            return
        self._stop_system_route()
        used = tuple(port for port in (self.socks_port, self.http_port) if port)
        self.tproxy_port = pick_port(TPROXY_PORT_START, avoid=used)
        self.direct_port = pick_port(DIRECT_PORT_START, avoid=used + (self.tproxy_port,))
        self.control_port = pick_port(DIRECT_PORT_START + 20, avoid=used + (self.tproxy_port, self.direct_port))
        if not self.tproxy_port or not self.direct_port or not self.control_port:
            self.notice = "VPN is on for Chrome and Cursor. No free port for whole-system routing."
            self._update_ui()
            return
        try:
            self.redirect_ip = outbound_ip()
            self.capture = SystemCapture(
                self.tproxy_port, self.socks_port, self.direct_port, self.pattern_box, self.redirect_ip
            )
            self.capture.start()
        except OSError as exc:
            self.notice = f"VPN is on for Chrome and Cursor. System listener failed: {exc}"
            self._update_ui()
            return
        firewall = BASE / "firewall.py"
        if not firewall.is_file():
            self.notice = "VPN is on for Chrome and Cursor. System routing helper is missing."
            self._update_ui()
            return
        env = os.environ.copy()
        env["DISPLAY"] = env.get("DISPLAY") or ":0"
        self._awaiting_root = True
        self.firewall = subprocess.Popen(
            [
                "pkexec", "/usr/bin/python3", "-u", str(firewall),
                "--tproxy", str(self.tproxy_port),
                "--direct", str(self.direct_port),
                "--control", str(self.control_port),
                "--server", self.profile["host"],
                "--redirect-ip", self.redirect_ip,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
            env=env,
        )
        threading.Thread(target=self._await_firewall, daemon=True).start()
        self._update_ui()

    def _await_firewall(self):
        proc = self.firewall
        line = ""
        err = ""
        try:
            if proc is not None and proc.stdout is not None:
                line = proc.stdout.readline().strip()
            if line != "READY" and proc is not None:
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
                if proc.stderr is not None:
                    err = proc.stderr.read(400) or ""
        except Exception as exc:
            err = str(exc)
        GLib.idle_add(self._firewall_result, line, err.strip(), proc)

    def _firewall_result(self, line, err, proc):
        if not self._awaiting_root or proc is not self.firewall:
            return False
        self._awaiting_root = False
        if line == "READY" and proc.poll() is None:
            self.notice = ""
            self.error = ""
            self.ready = True
            self._update_ui()
            self._ping_tick()
            return False
        self._stop_system_route()
        detail = (err or "the system prompt was not approved").replace("\n", " ")[:160]
        self.notice = f"VPN is on for Chrome and Cursor. Whole-system routing needs approval ({detail})."
        self.error = ""
        self.ready = self._running()
        self._update_ui()
        return False

    def _stop_system_route(self):
        self._awaiting_root = False
        if self.control_port:
            try:
                with socket.create_connection(("127.0.0.1", self.control_port), 2) as ctrl:
                    ctrl.sendall(b"STOP\n")
            except OSError:
                pass
        proc = self.firewall
        self.firewall = None
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.terminate()
        if self.capture is not None:
            self.capture.close()
            self.capture = None

    def connect(self):
        if self._running() or not self.profile:
            return
        self.error = ""
        self.notice = ""
        self.ready = False
        self.ping_ms = None
        if self.mode == "system":
            _patterns, bypass_error = self._compiled_bypass()
            if bypass_error:
                self.error = bypass_error
                self._update_ui()
                return
        self.socks_port = pick_port(SOCKS_PORT_START)
        self.http_port = pick_port(HTTP_PORT_START, avoid=(self.socks_port,))
        if not self.socks_port or not self.http_port:
            self.error = "No free local port for the proxy."
            self._update_ui()
            return
        try:
            self._write_secret(self.profile["password"])
            askpass = self._ensure_askpass()
            ssh_dir = Path.home() / ".ssh"
            ssh_dir.mkdir(mode=0o700, exist_ok=True)
            env = os.environ.copy()
            env["SSH_ASKPASS"] = str(askpass)
            env["SSH_ASKPASS_REQUIRE"] = "force"
            env["DISPLAY"] = env.get("DISPLAY") or ":0"
            env.pop("SSH_ASKPASS_PROMPT", None)
            cmd = [
                "ssh", "-N", "-D", f"127.0.0.1:{self.socks_port}",
                "-p", str(self.profile["port"]),
                "-o", "PreferredAuthentications=password,keyboard-interactive",
                "-o", "PubkeyAuthentication=no",
                "-o", "IdentitiesOnly=yes",
                "-o", "NumberOfPasswordPrompts=1",
                "-o", "StrictHostKeyChecking=accept-new",
                "-o", f"UserKnownHostsFile={ssh_dir / 'known_hosts'}",
                "-o", "ServerAliveInterval=20",
                "-o", "ServerAliveCountMax=3",
                "-o", "ExitOnForwardFailure=yes",
                "-o", "ConnectTimeout=25",
                "-o", "AddressFamily=inet",
                "-o", "GSSAPIAuthentication=no",
                f"{self.profile['username']}@{self.profile['host']}",
            ]
            self.logf = open(SSH_LOG, "w", buffering=1)
            self.proc = subprocess.Popen(
                cmd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=self.logf,
                stderr=self.logf,
                start_new_session=True,
            )
        except Exception as exc:
            self._wipe_secret()
            self.error = f"Could not start: {exc}"
            self.proc = None
            self._update_ui()
            return
        self._wait_ticks = 0
        self._update_ui()
        GLib.timeout_add(400, self._wait_ready)

    def _wait_ready(self):
        if self.proc is None:
            return False
        if self.proc.poll() is not None:
            self._fail("Connection failed")
            return False
        if self._port_open():
            self._wipe_secret()
            self.error = ""
            try:
                self.gateway = LocalGateway(self.socks_port, self.http_port)
            except OSError as exc:
                self._fail(f"Tunnel is up, but the local proxy failed: {exc}")
                return False
            self.ready = True
            if self.mode == "system":
                try:
                    self.apply_desktop_proxy()
                except Exception as exc:
                    self.notice = f"Tunnel is on, but the desktop proxy could not be set: {exc}"
            self._update_ui()
            self._ping_tick()
            return False
        self._wait_ticks += 1
        if self._wait_ticks > 75:
            self._fail("Connection timed out")
            return False
        return True

    def _fail(self, message):
        detail = self._redact(self._log_tail())
        self.error = f"{message} — {detail}" if detail else message
        self.disconnect()

    def disconnect(self):
        proc = self.proc
        self.proc = None
        self.ready = False
        self.ping_ms = None
        self.notice = ""
        self._awaiting_root = False
        self._stop_system_route()
        if self.gateway is not None:
            self.gateway.close()
            self.gateway = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        self._close_log()
        try:
            self.restore_system_proxy()
        except Exception as exc:
            self.error = self.error or f"Could not restore the system proxy: {exc}"
        try:
            self.restore_cursor_proxy()
        except Exception:
            pass
        self._clear_shell_proxy()
        self._wipe_secret()
        self._update_ui()

    def _watch_process(self):
        if self.proc is not None and self.proc.poll() is not None:
            detail = self._redact(self._log_tail())
            self.error = "Connection dropped" + (f" — {detail}" if detail else "")
            self.disconnect()
        return True

    def apply_system_proxy(self):
        if not PROXY_BACKUP.exists():
            saved = {f"{schema} {key}": gget(schema, key) for schema, key in PROXY_KEYS}
            PROXY_BACKUP.write_text(json.dumps(saved, indent=2) + "\n")
            os.chmod(PROXY_BACKUP, 0o600)
        values = {
            ("org.gnome.system.proxy", "use-same-proxy"): "false",
            ("org.gnome.system.proxy.http", "host"): "'127.0.0.1'",
            ("org.gnome.system.proxy.http", "port"): str(self.http_port),
            ("org.gnome.system.proxy.https", "host"): "'127.0.0.1'",
            ("org.gnome.system.proxy.https", "port"): str(self.http_port),
            ("org.gnome.system.proxy.ftp", "host"): "''",
            ("org.gnome.system.proxy.ftp", "port"): "0",
            ("org.gnome.system.proxy.socks", "host"): "''",
            ("org.gnome.system.proxy.socks", "port"): "0",
            ("org.gnome.system.proxy", "mode"): "'manual'",
        }
        for schema, key in PROXY_KEYS:
            if key == "mode":
                continue
            gset(schema, key, values[(schema, key)])
        gset("org.gnome.system.proxy", "mode", values[("org.gnome.system.proxy", "mode")])

    def apply_desktop_proxy(self):
        self.apply_system_proxy()
        self.apply_cursor_proxy()
        self._write_shell_proxy()

    def apply_cursor_proxy(self):
        if not CURSOR_SETTINGS.exists():
            return
        data = json.loads(CURSOR_SETTINGS.read_text())
        if not isinstance(data, dict):
            return
        if not CURSOR_BACKUP.exists():
            CURSOR_BACKUP.write_text(json.dumps({
                "http.proxy": data.get("http.proxy"),
                "http.proxySupport": data.get("http.proxySupport"),
                "present_proxy": "http.proxy" in data,
                "present_support": "http.proxySupport" in data,
            }, indent=2) + "\n")
            os.chmod(CURSOR_BACKUP, 0o600)
        data["http.proxy"] = f"http://127.0.0.1:{self.http_port}"
        data["http.proxySupport"] = "override"
        CURSOR_SETTINGS.write_text(json.dumps(data, indent=4) + "\n")

    def restore_cursor_proxy(self):
        if not CURSOR_BACKUP.exists() or not CURSOR_SETTINGS.exists():
            if CURSOR_BACKUP.exists() and not CURSOR_SETTINGS.exists():
                CURSOR_BACKUP.unlink()
            return
        saved = json.loads(CURSOR_BACKUP.read_text())
        data = json.loads(CURSOR_SETTINGS.read_text())
        if saved.get("present_proxy"):
            data["http.proxy"] = saved.get("http.proxy")
        else:
            data.pop("http.proxy", None)
        if saved.get("present_support"):
            data["http.proxySupport"] = saved.get("http.proxySupport")
        else:
            data.pop("http.proxySupport", None)
        CURSOR_SETTINGS.write_text(json.dumps(data, indent=4) + "\n")
        CURSOR_BACKUP.unlink()

    def _write_shell_proxy(self):
        noproxy = "localhost,127.0.0.1,::1,10.0.0.0/8,192.168.0.0/16,172.16.0.0/12"
        http = f"http://127.0.0.1:{self.http_port}"
        socks = f"socks5h://127.0.0.1:{self.socks_port}"
        PROXY_ENV.write_text(
            f"export http_proxy={http}\n"
            f"export https_proxy={http}\n"
            f"export HTTP_PROXY={http}\n"
            f"export HTTPS_PROXY={http}\n"
            f"export all_proxy={socks}\n"
            f"export ALL_PROXY={socks}\n"
            f"export no_proxy={noproxy}\n"
            f"export NO_PROXY={noproxy}\n"
        )
        os.chmod(PROXY_ENV, 0o600)
        hook = (
            "\n# rocketssh-proxy\n"
            '[ -f "$HOME/.config/rocketssh/proxy.env" ] && . "$HOME/.config/rocketssh/proxy.env"\n'
        )
        for path in (Path.home() / ".zshrc", Path.home() / ".bashrc"):
            text = path.read_text() if path.exists() else ""
            if SHELL_MARK not in text:
                path.write_text(text + hook)
        subprocess.run(
            [
                "systemctl", "--user", "set-environment",
                f"http_proxy={http}", f"https_proxy={http}",
                f"HTTP_PROXY={http}", f"HTTPS_PROXY={http}",
                f"all_proxy={socks}", f"ALL_PROXY={socks}",
                f"no_proxy={noproxy}", f"NO_PROXY={noproxy}",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    def _clear_shell_proxy(self):
        if PROXY_ENV.exists():
            PROXY_ENV.write_text("")
        subprocess.run(
            [
                "systemctl", "--user", "unset-environment",
                "http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
                "all_proxy", "ALL_PROXY", "no_proxy", "NO_PROXY",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    def restore_system_proxy(self):
        if not PROXY_BACKUP.exists():
            return
        saved = json.loads(PROXY_BACKUP.read_text())
        gset("org.gnome.system.proxy", "mode", "'none'")
        for schema, key in PROXY_KEYS:
            if key == "mode":
                continue
            gset(schema, key, saved[f"{schema} {key}"])
        gset("org.gnome.system.proxy", "mode", saved["org.gnome.system.proxy mode"])
        PROXY_BACKUP.unlink()

    def _port_open(self):
        try:
            with socket.create_connection(("127.0.0.1", self.socks_port), 0.25):
                return True
        except OSError:
            return False

    def _write_secret(self, password):
        SECRET.write_text(password + "\n")
        os.chmod(SECRET, 0o600)

    def _wipe_secret(self):
        if SECRET.exists():
            SECRET.write_bytes(b"\0" * 64)
            SECRET.unlink()

    def _ensure_askpass(self):
        ASKPASS.write_text(ASKPASS_SRC)
        os.chmod(ASKPASS, 0o700)
        return ASKPASS

    def _close_log(self):
        if self.logf is not None:
            try:
                self.logf.close()
            except Exception:
                pass
            self.logf = None

    def _log_tail(self):
        try:
            text = SSH_LOG.read_text(errors="replace")
        except Exception:
            return ""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return " ".join(lines[-3:])[:280]

    def _redact(self, text):
        if self.profile and self.profile.get("password"):
            text = text.replace(self.profile["password"], "••••")
        return text

    def _signal_quit(self):
        self.quit()
        return GLib.SOURCE_REMOVE

    def quit(self):
        self.disconnect()
        Gtk.main_quit()


def main():
    if not acquire_lock():
        print("RocketSSH is already running. Look for the rocket icon in the top bar.")
        return 0
    RocketSSH()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
