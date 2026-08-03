# 🎙️ PipePad

**A [Soundpad](https://store.steampowered.com/app/629520/Soundpad/)-style soundboard with a virtual microphone for Linux, 100% native (PipeWire).**
Play sounds that your teammates hear over voice chat in **Left 4 Dead 2, CS2, Discord…** — no Wine, and **no physical microphone required**.

*(Versión en español: [README.md](README.md))*

## How it works

PipePad uses PipeWire to create a virtual microphone called **"PipePad-Microphone"**:

```
sound.mp3 ──▶ pipepad_sink ──▶ pipepad_mic ("PipePad-Microphone") ──▶ your game
       └──▶ your speakers (optional, "monitor")
```

Any game or voice app sees it as a regular microphone. On startup PipePad also
sets it as the system **default input** (restoring the previous one on exit),
so most games pick it up with zero configuration.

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
pipepad                      # GUI
pipepad list                 # list your library (default: ~/Music/soundpad)
pipepad play xd              # play a sound (prefix matching works)
pipepad stop                 # stop everything
pipepad add https://... lol  # download audio with yt-dlp, save as "lol"
pipepad add ~/clip.mp4 clip  # import a local file (auto-converted)
pipepad daemon               # headless mode (CLI-only)
pipepad setup / teardown     # create / destroy the virtual mic manually
```

While the GUI or daemon is running, `pipepad play <name>` responds instantly
through a Unix socket — bind it to system keyboard shortcuts
(GNOME: Settings → Keyboard → Custom Shortcuts) for **global hotkeys that work
inside games, even on Wayland**.

## Game setup

1. Launch PipePad (or `pipepad setup`).
2. In **Steam → Settings → Voice** (or the game's audio settings) pick
   **PipePad-Microphone**. Games using the "default" mic need no changes.
3. Enjoy. In L4D2, `voice_loopback 1` in the console lets you hear yourself.

## Configuration

`~/.config/pipepad/config.json` — see the Spanish README for the full table:
`sounds_dir`, `volume`, `monitor`, `monitor_volume`, `set_default`,
`keep_devices`, `yt_dlp`.

## Alternatives

[Soundux](https://github.com/Soundux/Soundux).
PipePad is intentionally small, Python-based and easy to hack on.

## License

[MIT](LICENSE)
