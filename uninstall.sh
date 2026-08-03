#!/usr/bin/env bash
set -euo pipefail
"$HOME/.local/bin/pipepad" teardown 2>/dev/null || true
rm -rf "$HOME/.local/share/pipepad"
rm -f "$HOME/.local/bin/pipepad" "$HOME/.local/share/applications/pipepad.desktop"
echo "PipePad desinstalado. (Tu biblioteca de sonidos y ~/.config/pipepad no se tocan.)"
