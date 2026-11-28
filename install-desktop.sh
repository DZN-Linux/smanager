#!/bin/bash
# Installs the smanager icon and an app-launcher entry for the current user.
# Undo: rm ~/.local/share/applications/me.sethdawson.smanager.desktop \
#          ~/.local/share/icons/hicolor/scalable/apps/me.sethdawson.smanager.svg
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
icondir="$HOME/.local/share/icons/hicolor/scalable/apps"
appdir="$HOME/.local/share/applications"
mkdir -p "$icondir" "$appdir"
cp "$here/icons/me.sethdawson.smanager.svg" "$icondir/"
cat > "$appdir/me.sethdawson.smanager.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=smanager
GenericName=Package Repository Manager
Comment=Update, build, sign and publish the smdlinux_repo_3party AUR packages
Exec=python3 $here/smanager.py
Icon=me.sethdawson.smanager
Terminal=false
Categories=System;PackageManager;GTK;
StartupWMClass=me.sethdawson.smanager
DESKTOP
gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$appdir" 2>/dev/null || true
echo "Installed. smanager should now appear in your app launcher."
