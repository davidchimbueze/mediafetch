<div align="center">

<img src="brand_banner.png" alt="Media Fetch" width="380" />

**Cross-platform desktop media downloader and format converter built with Python, CustomTkinter, and FFmpeg.**

[![Platform: Windows | Linux | macOS](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux%20%7C%20macOS-2563EB.svg)](https://github.com/davidchimbueze/mediafetch)
[![Release: v3.0.0](https://img.shields.io/badge/Release-v3.0.0-2563EB.svg)](https://github.com/davidchimbueze/mediafetch/releases)
[![Python: 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/)
[![UI: CustomTkinter](https://img.shields.io/badge/UI-CustomTkinter-blueviolet.svg)](https://github.com/TomSchimansky/CustomTkinter)
[![Engine: yt-dlp](https://img.shields.io/badge/Engine-yt--dlp-red.svg)](https://github.com/yt-dlp/yt-dlp)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[Overview](#overview) | [Key Features](#key-features) | [Installation](#installation) | [Architecture & Engineering](#architecture--engineering) | [Security & Updates](#security--updates) | [Building from Source](#building-from-source)

</div>

---

## Overview

**Media Fetch** is a standalone desktop application for downloading and converting online media across Windows, Linux, and macOS. Designed with a clean, uncluttered interface, it supports single media links, full playlists, batch URL lists, audio extraction, and background queue management.

### Application Views
- **Downloader**: Defaults to Video Download mode with resolution chips (4K, 1440p, 1080p, 720p, 480p), subtitle controls, and precision timestamp trimming. Includes a one-click switcher to Audio Extraction mode.
- **Playlist & Batch**: Inline views for inspecting playlists (with track numbering and automatic subfolder organization) and parsing multi-line batch URLs with duplicate and protocol validation.
- **Live Queue**: Multi-worker download scheduler with throttled real-time telemetry (download speed, transferred size, ETA), filter tabs (All, Active, Completed, Failed), and native Pause/Resume controls.
- **Library**: Searchable history of completed downloads with direct media playback and folder access.
- **Settings**: Configurable download directory, concurrency limits (1 to 5 workers), speed caps, optional session authentication, and FFmpeg status management.
- **About & Diagnostics**: Displays engine versions, system health, storage paths, runtime log access, and in-app update controls.

---

## Key Features

- **Video Downloading**: Single videos, playlists, and channels from 480p up to 4K (2160p), merged into MP4 or MKV containers with optional embedded subtitles.
- **Consolidated Audio Extraction**: Dedicated mode with one-click format presets (`MP3 320 kbps`, `MP3 256 kbps`, `FLAC Lossless`, `M4A AAC`, `WAV`), automatic album art embedding, and optional Artist/Album ID3 metadata overrides via Mutagen.
- **Timestamp Trimming**: Extract exact time segments (`Start` to `End`) without downloading entire source files.
- **Queue Pause & Resume**: Pause active downloads without losing partial progress and resume seamlessly.
- **Appearance Themes**: Native System, Dark, and Light theme modes accessible from the sidebar dock.

---

## Installation

Precompiled binaries for Windows, Linux, and macOS are published on the [Releases](https://github.com/davidchimbueze/mediafetch/releases) page.

### Windows
1. Download **`MediaFetch-Setup-v3.0.0.exe`**.
2. Run the setup wizard (installs to `%LOCALAPPDATA%\Programs\MediaFetch` without administrator privileges).
3. Launch **Media Fetch** from the desktop shortcut or Start Menu. Static `ffmpeg.exe` and `ffprobe.exe` binaries are bundled inside the installer.

### Ubuntu / Debian Linux
1. Install required system packages:
   ```bash
   sudo apt update && sudo apt install -y python3-tk ffmpeg
   ```
2. Download and extract **`MediaFetch-Linux-x86_64.tar.gz`**:
   ```bash
   tar -xzvf MediaFetch-Linux-x86_64.tar.gz
   chmod +x MediaFetch
   ./MediaFetch
   ```

### macOS (Intel & Apple Silicon)
1. Install FFmpeg via Homebrew:
   ```bash
   brew install ffmpeg
   ```
2. Download **`MediaFetch-macOS.zip`**, extract the archive, and move **`MediaFetch.app`** to `/Applications`.

---

## Architecture & Engineering

Media Fetch runs as a self-contained local desktop application rather than a cloud-hosted service. Local execution routes traffic over standard residential connections (avoiding datacenter IP bot blocks), eliminates cloud bandwidth fees, and uses local CPU/storage directly for FFmpeg multiplexing.

| Technical Challenge | Root Cause | Resolution in Media Fetch |
| :--- | :--- | :--- |
| **Datacenter Bot Blocks** | Cloud host IP ranges trigger automated bot verification walls on major streaming sites. | **Local Execution & Client Rotation**: Runs natively on user hardware with anti-bot client profile fallback. |
| **TLS Fingerprinting** | Alternative media platforms reject standard Python HTTP handshakes. | **`curl_cffi` Impersonation**: Uses browser-compatible TLS signatures across supported extractors. |
| **UI Event Loop Flooding** | High-speed downloads emit 20-50 progress hooks per second, causing Tkinter GUI lag. | **Throttled Telemetry**: Queue progress dispatches are capped at 150ms intervals (~6.6 FPS) in `core/queue.py`. |
| **Bundled FFmpeg Discovery** | PyInstaller single-file builds extract to temporary folders (`sys._MEIPASS`), missing `{app}\bin`. | **Application-Relative Lookup**: `get_ffmpeg_location()` checks `os.path.join(os.path.dirname(sys.executable), "bin")` first. |
| **Windows File Locking** | Antivirus and search indexers can lock `.part` files during download finalization. | **Direct-to-Target I/O**: Streams directly to destination containers (`nopart: True`) with retry backoff. |
| **Windowed Crash Visibility** | Packaged GUI builds (`--noconsole`) discard `stdout` and `stderr`. | **Diagnostic Logging**: Unhandled exceptions are trapped via `sys.excepthook` and written to the platform runtime log. |

---

## Security & Updates

- **SHA-256 Update Verification**: Every GitHub Release generated by the CI/CD pipeline includes a `SHA256SUMS.txt` manifest. When checking for and downloading updates (`core/updater.py`), Media Fetch computes the SHA-256 hash of the downloaded installer and aborts if there is a mismatch.
- **Input Protocol Sanitization**: Incoming links are validated with `is_valid_media_url()` to ensure only valid `http://` or `https://` URLs without control characters reach backend extractors.
- **Automated Multi-Platform CI/CD**: Pushing a `v*` tag triggers [`.github/workflows/build-releases.yml`](.github/workflows/build-releases.yml), compiling native packages for Windows, Linux, and macOS in parallel.

---

## Building from Source

### Requirements
- Python 3.11 or higher
- Git
- FFmpeg (system package on Linux/macOS; placed in `bin/` on Windows)
- [Inno Setup 6](https://jrsoftware.org/isdl.php) (Windows only, for compiling the setup installer)

### Run from Source
```bash
git clone https://github.com/davidchimbueze/mediafetch.git
cd mediafetch
pip install -r requirements.txt
python app.py
```

### Compile Binaries
```powershell
# Windows (PyInstaller + Inno Setup)
python -m PyInstaller MediaFetch.spec --noconfirm
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" installer.iss

# Linux (Standalone Binary)
pyinstaller --name MediaFetch --onefile --windowed --add-data "app_icon.png:." --add-data "brand_banner.png:." app.py

# macOS (Application Bundle)
pyinstaller --name MediaFetch --windowed --noconfirm --add-data "app_icon.png:." --add-data "brand_banner.png:." app.py
```

---

## Diagnostics

Runtime logs are stored in the platform-native application data directory:
- **Windows**: `%APPDATA%\MediaFetch\mediafetch_runtime.log`
- **Linux**: `~/.local/share/MediaFetch/mediafetch_runtime.log`
- **macOS**: `~/Library/Application Support/MediaFetch/mediafetch_runtime.log`

---

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.
