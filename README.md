# Universal Media Downloader

Paste any link, get the file. YouTube, YouTube Music, Spotify, Instagram, TikTok, Twitter/X, Reddit, and 1000+ more sites. Audio, video, or image galleries — auto-detected.

## Features

- Auto-detects media type per URL (video / audio / image gallery)
- YouTube Music links auto-forced to MP3, no menu
- Spotify tracks/albums/playlists via spotdl
- Parallel downloads (4 workers)
- Auto-retry + pytubefix fallback for stubborn YouTube links
- MP3 metadata + thumbnail tagging
- Batch mode — paste multiple links at once

## Prerequisites

### Linux (Debian/Ubuntu)
```bash
sudo apt update && sudo apt install -y python3 python3-pip ffmpeg
pip install yt-dlp mutagen gallery-dl pytubefix spotdl requests --break-system-packages
```

### Linux (Fedora)
```bash
sudo dnf install -y python3 python3-pip ffmpeg
pip install yt-dlp mutagen gallery-dl pytubefix spotdl requests --break-system-packages
```

### macOS
```bash
brew install python ffmpeg
pip3 install yt-dlp mutagen gallery-dl pytubefix spotdl requests
```

### Windows
```powershell
winget install Python.Python.3.12
winget install Gyan.FFmpeg
pip install yt-dlp mutagen gallery-dl pytubefix spotdl requests
```

### Android (Termux)
```bash
pkg update -y && pkg upgrade -y && pkg install -y python ffmpeg git nodejs-lts && pip install --upgrade pip && pip install yt-dlp mutagen gallery-dl pytubefix spotdl requests
```
Then run `termux-setup-storage` once and grant permission. Use `/storage/emulated/0/Download` as the save folder.

### Optional (better YouTube format resolution)
```bash
curl -fsSL https://deno.land/install.sh | sh
```
Not available on Termux — skip there, the android/web_embedded clients work without it.

## Usage

```bash
python3 universal_downloader.py
```

Paste a link, press Enter twice. Type `manual` for the old menu (mode/media/quality control), or `q` to quit.

## Requirements file

Save as `requirements.txt`:
```
yt-dlp
mutagen
gallery-dl
pytubefix
spotdl
requests
```
Install with: `pip install -r requirements.txt`
