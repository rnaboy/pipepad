# 🎙️ PipePad

**A [Soundpad](https://store.steampowered.com/app/629520/Soundpad/)-style soundboard with a virtual microphone for Linux, 100% native (PipeWire).**
Play sounds that your teammates hear over voice chat in **Left 4 Dead 2, CS2, Discord…** — no Wine, and **no physical microphone required**.

*(Versión en español: [README.md](README.md))*

## How it works

PipePad uses PipeWire to create a virtual microphone called **"PipePad Microphone"**:

```
sound.mp3 ──▶ pipepad_sink ──▶ pipepad_mic ("PipePad Microphone") ──▶ your game
       └──▶ your speakers (optional, "monitor")
```

On startup PipePad also sets it as the system **default input** (restoring the
previous one on exit). To keep the signal **constant and glitch-free** (like
Soundpad on Windows), PipePad feeds a continuous silence stream into the mic
(keepalive) and creates the nodes with suspension disabled, so the device never
"falls asleep" between sounds.

## Features

- 🎛️ **Sound list with per-sound hotkeys** shown next to each name.
- ⌨️ **Real global hotkeys on Wayland** (XDG GlobalShortcuts portal): they work
  with a game in the foreground, on KDE and GNOME.
- ✂️ **Exclusive mode**: playing a sound cuts off the previous one (configurable).
- ⏹ **Global stop hotkey**: one key cuts everything, even mid-game.
- 🔥 **3-level saturation** ("broken mic" effect): normal, medium, high.
- 📥 `pipepad add <url> <name>` downloads audio via yt-dlp (YouTube, TikTok…).
- 🔊 Local monitoring with independent volume.

## Install

```bash
# Dependencies (Fedora; ffmpeg-free is enough, no RPM Fusion needed)
sudo dnf install pipewire-utils pulseaudio-utils python3-gobject gtk4 ffmpeg-free yt-dlp

git clone https://github.com/rnaboy/pipepad.git
cd pipepad
./install.sh        # installs into your $HOME, no sudo
```

Uninstall with `./uninstall.sh`.

## Usage

```bash
pipepad                      # GUI (click a row to play; "＋ tecla" assigns a hotkey)
pipepad list                 # list your library (default: ~/Music/soundpad)
pipepad play xd              # play a sound (prefix matching works)
pipepad bind xd F6           # global hotkey (CTRL, ALT, SHIFT, LOGO modifiers)
pipepad bind stop F12        # global stop-everything hotkey ("stop" is reserved)
pipepad unbind xd
pipepad set saturation 2     # 0 normal, 1 medium, 2 high
pipepad set exclusive off    # allow overlapping sounds
pipepad stop                 # stop everything
pipepad add https://... lol  # download audio with yt-dlp
pipepad daemon               # headless mode (hotkeys + CLI, no window)
pipepad setup / teardown     # create / destroy the virtual mic manually
```

## Game setup

1. Launch PipePad (or `pipepad daemon`).
2. In **Steam → Settings → Voice** (or the game's audio settings) pick
   **PipePad Microphone**. Games using the "default" mic need no changes.
3. In L4D2, `voice_loopback 1` in the console lets you hear yourself.

### If the game doesn't pick up the mic (L4D2, CS2…)

Source games **ignore the mic chosen in Steam's settings** and capture the
system default input, resolved inside the game's container. Launch PipePad
*before* the game, leave Steam's voice input on **"Default"**, and if it still
doesn't work force it with a launch option: `PULSE_SOURCE=pipepad_mic %command%`.
Diagnose with `pactl list source-outputs` and move a stream live with
`pactl move-source-output <id> pipepad_mic`. PipeWire also remembers per-stream
volumes and some games (CS2) get stored with the mic **muted at 0%** — routing
fine, zero audio; PipePad checks and un-mutes affected streams on every play
(`auto_unmute`).

### If it sounds choppy or robotic

Voice apps ship filters tuned for human speech that mangle music:

- **Discord**: Settings → Voice & Video → disable **Noise Suppression** (Krisp),
  **Echo Cancellation** and **Automatic Input Volume**; switch Input Sensitivity
  to manual and drop the threshold to minimum.
- **Steam**: Settings → Voice → disable echo cancellation and noise suppression,
  set the mic threshold to off.

## Configuration

`~/.config/pipepad/config.json` — see the Spanish README for the full table:
`sounds_dir`, `volume`, `monitor`, `monitor_volume`, `set_default`,
`keep_devices`, `keepalive`, `exclusive`, `saturation`, `keymap`, `stop_key`,
`auto_unmute`, `yt_dlp`.

## Alternatives

[Soundux](https://github.com/Soundux/Soundux).
PipePad is intentionally small, Python-based and easy to hack on.

## License

[MIT](LICENSE)
