# RocketTunnel for Linux

RocketTunnel is a small, dependency-free Linux command-line client for SSH tunnels. It uses the OpenSSH client installed by your Linux distribution, so it works across common Linux distributions without requiring a desktop environment.

## Requirements

- Python 3.9 or later
- OpenSSH client (`ssh`)
- An SSH server you are authorized to access

## Install

From a checkout, install for your user:

```sh
python3 -m pip install --user .
```

Or run it directly without installation:

```sh
python3 -m rockettunnel --help
```

## Import a profile

Import a standard SSH URL:

```sh
rockettunnel import 'ssh://alice@ssh.example.com:22#My%20server'
```

Or import profile JSON:

```sh
rockettunnel import '{"name":"Work","host":"ssh.example.com","port":22,"username":"alice","identity_file":"~/.ssh/id_ed25519","local_port":1080}'
```

An HTTPS `rcktnl.site` share URL can also be imported when it resolves to an `ssh://` URL or JSON profile with `name`, `host`, and `username` fields. Share data is fetched only over HTTPS from `rcktnl.site`; passwords embedded in SSH URLs are rejected rather than saved in plaintext. For other config formats, convert the server, SSH username, port, optional key path, and optional local port to the JSON shape above.

Profiles are stored in `~/.config/rockettunnel/profiles` with owner-only permissions. Set `ROCKETTUNNEL_HOME` to use another config directory.

## Connect

```sh
rockettunnel list
rockettunnel connect 'My server'
```

The command runs OpenSSH in the foreground and listens for SOCKS5 connections on `127.0.0.1:1080`. Authenticate with your SSH key or enter a password at OpenSSH's prompt. Stop the tunnel with Ctrl+C. For example:

```sh
curl --socks5-hostname 127.0.0.1:1080 https://example.com
```

Use `rockettunnel remove 'My server'` to delete a profile. No system-wide proxy or root access is required.

## Tests

```sh
python3 -m unittest discover -s tests -v
```
