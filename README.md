<p align="center">
  <img src="docs/icon.png" width="96" alt="RocketSSH icon">
</p>

<h1 align="center">RocketSSH</h1>

<p align="center">
  An Ubuntu desktop app for turning an SSH internet proxy on and off.
</p>

<p align="center">
  <img src="docs/window.png" width="390" alt="RocketSSH window, with the power button off">
</p>

RocketSSH is a small GTK window and a rocket icon in the top bar. The center button is the whole point: **Off** or **On**. While it is on, the app shows a live ping and can either set the GNOME system proxy or leave that proxy empty and only open a local SOCKS port.

No VPN profile is shipped with the app. A link you add is saved only on your machine.

## Features

| | |
| --- | --- |
| Power button | Large center button. **Off** disconnects. **On** connects. |
| System-wide | Sends the machine's TCP through the tunnel, including the terminal and Cursor. A system password prompt appears once when you turn it on. |
| Local only | Leaves other apps alone. Only programs pointed at the local proxy address use the tunnel. |
| Bypass list | One regular expression per line. A matching site name or IP stays off the VPN. |
| Ping | After the tunnel is up, the window and the tray icon show the round-trip time in milliseconds. |
| Tray | Gray rocket when off, green rocket when on. The menu can turn the tunnel on or off, switch proxy mode, open the window, or quit. |
| Link import | Paste an SSH profile link. It is stored in your home directory, not in the source tree or the `.deb`. |
| Window close | Closing the window keeps RocketSSH running in the top bar. **Quit** in the tray menu exits. |

**System-wide** is the mode that reaches the terminal and Cursor. Turn it on and approve the system prompt. New connections from already-open apps start using the tunnel; restart Cursor if it still has a failed connection cached.

If port 1080 is taken, RocketSSH uses the next free port.

**Bypass list.** Each line is a regex. When the name in the TLS handshake, the HTTP Host, or the destination IP matches, that connection stays direct. The defaults skip localhost and private LAN addresses. Examples:

```text
^localhost$
.*\.ir$
accounts\.google\.com
```

## Install

The package is `rocketssh_1.0.0_all.deb`.

```bash
sudo apt install ./dist/rocketssh_1.0.0_all.deb
```

A copy is also placed in `~/Downloads` when you build it. Apt installs the GTK and OpenSSH dependencies with the package. Then open **RocketSSH** from the applications menu, or run `rocketssh`.

Build the package from this tree:

```bash
./build-deb.sh
```

## Add a link

1. Open RocketSSH.
2. Choose **Add link**.
3. Paste the profile link and press **Save**.

The link is decoded and written to `~/.config/rocketssh/profile.json` with permissions `0600`. Replacing a link requires the tunnel to be off.

## Proxy modes

**System-wide.** Outbound TCP is redirected through SSH. The site name is taken from the connection and resolved on the server, so YouTube and Cursor are covered, and so are `curl`, `git`, and other terminal programs. `ping` stays direct because it is not TCP. Turning it off removes the redirect.

**Local only.** A local HTTP and SOCKS proxy is opened and nothing else is changed. Point one app at the address shown in the window.

You can switch modes while the tunnel is connected.

## Tray icon

<p align="center">
  <img src="rocketssh/icons/rocketssh-off.png" width="64" alt="Off icon">
  &nbsp;&nbsp;&nbsp;
  <img src="rocketssh/icons/rocketssh-on.png" width="64" alt="On icon">
</p>

The top bar keeps the rocket icon while the app is running. When a ping is available, the milliseconds are shown beside it. The menu contains:

- status, including ping when connected
- Turn on / Turn off
- System proxy / Local proxy
- Open window
- Quit

## What it does not do

- It does not ship or embed a default VPN profile.
- System-wide mode covers TCP. It does not carry ping.
- It is not a firewall kill switch. Turning it off, or a dropped SSH session, stops the redirect and traffic goes direct again.
- ICMP ping measures the path to the SSH server. It is the latency of the tunnel endpoint, refreshed about every two seconds.

## Remove

```bash
sudo apt remove rocketssh
```

That removes the program. It does not delete `~/.config/rocketssh`. Remove that directory yourself if you also want the saved link gone.
