# NexonInstaller

The installer and bootstrapper suite for **Nexon**. This folder does not contain the
assistant — it contains the two GUI programs that *get the assistant onto a machine
and start it*.

The assistant itself lives in [`D:\Sam\NexonTorrent`](../NexonTorrent/README.md).

---

## What's in here

| File | Ships as | Toolkit | Role |
| --- | --- | --- | --- |
| `Nexon.py` | `Nexon.exe` | PySide6 | **The launcher.** Creates the venv, installs dependencies, checks GitHub for updates, then starts the payload. |
| `Nexon_Torrent_Helper.py` | separate exe | **PyQt6** | **The payload downloader.** Pulls the ~3.9 GB model bundle from HuggingFace with resumable download, extracts it to `%USERPROFILE%`. |
| `Guard/Config_Helper.py` | — | — | Reads/writes `%USERPROFILE%\NexonTorrent\config\Config.json`. Shared with the payload, but this copy is the superset (see below). |
| `Model-Icon/` | bundled asset | — | `forward.png` / `close.png` — the start and stop buttons on the downloader. |
| `BuildConfig/Nexon_Orca.json` | — | — | auto-py-to-exe config that builds `Nexon.exe` (onefile, windowed). |
| `BuildConfig/Nexon.iss` | — | — | Inno Setup script that wraps the built exe into `NexonSetup.exe`. |

**The two scripts use different Qt bindings.** `Nexon.py` is PySide6, `Nexon_Torrent_Helper.py`
is PyQt6. That's why `requirements.txt` lists both. Don't consolidate them without
porting the downloader first.

---

## The three-directory model

Nexon spreads itself across three places at runtime. Knowing which is which explains
almost every "why isn't my change taking effect" question:

```
D:\Sam\NexonInstaller\           <- this folder: source of the installer
D:\Sam\NexonTorrent\             <- source of the assistant (the payload)

%USERPROFILE%\NexonTorrent\      <- where the payload must physically live to run
%USERPROFILE%\.Nexon\            <- the venv the launcher builds
```

`Guard/Config_Helper.py` hardcodes the config path to
`%USERPROFILE%\NexonTorrent\config\Config.json`. Both the installer and the payload
read that one file. Editing `Config.json` in either source tree changes nothing
unless that tree *is* `%USERPROFILE%\NexonTorrent`.

---

## Install flow

```
1. NexonSetup.exe        (Inno Setup, from BuildConfig/Nexon.iss)
      installs Nexon.exe

2. Nexon_Torrent_Helper  (if the payload isn't present yet)
      downloads Engine-Models.zip from HuggingFace
      extracts to %USERPROFILE%  ->  creates %USERPROFILE%\NexonTorrent\

3. Nexon.exe             (Nexon.py)
      reads %USERPROFILE%\NexonTorrent\config\Config.json
      verifies install_path lock  (refuses to run if the exe moved)
      checks GitHub releases for a newer version
      creates %USERPROFILE%\.Nexon venv if missing
      pip install -r %USERPROFILE%\NexonTorrent\requirements.txt
      pip install torch torchvision torchaudio      (cu121 index)
      pip install llama-cpp-python==0.3.4           (cu121 index)
      launches: .Nexon\Scripts\python.exe  NexonTorrent\Orchestrator.py
                  -> hands off to the payload
```

Step 3's last line is the handoff point. Everything after it is documented in the
[payload README](../NexonTorrent/README.md).

---

## Running from source

```bash
python -m venv .venv
```

```bash
.venv\Scripts\pip install -r requirements.txt
```

Run from **this folder** — `Nexon.py` does `from Guard.Config_Helper import ...`,
and with no `__init__.py` that resolves as an implicit namespace package relative to
the working directory:

```bash
cd D:\Sam\NexonInstaller && .venv\Scripts\python Nexon.py
```

`Nexon.py` will fail immediately with `FileNotFoundError` if
`%USERPROFILE%\NexonTorrent\config\Config.json` doesn't exist. Either run the payload
downloader first, or copy `NexonTorrent\config\` there by hand.

To run just the downloader:

```bash
cd D:\Sam\NexonInstaller && .venv\Scripts\python Nexon_Torrent_Helper.py
```

---

## Building

Both build configs are `auto-py-to-exe` format — load them from its GUI, or feed the
equivalent flags to PyInstaller directly.

**`BuildConfig/Nexon_Orca.json` still points at an old project directory**
(`C:\Users\nateg\Documents\Virus_Defense_Engine\Nexon.py`) and an icon at
`C:\Users\nateg\Downloads\icons8-ai-96.ico`. Update `filenames` and `icon_file` to
this folder before building.

`BuildConfig/Nexon.iss` has the same problem: `OutputDir`, `Source`, and
`SetupIconFile` all reference `Virus_Defense_Engine`. It also sets a **hardcoded
installer password** (`Password=Nate@360`, `Encryption=yes`) — worth removing or
rotating if this ever ships beyond your own machine.

---

## Known rough edges

- **`Config_Helper.py` is duplicated and the two copies differ.** This folder's copy
  has `save_config()` and `update_config_field()`; the payload's copy
  (`NexonTorrent/Guard/Config_Helper.py`) has only `load_config()`. `Nexon.py`
  imports `save_config`, so it needs *this* version. If you ever consolidate them,
  the installer's superset is the one to keep.
- **The install-path lock is strict.** On first run `Nexon.py` writes its own
  directory into `config["install_path"]`. On later runs a mismatch blocks startup.
  Moving `Nexon.exe` means clearing that key by hand.
- **The downloader always extracts to `%USERPROFILE%`**, hardcoded. The zip's
  internal structure is what creates the `NexonTorrent` folder name — the script
  doesn't verify the result landed anywhere sensible.
- **A stale duplicate of the payload still exists** at
  `D:\Sam\ZashironSentinel\Nexon_Project\Guard\` (~3.9 GB). It's an older copy of
  `NexonTorrent/Guard` — different `Backend_Main.py`, ships `Brain_M2.gguf` instead
  of the `Llama-3-Groq` model that `Config.json` expects, and is missing
  `yolov8n-face.pt` that `presence_watcher.py` requires. Nothing references it. It
  was left in place deliberately; delete it once you've confirmed this folder builds.
