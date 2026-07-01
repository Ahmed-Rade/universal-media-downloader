#!/usr/bin/env python3
"""
Universal Media Downloader — Audio, Video & Images
Supports 1000+ sites: YouTube, Instagram, Reddit, Twitter/X, TikTok,
Facebook, Vimeo, SoundCloud, Pinterest, Twitch, Spotify, and more.

YouTube Music + Spotify links need no menu — auto-forced to MP3.
ytm_extract.py merged in: playlist/track resolution now happens inline
via fetch_entries() (YT Music) / spotdl (Spotify), paste-and-go.

Requirements:
    pip install yt-dlp mutagen gallery-dl pytubefix spotdl requests
    sudo apt install ffmpeg          # Linux / Termux
    brew install ffmpeg              # macOS
"""

import os
import re
import glob
import functools
import threading
import queue
import datetime
import subprocess
import shutil
import yt_dlp

# ── pytubefix availability check ────────────────────────────────────────────
try:
    from pytubefix import YouTube as PyTube
    from pytubefix.cli import on_progress
    HAS_PYTUBEFIX = True
except ImportError:
    HAS_PYTUBEFIX = False

# ─────────────────────────────── config ────────────────────────────────────

MAX_WORKERS = 4
MAX_RETRIES  = 3

# Sites best handled by gallery-dl (image-focused platforms)
GALLERY_DL_SITES = (
    "instagram.com", "pinterest.com", "flickr.com",
    "deviantart.com", "artstation.com", "danbooru",
    "gelbooru", "pixiv.net", "tumblr.com",
)

# Sites that are audio-only by nature
AUDIO_ONLY_SITES = (
    "soundcloud.com", "bandcamp.com", "mixcloud.com", "audiomack.com",
)

# YouTube Music — force audio, no menu needed
YTM_HOSTS = ("music.youtube.com",)

# Spotify — yt-dlp can't touch DRM'd streams, route to spotdl instead
SPOTIFY_SITES = ("open.spotify.com", "spotify.com")

# ──────────────────────────── shared state ─────────────────────────────────

download_lock = threading.Lock()
progress_lock = threading.Lock()
completed  = 0
failed_log = []


# ──────────────────────────── helpers ──────────────────────────────────────

def sanitize(name: str) -> str:
    return "".join(c for c in name if c not in r'\/:*?"<>|').strip() or "media"


def normalize_url(url: str) -> str:
    """Convert music.youtube.com → www.youtube.com for yt-dlp compatibility."""
    return url.replace("music.youtube.com", "www.youtube.com")


def gallery_name_parts(url: str) -> tuple[str, str]:
    """Derive a clean (title, parent_name) pair from a gallery URL, ignoring ?query/#fragment junk."""
    from urllib.parse import urlparse
    path = urlparse(url).path.rstrip("/")
    parts = [p for p in path.split("/") if p]
    title = sanitize(parts[-1] if parts else "gallery")
    name  = sanitize(parts[-2] if len(parts) > 1 else title)
    return title, name


def log_failed(entry: str):
    with progress_lock:
        failed_log.append(entry)


def print_progress(total: int):
    global completed
    with progress_lock:
        completed += 1
        pct = int((completed / total) * 100)
        bar = ("█" * (pct // 5)).ljust(20)
        print(f"\r  [{bar}] {pct}% — {completed}/{total}", end="", flush=True)


def already_downloaded(title: str, output_dir: str, ext: str) -> bool:
    return os.path.exists(os.path.join(output_dir, f"{sanitize(title)}.{ext}"))


def is_gallery_site(url: str) -> bool:
    return any(s in url.lower() for s in GALLERY_DL_SITES)


def is_ytm_url(url: str) -> bool:
    return any(h in url.lower() for h in YTM_HOSTS)


def is_spotify_url(url: str) -> bool:
    return any(s in url.lower() for s in SPOTIFY_SITES)


def detect_media(raw_url: str) -> str:
    """Auto-pick media type from the RAW (pre-normalize) URL — no questions asked."""
    u = raw_url.lower()
    if is_spotify_url(u):
        return "spotify"
    if is_ytm_url(u):
        return "audio"
    if is_gallery_site(u):
        return "image"
    if any(s in u for s in AUDIO_ONLY_SITES):
        return "audio"
    return "video"


def has_gallery_dl() -> bool:
    return shutil.which("gallery-dl") is not None or _check_gallery_dl_module()


def _check_gallery_dl_module() -> bool:
    try:
        import gallery_dl  # noqa
        return True
    except ImportError:
        return False


def has_spotdl() -> bool:
    return shutil.which("spotdl") is not None


# ──────────────────────────── metadata fetchers ────────────────────────────

@functools.lru_cache(maxsize=1)
def _detect_browser():
    """Return cookiesfrombrowser tuple for the first detected browser profile."""
    candidates = [
        ("firefox", [
            os.path.expanduser("~/.zen"),
            os.path.expanduser("~/.mozilla/firefox"),
        ]),
        ("chrome", [
            os.path.expanduser("~/.config/google-chrome"),
        ]),
        ("chromium", [
            os.path.expanduser("~/.config/chromium"),
        ]),
    ]
    for browser, paths in candidates:
        for p in paths:
            if os.path.exists(p):
                return (browser, p, None, None)
    return None



def fetch_entries(url: str, mode: str):
    """
    Universal entry resolver — works for any yt-dlp supported URL.
    mode: 'auto' | 'single' | 'playlist'
    """
    url = normalize_url(url)
    noplaylist = (mode == "single")
    yes_playlist = (mode == "playlist")

    # First pass: flat extract to detect playlists
    flat_opts = {
        "quiet": True,
        "ignoreerrors": True,
        "extract_flat": "in_playlist",
        "noplaylist": noplaylist,
        "yes_playlist": yes_playlist,
        "extractor_args": {"youtube": {"player_client": ["web_embedded", "web"]}},  # no cookies
    }

    with yt_dlp.YoutubeDL(flat_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not info:
        return [{"url": url, "title": "media"}], "media", "Unknown"

    uploader = sanitize(info.get("uploader") or info.get("channel") or "Unknown")

    # Playlist / channel
    if "entries" in info and info["entries"] and not noplaylist:
        entries = []
        for e in info["entries"]:
            if not e:
                continue
            eid = e.get("id") or e.get("url", "")
            if not eid:
                continue
            eurl  = e.get("url") or e.get("webpage_url") or f"https://www.youtube.com/watch?v={eid}"
            etitle = sanitize(e.get("title") or eid)
            entries.append({"url": eurl, "title": etitle})
        name = sanitize(info.get("title") or info.get("playlist_title") or "playlist")
        return entries, name, uploader

    # Single item
    title = sanitize(info.get("title") or "media")
    return [{"url": url, "title": title}], title, uploader


# ──────────────────────── yt-dlp format strings ────────────────────────────

def build_ydl_opts(output_dir: str, media: str, quality: str) -> dict:
    base = {
        "outtmpl": os.path.join(output_dir, "%(title)s.%(ext)s"),
        "paths": {
            "temp": os.path.join(output_dir, ".tmp")
        },
        "noplaylist": True,
        "writethumbnail": True,
        "overwrites": False,
        "ignoreerrors": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "concurrent_fragment_downloads": 1,
        "format_sort": ["res", "ext:mp4:m4a"],
        "extractor_args": {"youtube": {"player_client": ["web_embedded", "web"]}},  # tv: full-res, no SABR cap
    }

    os.makedirs(os.path.join(output_dir, ".tmp"), exist_ok=True)

    if media == "audio":
        base["format"] = "bestaudio/best"

        base["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            },
            {
                "key": "FFmpegMetadata",
                "add_metadata": True,
            },
            {
                "key": "EmbedThumbnail",
                "already_have_thumbnail": False,
            },
        ]

        base["postprocessor_args"] = {
            "EmbedThumbnail": ["-loglevel", "error"],
            "FFmpegExtractAudio": ["-threads", "1"],
        }

        base["convert_thumbnail"] = "jpg"
        return base

    if quality == "best":
        base["format"] = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
    elif quality == "720p":
        base["format"] = (
            "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]"
            "/bestvideo[height<=720]+bestaudio/best[height<=720]/best"
        )
    elif quality == "480p":
        base["format"] = (
            "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]"
            "/bestvideo[height<=480]+bestaudio/best[height<=480]/best"
        )

    base["merge_output_format"] = "mp4"

    base["postprocessors"] = [
        {
            "key": "FFmpegMetadata",
            "add_metadata": True,
        },
        {
            "key": "EmbedThumbnail",
        },
    ]

    return base


# ──────────────────────── pytubefix fallback ───────────────────────────────

def is_youtube_url(url: str) -> bool:
    return any(s in url for s in ("youtube.com/watch", "youtu.be/", "youtube.com/shorts/"))


def _tag_mp3(mp3_path: str, yt) -> None:
    """Embed title/artist/album/thumbnail into an mp3 via mutagen — mirrors
    what yt-dlp's FFmpegMetadata + EmbedThumbnail postprocessors do."""
    try:
        import requests
        from mutagen.mp3 import MP3
        from mutagen.id3 import ID3, ID3NoHeaderError, TIT2, TPE1, TALB, APIC

        try:
            tags = ID3(mp3_path)
        except ID3NoHeaderError:
            tags = ID3()

        title  = getattr(yt, "title", "") or ""
        artist = getattr(yt, "author", "") or ""
        album  = (getattr(yt, "metadata", None) and yt.metadata.get("Album")) or artist

        tags["TIT2"] = TIT2(encoding=3, text=title)
        tags["TPE1"] = TPE1(encoding=3, text=artist)
        tags["TALB"] = TALB(encoding=3, text=album)

        thumb_url = getattr(yt, "thumbnail_url", None)
        if thumb_url:
            img = requests.get(thumb_url, timeout=10).content
            tags["APIC"] = APIC(
                encoding=3, mime="image/jpeg", type=3, desc="Cover", data=img
            )

        tags.save(mp3_path, v2_version=3)
    except Exception:
        pass  # tagging is best-effort, never fail the download over it


def download_with_pytubefix(url: str, output_dir: str, media: str) -> bool:
    """
    Fallback downloader using pytubefix for YouTube URLs.
    Returns True on success.
    """
    if not HAS_PYTUBEFIX:
        return False
    try:
        yt = PyTube(url, on_progress_callback=on_progress)
        title = sanitize(yt.title)

        if media == "audio":
            stream = yt.streams.filter(only_audio=True).order_by("abr").last()
            if not stream:
                return False
            tmp_path = stream.download(output_path=output_dir, filename=title + "_tmp.m4a")
            mp3_path = os.path.join(output_dir, title + ".mp3")
            if shutil.which("ffmpeg"):
                subprocess.run(
                    ["ffmpeg", "-y", "-i", tmp_path, "-vn", "-ab", "192k", mp3_path],
                    capture_output=True,
                )
                os.remove(tmp_path)
                _tag_mp3(mp3_path, yt)
            else:
                os.rename(tmp_path, os.path.join(output_dir, title + ".m4a"))
        else:
            # Adaptive streams go to 4K/8K; progressive caps at 720p — mux adaptive first
            vstream = yt.streams.filter(adaptive=True, only_video=True, file_extension="mp4") \
                                 .order_by("resolution").last()
            astream = yt.streams.filter(only_audio=True).order_by("abr").last()

            if vstream and astream and shutil.which("ffmpeg"):
                v_tmp = vstream.download(output_path=output_dir, filename=title + "_v.mp4")
                a_tmp = astream.download(output_path=output_dir, filename=title + "_a.m4a")
                out_path = os.path.join(output_dir, title + ".mp4")
                subprocess.run(
                    ["ffmpeg", "-y", "-i", v_tmp, "-i", a_tmp,
                     "-c", "copy", out_path],
                    capture_output=True,
                )
                os.remove(v_tmp)
                os.remove(a_tmp)
            else:
                # No ffmpeg or no adaptive stream — fall back to capped progressive
                stream = (
                    yt.streams.filter(progressive=True, file_extension="mp4")
                              .order_by("resolution").last()
                    or yt.streams.filter(file_extension="mp4").order_by("resolution").last()
                )
                if not stream:
                    return False
                stream.download(output_path=output_dir, filename=title + ".mp4")
        return True
    except Exception as exc:
        print(f"\n  [pytubefix error] {exc}")
        return False


# ──────────────────────── gallery-dl downloader ────────────────────────────

def download_with_gallery_dl(url: str, output_dir: str) -> tuple[bool, str]:
    """
    Downloads images/galleries via gallery-dl.
    Returns (success, error_message). error_message is "" on success.
    """
    browser = _detect_browser()  # (name, profile_path, keyring, container)
    cookie_arg = []
    if browser:
        name, profile, *_ = browser
        cookie_arg = ["--cookies-from-browser", f"{name}:{profile}" if profile else name]

    try:
        import gallery_dl  # noqa
        cmd = ["python3", "-m", "gallery_dl", *cookie_arg, "-d", output_dir, url]
    except ImportError:
        if not shutil.which("gallery-dl"):
            return False, "gallery-dl not installed (pip install gallery-dl)"
        cmd = ["gallery-dl", *cookie_arg, "-d", output_dir, url]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        return True, ""
    # Pull the most useful line out of gallery-dl's output for diagnosis
    err_lines = [ln for ln in (result.stderr or result.stdout).splitlines() if ln.strip()]
    err = err_lines[-1] if err_lines else f"exit code {result.returncode}"
    return False, err


# ──────────────────────── spotdl downloader (Spotify) ──────────────────────

def download_with_spotdl(url: str, output_dir: str) -> tuple[bool, str]:
    """
    Spotify tracks/albums/playlists via spotdl — it matches metadata against
    YouTube Music audio under the hood since Spotify streams are DRM'd.
    Returns (success, error_message).
    """
    if not shutil.which("spotdl"):
        return False, "spotdl not installed (pip install spotdl)"

    cmd = [
        "spotdl", "download", url,
        "--output", os.path.join(output_dir, "{title}.{output-ext}"),
        "--format", "mp3",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
        return True, ""
    err_lines = [ln for ln in (result.stderr or result.stdout).splitlines() if ln.strip()]
    err = err_lines[-1] if err_lines else f"exit code {result.returncode}"
    return False, err


# ─────────────────────────── downloader ────────────────────────────────────

def download_single(entry: dict, output_dir: str, total: int,
                    media: str, quality: str, use_gallery: bool = False,
                    attempt: int = 1):
    url   = entry["url"]
    title = entry["title"]
    media = entry.get("media", media)        # per-entry override (full-auto mixed batches)
    use_gallery = (media == "image")          # always route images to gallery-dl
    ext   = {"audio": "mp3", "video": "mp4"}.get(media, "")

    if media in ("audio", "video") and already_downloaded(title, output_dir, ext):
        with download_lock:
            print(f"\n  [SKIP] {title}")
        log_failed(f"SKIPPED | {title} | {url}")
        print_progress(total)
        return

    # Route image-heavy platforms to gallery-dl
    if use_gallery and media == "image":
        ok, err = download_with_gallery_dl(url, output_dir)
        if ok:
            with download_lock:
                print(f"\n  [✔] {title}")
        else:
            with download_lock:
                print(f"\n  [✘] FAILED (gallery-dl): {title}\n      → {err}")
            log_failed(f"FAILED | {title} | {url} | {err}")
        print_progress(total)
        return

    # Route Spotify links to spotdl (yt-dlp can't fetch DRM'd streams)
    if media == "spotify":
        ok, err = download_with_spotdl(url, output_dir)
        if ok:
            with download_lock:
                print(f"\n  [✔] {title}")
        else:
            with download_lock:
                print(f"\n  [✘] FAILED (spotdl): {title}\n      → {err}")
            log_failed(f"FAILED | {title} | {url} | {err}")
        print_progress(total)
        return

    opts = build_ydl_opts(output_dir, media, quality)

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            rc = ydl.download([url])

        if rc != 0:
            raise RuntimeError("yt-dlp returned non-zero")
        # Clean up this title's leftover thumbnail/webm files only —
        # globbing the whole dir here deleted other in-flight downloads' files
        for f in glob.glob(os.path.join(output_dir, f"{title}.*")):
            if f.lower().endswith((".webp", ".webm", ".jpg", ".png")):
                try:
                    os.remove(f)
                except Exception:
                    pass
        with download_lock:
            print(f"\n  [✔] {title}")
        print_progress(total)

    except Exception as exc:
        if attempt < MAX_RETRIES:
            with download_lock:
                print(f"\n  [RETRY {attempt}/{MAX_RETRIES}] {title}")
            download_single(entry, output_dir, total, media, quality, use_gallery, attempt + 1)
        else:
            # Fallback 1: pytubefix for YouTube URLs
            if is_youtube_url(url) and media in ("audio", "video"):
                with download_lock:
                    print(f"\n  [FALLBACK→pytubefix] {title}")
                ok = download_with_pytubefix(url, output_dir, media)
                if ok:
                    with download_lock:
                        print(f"\n  [✔] {title} (via pytubefix)")
                    print_progress(total)
                    return
                else:
                    with download_lock:
                        print(f"\n  [pytubefix also failed] {title}")

            # Fallback 2: gallery-dl for image platforms
            if is_gallery_site(url) and media != "audio":
                with download_lock:
                    print(f"\n  [FALLBACK→gallery-dl] {title}")
                ok, gd_err = download_with_gallery_dl(url, output_dir)
                if ok:
                    with download_lock:
                        print(f"\n  [✔] {title} (via gallery-dl)")
                    print_progress(total)
                    return
                exc = gd_err  # report the gallery-dl reason, it's more specific

            with download_lock:
                print(f"\n  [✘] FAILED: {title}\n      → {exc}")
            log_failed(f"FAILED | {title} | {url} | {exc}")
            print_progress(total)


def worker(q: queue.Queue, output_dir: str, total: int,
           media: str, quality: str, use_gallery: bool):
    while True:
        item = q.get()
        if item is None:
            break
        download_single(item, output_dir, total, media, quality, use_gallery)
        q.task_done()


def save_log(output_dir: str, name: str):
    if not failed_log:
        return
    log_path = os.path.join(output_dir, f"{name}_log.txt")
    with open(log_path, "w", encoding="utf-8") as f:
        f.write(f"Download log — {datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n")
        f.write("=" * 60 + "\n")
        for line in failed_log:
            f.write(line + "\n")
    print(f"\n  📄 Log → {log_path}")


# ──────────────────────────── main runner ──────────────────────────────────

def run_download(url: str, base_dir: str, mode: str, media: str, quality: str):
    global completed, failed_log
    completed  = 0
    failed_log = []

    use_spotify = is_spotify_url(url)
    if not use_spotify:
        url = normalize_url(url)
    use_gallery = is_gallery_site(url) and media == "image"

    print("\n🔍 Fetching info...")

    if use_spotify:
        media = "spotify"
        title, name = gallery_name_parts(url)
        entries  = [{"url": url, "title": title}]
        uploader = name
    elif use_gallery:
        # gallery-dl handles its own playlist resolution
        title, name = gallery_name_parts(url)
        entries  = [{"url": url, "title": title}]
        uploader = name
    else:
        entries, name, uploader = fetch_entries(url, mode)

    total      = len(entries)
    output_dir = base_dir
    os.makedirs(output_dir, exist_ok=True)

    label      = "playlist/gallery" if total > 1 else "single item"
    media_icon = {"audio": "🎵", "video": "🎬", "image": "🖼️", "spotify": "🎧"}.get(media, "📦")
    qual_label = "" if media == "audio" else f" @ {quality}"

    print(f"📋 {name}")
    print(f"👤 {uploader}")
    print(f"{media_icon} {total} {label} | {media.upper()}{qual_label} | {MAX_WORKERS} workers")
    print(f"📁 {os.path.abspath(output_dir)}\n")

    q       = queue.Queue()
    threads = []

    for _ in range(MAX_WORKERS):
        t = threading.Thread(
            target=worker,
            args=(q, output_dir, total, media, quality, use_gallery),
            daemon=True,
        )
        t.start()
        threads.append(t)

    for entry in entries:
        q.put(entry)

    q.join()

    for _ in range(MAX_WORKERS):
        q.put(None)
    for t in threads:
        t.join()

    save_log(output_dir, name)
    print(f"\n✅ Done → {os.path.abspath(output_dir)}")


# ─────────────────────────────── UI ────────────────────────────────────────

BANNER = """\
╔══════════════════════════════════════════════════╗
║   Universal Media Downloader                     ║
║   YouTube · Instagram · Reddit · TikTok · 1000+  ║
║   Audio · Video · Images · Metadata · Parallel   ║
╚══════════════════════════════════════════════════╝"""

SUPPORTED = """
Supported platforms (partial list):
  Video/Audio : YouTube, TikTok, Twitter/X, Facebook, Vimeo,
                SoundCloud, Twitch, Dailymotion, Reddit, Bilibili,
                LinkedIn, Snapchat, WhatsApp (direct links), 1000+ more
  Images      : Instagram, Pinterest, Flickr, DeviantArt,
                ArtStation, Pixiv, Tumblr (via gallery-dl)
  YT Music    : music.youtube.com links auto-forced to MP3, no menu
  Spotify     : open.spotify.com tracks/albums/playlists (via spotdl)
"""


def pick_mode() -> str:
    print("""
Source mode:
  [1] Auto-detect   (recommended)
  [2] Single item only
  [3] Full playlist / gallery""")
    c = input("Mode [1/2/3, default 1]: ").strip()
    return {"2": "single", "3": "playlist"}.get(c, "auto")


def pick_media(url: str) -> str:
    is_img = is_gallery_site(url)
    print(f"""
Download as:
  [1] 🎵 Audio  — MP3, 192 kbps
  [2] 🎬 Video  — MP4{"  ← default" if not is_img else ""}
  [3] 🖼️  Images — Original files (gallery-dl){"  ← detected" if is_img else ""}""")
    c = input("Choice [1/2/3, default 2]: ").strip()
    if c == "1":
        return "audio"
    if c == "3":
        return "image"
    return "image" if (is_img and c == "") else "video"


def pick_quality() -> str:
    print("""
Video quality:
  [1] Best available
  [2] 720p
  [3] 480p""")
    c = input("Quality [1/2/3, default 1]: ").strip()
    return {"2": "720p", "3": "480p"}.get(c, "best")


def collect_urls() -> list[str]:
    """Paste all URLs at once or one by one. Empty line ends input."""
    print("""
Paste URLs — one per line (paste all at once or one by one).
Empty line when done:""")
    urls = []
    while True:
        try:
            line = input("  URL: ")
        except EOFError:
            break
        stripped = line.strip()
        if not stripped:
            break
        if stripped.lower() in ("q", "quit", "exit"):
            break
        # Support pasting multiple lines at once
        for part in stripped.splitlines():
            part = part.strip()
            if part and "http" in part.lower():
                urls.append(part)
    return urls


def run_batch(urls: list[str], base_dir: str, mode: str, media: str, quality: str):
    """Resolve all URLs into entries, then download everything in one shared worker pool."""
    global completed, failed_log
    completed  = 0
    failed_log = []

    all_entries   = []
    output_dirs   = {}   # entry url → output_dir

    print(f"\n🔍 Fetching info for {len(urls)} URL(s)...")

    for url in urls:
        use_spotify = is_spotify_url(url)
        use_gallery = is_gallery_site(url) and media == "image"
        if use_spotify:
            title, name = gallery_name_parts(url)
            entries  = [{"url": url, "title": title, "media": "spotify"}]
        elif use_gallery:
            title, name = gallery_name_parts(url)
            entries  = [{"url": url, "title": title}]
        else:
            entries, name, uploader = fetch_entries(url, mode)

        out = base_dir
        os.makedirs(out, exist_ok=True)

        for e in entries:
            output_dirs[e["url"]] = out
        all_entries.extend(entries)
        print(f"  ✔ {name} — {len(entries)} item(s)")

    total      = len(all_entries)
    media_icon = {"audio": "🎵", "video": "🎬", "image": "🖼️"}.get(media, "📦")
    qual_label = "" if media == "audio" else f" @ {quality}"
    print(f"\n{media_icon} {total} total item(s) | {media.upper()}{qual_label} | {MAX_WORKERS} workers\n")

    q       = queue.Queue()
    threads = []

    def batch_worker():
        while True:
            item = q.get()
            if item is None:
                break
            entry, out, use_g = item
            download_single(entry, out, total, media, quality, use_g)
            q.task_done()

    for _ in range(MAX_WORKERS):
        t = threading.Thread(target=batch_worker, daemon=True)
        t.start()
        threads.append(t)

    for entry in all_entries:
        out     = output_dirs[entry["url"]]
        use_g   = is_gallery_site(entry["url"]) and media == "image"
        q.put((entry, out, use_g))

    q.join()
    for _ in range(MAX_WORKERS):
        q.put(None)
    for t in threads:
        t.join()

    save_log(base_dir, "batch")
    print(f"\n✅ Batch done → {os.path.abspath(base_dir)}")


def quick_auto(urls: list[str], base_dir: str):
    """
    Full-auto mode: paste link(s), nothing else.
    Each URL gets its own media type auto-detected (image/audio/video),
    mode is always 'auto' and quality is always 'best' — all in one shared pool.
    """
    global completed, failed_log
    completed  = 0
    failed_log = []

    all_entries = []
    os.makedirs(base_dir, exist_ok=True)
    print(f"\n🔍 Auto-detecting {len(urls)} link(s)...")

    for raw_url in urls:
        media = detect_media(raw_url)          # inspect RAW url first (music.youtube.com, spotify)
        url   = raw_url if media == "spotify" else normalize_url(raw_url)
        icon  = {"audio": "🎵", "video": "🎬", "image": "🖼️", "spotify": "🎧"}[media]

        if media == "image":
            # gallery-dl resolves its own playlist/album — one entry is enough
            title, name = gallery_name_parts(url)
            entries = [{"url": url, "title": title}]
        elif media == "spotify":
            # spotdl resolves its own track/album/playlist — one entry is enough
            title, name = gallery_name_parts(url)
            entries = [{"url": url, "title": title}]
        else:
            try:
                entries, name, _uploader = fetch_entries(url, "auto")
            except Exception as exc:
                print(f"  ✘ Could not read {url} ({exc})")
                log_failed(f"FAILED | fetch | {url} | {exc}")
                continue

        for e in entries:
            e["media"] = media
        all_entries.extend(entries)
        print(f"  {icon} {name} — {len(entries)} item(s) [{media}]")

    total = len(all_entries)
    if total == 0:
        print("Nothing to download.")
        return

    print(f"\n📦 {total} total item(s) | quality: best | {MAX_WORKERS} workers")
    print(f"📁 {os.path.abspath(base_dir)}\n")

    q       = queue.Queue()
    threads = []

    def auto_worker():
        while True:
            item = q.get()
            if item is None:
                break
            download_single(item, base_dir, total, item.get("media", "video"), "best")
            q.task_done()

    for _ in range(MAX_WORKERS):
        t = threading.Thread(target=auto_worker, daemon=True)
        t.start()
        threads.append(t)

    for entry in all_entries:
        q.put(entry)

    q.join()
    for _ in range(MAX_WORKERS):
        q.put(None)
    for t in threads:
        t.join()

    save_log(base_dir, "auto")
    print(f"\n✅ Done → {os.path.abspath(base_dir)}")


def manual_round(base_dir: str):
    """The old menu flow — explicit mode/media/quality control."""
    print("""
Input mode:
  [1] Single URL
  [2] Multiple URLs (batch)""")
    choice = input("Choice [1/2, default 1]: ").strip()
    multi = (choice == "2")

    if multi:
        urls = collect_urls()
        if not urls:
            print("No URLs entered.")
            return
        mode    = pick_mode()
        media   = pick_media(urls[0])
        quality = pick_quality() if media == "video" else "best"
        try:
            run_batch(urls, base_dir, mode, media, quality)
        except KeyboardInterrupt:
            print("\n⚠️  Interrupted.")
        except Exception as exc:
            print(f"\n✘ Error: {exc}")
    else:
        print()
        url = input("URL (or 'q' to quit): ").strip()
        if url.lower() in ("q", "quit", "exit", "") or "http" not in url.lower():
            return
        mode    = pick_mode()
        media   = pick_media(url)
        quality = pick_quality() if media == "video" else "best"
        try:
            run_download(url, base_dir, mode, media, quality)
        except KeyboardInterrupt:
            print("\n⚠️  Interrupted.")
        except Exception as exc:
            print(f"\n✘ Error: {exc}")


def main():
    print(BANNER)
    print(SUPPORTED)

    if not has_gallery_dl():
        print("⚠️  gallery-dl not found. Image platforms may fail.")
        print("   Install: pip install gallery-dl\n")

    if not HAS_PYTUBEFIX:
        print("⚠️  pytubefix not found. YouTube fallback disabled.")
        print("   Install: pip install pytubefix\n")

    if not has_spotdl():
        print("⚠️  spotdl not found. Spotify links will fail.")
        print("   Install: pip install spotdl\n")

    base_dir = input("Save folder [default: downloads]: ").strip() or "downloads"

    print("""
🚀 Auto mode is on — just paste a link and press Enter twice.
   Media type, quality, and playlist detection are all automatic.
   Paste several links (one per line) for an automatic mixed batch.
   Type 'manual' for the old menu, or 'q' to quit.""")

    while True:
        first = input("\n  Link: ").strip()

        if first.lower() in ("q", "quit", "exit"):
            print("Bye! 👋")
            break

        if first.lower() == "manual":
            manual_round(base_dir)
        else:
            urls = [p.strip() for p in first.splitlines() if p.strip() and "http" in p.lower()]
            if not urls:
                print("  (not a recognized link — try again, or type 'manual'/'q')")
                continue
            # allow pasting more links, one per line, blank line to start
            while True:
                try:
                    line = input("  Link (blank to start): ")
                except EOFError:
                    break
                line = line.strip()
                if not line:
                    break
                urls.extend(p.strip() for p in line.splitlines() if p.strip() and "http" in p.lower())

            try:
                quick_auto(urls, base_dir)
            except KeyboardInterrupt:
                print("\n⚠️  Interrupted.")
            except Exception as exc:
                print(f"\n✘ Error: {exc}")

        print("\n" + "─" * 55)
        if input("Download another? [Y/n]: ").strip().lower() in ("n", "no"):
            print("Bye! 👋")
            break


if __name__ == "__main__":
    main()
