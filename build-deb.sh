#!/usr/bin/env bash
# Build a clean .deb. The package does not contain a VPN profile.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VER="1.0.0"
STAGE="$(mktemp -d)"
DIST="$ROOT/dist"
OUT="$DIST/rocketssh_${VER}_all.deb"
trap 'rm -rf "$STAGE"' EXIT
chmod 755 "$STAGE"

mkdir -p \
  "$STAGE/DEBIAN" \
  "$STAGE/usr/bin" \
  "$STAGE/usr/share/rocketssh/icons" \
  "$STAGE/usr/share/applications" \
  "$STAGE/usr/share/icons/hicolor/256x256/apps" \
  "$DIST"

install -m 0755 "$ROOT/rocketssh/app.py" "$STAGE/usr/share/rocketssh/app.py"
install -m 0755 "$ROOT/rocketssh/firewall.py" "$STAGE/usr/share/rocketssh/firewall.py"
install -m 0644 "$ROOT/rocketssh/icons/rocketssh-on.png" "$STAGE/usr/share/rocketssh/icons/rocketssh-on.png"
install -m 0644 "$ROOT/rocketssh/icons/rocketssh-off.png" "$STAGE/usr/share/rocketssh/icons/rocketssh-off.png"
install -m 0644 "$ROOT/rocketssh/icons/rocketssh-on.png" "$STAGE/usr/share/icons/hicolor/256x256/apps/rocketssh.png"

cat > "$STAGE/usr/bin/rocketssh" << 'EOF'
#!/bin/sh
exec python3 /usr/share/rocketssh/app.py "$@"
EOF
chmod 0755 "$STAGE/usr/bin/rocketssh"

cat > "$STAGE/usr/share/applications/rocketssh.desktop" << 'EOF'
[Desktop Entry]
Name=RocketSSH
Comment=SSH internet proxy
Exec=rocketssh
Icon=rocketssh
Terminal=false
Type=Application
Categories=Network;
Keywords=vpn;proxy;ssh;
StartupNotify=true
EOF

cat > "$STAGE/DEBIAN/control" << EOF
Package: rocketssh
Version: ${VER}
Section: net
Priority: optional
Architecture: all
Depends: python3, python3-gi, gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1, openssh-client, iputils-ping
Maintainer: matt <mahdifazeli@live.com>
Description: SSH internet proxy for Ubuntu
 A small glass-style window and top-bar icon. Turn a local SOCKS proxy
 on or off, with system proxy or an empty local proxy, and a live ping.
 The VPN profile is stored in the user config, not in this package.
EOF

cat > "$STAGE/DEBIAN/postinst" << 'EOF'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
EOF
chmod 0755 "$STAGE/DEBIAN/postinst"

cat > "$STAGE/DEBIAN/postrm" << 'EOF'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
EOF
chmod 0755 "$STAGE/DEBIAN/postrm"

dpkg-deb --root-owner-group --build "$STAGE" "$OUT" >/dev/null
cp -f "$OUT" "$HOME/Downloads/rocketssh_${VER}_all.deb"
echo "$OUT"
echo "$HOME/Downloads/rocketssh_${VER}_all.deb"
