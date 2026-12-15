import hashlib
import ipaddress
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path


MAX_PROFILE_SIZE = 1024 * 1024
SHARE_HOSTS = {"rcktnl.site", "www.rcktnl.site"}


@dataclass(frozen=True)
class Profile:
    name: str
    host: str
    username: str
    port: int = 22
    local_port: int = 1080
    identity_file: str = ""

    @classmethod
    def from_mapping(cls, data, default_name="SSH tunnel"):
        if not isinstance(data, dict):
            raise ValueError("A profile must be a JSON object")
        for key in ("profile", "config"):
            if isinstance(data.get(key), dict):
                data = data[key]
                break

        protocol = data.get("protocol")
        if protocol is not None and (not isinstance(protocol, str) or protocol.casefold() not in {"ssh", "ssh-direct"}):
            raise ValueError(f"Unsupported tunnel protocol: {protocol}")
        if "password" in data or (data.get("auth_method") == "password" and data.get("auth")):
            raise ValueError("Password profiles are not supported; use an SSH key or authenticate with OpenSSH")
        name = data.get("name", default_name)
        host = data.get("host")
        username = data.get("username")
        if not isinstance(name, str) or not name.strip() or any(ord(char) < 32 or ord(char) == 127 for char in name):
            raise ValueError("Profile name cannot be empty")
        if not isinstance(host, str) or not _valid_host(host):
            raise ValueError("Profile must have a valid host")
        if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", username):
            raise ValueError("Profile must have a valid SSH username")
        port = _valid_port(data.get("port", 22), "SSH port")
        local_port = _valid_port(data.get("local_port", 1080), "Local SOCKS port")
        identity_file = data.get("identity_file", "")
        if not isinstance(identity_file, str):
            raise ValueError("identity_file must be a string")
        return cls(name.strip(), host, username, port, local_port, identity_file)


def _valid_port(value, label):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be between 1 and 65535")
    if isinstance(value, int) and not isinstance(value, bool):
        port = value
    elif isinstance(value, str) and value.isdecimal():
        port = int(value)
    else:
        raise ValueError(f"{label} must be between 1 and 65535") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"{label} must be between 1 and 65535")
    return port


def _valid_host(host):
    if not host or len(host) > 253 or host.startswith("-") or any(c.isspace() for c in host):
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    labels = host.rstrip(".").split(".")
    return all(
        label
        and len(label) <= 63
        and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", label)
        for label in labels
    )


def _profile_from_ssh_url(value):
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme.lower() != "ssh" or not parsed.hostname:
        raise ValueError("Expected an ssh:// URL")
    if parsed.password is not None:
        raise ValueError("Passwords in SSH URLs are not stored; use SSH keys or enter a password when prompted")
    if parsed.path not in ("", "/") or parsed.query:
        raise ValueError("SSH URL paths and query parameters are not supported")
    username = urllib.parse.unquote(parsed.username or "")
    name = urllib.parse.unquote(parsed.fragment) if parsed.fragment else parsed.hostname
    return Profile.from_mapping(
        {
            "name": name,
            "host": parsed.hostname,
            "username": username,
            "port": parsed.port if parsed.port is not None else 22,
        }
    )


class _ShareRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in SHARE_HOSTS
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
        ):
            raise urllib.error.HTTPError(newurl, code, "Refusing redirect outside rcktnl.site", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_share_url(value):
    parsed = urllib.parse.urlsplit(value)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in SHARE_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port not in (None, 443)
    ):
        raise ValueError("Only HTTPS share links from rcktnl.site are supported")
    opener = urllib.request.build_opener(_ShareRedirectHandler)
    request = urllib.request.Request(value, headers={"Accept": "application/json, text/plain"})
    try:
        with opener.open(request, timeout=10) as response:
            body = response.read(MAX_PROFILE_SIZE + 1)
    except (urllib.error.URLError, TimeoutError) as error:
        raise ValueError(f"Could not fetch RocketTunnel share link: {error}") from error
    if len(body) > MAX_PROFILE_SIZE:
        raise ValueError("Share response is too large")
    return body.decode("utf-8-sig").strip()


def parse_profile_source(source):
    if source.startswith("ssh://"):
        return _profile_from_ssh_url(source)
    if source.startswith("https://"):
        parsed = urllib.parse.urlsplit(source)
        if parsed.hostname not in SHARE_HOSTS:
            raise ValueError("Only HTTPS share links from rcktnl.site are supported")
        source = _fetch_share_url(source)
        if source.startswith("ssh://"):
            return _profile_from_ssh_url(source)
    try:
        data = json.loads(source)
    except (json.JSONDecodeError, TypeError, UnicodeDecodeError) as error:
        raise ValueError("Expected an ssh:// URL or a JSON SSH profile") from error
    if isinstance(data, str) and data.startswith("ssh://"):
        return _profile_from_ssh_url(data)
    return Profile.from_mapping(data)


def profile_directory():
    override = os.environ.get("ROCKETTUNNEL_HOME")
    base = Path(override).expanduser() if override else Path.home() / ".config" / "rockettunnel"
    return base / "profiles"


def save_profile(profile, directory=None):
    directory = Path(directory) if directory else profile_directory()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    existing = load_profiles(directory)
    if any(item.name.casefold() == profile.name.casefold() for item in existing):
        raise ValueError(f"A profile named {profile.name!r} already exists")
    filename = hashlib.sha256(profile.name.casefold().encode("utf-8")).hexdigest() + ".json"
    path = directory / filename
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        json.dump(asdict(profile), output, indent=2)
        output.write("\n")
    return path


def load_profiles(directory=None):
    directory = Path(directory) if directory else profile_directory()
    if not directory.exists():
        return []
    profiles = []
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            profiles.append(Profile.from_mapping(data))
        except (OSError, json.JSONDecodeError, ValueError):
            continue
    return profiles


def find_profile(name, directory=None):
    for profile in load_profiles(directory):
        if profile.name.casefold() == name.casefold():
            return profile
    raise ValueError(f"No profile named {name!r}")


def delete_profile(name, directory=None):
    directory = Path(directory) if directory else profile_directory()
    profile = find_profile(name, directory)
    filename = hashlib.sha256(profile.name.casefold().encode("utf-8")).hexdigest() + ".json"
    (directory / filename).unlink()
