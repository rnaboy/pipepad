#!/usr/bin/env bash
# Instalador de PipePad para el usuario actual (sin sudo).
set -euo pipefail

APP_DIR="$HOME/.local/share/pipepad"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="$HOME/.local/share/applications"
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "== Comprobando dependencias =="
missing=()
for cmd in python3 pactl pw-play pw-link ffmpeg; do
    command -v "$cmd" >/dev/null || missing+=("$cmd")
done
python3 -c "import gi; gi.require_version('Gtk','4.0'); from gi.repository import Gtk" \
    2>/dev/null || missing+=("python3-gobject/gtk4")
if [ ${#missing[@]} -gt 0 ]; then
    echo "Faltan dependencias: ${missing[*]}"
    echo "En Fedora:  sudo dnf install pipewire-utils pulseaudio-utils python3-gobject gtk4 ffmpeg-free"
    echo "En Arch:    sudo pacman -S pipewire libpulse python-gobject gtk4 ffmpeg"
    echo "En Debian:  sudo apt install pipewire-bin pulseaudio-utils python3-gi gir1.2-gtk-4.0 ffmpeg"
    exit 1
fi
command -v yt-dlp >/dev/null || \
    echo "Aviso: yt-dlp no está instalado; 'pipepad add <url>' no funcionará."

echo "== Instalando en $APP_DIR =="
mkdir -p "$APP_DIR" "$BIN_DIR" "$DESKTOP_DIR"
rm -rf "$APP_DIR/pipepad"
cp -r "$SRC_DIR/pipepad" "$APP_DIR/pipepad"

cat > "$BIN_DIR/pipepad" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="$APP_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m pipepad "\$@"
EOF
chmod +x "$BIN_DIR/pipepad"

sed "s|^Exec=.*|Exec=$BIN_DIR/pipepad gui|" "$SRC_DIR/data/pipepad.desktop" \
    > "$DESKTOP_DIR/pipepad.desktop"

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) echo "Aviso: añade $BIN_DIR a tu PATH para usar el comando 'pipepad'." ;;
esac

echo
echo "Listo ✔  Prueba:  pipepad          (interfaz gráfica)"
echo "               pipepad list      (sonidos disponibles)"
echo "               pipepad play xd   (reproducir desde terminal)"
