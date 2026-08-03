# 🎙️ PipePad

**Soundboard con micrófono virtual para Linux, estilo [Soundpad](https://store.steampowered.com/app/629520/Soundpad/), 100 % nativo (PipeWire).**
Reproduce sonidos que tus compañeros escuchan por el chat de voz de juegos como **Left 4 Dead 2, CS2, Discord…** — sin Wine y **sin necesitar un micrófono físico**.

*(English version: [README.en.md](README.en.md))*

## ¿Cómo funciona?

PipePad crea con PipeWire un micrófono virtual llamado **«PipePad Microphone»**:

```
sonido.mp3 ──▶ pipepad_sink ──▶ pipepad_mic («PipePad Microphone») ──▶ tu juego
        └──▶ tus altavoces (opcional, "Escucharme")
```

Cualquier juego o app de voz lo ve como un micrófono normal. Al activarse,
PipePad lo pone además como **entrada por defecto** del sistema (y restaura la
anterior al salir), así la mayoría de juegos lo usan sin tocar nada.

Para que la voz se oiga **constante y sin cortes** (como Soundpad en Windows),
PipePad mantiene un flujo continuo de silencio hacia el micrófono (keepalive) y
crea los nodos con la suspensión deshabilitada: el dispositivo nunca "se duerme"
entre sonido y sonido.

## Características

- 🎛️ **Lista de sonidos con tecla asignable**: cada sonido muestra su atajo al lado.
- ⌨️ **Atajos globales reales en Wayland** (portal XDG GlobalShortcuts): funcionan
  con el juego en primer plano, en KDE y GNOME. La primera vez el sistema pide
  confirmación.
- ✂️ **Modo exclusivo**: lanzar un sonido corta el anterior (configurable).
- ⏹ **Tecla global de detener**: corta todo lo que suene, también en plena partida.
- 🔥 **Saturación en 3 niveles**: normal, media y alta (efecto "micrófono roto").
- 📥 `pipepad add <url> <nombre>` descarga audios con yt-dlp (YouTube, TikTok…).
- 🔊 Monitoreo local («Escucharme») con volumen independiente.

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

- Lista con todos los sonidos de tu biblioteca (por defecto `~/Music/soundpad`);
  clic en una fila para reproducir.
- Botón **«＋ tecla»** en cada fila: púlsalo y luego la tecla que quieras
  (Retroceso borra el atajo, Esc cancela). El atajo funciona globalmente,
  también dentro del juego.
- El **«＋ tecla»** junto al botón ⏹ asigna la tecla global de **detener todo**.
- **Sat: No / Media / Alta** cambia la saturación.
- 🔊 **Escucharme**: oyes el sonido también por tus altavoces.
- **Esc** o ⏹ detiene todo; **+** añade sonidos desde un archivo.

### Terminal

```bash
pipepad list                 # ver sonidos
pipepad play xd              # reproducir (admite prefijos: "pipepad play aya")
pipepad play ~/clip.mp3      # también rutas
pipepad stop                 # silencio
pipepad bind xd F6           # atajo global para un sonido
pipepad bind kiss CTRL+F1    # con modificadores: CTRL, ALT, SHIFT, LOGO
pipepad bind stop F12        # tecla global para detener todo ("stop" es reservado)
pipepad unbind xd            # quitar atajo
pipepad set saturation 2     # 0 normal, 1 media, 2 alta
pipepad set exclusive off    # permitir sonidos solapados
pipepad add https://... risa # descargar un audio con yt-dlp
pipepad add ~/video.mp4 clip # importar un archivo local (se convierte solo)
pipepad daemon               # modo sin ventana (atajos + CLI, sin GUI)
pipepad setup / teardown     # crear / destruir el micrófono virtual a mano
pipepad status               # estado general
```

Mientras la GUI o el daemon están abiertos, `pipepad play <nombre>` responde al
instante a través de un socket.

## Configurarlo en los juegos

1. Abre PipePad (o `pipepad daemon`).
2. En **Steam → Ajustes → Voz**, o en los ajustes de audio del juego,
   elige **PipePad Microphone**. Si el juego usa el micrófono «por defecto»,
   no tienes que hacer nada.
3. Asigna teclas a tus sonidos y dispáralos en plena partida.

> 💡 En Left 4 Dead 2 puedes probar cómo te oyen con `voice_loopback 1` en la consola.

### Si el juego no capta el micrófono (L4D2, CS2…)

Los juegos Source **ignoran el micrófono elegido en los ajustes de Steam**:
capturan el dispositivo de entrada por defecto del sistema, resuelto dentro
del contenedor del juego. Con PipePad abierto:

1. Abre PipePad **antes** de lanzar el juego y no lo cierres a mitad de partida.
2. En Steam → Ajustes → Voz deja la entrada de voz en **«Predeterminado»**
   (elegir el dispositivo exacto suele fallar dentro del contenedor).
3. Si aún no capta, fuérzalo: clic derecho al juego → Propiedades →
   Opciones de lanzamiento:

   ```
   PULSE_SOURCE=pipepad_mic %command%
   ```

4. En L4D2 comprueba que el chat de voz está activado (Opciones → Audio).
5. Diagnóstico en vivo: con el juego abierto, `pactl list source-outputs`
   muestra de qué fuente captura cada aplicación; si el juego apunta a otra,
   muévelo al vuelo con `pactl move-source-output <id> pipepad_mic`.

> 💡 PipeWire recuerda el volumen por tipo de stream, y algunos juegos (le
> pasó a CS2) quedan guardados con el micrófono **silenciado al 0 %**: el
> enrutado es correcto pero no se oye nada. PipePad revisa esto en cada
> reproducción y desmutea solo los streams afectados (`auto_unmute`).

### Si se oye entrecortado o robótico

Las apps de voz traen filtros pensados para voz humana que destrozan la música:

- **Discord**: Ajustes → Voz y vídeo → desactiva **Supresión de ruido** (Krisp),
  **Cancelación de eco** y **Volumen de entrada automático**; en *Sensibilidad
  de entrada* desactiva el modo automático y baja el umbral al mínimo.
- **Steam**: Ajustes → Voz → desactiva **Cancelación de eco** y **Supresión de
  ruido**, y pon el umbral del micrófono en «apagado».
- Comprueba que el keepalive está activo: `pipepad status` debe decir
  «Micrófono virtual: activo» y debe existir un proceso `pw-cat … pipepad_sink`.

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
| `keepalive` | `true` | flujo continuo (evita cortes en Discord/juegos) |
| `exclusive` | `true` | lanzar un sonido corta el anterior |
| `saturation` | `0` | 0 normal, 1 media, 2 alta |
| `keymap` | `{}` | atajos: `{"xd": "F6", "kiss": "CTRL+F1"}` |
| `stop_key` | `""` | tecla global para detener todo (`"F12"`) |
| `auto_unmute` | `true` | desmutear juegos que abren el mic silenciados al 0 % |
| `yt_dlp` | `yt-dlp` | binario para `pipepad add <url>` |

## Solución de problemas

- **El juego no ve el micrófono** → `pipepad status` y, si hace falta, `pipepad setup`.
  Comprueba con `pactl list sources short | grep pipepad`.
- **Quedaron dispositivos huérfanos** (tras un cierre forzado) → `pipepad teardown`.
- **Los atajos globales no responden** → la primera vez el escritorio muestra un
  diálogo de confirmación; acéptalo. Puedes revisarlos en los ajustes de atajos
  del sistema (KDE: Preferencias → Atajos → Aplicaciones).
- **`pipepad add` falla con TikTok** → actualiza yt-dlp (los extractores de TikTok
  cambian a menudo): usa la versión *nightly* de yt-dlp si hace falta.
- **No suena nada en el juego pero sí en local** → verifica los enlaces:
  `pw-link -l | grep pipepad` debe mostrar `pipepad_sink:monitor_* -> pipepad_mic:input_*`.

## Alternativas

Si buscas algo más completo, mira [Soundux](https://github.com/Soundux/Soundux).
PipePad nace como proyecto propio: pequeño, en Python y fácil de modificar.

## Licencia

[MIT](LICENSE)
