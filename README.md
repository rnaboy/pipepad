# 🎙️ PipePad

**Soundboard con micrófono virtual para Linux, estilo [Soundpad](https://store.steampowered.com/app/629520/Soundpad/), 100 % nativo (PipeWire).**
Reproduce sonidos que tus compañeros escuchan por el chat de voz de juegos como **Left 4 Dead 2, CS2, Discord…** — sin Wine y **sin necesitar un micrófono físico**.

*(English version: [README.en.md](README.en.md))*

## ¿Cómo funciona?

PipePad crea con PipeWire un micrófono virtual llamado **«PipePad-Microphone»**:

```
sonido.mp3 ──▶ pipepad_sink ──▶ pipepad_mic («PipePad-Microphone») ──▶ tu juego
        └──▶ tus altavoces (opcional, "Escucharme")
```

Cualquier juego o app de voz lo ve como un micrófono normal. Al activarse,
PipePad lo pone además como **entrada por defecto** del sistema (y restaura la
anterior al salir), así la mayoría de juegos lo usan sin tocar nada.

## Instalación

```bash
# Dependencias (Fedora; ffmpeg-free basta, no hace falta RPM Fusion)
sudo dnf install pipewire-utils pulseaudio-utils python3-gobject gtk4 ffmpeg-free yt-dlp

git clone https://github.com/rnaboy/pipepad.git
cd pipepad
./install.sh
```

`install.sh` instala todo en tu `$HOME` (sin sudo). Para desinstalar: `./uninstall.sh`.

## Uso

### Interfaz gráfica

```bash
pipepad
```

- Botones para cada sonido de tu biblioteca (por defecto `~/Music/soundpad`).
- 🔊 **Escucharme**: oyes el sonido también por tus altavoces.
- Deslizador de **volumen** hacia el micrófono virtual.
- **Esc** o el botón ⏹ detiene todo.
- **+** añade sonidos desde un archivo.

### Terminal

```bash
pipepad list                 # ver sonidos
pipepad play xd              # reproducir (admite prefijos: "pipepad play bus")
pipepad stop                 # silencio
pipepad add https://... risa # descargar un audio con yt-dlp y guardarlo como "risa"
pipepad add ~/video.mp4 clip # importar un archivo local (se convierte solo)
pipepad daemon               # modo sin ventana (deja el mic activo y atiende la CLI)
pipepad setup / teardown     # crear / destruir el micrófono virtual a mano
pipepad status               # estado general
```

Mientras la GUI o el daemon están abiertos, `pipepad play <nombre>` responde al
instante a través de un socket.

### Atajos de teclado globales (funciona en Wayland, dentro de juegos)

Como los atajos globales no son posibles dentro de una app en Wayland, se usan
los del sistema: **Configuración → Teclado → Atajos personalizados** (GNOME) y
asigna, por ejemplo:

| Atajo | Comando |
|---|---|
| `Ctrl+F1` | `pipepad play kiss` |
| `Ctrl+F2` | `pipepad play xd` |
| `Ctrl+F12` | `pipepad stop` |

¡Y ya puedes lanzar sonidos sin salir del juego!

## Configurarlo en los juegos

1. Abre PipePad (o `pipepad setup`).
2. En **Steam → Ajustes → Voz**, o en los ajustes de audio del juego,
   elige **PipePad-Microphone** como micrófono. Si el juego usa el micrófono
   «por defecto», no tienes que hacer nada.
3. En L4D2/CS2 activa el chat de voz y dispara sonidos con tus atajos.

> 💡 En Left 4 Dead 2 puedes probar cómo te oyen con `voice_loopback 1` en la consola.

## Configuración

`~/.config/pipepad/config.json`:

| Clave | Por defecto | Descripción |
|---|---|---|
| `sounds_dir` | `~/Music/soundpad` | carpeta de la biblioteca |
| `volume` | `1.0` | volumen hacia el mic virtual (0–2) |
| `monitor` | `true` | escuchar los sonidos también en local |
| `monitor_volume` | `1.0` | volumen del monitoreo |
| `set_default` | `true` | poner el mic virtual como entrada por defecto |
| `keep_devices` | `false` | conservar el mic virtual al cerrar |
| `yt_dlp` | `yt-dlp` | binario para `pipepad add <url>` |

## Solución de problemas

- **El juego no ve el micrófono** → `pipepad status` y, si hace falta, `pipepad setup`.
  Comprueba con `pactl list sources short | grep pipepad`.
- **Quedaron dispositivos huérfanos** (tras un cierre forzado) → `pipepad teardown`.
- **`pipepad add` falla con TikTok** → actualiza yt-dlp (los extractores de TikTok
  cambian a menudo): usa la versión *nightly* de yt-dlp si hace falta.
- **No suena nada en el juego pero sí en local** → verifica los enlaces:
  `pw-link -l | grep pipepad` debe mostrar `pipepad_sink:monitor_* -> pipepad_mic:input_*`.

## Alternativas

Si buscas algo más completo, mira [Soundux](https://github.com/Soundux/Soundux).
PipePad nace como proyecto propio: pequeño, en Python y fácil de modificar.

## Licencia

[MIT](LICENSE)
