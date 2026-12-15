#!/usr/bin/env bash
set -euo pipefail

echo "Installing RocketSSH..."

sudo apt update
sudo apt install -y \
  python3 \
  python3-gi \
  python3-cairo \
  gir1.2-gtk-3.0 \
  gir1.2-ayatanaappindicator3-0.1 \
  openssh-client

mkdir -p "$HOME/.local/bin"
mkdir -p "$HOME/.local/share/applications"
mkdir -p "$HOME/.local/share/icons/hicolor/256x256/apps"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

rm -rf "$HOME/.local/bin/rocketssh"
cp -a "$SCRIPT_DIR/rocketssh" "$HOME/.local/bin/rocketssh"
chmod +x "$HOME/.local/bin/rocketssh/app.py"

cp "$SCRIPT_DIR/rocketssh/icons/rocketssh-on.png" \
  "$HOME/.local/share/icons/hicolor/256x256/apps/rocketssh.png"

cat > "$HOME/.local/bin/rocketssh-launcher" <<'LAUNCHER'
#!/usr/bin/env bash
exec python3 "$HOME/.local/bin/rocketssh/app.py"
LAUNCHER
chmod +x "$HOME/.local/bin/rocketssh-launcher"

cat > "$HOME/.local/share/applications/rocketssh.desktop" <<DESKTOP
[Desktop Entry]
Name=RocketSSH
Comment=SSH internet proxy
Exec=$HOME/.local/bin/rocketssh-launcher
Icon=$HOME/.local/share/icons/hicolor/256x256/apps/rocketssh.png
Terminal=false
Type=Application
Categories=Network;
Keywords=vpn;proxy;ssh;
StartupNotify=true
DESKTOP

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
fi

echo ""
echo "RocketSSH installed."
echo "Open RocketSSH from the applications menu, or run: rocketssh-launcher"
