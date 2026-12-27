#!/usr/bin/env bash
# Install Sweep (desktop entry + icon) into the user's app grid.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
APPS_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"
TARGET="$APPS_DIR/sweep.desktop"

mkdir -p "$APPS_DIR" "$ICON_DIR"

# Icon: scalable SVG into the hicolor theme.
cp "$DIR/sweep.svg" "$ICON_DIR/sweep.svg"

# Desktop entry with the correct Exec path and icon name.
sed -e "s|Exec=.*|Exec=python3 $DIR/sweep.py|" "$DIR/sweep.desktop" > "$TARGET"

command -v update-desktop-database >/dev/null 2>&1 \
    && update-desktop-database "$APPS_DIR" || true
command -v gtk-update-icon-cache >/dev/null 2>&1 \
    && gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" || true

echo "Installed $TARGET and $ICON_DIR/sweep.svg"
echo "Find 'Sweep' in your app grid, or run:  python3 $DIR/sweep.py"