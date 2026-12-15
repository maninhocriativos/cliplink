from __future__ import annotations

import json
import hashlib
import base64
import html
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
from functools import lru_cache
from pathlib import Path

from app_paths import app_data_dir


if getattr(sys, "frozen", False):
    _frozen_root = Path(getattr(sys, "_MEIPASS", ""))
    _bundled_tkinter = _frozen_root / "tkinter"
    if _bundled_tkinter.is_dir():
        sys.path.insert(0, str(_frozen_root))

    # Some Windows Python installations expose Tcl/Tk but cannot resolve the
    # scripts from their original path. Use a persistent local copy instead of
    # relying on the one-file extraction directory or a broken system path.
    _tcl_source = _frozen_root / "_tcl_data"
    _tk_source = _frozen_root / "_tk_data"
    _runtime_root = Path(sys.executable).resolve().parent / "tcl-runtime"
    _runtime_tcl = _runtime_root / "tcl8.6"
    _runtime_tk = _runtime_root / "tk8.6"
    if not (_runtime_tcl / "init.tcl").is_file() or not (_runtime_tk / "tk.tcl").is_file():
        try:
            if _tcl_source.is_dir():
                _runtime_tcl.mkdir(parents=True, exist_ok=True)
                shutil.copytree(_tcl_source, _runtime_tcl, dirs_exist_ok=True)
            if _tk_source.is_dir():
                _runtime_tk.mkdir(parents=True, exist_ok=True)
                shutil.copytree(_tk_source, _runtime_tk, dirs_exist_ok=True)
        except OSError:
            pass
    if (_runtime_tcl / "init.tcl").is_file():
        os.environ["TCL_LIBRARY"] = str(_runtime_tcl)
    if (_runtime_tk / "tk.tcl").is_file():
        os.environ["TK_LIBRARY"] = str(_runtime_tk)

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ModuleNotFoundError as exc:
    if getattr(sys, "frozen", False):
        try:
            log_dir = app_data_dir()
            log_dir.mkdir(parents=True, exist_ok=True)
            (log_dir / "startup.log").write_text(
                f"Falha ao carregar a interface: {exc}\n"
                f"MEIPASS={getattr(sys, '_MEIPASS', '')}\n"
                f"sys.path={sys.path}\n",
                encoding="utf-8",
            )
        except OSError:
            pass
    raise

# Pillow is intentionally loaded only when a preview is requested. Importing it
# during startup adds noticeable latency to the desktop window.
Image = None
ImageTk = None

from typing import Any

from url_safety import validate_url
from app_version import APP_NAME, APP_VERSION, UPDATE_MANIFEST_URL


BG = "#0B100E"
PANEL = "#121916"
PANEL_SOFT = "#17211D"
BORDER = "#26332D"
TEXT = "#F0F4EE"
MUTED = "#92A097"
ACCENT = "#C5F27A"
ACCENT_HOVER = "#D4FF8F"
RED = "#F08D82"
MAX_HISTORY_ITEMS = 8
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp", ".tif", ".tiff"}
VIDEO_EXTENSIONS = {".mp4", ".m4v", ".webm", ".mov", ".avi", ".mkv"}
QUALITY_PRESETS = ("Melhor disponível", "2160p", "1440p", "1080p", "720p", "480p", "360p", "240p")

# TikTok increasingly serves a challenge page to generic web requests. yt-dlp
# already contains a supported mobile API fallback; an ephemeral install id
# enables it without storing cookies, accounts, or other credentials.
_TIKTOK_IID = str(7250000000000000000 + secrets.randbelow(7509999899994577))


def app_resource_path(relative: str) -> Path:
    """Return a bundled resource path when running from a PyInstaller build."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative


def _ensure_pillow() -> bool:
    global Image, ImageTk
    if Image is not None and ImageTk is not None:
        return True
    try:
        from PIL import Image as pillow_image, ImageTk as pillow_image_tk
    except ImportError:
        return False
    Image = pillow_image
    ImageTk = pillow_image_tk
    return True


@lru_cache(maxsize=8)
def media_tool(name: str) -> str | None:
    bundled = app_resource_path(f"tools/{name}")
    if bundled.is_file():
        return str(bundled)
    return shutil.which(name)


def _history_file() -> Path:
    return app_data_dir() / "history.json"


def _settings_file() -> Path:
    return app_data_dir() / "settings.json"


def _load_settings() -> dict[str, Any]:
    try:
        raw = json.loads(_settings_file().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _save_settings(settings: dict[str, Any]) -> bool:
    try:
        path = _settings_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
        return True
    except OSError:
        return False


def _saved_chrome_cookie_file() -> str:
    """Reuse the cookies.txt the user exported before, while it still exists."""
    saved = _load_settings().get("chrome_cookie_file")
    if not isinstance(saved, str) or not saved.strip():
        return ""
    try:
        return str(Path(saved).expanduser()) if Path(saved).expanduser().is_file() else ""
    except OSError:
        return ""


_VALID_FORMATS = ("MP4", "MP3", "Imagem")


def _saved_preset(key: str, allowed: tuple[str, ...], fallback: str) -> str:
    """Read a remembered dropdown/button choice, ignoring stale values."""
    value = _load_settings().get(key)
    return value if isinstance(value, str) and value in allowed else fallback


def _default_download_dir() -> Path:
    settings = _load_settings()
    saved = settings.get("download_dir")
    if isinstance(saved, str) and saved.strip():
        return Path(saved).expanduser()
    return app_data_dir() / "Downloads"


def _quality_values(available_heights: list[int] | None = None) -> tuple[str, ...]:
    heights = sorted({int(height) for height in (available_heights or []) if int(height) > 0}, reverse=True)
    return (QUALITY_PRESETS[0],) + tuple(f"{height}p" for height in heights)


def _load_history(path: Path) -> list[dict[str, str]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    items: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            continue
        file_path = Path(item["path"])
        if not file_path.is_file():
            continue
        entry = {
            "title": str(item.get("title") or file_path.name)[:180],
            "platform": str(item.get("platform") or "Vídeo")[:40],
            "path": str(file_path),
            "saved_at": str(item.get("saved_at") or "")[:32],
        }
        raw_url = item.get("url")
        if isinstance(raw_url, str) and raw_url.strip()[:8].lower().startswith(("http://", "https:")):
            entry["url"] = raw_url.strip()[:2048]
        items.append(entry)
        if len(items) >= MAX_HISTORY_ITEMS:
            break
    return items


def _save_history(path: Path, items: list[dict[str, str]]) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(items[:MAX_HISTORY_ITEMS], ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
        return True
    except OSError:
        return False


def _quiet_logger() -> Any:
    class QuietLogger:
        def debug(self, _message: str) -> None:
            pass

        def warning(self, _message: str) -> None:
            pass

        def error(self, _message: str) -> None:
            pass

    return QuietLogger()


def _parse_item_selection(text: str, count: int) -> set[int] | None:
    """Turn '1,3,5' or '1-3' into 1-based indices; None means every item.

    Values outside 1..count are dropped. Empty text, 'todos'/'all' or no valid
    number returns None so the whole carousel is downloaded.
    """
    cleaned = (text or "").strip().lower()
    if not cleaned or cleaned in {"todos", "todas", "all", "tudo", "*"}:
        return None
    chosen: set[int] = set()
    for part in re.split(r"[,\s]+", cleaned):
        part = part.strip()
        if not part:
            continue
        range_match = re.fullmatch(r"(\d+)\s*-\s*(\d+)", part)
        if range_match:
            start, end = int(range_match.group(1)), int(range_match.group(2))
            for value in range(min(start, end), max(start, end) + 1):
                if 1 <= value <= count:
                    chosen.add(value)
        elif part.isdigit():
            value = int(part)
            if 1 <= value <= count:
                chosen.add(value)
    return chosen or None


def _split_links(text: str) -> list[str]:
    """Pull the http(s) links out of pasted text, de-duplicated, order kept."""
    found: list[str] = []
    for token in re.split(r"\s+", (text or "").strip()):
        token = token.strip().strip(",;")
        if token[:7].lower() == "http://" or token[:8].lower() == "https://":
            if token not in found:
                found.append(token)
    return found


def _is_instagram_url(source_url: str) -> bool:
    host = (urllib.parse.urlparse(source_url).hostname or "").lower().rstrip(".")
    return host == "instagram.com" or host.endswith(".instagram.com")


def _is_instagram_post_url(source_url: str) -> bool:
    if not _is_instagram_url(source_url):
        return False
    path_parts = [part for part in urllib.parse.urlparse(source_url).path.split("/") if part]
    return bool(path_parts and path_parts[0].lower() in {"p", "reel", "tv"})


def _decode_private_text(value: str) -> str:
    return base64.b64decode(value).decode("ascii")


_PRIVATE_DOMAIN_A = _decode_private_text("cG9ybm9jYXJpb2NhLmNvbQ==")
_PRIVATE_DOMAIN_B = _decode_private_text("eGhhY2Nlc3MuY29t")
_PRIVATE_CDN_SUFFIX = _decode_private_text("eGhjZG4uY29t")
_PRIVATE_EXTRACTOR = _decode_private_text("WFZpZGVvcw==")
_PRIVATE_PLAYER_HOST = f"videos.{_PRIVATE_DOMAIN_A}"
_PRIVATE_CDN_PLAYER_HOST = f"{_decode_private_text('dmlkZW8tbnNz')}.{_PRIVATE_CDN_SUFFIX}"


def _site_host(source_url: str) -> str:
    return (urllib.parse.urlparse(source_url).hostname or "").lower().rstrip(".")


def _is_private_domain(source_url: str, domain: str) -> bool:
    host = _site_host(source_url)
    return host == domain or host.endswith(f".{domain}")


def _is_private_video_url(source_url: str) -> bool:
    if not _is_private_domain(source_url, _PRIVATE_DOMAIN_B):
        return False
    path_parts = [part for part in urllib.parse.urlparse(source_url).path.split("/") if part]
    return bool(path_parts and path_parts[0].lower() == "videos")


_KWAI_DOMAINS = ("kwai.com", "kuaishou.com", "kw.ai")


def _is_kwai_url(source_url: str) -> bool:
    host = _site_host(source_url)
    return any(host == domain or host.endswith(f".{domain}") for domain in _KWAI_DOMAINS)


def _decode_js_string(value: str) -> str:
    """Decode the common JS escape sequences that Kwai's SSR payload emits."""
    def _unicode(match: "re.Match[str]") -> str:
        return chr(int(match.group(1), 16))

    text = re.sub(r"\\u([0-9a-fA-F]{4})", _unicode, value)
    return text.replace("\\/", "/").replace('\\"', '"').replace("\\n", " ").replace("\\t", " ").strip()


def _http_text(url: str, referer: str = "", max_bytes: int = 20 * 1024 * 1024) -> str:
    safe_url = validate_url(url)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/146 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    request = urllib.request.Request(safe_url, headers=headers)
    with _safe_urlopen(request, timeout=30) as response:
        body = response.read(max_bytes + 1)
    if len(body) > max_bytes:
        raise ValueError("A página do site excede o limite de análise do ClipLink.")
    return body.decode("utf-8", errors="replace")


class _PublicRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Revalidate every redirect so public URLs cannot reach local targets."""

    def redirect_request(
        self,
        request: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        try:
            safe_url = validate_url(newurl)
        except ValueError as exc:
            raise ValueError("O site redirecionou para um endereço não público.") from exc
        return super().redirect_request(request, fp, code, msg, headers, safe_url)


_SAFE_HTTP_OPENER = urllib.request.build_opener(_PublicRedirectHandler)


def _safe_urlopen(request: urllib.request.Request, timeout: int):
    """Open a URL while enforcing public-target checks on redirects."""
    return _SAFE_HTTP_OPENER.open(request, timeout=timeout)


def _html_meta(content: str, name: str) -> str | None:
    expected = name.casefold()
    for tag in re.findall(r"<meta\b[^>]*>", content, flags=re.IGNORECASE):
        attributes = {
            key.casefold(): html.unescape(value).strip()
            for key, value in re.findall(r"([:\w-]+)\s*=\s*[\"']([^\"']*)[\"']", tag)
        }
        if attributes.get("property", "").casefold() == expected or attributes.get("name", "").casefold() == expected:
            value = attributes.get("content")
            if value:
                return value
    return None


def _html_title(content: str) -> str | None:
    match = re.search(r"<title\b[^>]*>(.*?)</title>", content, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    value = re.sub(r"\s+", " ", html.unescape(match.group(1))).strip()
    return value or None


def _public_media_url(value: str, source_url: str) -> str | None:
    """Normalize a media URL found in public HTML and enforce URL safety."""
    candidate = html.unescape(str(value)).replace("\\/", "/").strip()
    if not candidate or candidate.startswith(("data:", "blob:", "javascript:")):
        return None
    candidate = urllib.parse.urljoin(source_url, candidate)
    try:
        return validate_url(candidate)
    except ValueError:
        return None


def _media_url_extension(media_url: str) -> str:
    path = urllib.parse.urlparse(media_url).path.lower()
    suffix = Path(path).suffix.lstrip(".")
    if suffix == "m3u8":
        return "mp4"
    return suffix if suffix in {"mp4", "m4v", "webm", "mov", "ts"} else "mp4"


def _media_url_height(media_url: str) -> int | None:
    path = urllib.parse.urlparse(media_url).path.lower()
    matches = re.findall(r"(?:^|[._/-])(\d{3,4})p(?:[._/-]|$)", path)
    matches += re.findall(r"(?:^|[._/-])(\d{3,4})x(\d{3,4})(?:[._/-]|$)", path)
    values: list[int] = []
    for value in matches:
        if isinstance(value, tuple):
            value = value[-1]
        if str(value).isdigit() and int(value) > 0:
            values.append(int(value))
    return max(values) if values else None


_PLAYER_CONFIG_KEYS = (
    "file", "src", "source", "hls", "hlsurl", "hls_url", "m3u8",
    "videourl", "video_url", "contenturl", "stream", "streamurl", "playurl",
)

# Widgets that are never the media the person asked for.
_NON_PLAYER_EMBED_HOSTS = (
    "doubleclick.net", "googlesyndication.com", "google-analytics.com",
    "googletagmanager.com", "facebook.com", "facebook.net", "disqus.com",
    "recaptcha.net", "google.com/recaptcha", "exoclick.com", "juicyads.com",
    "trafficjunky.net", "adsterra.com", "popads.net", "hotjar.com",
)


def _json_ld_media_urls(page: str) -> list[str]:
    """Read schema.org VideoObject blocks, a standard the page publishes itself."""
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key in ("contentUrl", "contentURL", "embedUrl", "embedURL"):
                value = node.get(key)
                if isinstance(value, str) and value.strip():
                    found.append(value.strip())
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for block in re.findall(
        r"<script[^>]+type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
        page,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        try:
            walk(json.loads(html.unescape(block.strip())))
        except (ValueError, TypeError):
            continue
    return found


def _player_config_media_urls(page: str) -> list[str]:
    """Read the URL out of the player keys a page embeds in its own JSON.

    Many players point at an extensionless streaming endpoint, which the
    media-extension scan cannot see. Only well-known player keys are read, so
    unrelated links on the page are not mistaken for the media.
    """
    keys = "|".join(_PLAYER_CONFIG_KEYS)
    pattern = rf"""[\"'](?:{keys})[\"']\s*:\s*[\"'](https?://[^\"'\s]+)[\"']"""
    return [
        html.unescape(match).replace("\\/", "/")
        for match in re.findall(pattern, page, flags=re.IGNORECASE)
    ]


def _embedded_player_urls(page: str, source_url: str, limit: int = 4) -> list[str]:
    """List the iframe players a page points at, skipping ad and widget frames."""
    embeds: list[str] = []
    for tag in re.findall(r"<iframe\b[^>]*>", page, flags=re.IGNORECASE):
        attributes = {
            key.casefold(): html.unescape(value).strip()
            for key, value in re.findall(r"([:\w-]+)\s*=\s*[\"']([^\"']*)[\"']", tag)
        }
        raw = attributes.get("src") or attributes.get("data-src") or attributes.get("data-lazy-src")
        if not raw:
            continue
        candidate = _public_media_url(raw, source_url)
        if not candidate:
            continue
        lowered = candidate.casefold()
        if any(host in lowered for host in _NON_PLAYER_EMBED_HOSTS):
            continue
        if candidate not in embeds and candidate != source_url:
            embeds.append(candidate)
        if len(embeds) >= limit:
            break
    return embeds


def _generic_media_info(source_url: str, page: str | None = None) -> dict[str, Any]:
    """Extract a public media URL from common HTML player conventions.

    This is deliberately limited to URLs explicitly published by the page. It
    does not execute page JavaScript, access accounts, or bypass protected
    players; sites with a dedicated yt-dlp extractor are handled first.
    """
    from yt_dlp.utils import DownloadError

    if page is None:
        page = _http_text(source_url)
    video_values: list[str] = []
    video_values.extend(_json_ld_media_urls(page))
    for meta_name in (
        "og:video:secure_url",
        "og:video:url",
        "og:video",
        "twitter:player:stream",
    ):
        value = _html_meta(page, meta_name)
        if value:
            video_values.append(value)

    for tag in re.findall(r"<(?:video|source)\b[^>]*>", page, flags=re.IGNORECASE):
        attributes = {
            key.casefold(): html.unescape(value).strip()
            for key, value in re.findall(r"([:\w-]+)\s*=\s*[\"']([^\"']*)[\"']", tag)
        }
        for key in ("src", "data-src", "data-video", "data-file"):
            if attributes.get(key):
                video_values.append(attributes[key])

    normalized_page = html.unescape(page).replace("\\/", "/")
    video_values.extend(_player_config_media_urls(page))
    video_values.extend(
        match.group(0)
        for match in re.finditer(
            r"https?://[^\"'<>\s\\]+?\.(?:m3u8|mp4|m4v|webm|mov)(?:\?[^\"'<>\s\\]*)?",
            normalized_page,
            flags=re.IGNORECASE,
        )
    )

    media_urls: list[str] = []
    for value in video_values:
        media_url = _public_media_url(value, source_url)
        if media_url and media_url not in media_urls:
            media_urls.append(media_url)

    image_candidates = _public_image_candidates(page, source_url)
    image_url = image_candidates[0] if image_candidates else None
    if not media_urls and image_url:
        image_extension = _image_extension(image_url)
        info: dict[str, Any] = {
            "id": urllib.parse.urlparse(source_url).path.rstrip("/").split("/")[-1] or "image",
            "title": _html_meta(page, "og:title") or _html_meta(page, "twitter:title") or _html_title(page) or "Imagem pública",
            "extractor_key": "Site público",
            "webpage_url": source_url,
            "ext": image_extension.lstrip("."),
            "mime_type": mimetypes.guess_type(f"image{image_extension}")[0] or "image/jpeg",
            "thumbnail": image_url,
            "_cliplink_direct_url": image_url,
            "_cliplink_generic_adapter": True,
        }
        return info

    if not media_urls:
        raise DownloadError("Não encontrei uma mídia pública exposta nesta página.")

    formats: list[dict[str, Any]] = []
    for index, media_url in enumerate(media_urls, start=1):
        height = _media_url_height(media_url)
        formats.append({
            "format_id": f"{height}p" if height else f"source{index}",
            "url": media_url,
            "ext": _media_url_extension(media_url),
            "height": height,
            "vcodec": "unknown",
            "acodec": "unknown",
        })
    best_format = max(
        formats,
        key=lambda item: (item.get("height") or 0, -formats.index(item)),
    )
    poster = image_candidates[0] if image_candidates else None
    title = _html_meta(page, "og:title") or _html_meta(page, "twitter:title") or _html_title(page) or "Vídeo público"
    return {
        "id": urllib.parse.urlparse(source_url).path.rstrip("/").split("/")[-1] or "video",
        "title": title,
        "extractor_key": "Site público",
        "webpage_url": source_url,
        "ext": best_format["ext"],
        "formats": formats,
        "thumbnail": poster,
        "_cliplink_direct_url": best_format["url"],
        "_cliplink_generic_adapter": True,
    }


def _is_extractor_miss(exc: Exception) -> bool:
    message = str(exc).casefold()
    return "unsupported url" in message or "no suitable extractor" in message or "no extractor" in message


def _public_html_info(ydl: Any, source_url: str) -> dict[str, Any]:
    """Read the page itself, then follow one level of embedded player.

    Sites without a dedicated extractor often host nothing but an iframe
    pointing at the real player. Following that single hop lets the regular
    yt-dlp extractors handle the embed, and keeps the generic reader as the
    last resort. Only public URLs are followed and nothing is nested further.
    """
    page = _http_text(source_url)
    try:
        return _generic_media_info(source_url, page)
    except Exception as page_error:
        for embed in _embedded_player_urls(page, source_url):
            try:
                info = ydl.extract_info(embed, download=False)
                if isinstance(info, dict):
                    return info
            except Exception as exc:
                if not _is_extractor_miss(exc):
                    continue
            try:
                return _generic_media_info(embed)
            except Exception:
                continue
        raise page_error


def _extract_public_info(ydl: Any, source_url: str) -> dict[str, Any]:
    """Use yt-dlp first, then the narrow public-HTML fallback when needed."""
    custom_info = _custom_media_info(source_url)
    if custom_info is not None:
        return custom_info
    try:
        info = ydl.extract_info(source_url, download=False)
    except Exception as exc:
        if not _is_extractor_miss(exc):
            raise
        info = _public_html_info(ydl, source_url)
    if not isinstance(info, dict):
        from yt_dlp.utils import DownloadError
        raise DownloadError("Não encontrei uma mídia neste link.")
    return info


def _kwai_photo_id_from_url(value: str) -> str | None:
    """Extract the numeric photo id Kwai uses to key its videos.

    The share page carries the requested video alongside recommendations, so
    the extractor needs the exact id to pick the correct ``main_mv_urls`` block
    out of the SSR payload. Order of preference: URL path (``/@user/video/<id>``
    or ``/video/<id>``), then common query parameters.
    """
    try:
        parsed = urllib.parse.urlparse(value)
    except ValueError:
        return None
    parts = [part for part in parsed.path.split("/") if part]
    for index, part in enumerate(parts[:-1]):
        if part.lower() == "video" and parts[index + 1].isdigit():
            return parts[index + 1]
    query = urllib.parse.parse_qs(parsed.query)
    for key in ("photoId", "photo_id", "share_item_info"):
        candidates = query.get(key) or []
        for candidate in candidates:
            if candidate.isdigit():
                return candidate
    return None


def _kwai_media_info(source_url: str) -> dict[str, Any]:
    """Resolve Kwai share links to the actual video URL exposed in the SSR payload.

    yt-dlp currently ships no Kwai extractor. The share page embeds the
    requested video together with two or three recommendations, each with its
    own ``main_mv_urls`` block, so the extractor must anchor on the requested
    ``photo_id`` instead of taking whichever block appears first.
    """
    from yt_dlp.utils import DownloadError

    page = _http_text(source_url)
    # Kwai's SSR payload stringifies slashes as ``/``. Normalize those plus
    # the ``\/`` escape so the URL regex matches both the IIFE body and any
    # plain JSON fragments.
    normalized = page.replace("\\u002F", "/").replace("\\/", "/")

    target_id = _kwai_photo_id_from_url(source_url)
    if not target_id:
        canonical = _html_meta(page, "og:url") or ""
        target_id = _kwai_photo_id_from_url(canonical)
    if not target_id:
        canonical_match = re.search(
            r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"',
            page,
            flags=re.IGNORECASE,
        )
        if canonical_match:
            target_id = _kwai_photo_id_from_url(canonical_match.group(1))

    main_mv_block: str | None = None
    if target_id:
        anchor = re.search(r'photo_id_str:"' + re.escape(target_id) + r'"', normalized)
        if anchor:
            tail_match = re.search(r"main_mv_urls:(\[[^\]]+\])", normalized[anchor.end():])
            if tail_match:
                main_mv_block = tail_match.group(1)
            else:
                head_matches = list(re.finditer(r"main_mv_urls:(\[[^\]]+\])", normalized[:anchor.start()]))
                if head_matches:
                    main_mv_block = head_matches[-1].group(1)
    if main_mv_block is None:
        first_block = re.search(r"main_mv_urls:(\[[^\]]+\])", normalized)
        main_mv_block = first_block.group(1) if first_block else None
    if main_mv_block is None:
        raise DownloadError("Esse link do Kwai não trouxe um arquivo de vídeo público.")

    media_urls: list[str] = []
    for match in re.finditer(r'url:"([^"]+\.mp4[^"]*)"', main_mv_block):
        candidate = _decode_js_string(match.group(1))
        try:
            safe_candidate = validate_url(candidate)
        except ValueError:
            continue
        if safe_candidate not in media_urls:
            media_urls.append(safe_candidate)
    if not media_urls:
        raise DownloadError("Esse link do Kwai não trouxe um arquivo de vídeo público.")

    # Match a cover image whose upload path (``/upic/YYYY/MM/DD/HH/``) comes
    # from the same video — otherwise a recommendation's cover would be shown
    # in the preview and saved alongside the download.
    poster_url: str | None = None
    mp4_segments = urllib.parse.urlparse(media_urls[0]).path.split("/")
    upload_prefix = ""
    if "upic" in mp4_segments:
        marker = mp4_segments.index("upic")
        if len(mp4_segments) >= marker + 5:
            upload_prefix = "/" + "/".join(mp4_segments[marker:marker + 5]) + "/"
    if upload_prefix:
        for match in re.finditer(r'url:"([^"]+\.(?:webp|jpg|jpeg|png)[^"]*)"', normalized):
            candidate = _decode_js_string(match.group(1))
            if upload_prefix in urllib.parse.urlparse(candidate).path:
                try:
                    poster_url = validate_url(candidate)
                    break
                except ValueError:
                    continue

    # The IIFE minifies strings into single-letter variables, so caption and
    # user_name are rarely present as text. Fall back to the author handle in
    # the URL path (``/@puratentacao/video/...``) or the ``authorKwaiId`` query.
    author_match = re.search(r"/@([^/]+)/video/", urllib.parse.urlparse(source_url).path)
    author_handle = author_match.group(1) if author_match else ""
    if not author_handle:
        for key in ("authorKwaiId", "kwai_id"):
            values = urllib.parse.parse_qs(urllib.parse.urlparse(source_url).query).get(key) or []
            if values:
                author_handle = values[0]
                break

    photo_id = target_id or (
        urllib.parse.urlparse(source_url).path.rstrip("/").split("/")[-1] or "kwai"
    )
    title = f"Kwai @{author_handle} [{photo_id}]" if author_handle else f"Kwai {photo_id}"

    formats: list[dict[str, Any]] = []
    for index, media_url in enumerate(media_urls, start=1):
        formats.append({
            "format_id": f"mirror{index}",
            "url": media_url,
            "ext": "mp4",
            "height": None,
            "vcodec": "unknown",
            "acodec": "unknown",
        })

    return {
        "id": photo_id,
        "title": title,
        "uploader": author_handle or None,
        "extractor_key": "Kwai",
        "webpage_url": source_url,
        "ext": "mp4",
        "formats": formats,
        "thumbnail": poster_url,
        "_cliplink_direct_url": formats[0]["url"],
        "_cliplink_generic_adapter": True,
    }


def _custom_media_info(source_url: str) -> dict[str, Any] | None:
    """Extract public player URLs for sites without a yt-dlp extractor."""
    from yt_dlp.utils import DownloadError

    if _is_kwai_url(source_url):
        return _kwai_media_info(source_url)

    if _is_private_domain(source_url, _PRIVATE_DOMAIN_A):
        page = _http_text(source_url)
        iframe_match = re.search(
            rf'<(?:iframe|embed)[^>]+(?:src|data-src)=["\']([^"\']*{re.escape(_PRIVATE_PLAYER_HOST)}/embed/[^"\']+)',
            page,
            flags=re.IGNORECASE,
        )
        if not iframe_match:
            raise DownloadError("Não encontrei o player público nesta página.")
        embed_url = urllib.parse.urljoin(source_url, html.unescape(iframe_match.group(1)))
        embed_page = _http_text(embed_url, referer=source_url)
        source_match = re.search(
            r'<source[^>]+src=["\']([^"\']+)', embed_page, flags=re.IGNORECASE
        )
        if not source_match:
            source_match = re.search(
                rf'https://{re.escape(_PRIVATE_PLAYER_HOST)}/[^"\'\s<>]+\.(?:mp4|m3u8)[^"\'\s<>]*',
                embed_page,
                flags=re.IGNORECASE,
            )
            media_url = source_match.group(0) if source_match else None
        else:
            media_url = urllib.parse.urljoin(embed_url, html.unescape(source_match.group(1)))
        if not media_url:
            raise DownloadError("O site não disponibilizou o arquivo de vídeo público.")
        poster_match = re.search(r'(?:poster|data-poster)=["\']([^"\']+)', embed_page, flags=re.IGNORECASE)
        poster = (
            html.unescape(poster_match.group(1)).strip() if poster_match else None
        ) or _html_meta(embed_page, "og:image") or _html_meta(page, "og:image")
        title = _html_meta(page, "og:title") or _html_meta(embed_page, "og:title") or "Vídeo público"
        height_match = re.search(r"_(\d{3,4})p", media_url)
        height = int(height_match.group(1)) if height_match else None
        format_row: dict[str, Any] = {
            "format_id": f"{height}p" if height else "original",
            "url": media_url,
            "ext": "mp4" if ".m3u8" not in media_url.lower() else "mp4",
            "height": height,
            "vcodec": "unknown",
            "acodec": "unknown",
        }
        return {
            "id": urllib.parse.urlparse(source_url).path.rstrip("/").split("/")[-1] or "video",
            "title": title,
            "extractor_key": "Site público",
            "webpage_url": source_url,
            "ext": "mp4",
            "formats": [format_row],
            "thumbnail": poster,
            "_cliplink_direct_url": media_url,
            "_cliplink_private_adapter": True,
        }

    if _is_private_domain(source_url, _PRIVATE_DOMAIN_B):
        if not _is_private_video_url(source_url):
            path = urllib.parse.urlparse(source_url).path.lower()
            if path.startswith("/search"):
                raise DownloadError("Cole o link individual de um vídeo; páginas de busca não são arquivos para baixar.")
            return None
        page = _http_text(source_url)
        normalized = html.unescape(page).replace("\\/", "/")
        hls_matches = re.findall(
            rf'https://[^"\'\s<>]+{re.escape(".m3u8")}[^"\'\s<>]*', normalized, flags=re.IGNORECASE
        )
        mp4_matches = re.findall(
            rf'https://video[^"\'\s<>]+{re.escape(".h264.mp4")}[^"\'\s<>]*', normalized, flags=re.IGNORECASE
        )
        media_url = hls_matches[0] if hls_matches else (mp4_matches[0] if mp4_matches else None)
        if not media_url:
            raise DownloadError("O site não disponibilizou um arquivo de vídeo público nesta página.")
        poster_match = re.search(r'(?:poster|data-poster)=["\']([^"\']+)', normalized, flags=re.IGNORECASE)
        poster = (
            html.unescape(poster_match.group(1)).strip() if poster_match else None
        ) or _html_meta(page, "og:image")
        title = _html_meta(page, "og:title") or "Vídeo público"
        heights = [int(value) for value in re.findall(r"(?:^|[=:,])(?:\d+x\d+:)?(\d{3,4})p", media_url)]
        height = max(heights) if heights else None
        return {
            "id": urllib.parse.urlparse(source_url).path.rstrip("/").split("/")[-1] or "video",
            "title": title,
            "extractor_key": "Site público",
            "webpage_url": source_url,
            "ext": "mp4",
            "formats": [{
                "format_id": f"{height}p" if height else "original",
                "url": media_url,
                "ext": "mp4",
                "height": height,
                "vcodec": "unknown",
                "acodec": "unknown",
            }],
            "thumbnail": poster,
            "_cliplink_direct_url": media_url,
            "_cliplink_private_adapter": True,
        }
    return None


def _media_entries(info: dict[str, Any]) -> list[dict[str, Any]]:
    entries = info.get("entries")
    if not isinstance(entries, (list, tuple)):
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def _best_thumbnail_url(info: dict[str, Any]) -> str | None:
    # For Instagram photo entries yt-dlp exposes the original CDN URL in
    # ``thumbnail`` and only lists resized 150/240/320/480/667 variants in
    # ``thumbnails``. Prefer the direct URL so downloads do not save a small
    # preview image instead of the original photo.
    direct_url = info.get("thumbnail")
    if isinstance(direct_url, str) and direct_url.lower().startswith(("http://", "https://")):
        return direct_url
    candidates = info.get("thumbnails") or []
    if isinstance(candidates, dict):
        candidates = [candidates]
    urls: list[tuple[int, str]] = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        url = candidate.get("url")
        if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
            continue
        width = candidate.get("width") or 0
        height = candidate.get("height") or 0
        try:
            score = int(width) * int(height)
        except (TypeError, ValueError):
            score = 0
        urls.append((score, url))
    if not urls and isinstance(info.get("thumbnail"), str):
        return info["thumbnail"]
    return max(urls, key=lambda item: item[0])[1] if urls else None


def _preview_urls(info: dict[str, Any]) -> list[str]:
    items = _media_entries(info) or [info]
    urls: list[str] = []
    for item in items:
        url = _best_thumbnail_url(item)
        if url and url not in urls:
            urls.append(url)
    return urls


def _json_ld_image_urls(page: str) -> list[str]:
    """Read schema.org ImageObject / image fields the page publishes itself."""
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key in ("contentUrl", "contentURL", "url", "image", "thumbnailUrl"):
                value = node.get(key)
                if isinstance(value, str) and value.strip():
                    found.append(value.strip())
                elif isinstance(value, (dict, list)):
                    walk(value)
            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for block in re.findall(
        r"<script[^>]+type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
        page,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        try:
            walk(json.loads(html.unescape(block.strip())))
        except (ValueError, TypeError):
            continue
    return found


def _public_image_candidates(page: str, source_url: str) -> list[str]:
    """List public image URLs the page declares, in order of preference.

    Only images the page publishes about itself are read: social-card meta
    tags, the canonical image link, schema.org image fields, and finally the
    largest option offered by a lead ``<img>`` ``srcset``. Decorative sprites
    and tracking pixels are not pulled from arbitrary ``<img src>`` tags.
    """
    raw: list[str] = []
    for meta_name in (
        "og:image:secure_url", "og:image:url", "og:image",
        "twitter:image", "twitter:image:src",
    ):
        value = _html_meta(page, meta_name)
        if value:
            raw.append(value)

    link_match = re.search(
        r"<link\b[^>]*\brel\s*=\s*[\"'](?:image_src|apple-touch-icon)[\"'][^>]*>",
        page,
        flags=re.IGNORECASE,
    )
    if link_match:
        href = re.search(r"\bhref\s*=\s*[\"']([^\"']+)[\"']", link_match.group(0), flags=re.IGNORECASE)
        if href:
            raw.append(href.group(1))

    raw.extend(_json_ld_image_urls(page))

    first_srcset = re.search(r"<img\b[^>]*\bsrcset\s*=\s*[\"']([^\"']+)[\"']", page, flags=re.IGNORECASE)
    if first_srcset:
        widest, widest_w = None, -1
        for part in first_srcset.group(1).split(","):
            bits = part.strip().split()
            if not bits:
                continue
            width = 0
            if len(bits) > 1 and bits[1].endswith("w") and bits[1][:-1].isdigit():
                width = int(bits[1][:-1])
            if width >= widest_w:
                widest, widest_w = bits[0], width
        if widest:
            raw.append(widest)

    video_suffixes = {".m3u8", ".mp4", ".m4v", ".webm", ".mov", ".ts"}
    candidates: list[str] = []
    for value in raw:
        image_url = _public_media_url(value, source_url)
        if not image_url or image_url in candidates:
            continue
        suffix = Path(urllib.parse.urlparse(image_url).path).suffix.lower()
        if suffix in video_suffixes:
            continue
        candidates.append(image_url)
    return candidates


def _looks_like_image(info: dict[str, Any], source_url: str = "") -> bool:
    formats = info.get("formats") or []
    extension = str(info.get("ext") or "").lower()
    mime_type = str(info.get("mime_type") or "").lower()
    if extension in {item.lstrip(".") for item in IMAGE_EXTENSIONS} or mime_type.startswith("image/"):
        return True
    # Instagram's public extractor exposes photos as a thumbnail-only item and
    # raises "There is no video in this post" unless no-format errors are ignored.
    return bool(_is_instagram_url(source_url) and not formats and not info.get("duration") and _best_thumbnail_url(info))


def _system_memory_bytes() -> int:
    """Read total physical memory without adding a runtime dependency."""
    try:
        if os.name == "nt":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys)
        else:
            with open("/proc/meminfo", "r", encoding="ascii") as stream:
                for line in stream:
                    if line.startswith("MemTotal:"):
                        return int(line.split()[1]) * 1024
    except (OSError, ValueError, AttributeError):
        pass
    return 0


@lru_cache(maxsize=1)
def _download_tuning() -> dict[str, int]:
    """Choose bounded throughput settings from the machine's memory size."""
    total_memory = _system_memory_bytes()
    gib = 1024 ** 3
    if total_memory >= 16 * gib:
        return {
            "buffersize": 4 * 1024 * 1024,
            "http_chunk_size": 16 * 1024 * 1024,
            "concurrent_fragment_downloads": 6,
        }
    if total_memory >= 8 * gib:
        return {
            "buffersize": 2 * 1024 * 1024,
            "http_chunk_size": 8 * 1024 * 1024,
            "concurrent_fragment_downloads": 4,
        }
    return {
        "buffersize": 1024 * 1024,
        "http_chunk_size": 4 * 1024 * 1024,
        "concurrent_fragment_downloads": 2,
    }


class ClipLinkMessage(ValueError):
    """An error whose text is already written for the person using the app."""


_CHROME_COOKIE_HOSTS = ("instagram.com",)
_CHROME_APP_BOUND_TAG = b"v20"


def _chrome_user_data_dir() -> Path | None:
    """Return the Chrome profile root of this machine, when it exists."""
    override = os.environ.get("CLIPLINK_CHROME_USER_DATA", "").strip()
    if override:
        candidate: Path | None = Path(override).expanduser()
    elif os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "").strip()
        candidate = Path(local) / "Google" / "Chrome" / "User Data" if local else None
    elif sys.platform == "darwin":
        candidate = Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
    else:
        candidate = Path.home() / ".config" / "google-chrome"
    try:
        return candidate if candidate is not None and candidate.is_dir() else None
    except OSError:
        return None


def _chrome_cookie_databases(user_data: Path) -> list[Path]:
    """List the cookie database of every Chrome profile under ``user_data``."""
    databases: list[Path] = []
    try:
        profiles = sorted(user_data.iterdir())
    except OSError:
        return databases
    for profile in profiles:
        if not profile.is_dir():
            continue
        for candidate in (profile / "Network" / "Cookies", profile / "Cookies"):
            if candidate.is_file():
                databases.append(candidate)
                break
    return databases


def _file_is_readable(path: Path) -> bool:
    """Chrome keeps its cookie database locked while it runs; detect that here."""
    try:
        with path.open("rb") as handle:
            handle.read(1)
    except OSError:
        return False
    return True


def _chrome_uses_app_bound_encryption(user_data: Path) -> bool:
    """Chrome 127+ wraps the cookie key so only Chrome itself can unwrap it."""
    try:
        state = json.loads((user_data / "Local State").read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return False
    os_crypt = state.get("os_crypt") if isinstance(state, dict) else None
    return isinstance(os_crypt, dict) and bool(os_crypt.get("app_bound_encrypted_key"))


def _cookie_encryption_tags(database: Path, host_suffix: str) -> set[bytes]:
    """Return the encryption tags Chrome stored for the cookies of one site."""
    tags: set[bytes] = set()
    temporary = Path(tempfile.mkdtemp(prefix="cliplink-cookies-"))
    try:
        copy = temporary / "Cookies"
        shutil.copy(database, copy)
        connection = sqlite3.connect(str(copy))
        try:
            rows = connection.execute(
                "SELECT encrypted_value FROM cookies WHERE host_key LIKE ?",
                (f"%{host_suffix}",),
            ).fetchall()
        finally:
            connection.close()
        tags = {bytes(value or b"")[:3] for (value,) in rows}
    except (OSError, ValueError, sqlite3.Error):
        return set()
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    return tags


def _chrome_session_problem() -> str | None:
    """Explain why the live Chrome session cannot be read, or return None."""
    user_data = _chrome_user_data_dir()
    if user_data is None:
        return (
            "Não encontrei um perfil do Chrome neste computador. "
            "Exporte os cookies do Instagram para um cookies.txt e selecione esse arquivo no ClipLink."
        )
    databases = _chrome_cookie_databases(user_data)
    if not databases:
        return (
            "O perfil do Chrome deste computador não tem um banco de cookies para ler. "
            "Exporte os cookies do Instagram para um cookies.txt e selecione esse arquivo no ClipLink."
        )
    readable = [database for database in databases if _file_is_readable(database)]
    if not readable:
        return (
            "O Chrome está aberto e mantém os cookies bloqueados pelo Windows. "
            "Feche todas as janelas do Chrome, encerre os processos chrome.exe que continuam em segundo plano "
            "(Gerenciador de Tarefas) e tente novamente — ou selecione um cookies.txt exportado do Chrome."
        )
    if _chrome_uses_app_bound_encryption(user_data):
        tags: set[bytes] = set()
        for database in readable:
            for host in _CHROME_COOKIE_HOSTS:
                tags |= _cookie_encryption_tags(database, host)
        if tags and tags <= {_CHROME_APP_BOUND_TAG}:
            return (
                "Este Chrome protege os cookies com App-Bound Encryption (Chrome 127 ou mais recente), "
                "então nenhum aplicativo externo consegue abrir a sessão diretamente. "
                "Exporte os cookies do Instagram para um cookies.txt no Chrome e selecione esse arquivo no ClipLink."
            )
    return None


def _resolve_chrome_session(
    source_url: str = "",
    use_chrome_session: bool = False,
    chrome_cookie_file: str = "",
) -> tuple[bool, str, str]:
    """Decide what this run can really use.

    The Chrome session only improves the available resolution, so an
    unreadable session must never stop a public download. Returns the
    session flag, the cookie file to use and a warning to show the user.
    """
    if not use_chrome_session or not _is_instagram_url(source_url):
        return False, "", ""
    chosen = chrome_cookie_file.strip()
    if chosen:
        try:
            usable = Path(chosen).expanduser().is_file()
        except OSError:
            usable = False
        if usable:
            return True, chosen, ""
        return False, "", (
            "O cookies.txt selecionado não está mais acessível, então a análise seguiu sem a sessão do Chrome. "
            "Exporte os cookies do Instagram novamente e selecione o novo arquivo."
        )
    problem = _chrome_session_problem()
    if problem:
        return False, "", f"{problem} O ClipLink seguiu sem a sessão, usando apenas o conteúdo público."
    return True, "", ""


def _base_options(
    source_url: str = "",
    use_chrome_session: bool = False,
    chrome_cookie_file: str = "",
) -> dict[str, Any]:
    ffmpeg = media_tool("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    node = media_tool("node.exe" if os.name == "nt" else "node")
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        # A post URL is a single logical item, but it can contain a carousel.
        # Keep playlists disabled everywhere else so profile/feed URLs do not
        # accidentally turn into bulk downloads.
        "noplaylist": not _is_instagram_post_url(source_url),
        # Required to inspect public Instagram photo posts. The extractor
        # still returns an error for inaccessible content; this only lets the
        # app receive thumbnail-only entries for legitimate image posts.
        "ignore_no_formats_error": True,
        "ignoreconfig": True,
        "cachedir": False,
        "socket_timeout": 20,
        "retries": 3,
        "fragment_retries": 3,
        "extractor_args": {
            "tiktok": {
                "app_info": [_TIKTOK_IID],
            },
        },
        "restrictfilenames": True,
        "color": "never",
        "logger": _quiet_logger(),
    }
    options.update(_download_tuning())
    if ffmpeg:
        options["ffmpeg_location"] = ffmpeg
    if node:
        options["js_runtimes"] = {"node": {"path": node}}
    if _is_instagram_url(source_url) and chrome_cookie_file.strip():
        cookie_path = Path(chrome_cookie_file).expanduser()
        if not cookie_path.is_file():
            raise ClipLinkMessage(
                "O arquivo cookies.txt selecionado não existe mais. "
                "Exporte os cookies do Instagram novamente e selecione o novo arquivo."
            )
        options["cookiefile"] = str(cookie_path.resolve())
    elif use_chrome_session and _is_instagram_url(source_url):
        # yt-dlp reads Chrome cookies only for this operation. The cookies are
        # not saved and are never included in the local diagnostic report.
        options["cookiesfrombrowser"] = ("chrome",)
    return options


def _safe_metadata(info: dict[str, Any], source_url: str = "") -> dict[str, Any]:
    entries = _media_entries(info)
    media_items = entries or [info]
    formats = [
        item
        for media_item in media_items
        for item in (media_item.get("formats") or [])
        if isinstance(item, dict)
    ]
    heights = sorted({
        int(item["height"])
        for item in formats
        if isinstance(item, dict) and item.get("height") and str(item["height"]).isdigit()
        and int(item["height"]) > 0
    }, reverse=True)
    duration = info.get("duration")
    duration = int(duration) if isinstance(duration, (int, float)) and duration >= 0 else None
    extractor = str(info.get("extractor_key") or info.get("extractor") or "Site compatível")
    private_source = bool(info.get("_cliplink_private_adapter")) or extractor.casefold() == _PRIVATE_EXTRACTOR.casefold()
    if private_source:
        extractor = "Site público"
    elif info.get("_cliplink_generic_adapter"):
        extractor = _site_host(source_url).removeprefix("www.") or "Site público"
    else:
        extractor = extractor.replace("IE", "").replace("_", " ").strip().title()[:40]
    extension = str(info.get("ext") or "").lower()
    mime_type = str(info.get("mime_type") or "").lower()
    is_story = "story" in extractor.lower() or "/stories/" in source_url.lower()
    collection = bool(entries) and (str(info.get("_type") or "") in {"playlist", "multi_video"} or len(entries) > 1)
    image_items = [item for item in media_items if _looks_like_image(item, source_url)]
    is_image = (
        _looks_like_image(info, source_url)
        if not collection
        else bool(image_items) and len(image_items) == len(media_items)
    )
    media_kind = "image" if is_image else "story" if is_story else "video"
    format_sizes = [
        item.get("filesize") or item.get("filesize_approx")
        for item in formats
        if isinstance(item, dict)
    ]
    estimated_size = max((int(size) for size in format_sizes if isinstance(size, (int, float)) and size > 0), default=None)
    return {
        "title": str(info.get("title") or "Vídeo encontrado")[:180],
        "platform": extractor or "Site compatível",
        "duration": duration,
        "max_height": max(heights) if heights else None,
        "available_heights": heights,
        "is_live": bool(info.get("is_live")),
        "has_drm": bool(info.get("has_drm")),
        "availability": str(info.get("availability") or "unknown"),
        "content_type": str(info.get("_type") or "video"),
        "media_kind": media_kind,
        "extension": extension,
        "format_count": len(formats),
        "estimated_size": estimated_size,
        "has_audio": any(str(item.get("acodec") or "none") not in {"", "none"} for item in formats if isinstance(item, dict)),
        "has_video": any(str(item.get("vcodec") or "none") not in {"", "none"} for item in formats if isinstance(item, dict)),
        "is_collection": collection,
        "item_count": len(media_items) if collection else 1,
        "image_count": len(image_items),
    }


def _check_content_scope(info: dict[str, Any], source_url: str = "") -> None:
    from yt_dlp.utils import DownloadError

    metadata = _safe_metadata(info, source_url)
    if metadata["has_drm"]:
        raise DownloadError("Este conteúdo está protegido e não pode ser processado.")
    if metadata["content_type"] in {"playlist", "multi_video"} and not _is_instagram_post_url(source_url):
        raise DownloadError("Playlists e coleções não entram nesta versão.")
    # A disponibilidade informada pelo extrator é apenas uma indicação. Não
    # bloqueamos preventivamente: o usuário decide se possui autorização e o
    # próprio site determina se a requisição pode ser concluída.


def _format_selector(quality: str, media_format: str = "MP4") -> str:
    if media_format == "Imagem":
        return "best"
    if quality == "Melhor disponível":
        return "bv*+ba/b"
    height = int(quality.replace("p", ""))
    return f"bv*[height<={height}]+ba/b[height<={height}]/bv*+ba/b"


def _select_direct_media_url(info: dict[str, Any], quality: str) -> str | None:
    """Pick one URL from a public HTML adapter according to the UI quality."""
    candidates = [
        item for item in (info.get("formats") or [])
        if isinstance(item, dict) and isinstance(item.get("url"), str)
    ]
    if not candidates:
        direct_url = info.get("_cliplink_direct_url")
        return direct_url if isinstance(direct_url, str) else None
    if quality == "Melhor disponível":
        selected = max(candidates, key=lambda item: int(item.get("height") or 0))
        return str(selected["url"])
    try:
        limit = int(quality.removesuffix("p"))
    except (AttributeError, ValueError):
        return str(candidates[0]["url"])
    eligible = [item for item in candidates if isinstance(item.get("height"), (int, float)) and item["height"] <= limit]
    selected = max(eligible or candidates, key=lambda item: int(item.get("height") or 0))
    return str(selected["url"])


def _duration_label(seconds: int | None) -> str:
    if not seconds:
        return "Duração indisponível"
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{sec:02d}" if hours else f"{minutes}:{sec:02d} min"


def _size_label(value: int | float | None) -> str:
    amount = float(value or 0)
    units = ("B", "KB", "MB", "GB", "TB")
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            return f"{amount:.1f} {unit}" if unit != "B" else f"{int(amount)} B"
        amount /= 1024
    return "0 B"


def _eta_label(seconds: int | float | None) -> str:
    if seconds is None or seconds < 0:
        return "calculando"
    total = int(seconds)
    minutes, remaining = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m {remaining:02d}s" if minutes else f"{remaining}s"


def _confine_output_path(path: Path, folder: Path) -> Path:
    """Ensure a downloader-generated path stays inside the selected folder."""
    resolved_path = path.resolve()
    resolved_folder = folder.resolve()
    if resolved_path == resolved_folder or resolved_folder not in resolved_path.parents:
        raise ValueError("O arquivo gerado não pertence à pasta escolhida.")
    return resolved_path


def _safe_image_name(value: str, fallback: str = "imagem") -> str:
    cleaned = re.sub(r"[^\w .-]+", "_", str(value), flags=re.UNICODE).strip(" .")
    return (cleaned or fallback)[:90]


def _image_extension(image_url: str, content_type: str = "") -> str:
    mime_extension = mimetypes.guess_extension(content_type.split(";", 1)[0].strip().lower())
    if mime_extension and mime_extension.lower() in IMAGE_EXTENSIONS:
        return mime_extension.lower()
    suffix = Path(urllib.parse.urlparse(image_url).path).suffix.lower()
    return suffix if suffix in IMAGE_EXTENSIONS else ".jpg"


def _download_image_url(image_url: str, source_url: str, folder: Path, name: str) -> Path:
    from yt_dlp.utils import DownloadError

    try:
        safe_image_url = validate_url(image_url)
    except ValueError as exc:
        raise DownloadError("A página não forneceu um endereço de imagem pública válido.") from exc

    request = urllib.request.Request(
        safe_image_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/146 Safari/537.36",
            "Referer": source_url,
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        },
    )
    clean_name = _safe_image_name(name)
    temporary = folder / f"{clean_name}.part"
    try:
        with _safe_urlopen(request, timeout=30) as response:
            extension = _image_extension(safe_image_url, response.headers.get("Content-Type", ""))
            output = folder / f"{clean_name}{extension}"
            counter = 2
            while output.exists():
                output = folder / f"{clean_name} ({counter}){extension}"
                counter += 1
            with temporary.open("wb") as stream:
                shutil.copyfileobj(response, stream, length=_download_tuning()["buffersize"])
        temporary.replace(output)
        return _confine_output_path(output, folder)
    except (OSError, urllib.error.URLError, ValueError) as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise DownloadError("Não foi possível baixar uma das imagens deste post.") from exc


def _fetch_preview_bytes(image_url: str, source_url: str) -> bytes | None:
    parsed = urllib.parse.urlparse(image_url)
    if parsed.scheme.lower() != "https":
        return None
    try:
        safe_image_url = validate_url(image_url)
    except ValueError:
        return None
    request = urllib.request.Request(
        safe_image_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/146 Safari/537.36",
            "Referer": source_url,
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        },
    )
    try:
        with _safe_urlopen(request, timeout=15) as response:
            chunks: list[bytes] = []
            size = 0
            for chunk in iter(lambda: response.read(256 * 1024), b""):
                size += len(chunk)
                if size > 12 * 1024 * 1024:
                    return None
                chunks.append(chunk)
            return b"".join(chunks)
    except (OSError, urllib.error.URLError, ValueError):
        return None


def _new_download_files(folder: Path, started_at: float) -> list[Path]:
    try:
        return sorted(
            [
                path
                for path in folder.iterdir()
                if path.is_file()
                and not path.name.endswith((".part", ".ytdl"))
                and path.stat().st_mtime >= started_at
            ],
            key=lambda path: (path.stat().st_mtime, path.name),
        )
    except OSError:
        return []


def _video_preview_path(media_path: Path) -> Path | None:
    """Create a small local video frame for the preview card when FFmpeg exists."""
    ffmpeg = media_tool("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if not ffmpeg or not media_path.is_file():
        return None
    try:
        cache_dir = app_data_dir() / "preview-cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        stamp = media_path.stat().st_mtime_ns
        cache_path = cache_dir / f"{hashlib.sha1(f'{media_path.resolve()}:{stamp}'.encode()).hexdigest()[:20]}.png"
        if cache_path.is_file():
            return cache_path
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        completed = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-ss", "00:00:01", "-i", str(media_path),
                "-frames:v", "1", "-vf", "scale=620:-2", str(cache_path),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation_flags,
            timeout=20,
            check=False,
        )
        return cache_path if completed.returncode == 0 and cache_path.is_file() else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = []
    for item in str(value).strip().split(".")[:4]:
        try:
            parts.append(int(item))
        except ValueError:
            parts.append(0)
    return tuple(parts or [0])


def _update_manifest_url() -> str:
    return os.environ.get("CLIPLINK_UPDATE_URL", UPDATE_MANIFEST_URL).strip()


def _github_release_to_manifest(payload: dict[str, Any]) -> dict[str, Any]:
    """Shape a GitHub /releases/latest response like the static manifest.

    Publishing a GitHub release becomes enough to update every installed app:
    the version comes from the tag, the installer from the .exe asset, and the
    SHA-256 from the asset digest GitHub serves over HTTPS, so no manifest file
    has to be edited by hand for each release.
    """
    tag = str(payload.get("tag_name") or "").strip().lstrip("vV")
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?", tag):
        raise RuntimeError("O release mais recente não tem uma versão válida na tag.")
    assets = payload.get("assets")
    assets = assets if isinstance(assets, list) else []
    chosen: dict[str, Any] | None = None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "").lower()
        if name == "cliplink-setup.exe":
            chosen = asset
            break
        if name.endswith(".exe") and chosen is None:
            chosen = asset
    if chosen is None:
        raise RuntimeError("O release mais recente não traz um instalador .exe.")
    installer_url = str(chosen.get("browser_download_url") or "")
    parsed_installer = urllib.parse.urlparse(installer_url)
    if parsed_installer.scheme != "https" or not parsed_installer.netloc:
        raise RuntimeError("O instalador do release não tem uma URL HTTPS válida.")
    digest = str(chosen.get("digest") or "").strip().lower()
    if digest.startswith("sha256:"):
        digest = digest[len("sha256:"):]
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise RuntimeError(
            "O release mais recente não traz o checksum SHA-256 do instalador."
        )
    return {
        "version": tag,
        "installer_url": installer_url,
        "sha256": digest,
        "release_notes": str(payload.get("body") or "").strip()[:4000],
    }


def _is_github_release_api(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    return parsed.netloc.lower() == "api.github.com" and parsed.path.endswith("/releases/latest")


def _read_update_manifest() -> dict[str, Any]:
    manifest_url = _update_manifest_url()
    if not manifest_url:
        raise RuntimeError("O canal de atualizações ainda não foi configurado.")
    parsed = urllib.parse.urlparse(manifest_url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise RuntimeError("O canal de atualizações precisa usar uma URL HTTPS válida.")
    if _is_github_release_api(manifest_url):
        request = urllib.request.Request(
            manifest_url,
            headers={
                "User-Agent": f"{APP_NAME}/{APP_VERSION}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with _safe_urlopen(request, timeout=15) as response:
            raw = response.read(1024 * 1024)
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise RuntimeError("A resposta do GitHub não pôde ser interpretada.")
        return _github_release_to_manifest(payload)
    request = urllib.request.Request(manifest_url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
    with _safe_urlopen(request, timeout=15) as response:
        raw = response.read(512 * 1024)
    manifest = json.loads(raw.decode("utf-8"))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("version"), str):
        raise RuntimeError("O manifesto de atualização está incompleto.")
    version = str(manifest["version"]).strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?", version):
        raise RuntimeError("O manifesto de atualização informou uma versão inválida.")
    installer_url = str(manifest.get("installer_url") or "")
    parsed_installer = urllib.parse.urlparse(urllib.parse.urljoin(manifest_url, installer_url))
    if parsed_installer.scheme != "https" or not parsed_installer.netloc:
        raise RuntimeError("O manifesto não informou um instalador HTTPS válido.")
    expected = str(manifest.get("sha256") or "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise RuntimeError("O manifesto não informou um SHA-256 válido para o instalador.")
    manifest["installer_url"] = urllib.parse.urljoin(manifest_url, installer_url)
    return manifest


def _download_update_installer(manifest: dict[str, Any]) -> Path:
    installer_url = str(manifest["installer_url"])
    parsed_installer = urllib.parse.urlparse(installer_url)
    if parsed_installer.scheme != "https" or not parsed_installer.netloc:
        raise RuntimeError("O instalador da atualização precisa usar HTTPS.")
    expected = str(manifest.get("sha256") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise RuntimeError("A atualização não possui uma assinatura SHA-256 válida.")
    version = "".join(character for character in str(manifest["version"]) if character.isalnum() or character in ".-_")
    if not version:
        raise RuntimeError("A atualização informou uma versão inválida.")
    update_dir = Path(sys.executable).resolve().parent / ".updates"
    update_dir.mkdir(parents=True, exist_ok=True)
    destination = update_dir / f"ClipLink-Setup-{version}.exe"
    temporary = destination.with_suffix(".download")
    request = urllib.request.Request(installer_url, headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
    digest = hashlib.sha256()
    try:
        with _safe_urlopen(request, timeout=60) as response, temporary.open("wb") as stream:
            for chunk in iter(lambda: response.read(1024 * 1024), b""):
                stream.write(chunk)
                digest.update(chunk)
        if digest.hexdigest().lower() != expected:
            raise RuntimeError("A assinatura SHA-256 do instalador não confere.")
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    temporary.replace(destination)
    return destination


def _redacted_url_fingerprint(source_url: str) -> str:
    return hashlib.sha256(source_url.encode("utf-8")).hexdigest()[:16]


def _write_lab_report(
    source_url: str,
    info: dict[str, Any],
    metadata: dict[str, Any],
    browser_session: str | None = None,
) -> Path | None:
    """Write a local diagnostic report without storing cookie contents."""
    try:
        report_dir = app_data_dir() / "lab-reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        report_path = report_dir / f"cliplink-lab-{stamp}.json"
        formats = info.get("formats") or []
        format_rows = []
        for item in formats:
            if not isinstance(item, dict):
                continue
            format_rows.append({
                key: item.get(key)
                for key in (
                    "format_id", "ext", "format_note", "height", "width", "fps",
                    "acodec", "vcodec", "protocol", "filesize", "filesize_approx",
                )
                if item.get(key) is not None
            })
        report = {
            "app_version": APP_VERSION,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "url": "[oculto]",
            "url_fingerprint": _redacted_url_fingerprint(source_url),
            "title": metadata.get("title"),
            "platform": metadata.get("platform"),
            "media_kind": metadata.get("media_kind"),
            "content_type": metadata.get("content_type"),
            "availability": metadata.get("availability"),
            "is_live": metadata.get("is_live"),
            "has_drm": metadata.get("has_drm"),
            "format_count": metadata.get("format_count", 0),
            "estimated_size": metadata.get("estimated_size"),
            "has_audio": metadata.get("has_audio"),
            "has_video": metadata.get("has_video"),
            "available_heights": metadata.get("available_heights", []),
            "formats": format_rows,
            "evidence": [],
            "credentials_used": bool(browser_session),
            "browser_session": browser_session,
        }
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report_path
    except (OSError, TypeError, ValueError):
        return None


def _append_lab_evidence(report_path: Path, media_path: Path) -> bool:
    """Add a downloaded image/video and its integrity hash to a lab report."""
    try:
        if not report_path.is_file() or not media_path.is_file():
            return False
        digest = hashlib.sha256()
        with media_path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if not isinstance(report, dict):
            return False
        evidence = report.setdefault("evidence", [])
        if not isinstance(evidence, list):
            evidence = []
            report["evidence"] = evidence
        evidence.append({
            "path": str(media_path.resolve()),
            "filename": media_path.name,
            "size_bytes": media_path.stat().st_size,
            "sha256": digest.hexdigest().upper(),
            "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        })
        temporary = report_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(report_path)
        return True
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return False


class ClipLinkApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("ClipLink — Downloads rápidos")
        self.root.geometry("1280x900")
        self.root.minsize(1040, 700)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self._close)

        self.download_dir = tk.StringVar(value=str(_default_download_dir()))
        self.url = tk.StringVar()
        self.quality = tk.StringVar(value=_saved_preset("quality", QUALITY_PRESETS, "Melhor disponível"))
        self.format = tk.StringVar(value=_saved_preset("format", _VALID_FORMATS, "MP4"))
        self.status = tk.StringVar(value="Pronto para começar")
        self.download_detail = tk.StringVar(value="A pasta escolhida será usada para salvar o arquivo.")
        self.legal_confirmed = tk.BooleanVar(value=False)
        self.lab_mode = tk.BooleanVar(value=False)
        saved_cookie_file = _saved_chrome_cookie_file()
        self.use_chrome_session = tk.BooleanVar(value=bool(saved_cookie_file))
        self.chrome_cookie_file = tk.StringVar(value=saved_cookie_file)
        self.lab_report = tk.StringVar(value="")
        self.session_warning = ""
        self._last_source_url = ""
        self._carousel_selection: set[int] | None = None
        self.carousel_count = 0
        self.carousel_selection_var = tk.StringVar(value="todos")
        self.lab_report_path: Path | None = None
        self.current_metadata: dict[str, Any] | None = None
        self.history_path = _history_file()
        self.history = _load_history(self.history_path)
        self.last_download = Path(self.history[0]["path"]) if self.history else None
        self.working = False
        self.cancel_requested = False
        self.update_working = False
        self.update_manifest: dict[str, Any] | None = None
        self._last_progress_update = 0.0
        self.preview_paths: list[Path] = []
        self.preview_urls: list[str] = []
        self.preview_source_url = ""
        self.preview_index = 0
        self.preview_photo = None

        self._configure_styles()
        if os.name == "nt":
            try:
                self.root.iconbitmap(str(app_resource_path("assets/cliplink.ico")))
            except tk.TclError:
                pass
        self._build_ui()
        self.url.trace_add("write", self._input_changed)
        self.legal_confirmed.trace_add("write", lambda *_: self._sync_buttons())
        self.root.bind("<Control-Return>", lambda _event: self._inspect())
        # Tk normally provides Ctrl+V through the Entry class binding, but
        # explicit bindings keep paste reliable across Windows Tk builds and
        # packaged executables.  The handler only takes over when the URL
        # field owns focus, so other widgets keep their native paste behavior.
        self.url_entry.bind("<Control-v>", self._paste_clipboard, add="+")
        self.url_entry.bind("<Control-V>", self._paste_clipboard, add="+")
        self.root.bind_all("<Control-v>", self._paste_clipboard, add="+")
        self.root.bind_all("<Control-V>", self._paste_clipboard, add="+")
        self.root.after_idle(self._center_window)

    def _center_window(self) -> None:
        self.root.update_idletasks()
        width = self.root.winfo_width()
        height = self.root.winfo_height()
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=PANEL_SOFT, background=PANEL_SOFT,
                        foreground=TEXT, arrowcolor=ACCENT, bordercolor=BORDER,
                        lightcolor=BORDER, darkcolor=BORDER, padding=(12, 10))
        style.map("TCombobox", fieldbackground=[("readonly", PANEL_SOFT)],
                  foreground=[("readonly", TEXT)], selectbackground=[("readonly", PANEL_SOFT)],
                  selectforeground=[("readonly", TEXT)])
        style.configure("Clip.Horizontal.TProgressbar", troughcolor=PANEL_SOFT,
                        background=ACCENT, bordercolor=PANEL_SOFT, lightcolor=ACCENT,
                        darkcolor=ACCENT, thickness=7)
        style.configure("Clip.Vertical.TScrollbar", background=PANEL_SOFT, troughcolor=BG,
                        bordercolor=BG, arrowcolor=MUTED, width=9)
        style.map("Clip.Vertical.TScrollbar", background=[("active", BORDER)])
        style.configure("Clip.TCheckbutton", background=PANEL, foreground=TEXT,
                        font=("Segoe UI", 9), focuscolor=PANEL)
        style.map("Clip.TCheckbutton", background=[("active", PANEL)],
                  foreground=[("disabled", MUTED)])

    def _card(self, parent: tk.Widget, **kwargs: Any) -> tk.Frame:
        outer = tk.Frame(parent, bg=BORDER, padx=1, pady=1)
        inner = tk.Frame(outer, bg=PANEL, padx=kwargs.get("padx", 22), pady=kwargs.get("pady", 20))
        inner.pack(fill="both", expand=True)
        return outer

    def _build_ui(self) -> None:
        root = self.root
        viewport = tk.Frame(root, bg=BG)
        viewport.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(viewport, bg=BG, highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(viewport, orient="vertical", command=self.canvas.yview,
                                  style="Clip.Vertical.TScrollbar")
        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        shell = tk.Frame(self.canvas, bg=BG, padx=34, pady=20)
        shell_window = self.canvas.create_window((0, 0), window=shell, anchor="nw")
        shell.bind("<Configure>", lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(shell_window, width=event.width))
        self.canvas.bind("<Enter>", self._bind_mousewheel)
        self.canvas.bind("<Leave>", self._unbind_mousewheel)
        shell.grid_columnconfigure(0, weight=1)

        header = tk.Frame(shell, bg=BG)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 34))
        header.grid_columnconfigure(1, weight=1)
        mark = tk.Canvas(header, width=40, height=40, bg=BG, highlightthickness=0)
        mark.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 12))
        mark.create_rectangle(2, 2, 38, 38, fill=PANEL_SOFT, outline=BORDER, width=1)
        mark.create_oval(7, 12, 24, 29, outline=ACCENT, width=2)
        mark.create_oval(16, 10, 33, 27, outline=ACCENT, width=2)
        mark.create_polygon(17, 15, 17, 25, 25, 20, fill=ACCENT, outline=ACCENT)
        tk.Label(header, text="CLIPLINK", bg=BG, fg=TEXT, font=("Segoe UI", 13, "bold")).grid(
            row=0, column=1, sticky="sw")
        tk.Label(header, text=f"DESKTOP  ·  BETA {APP_VERSION}", bg=BG, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).grid(row=1, column=1, sticky="nw", pady=(2, 0))
        self._pill(header, "●  LOCAL  ·  PRIVADO", fg=ACCENT).grid(row=0, column=2, rowspan=2, sticky="e")

        titlebox = tk.Frame(shell, bg=BG)
        titlebox.grid(row=1, column=0, sticky="ew", pady=(0, 22))
        tk.Label(titlebox, text="Downloads, sem ruído.", bg=BG, fg=TEXT,
                 font=("Segoe UI", 28, "bold")).pack(anchor="w")
        tk.Label(titlebox, text="Salve no seu computador os vídeos que você tem autorização para guardar.",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w", pady=(6, 0))
        hero_meta = tk.Frame(titlebox, bg=BG)
        hero_meta.pack(anchor="w", pady=(12, 0))
        self._pill(hero_meta, "⚡  ACELERAÇÃO ADAPTATIVA", fg=ACCENT).pack(side="left")
        self._pill(hero_meta, "RAM CONTROLADA", fg=MUTED).pack(side="left", padx=(8, 0))

        content = tk.Frame(shell, bg=BG)
        content.grid(row=2, column=0, sticky="nsew")
        content.grid_columnconfigure(0, weight=7, uniform="columns")
        content.grid_columnconfigure(1, weight=4, uniform="columns")
        content.grid_rowconfigure(0, weight=1)
        left = tk.Frame(content, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        right = tk.Frame(content, bg=BG)
        right.grid(row=0, column=1, sticky="nsew", padx=(14, 0))

        self._build_download_card(left)
        self._build_result_card(left)
        self._build_progress_card(left)
        self._build_preview_card(left)
        self._build_history_card(left)
        self._build_info_card(right)
        self._build_update_card(right)
        self._build_privacy_card(right)
        self._build_footer(shell)

    def _bind_mousewheel(self, _event: tk.Event) -> None:
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

    def _unbind_mousewheel(self, _event: tk.Event) -> None:
        self.canvas.unbind_all("<MouseWheel>")

    def _on_mousewheel(self, event: tk.Event) -> None:
        delta = getattr(event, "delta", 0)
        if delta:
            self.canvas.yview_scroll(int(-delta / 120) or (-1 if delta > 0 else 1), "units")

    def _pill(self, parent: tk.Widget, text: str, fg: str = MUTED) -> tk.Label:
        return tk.Label(parent, text=text, bg=PANEL_SOFT, fg=fg,
                        font=("Segoe UI", 8, "bold"), padx=12, pady=7)

    def _section_title(self, parent: tk.Widget, title: str, subtitle: str | None = None) -> None:
        tk.Label(parent, text=title, bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 12, "bold")).pack(anchor="w")
        if subtitle:
            tk.Label(parent, text=subtitle, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 9)).pack(anchor="w", pady=(4, 0))

    def _build_download_card(self, parent: tk.Widget) -> None:
        card = self._card(parent, padx=22, pady=21)
        card.pack(fill="x", pady=(0, 12))
        body = card.winfo_children()[0]
        tk.Label(
            body,
            text="Redes sociais  \u2022  sites públicos  \u2022  conteúdo adulto autorizado",
            bg=PANEL,
            fg=ACCENT,
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 7))
        self._section_title(body, "Novo download", "Cole um link público — ou vários, separados por espaço, para baixar em fila.")

        tk.Label(body, text="LINK PÚBLICO", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(20, 7))
        url_row = tk.Frame(body, bg=PANEL_SOFT, highlightthickness=1, highlightbackground=BORDER)
        url_row.pack(fill="x")
        self.url_entry = tk.Entry(url_row, textvariable=self.url, bg=PANEL_SOFT, fg=TEXT,
                                  insertbackground=ACCENT, relief="flat", bd=0,
                                  font=("Segoe UI", 10), highlightthickness=0)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(13, 4), pady=12)
        self.url_entry.bind("<Return>", lambda _event: self._inspect())
        self.clear_button = self._text_button(url_row, "Limpar", self._clear_url, compact=True)
        self.clear_button.pack(side="right", padx=2, pady=5)
        self.paste_button = self._text_button(url_row, "Colar", self._paste_and_inspect, compact=True)
        self.paste_button.pack(side="right", padx=5, pady=5)

        options = tk.Frame(body, bg=PANEL)
        options.pack(fill="x", pady=(16, 0))
        options.grid_columnconfigure(0, weight=1)
        options.grid_columnconfigure(1, weight=1)
        for col, label in enumerate(("FORMATO", "QUALIDADE / RESOLUÇÃO")):
            tk.Label(options, text=label, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 8, "bold")).grid(row=0, column=col, sticky="w", pady=(0, 7))

        format_frame = tk.Frame(options, bg=PANEL_SOFT, padx=4, pady=4)
        format_frame.grid(row=1, column=0, sticky="ew", padx=(0, 8))
        self.format_buttons: dict[str, tk.Button] = {}
        for fmt in ("MP4", "MP3", "Imagem"):
            button = tk.Button(format_frame, text=fmt, command=lambda value=fmt: self._select_format(value),
                               relief="flat", bd=0, cursor="hand2", font=("Segoe UI", 9, "bold"),
                               padx=15, pady=7)
            button.pack(side="left", fill="x", expand=True)
            self.format_buttons[fmt] = button
        self._update_format_buttons()

        self.quality_combo = ttk.Combobox(options, textvariable=self.quality, state="readonly",
                                          values=("Melhor disponível", "1080p", "720p", "480p"),
                                          font=("Segoe UI", 9))
        self.quality_combo.grid(row=1, column=1, sticky="ew", padx=(8, 0))
        self.quality_combo.configure(values=QUALITY_PRESETS)
        self.quality_combo.bind(
            "<<ComboboxSelected>>",
            lambda _event: _save_settings({**_load_settings(), "quality": self.quality.get()}),
            add="+",
        )
        tk.Label(
            body,
            text="Escolha a resolu\u00e7\u00e3o m\u00e1xima; o ClipLink usa a melhor op\u00e7\u00e3o dispon\u00edvel at\u00e9 esse limite.",
            bg=PANEL,
            fg=MUTED,
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(7, 0))

        folder_header = tk.Frame(body, bg=PANEL)
        folder_header.pack(fill="x", pady=(17, 7))
        tk.Label(folder_header, text="SALVAR EM", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(side="left")
        self.folder_button = self._text_button(folder_header, "Escolher pasta", self._choose_folder, compact=True)
        self.folder_button.pack(side="right")
        folder_view = tk.Frame(body, bg=PANEL_SOFT, highlightthickness=1, highlightbackground=BORDER)
        folder_view.pack(fill="x")
        tk.Label(folder_view, text="↳", bg=PANEL_SOFT, fg=ACCENT,
                 font=("Segoe UI", 12, "bold")).pack(side="left", padx=(12, 8), pady=9)
        tk.Label(folder_view, textvariable=self.download_dir, bg=PANEL_SOFT, fg=TEXT,
                 font=("Segoe UI", 9), anchor="w").pack(side="left", fill="x", expand=True, pady=9, padx=(0, 12))

        check_row = tk.Frame(body, bg=PANEL)
        check_row.pack(fill="x", pady=(14, 0))
        ttk.Checkbutton(check_row, variable=self.legal_confirmed, style="Clip.TCheckbutton").pack(side="left", anchor="n", pady=(1, 0))
        tk.Label(check_row, text="Tenho 18 anos ou mais e autorização para salvar este conteúdo.\nUsarei apenas materiais públicos, legais e consensuais.",
                 bg=PANEL, fg=MUTED, justify="left", font=("Segoe UI", 8)).pack(side="left", anchor="w")

        lab_row = tk.Frame(body, bg=PANEL)
        lab_row.pack(fill="x", pady=(10, 0))
        ttk.Checkbutton(
            lab_row,
            text="Modo laboratório",
            variable=self.lab_mode,
            style="Clip.TCheckbutton",
        ).pack(side="left", anchor="n")
        tk.Label(
            lab_row,
            text="Testa links reais e gera diagnóstico local; não usa credenciais.",
            bg=PANEL,
            fg=MUTED,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(8, 0), anchor="w")

        chrome_row = tk.Frame(body, bg=PANEL)
        chrome_row.pack(fill="x", pady=(10, 0))
        self.chrome_session_button = ttk.Checkbutton(
            chrome_row,
            text="Usar sessão do Chrome para buscar a resolução original",
            variable=self.use_chrome_session,
            style="Clip.TCheckbutton",
        )
        self.chrome_session_button.pack(side="left", anchor="n")
        self.chrome_cookie_button = self._text_button(
            chrome_row,
            self._chrome_cookie_label(),
            self._choose_chrome_cookie_file,
            compact=True,
        )
        self.chrome_cookie_button.pack(side="right")
        tk.Label(
            chrome_row,
            text=(
                "Feche o Chrome antes. No Chrome 127+ a sessão é protegida: use um cookies.txt exportado."
            ),
            bg=PANEL,
            fg=MUTED,
            font=("Segoe UI", 8),
        ).pack(side="left", padx=(8, 0), anchor="w")

        actions = tk.Frame(body, bg=PANEL)
        actions.pack(fill="x", pady=(17, 0))
        self.analyze_button = tk.Button(actions, text="Analisar link  →", command=self._inspect,
                                        relief="flat", bd=0, cursor="hand2", bg=ACCENT, fg=BG,
                                        activebackground=ACCENT_HOVER, activeforeground=BG,
                                        font=("Segoe UI", 10, "bold"), padx=17, pady=11)
        self.analyze_button.pack(side="left", fill="x", expand=True)
        self.download_button = tk.Button(actions, text="Baixar arquivo", command=self._download,
                                         relief="flat", bd=0, cursor="hand2", bg=PANEL_SOFT, fg=MUTED,
                                         activebackground=PANEL_SOFT, font=("Segoe UI", 10, "bold"),
                                         padx=17, pady=11, state="disabled")
        self.download_button.pack(side="left", fill="x", expand=True, padx=(9, 0))

    def _build_result_card(self, parent: tk.Widget) -> None:
        card = self._card(parent, padx=18, pady=15)
        card.pack(fill="x", pady=(0, 12))
        body = card.winfo_children()[0]
        row = tk.Frame(body, bg=PANEL)
        row.pack(fill="x")
        self._pill(row, "LINK AINDA NÃO ANALISADO").pack(side="left")
        self.result_title = tk.Label(body, text="Os detalhes do vídeo aparecerão aqui", bg=PANEL,
                                     fg=TEXT, font=("Segoe UI", 10, "bold"), anchor="w", justify="left", wraplength=580)
        self.result_title.pack(fill="x", pady=(10, 4))
        self.result_subtitle = tk.Label(body, text="Plataforma  —     Duração  —     Resolução  —", bg=PANEL,
                                        fg=MUTED, font=("Segoe UI", 8), anchor="w")
        self.result_subtitle.pack(fill="x")
        self.detected_type = tk.StringVar(value="Tipo: aguardando an\u00e1lise")
        tk.Label(body, textvariable=self.detected_type, bg=PANEL, fg=ACCENT,
                 font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x", pady=(7, 0))
        tk.Label(body, textvariable=self.lab_report, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8), anchor="w", justify="left", wraplength=580).pack(fill="x", pady=(5, 0))

    def _build_progress_card(self, parent: tk.Widget) -> None:
        card = self._card(parent, padx=18, pady=15)
        card.pack(fill="x")
        body = card.winfo_children()[0]
        row = tk.Frame(body, bg=PANEL)
        row.pack(fill="x")
        tk.Label(row, textvariable=self.status, bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 9, "bold")).pack(side="left")
        self.progress_percent = tk.Label(row, text="", bg=PANEL, fg=ACCENT,
                                         font=("Segoe UI", 8, "bold"))
        self.progress_percent.pack(side="right")
        self.cancel_button = self._text_button(row, "Cancelar", self._cancel_download, compact=True)
        self.cancel_button.pack(side="right", padx=(0, 8))
        self.cancel_button.pack_forget()
        self.progress = ttk.Progressbar(body, style="Clip.Horizontal.TProgressbar", maximum=100, value=0)
        self.progress.pack(fill="x", pady=(12, 7))
        detail = tk.Frame(body, bg=PANEL)
        detail.pack(fill="x")
        tk.Label(detail, textvariable=self.download_detail, bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8)).pack(side="left")
        self.open_folder_button = self._text_button(detail, "Abrir pasta", self._open_folder, compact=True)
        self.open_folder_button.pack(side="right", padx=(7, 0))
        self.open_file_button = self._text_button(detail, "Abrir último arquivo", self._open_last_file, compact=True)
        self.open_file_button.pack(side="right")

    def _build_preview_card(self, parent: tk.Widget) -> None:
        card = self._card(parent, padx=18, pady=15)
        card.pack(fill="x", pady=(12, 0))
        body = card.winfo_children()[0]
        header = tk.Frame(body, bg=PANEL)
        header.pack(fill="x", pady=(0, 9))
        tk.Label(header, text="Prévia dos arquivos", bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        self.preview_open_button = self._text_button(header, "Abrir arquivo", self._open_preview_file, compact=True)
        self.preview_open_button.pack(side="right")
        self.preview_label = tk.Label(
            body,
            text="Depois de analisar o link, a prévia aparecerá aqui.",
            bg=PANEL_SOFT,
            fg=MUTED,
            font=("Segoe UI", 9),
            justify="center",
            anchor="center",
            padx=8,
            pady=8,
        )
        self.preview_label.pack(fill="x", pady=(0, 8))
        self.preview_details = tk.Label(body, text="", bg=PANEL, fg=MUTED,
                                        font=("Segoe UI", 8), anchor="w")
        self.preview_details.pack(fill="x")
        navigation = tk.Frame(body, bg=PANEL)
        navigation.pack(fill="x", pady=(8, 0))
        self.preview_prev_button = self._text_button(navigation, "‹ Anterior", self._preview_previous, compact=True)
        self.preview_prev_button.pack(side="left")
        self.preview_next_button = self._text_button(navigation, "Próximo ›", self._preview_next, compact=True)
        self.preview_next_button.pack(side="left", padx=(7, 0))

        self.carousel_row = tk.Frame(body, bg=PANEL)
        tk.Label(self.carousel_row, text="BAIXAR ITENS DO CARROSSEL", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(10, 4))
        entry_wrap = tk.Frame(self.carousel_row, bg=PANEL_SOFT, highlightthickness=1, highlightbackground=BORDER)
        entry_wrap.pack(fill="x")
        tk.Entry(entry_wrap, textvariable=self.carousel_selection_var, bg=PANEL_SOFT, fg=TEXT,
                 insertbackground=ACCENT, relief="flat", bd=0, font=("Segoe UI", 9),
                 highlightthickness=0).pack(side="left", fill="x", expand=True, padx=(12, 4), pady=9)
        self.carousel_hint = tk.Label(self.carousel_row, text="", bg=PANEL, fg=MUTED, font=("Segoe UI", 8),
                                      anchor="w", justify="left")
        self.carousel_hint.pack(anchor="w", pady=(4, 0))
        self._refresh_preview()

    def _show_carousel_selection(self, count: int) -> None:
        if not hasattr(self, "carousel_row"):
            return
        self.carousel_count = max(count, 0)
        self.carousel_selection_var.set("todos")
        self.carousel_hint.configure(
            text=f"Este post tem {self.carousel_count} itens. Digite \u201ctodos\u201d ou escolha "
                 f"por posi\u00e7\u00e3o (ex.: 1,3 ou 2-4); use a pr\u00e9via para ver cada n\u00famero."
        )
        self.carousel_row.pack(fill="x", pady=(4, 0))

    def _hide_carousel_selection(self) -> None:
        if not hasattr(self, "carousel_row"):
            return
        self.carousel_count = 0
        if self.carousel_row.winfo_manager():
            self.carousel_row.pack_forget()

    def _refresh_preview(self) -> None:
        if not hasattr(self, "preview_label"):
            return
        valid_paths = [path for path in self.preview_paths if path.is_file()]
        self.preview_paths = valid_paths
        if not valid_paths:
            if self.preview_urls:
                self.preview_index = min(self.preview_index, len(self.preview_urls) - 1)
                preview_url = self.preview_urls[self.preview_index]
                self.preview_open_button.configure(state="disabled")
                self.preview_prev_button.configure(state="normal" if len(self.preview_urls) > 1 else "disabled")
                self.preview_next_button.configure(state="normal" if len(self.preview_urls) > 1 else "disabled")
                self.preview_details.configure(
                    text=f"{self.preview_index + 1}/{len(self.preview_urls)}  ·  Prévia do link analisado"
                )
                self.preview_photo = None
                self.preview_label.configure(image="", text="Carregando prévia…")
                threading.Thread(
                    target=self._prepare_remote_preview,
                    args=(preview_url, self.preview_index),
                    daemon=True,
                ).start()
                return
            self.preview_index = 0
            self.preview_photo = None
            self.preview_label.configure(image="", text="Depois de analisar o link, a prévia aparecerá aqui.")
            self.preview_details.configure(text="")
            self.preview_open_button.configure(state="disabled")
            self.preview_prev_button.configure(state="disabled")
            self.preview_next_button.configure(state="disabled")
            return
        self.preview_index = min(self.preview_index, len(valid_paths) - 1)
        path = valid_paths[self.preview_index]
        self.preview_open_button.configure(state="normal")
        self.preview_prev_button.configure(state="normal" if len(valid_paths) > 1 else "disabled")
        self.preview_next_button.configure(state="normal" if len(valid_paths) > 1 else "disabled")
        self.preview_details.configure(text=f"{self.preview_index + 1}/{len(valid_paths)}  ·  {path.name}")
        if path.suffix.lower() in IMAGE_EXTENSIONS and _ensure_pillow():
            if self._set_preview_image(path):
                return
        if path.suffix.lower() in VIDEO_EXTENSIONS:
            self.preview_photo = None
            self.preview_label.configure(image="", text="Gerando prévia do vídeo…")
            selected_index = self.preview_index
            threading.Thread(
                target=self._prepare_video_preview,
                args=(path, selected_index),
                daemon=True,
            ).start()
            return
        self.preview_photo = None
        self.preview_label.configure(image="", text="Prévia rápida indisponível para este formato.\nUse ‘Abrir arquivo’ para visualizar.")

    def _set_preview_image(self, path: Path) -> bool:
        if not _ensure_pillow() or not path.is_file():
            return False
        try:
            with Image.open(path) as source:
                source.thumbnail((620, 260))
                image = source.convert("RGB")
                self.preview_photo = ImageTk.PhotoImage(image)
            self.preview_label.configure(image=self.preview_photo, text="")
            return True
        except (OSError, ValueError):
            return False

    def _set_preview_bytes(self, payload: bytes) -> bool:
        if not _ensure_pillow():
            return False
        try:
            import io

            with Image.open(io.BytesIO(payload)) as source:
                source.thumbnail((620, 260))
                image = source.convert("RGB")
                self.preview_photo = ImageTk.PhotoImage(image)
            self.preview_label.configure(image=self.preview_photo, text="")
            return True
        except (OSError, ValueError):
            return False

    def _prepare_remote_preview(self, image_url: str, selected_index: int) -> None:
        payload = _fetch_preview_bytes(image_url, self.preview_source_url)

        def update() -> None:
            if (
                selected_index != self.preview_index
                or selected_index >= len(self.preview_urls)
                or self.preview_urls[selected_index] != image_url
            ):
                return
            if payload and self._set_preview_bytes(payload):
                return
            self.preview_photo = None
            self.preview_label.configure(
                image="",
                text="Não foi possível carregar a prévia deste item.\nO arquivo ainda poderá ser baixado.",
            )

        self.root.after(0, update)

    def _prepare_video_preview(self, path: Path, selected_index: int) -> None:
        frame = _video_preview_path(path)

        def update() -> None:
            if (
                selected_index != self.preview_index
                or selected_index >= len(self.preview_paths)
                or self.preview_paths[selected_index] != path
            ):
                return
            if frame and self._set_preview_image(frame):
                return
            self.preview_photo = None
            self.preview_label.configure(
                image="",
                text="Prévia rápida indisponível para este formato.\nUse ‘Abrir arquivo’ para visualizar.",
            )

        self.root.after(0, update)

    def _show_preview(self, paths: list[Path]) -> None:
        self.preview_paths = list(paths)
        self.preview_urls = []
        self.preview_source_url = ""
        self.preview_index = 0
        self._refresh_preview()

    def _show_remote_preview(self, urls: list[str], source_url: str) -> None:
        self.preview_paths = []
        self.preview_urls = list(dict.fromkeys(urls))
        self.preview_source_url = source_url
        self.preview_index = 0
        self._refresh_preview()

    def _open_preview_file(self) -> None:
        if self.preview_paths and 0 <= self.preview_index < len(self.preview_paths):
            self._open_path(self.preview_paths[self.preview_index])

    def _preview_previous(self) -> None:
        items = self.preview_paths or self.preview_urls
        if items:
            self.preview_index = (self.preview_index - 1) % len(items)
            self._refresh_preview()

    def _preview_next(self) -> None:
        items = self.preview_paths or self.preview_urls
        if items:
            self.preview_index = (self.preview_index + 1) % len(items)
            self._refresh_preview()

    def _build_history_card(self, parent: tk.Widget) -> None:
        card = self._card(parent, padx=18, pady=15)
        card.pack(fill="x", pady=(12, 0))
        body = card.winfo_children()[0]
        header = tk.Frame(body, bg=PANEL)
        header.pack(fill="x", pady=(0, 9))
        tk.Label(header, text="Downloads recentes", bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        self.history_clear_button = self._text_button(header, "Limpar histórico", self._clear_history, compact=True)
        self.history_clear_button.pack(side="right")
        self.history_rows = tk.Frame(body, bg=PANEL)
        self.history_rows.pack(fill="x")
        self._refresh_history()

    def _refresh_history(self) -> None:
        self.open_file_button.configure(
            state="normal" if self.last_download and self.last_download.is_file() else "disabled"
        )
        for child in self.history_rows.winfo_children():
            child.destroy()
        if not self.history:
            tk.Label(self.history_rows, text="Os arquivos baixados aparecerão aqui.",
                     bg=PANEL, fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", pady=(2, 3))
            self.history_clear_button.configure(state="disabled")
            return
        self.history_clear_button.configure(state="normal")
        for item in self.history[:MAX_HISTORY_ITEMS]:
            row = tk.Frame(self.history_rows, bg=PANEL_SOFT, padx=10, pady=8)
            row.pack(fill="x", pady=(0, 6))
            details = tk.Frame(row, bg=PANEL_SOFT)
            details.pack(side="left", fill="x", expand=True)
            tk.Label(details, text=item["title"], bg=PANEL_SOFT, fg=TEXT,
                     font=("Segoe UI", 8, "bold"), anchor="w", justify="left",
                     wraplength=500).pack(anchor="w", fill="x")
            detail_text = "  ·  ".join(part for part in (item.get("platform"), item.get("saved_at")) if part)
            tk.Label(details, text=detail_text, bg=PANEL_SOFT, fg=MUTED,
                     font=("Segoe UI", 7), anchor="w").pack(anchor="w", pady=(2, 0))
            self._text_button(row, "Abrir", lambda entry=item: self._open_history_item(entry), compact=True).pack(side="right", padx=(8, 0))
            if item.get("url"):
                self._text_button(
                    row, "Baixar de novo",
                    lambda entry=item: self._redownload_history_item(entry),
                    compact=True,
                ).pack(side="right", padx=(8, 0))

    def _open_path(self, path: Path) -> None:
        if not path.exists():
            messagebox.showerror("Arquivo não encontrado", "Esse arquivo não está mais nesta pasta.", parent=self.root)
            return
        try:
            if os.name == "nt":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError as exc:
            messagebox.showerror("Não foi possível abrir o arquivo", str(exc), parent=self.root)

    def _open_last_file(self) -> None:
        if self.last_download:
            self._open_path(self.last_download)
        else:
            messagebox.showinfo("Ainda sem downloads", "Conclua um download para abrir o vídeo por aqui.", parent=self.root)

    def _open_history_item(self, item: dict[str, str]) -> None:
        self._open_path(Path(item["path"]))

    def _redownload_history_item(self, item: dict[str, str]) -> None:
        url = str(item.get("url") or "").strip()
        if not url or self.working:
            return
        self.url.set(url)
        self.url_entry.focus_set()
        self.url_entry.icursor("end")
        self._inspect()

    def _clear_history(self) -> None:
        if not self.history:
            return
        if not messagebox.askyesno("Limpar histórico", "Remover os itens recentes? Os arquivos de vídeo não serão apagados.", parent=self.root):
            return
        self.history = []
        self.last_download = None
        _save_history(self.history_path, self.history)
        self._refresh_history()

    def _remember_download(self, path: Path) -> None:
        metadata = self.current_metadata or {}
        entry = {
            "title": str(metadata.get("title") or path.name),
            "platform": str(metadata.get("platform") or "Vídeo"),
            "path": str(path),
            "saved_at": time.strftime("%d/%m/%Y %H:%M"),
        }
        if getattr(self, "_last_source_url", ""):
            entry["url"] = self._last_source_url
        self.history = [
            entry,
            *[item for item in self.history if item.get("path") != str(path)],
        ][:MAX_HISTORY_ITEMS]
        self.last_download = path
        if not _save_history(self.history_path, self.history):
            self.status.set("Download concluído · histórico local indisponível")
        self._refresh_history()

    def _build_info_card(self, parent: tk.Widget) -> None:
        card = self._card(parent, padx=21, pady=21)
        card.pack(fill="x", pady=(0, 12))
        body = card.winfo_children()[0]
        tk.Label(body, text="✳", bg=PANEL, fg=ACCENT, font=("Segoe UI", 18, "bold")).pack(anchor="w")
        self._section_title(body, "Simples por desenho")
        items = [
            ("01", "Cole o link", "O ClipLink identifica o site e os detalhes disponíveis."),
            ("02", "Escolha a qualidade", "Selecione o formato e a resolução que fazem sentido."),
            ("03", "Salve localmente", "O arquivo vai direto para a pasta que você escolheu."),
        ]
        for number, title, desc in items:
            row = tk.Frame(body, bg=PANEL)
            row.pack(fill="x", pady=(18, 0))
            tk.Label(row, text=number, bg=PANEL_SOFT, fg=ACCENT,
                     font=("Segoe UI", 8, "bold"), padx=8, pady=6).pack(side="left", anchor="n")
            text = tk.Frame(row, bg=PANEL)
            text.pack(side="left", fill="x", expand=True, padx=(11, 0))
            tk.Label(text, text=title, bg=PANEL, fg=TEXT,
                     font=("Segoe UI", 9, "bold")).pack(anchor="w")
            tk.Label(text, text=desc, bg=PANEL, fg=MUTED, justify="left", wraplength=205,
                     font=("Segoe UI", 8)).pack(anchor="w", pady=(3, 0))

    def _build_update_card(self, parent: tk.Widget) -> None:
        card = self._card(parent, padx=19, pady=18)
        card.pack(fill="x", pady=(0, 12))
        body = card.winfo_children()[0]
        top = tk.Frame(body, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text="↻", bg=PANEL, fg=ACCENT,
                 font=("Segoe UI", 14, "bold")).pack(side="left", padx=(0, 9))
        tk.Label(top, text="Aplicações / Atualizações", bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Label(body, text=f"Versão instalada: {APP_VERSION}", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8)).pack(anchor="w", pady=(9, 0))
        self.update_status_label = tk.Label(
            body, text="Verifique se existe uma versão nova.", bg=PANEL, fg=TEXT,
            font=("Segoe UI", 8), wraplength=260, justify="left")
        self.update_status_label.pack(anchor="w", pady=(6, 0))
        actions = tk.Frame(body, bg=PANEL)
        actions.pack(fill="x", pady=(12, 0))
        self.update_check_button = self._text_button(actions, "Verificar atualizações", self._check_updates, compact=True)
        self.update_check_button.pack(side="left")
        self.update_install_button = self._text_button(
            actions, "Atualizar para a versão mais recente", self._install_latest, compact=True
        )
        self.update_install_button.configure(bg=ACCENT, fg=BG)
        self.update_install_button.pack(side="right")

    def _build_privacy_card(self, parent: tk.Widget) -> None:
        card = self._card(parent, padx=19, pady=18)
        card.pack(fill="x")
        body = card.winfo_children()[0]
        top = tk.Frame(body, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text="◉", bg=PANEL, fg=ACCENT,
                 font=("Segoe UI", 14, "bold")).pack(side="left", padx=(0, 9))
        tk.Label(top, text="Privacidade local", bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Label(body, text="Os links são processados no seu computador. O ClipLink não pede senha; o histórico fica salvo apenas localmente.",
                 bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=260,
                 justify="left").pack(anchor="w", pady=(9, 0))
        tk.Frame(body, bg=BORDER, height=1).pack(fill="x", pady=13)
        tk.Label(body, text="LIMITES DE USO", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w")
        tk.Label(body, text="Não contorna login, assinatura ou DRM. Conteúdo público, inclusive transmissões ao vivo compatíveis, pode ser processado.",
                 bg=PANEL, fg=TEXT, font=("Segoe UI", 8), wraplength=260,
                 justify="left").pack(anchor="w", pady=(6, 0))

    def _build_footer(self, parent: tk.Widget) -> None:
        footer = tk.Frame(parent, bg=BG)
        footer.grid(row=3, column=0, sticky="ew", pady=(15, 0))
        tk.Label(footer, text=f"CLIPLINK {APP_VERSION}  ·  FERRAMENTA LOCAL PARA CONTEÚDO AUTORIZADO",
                 bg=BG, fg="#718078", font=("Segoe UI", 7, "bold")).pack(side="left")
        tk.Label(footer, text="Compatibilidade depende do site e da disponibilidade pública do link.",
                 bg=BG, fg="#718078", font=("Segoe UI", 7)).pack(side="right")

    def _text_button(self, parent: tk.Widget, label: str, command: Any, compact: bool = False) -> tk.Button:
        return tk.Button(parent, text=label, command=command, relief="flat", bd=0,
                         cursor="hand2", bg=PANEL_SOFT if compact else PANEL, fg=TEXT,
                         activebackground=PANEL_SOFT, activeforeground=ACCENT,
                         font=("Segoe UI", 8, "bold"), padx=10 if compact else 8,
                         pady=7 if compact else 5)

    def _update_format_buttons(self) -> None:
        for name, button in self.format_buttons.items():
            selected = self.format.get() == name
            button.configure(bg=ACCENT if selected else PANEL_SOFT,
                             fg=BG if selected else MUTED,
                             activebackground=ACCENT_HOVER if selected else PANEL_SOFT)

    def _select_format(self, value: str) -> None:
        self.format.set(value)
        _save_settings({**_load_settings(), "format": value})
        self._update_format_buttons()
        self.quality_combo.configure(state="disabled" if value in {"MP3", "Imagem"} else "readonly")
        if value == "MP3" and not self._ffmpeg_available():
            self.status.set("MP3 precisa do FFmpeg instalado")
        elif self.status.get() == "MP3 precisa do FFmpeg instalado":
            self.status.set("Pronto para começar")

    def _input_changed(self, *_args: Any) -> None:
        self.current_metadata = None
        self.detected_type.set("Tipo: aguardando an\u00e1lise")
        self.lab_report.set("")
        self.lab_report_path = None
        self.quality.set("Melhor disponível")
        self.quality_combo.configure(values=QUALITY_PRESETS)
        self._hide_carousel_selection()
        if not self.working:
            self.result_title.configure(text="Os detalhes do vídeo aparecerão aqui")
            self.result_subtitle.configure(text="Plataforma  —     Duração  —     Resolução  —")
            self.status.set("Pronto para começar")
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        if self.working:
            self.analyze_button.configure(state="disabled", text="Processando…")
            self.download_button.configure(state="disabled")
            self.url_entry.configure(state="disabled")
            self.paste_button.configure(state="disabled")
            self.clear_button.configure(state="disabled")
            self.folder_button.configure(state="disabled")
            for button in self.format_buttons.values():
                button.configure(state="disabled")
            self.quality_combo.configure(state="disabled")
            self.chrome_session_button.configure(state="disabled")
            self.chrome_cookie_button.configure(state="disabled")
        else:
            self.cancel_button.pack_forget()
            self.analyze_button.configure(state="normal", text="Analisar link  →")
            self.url_entry.configure(state="normal")
            self.paste_button.configure(state="normal")
            self.clear_button.configure(state="normal")
            self.folder_button.configure(state="normal")
            for button in self.format_buttons.values():
                button.configure(state="normal")
            self.quality_combo.configure(state="disabled" if self.format.get() in {"MP3", "Imagem"} else "readonly")
            self.chrome_session_button.configure(state="normal")
            self.chrome_cookie_button.configure(state="normal")
            batch_count = len(_split_links(self.url.get()))
            has_batch = batch_count >= 2
            can_download = bool(self.legal_confirmed.get() and (self.current_metadata or has_batch))
            self.download_button.configure(state="normal" if can_download else "disabled",
                                           text=f"Baixar lista ({batch_count})" if has_batch else "Baixar arquivo",
                                           bg=ACCENT if can_download else PANEL_SOFT,
                                           fg=BG if can_download else MUTED,
                                           activebackground=ACCENT_HOVER if can_download else PANEL_SOFT)

    def _clipboard_text(self) -> str:
        try:
            return self.root.clipboard_get().strip()
        except tk.TclError:
            return ""

    def _paste_clipboard(self, _event: tk.Event | None = None) -> str | None:
        # Ctrl+V only acts when the link field is focused, so it never hijacks
        # paste in another field.
        if self.root.focus_get() is not self.url_entry:
            return None
        text = self._clipboard_text()
        if text:
            self.url.set(text)
        self.url_entry.focus_set()
        self.url_entry.icursor("end")
        return "break"

    def _paste_and_inspect(self) -> None:
        """The 'Colar' button: fill the field and analyse a valid link at once."""
        text = self._clipboard_text()
        if text:
            self.url.set(text)
        self.url_entry.focus_set()
        self.url_entry.icursor("end")
        if self.working or not text:
            return
        try:
            validate_url(text)
        except ValueError:
            return
        self._inspect()

    def _clear_url(self) -> None:
        self.url.set("")
        self.url_entry.focus_set()

    def _choose_folder(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.download_dir.get(), title="Escolha onde salvar")
        if chosen:
            self.download_dir.set(chosen)
            _save_settings({**_load_settings(), "download_dir": chosen})

    def _chrome_cookie_label(self) -> str:
        chosen = self.chrome_cookie_file.get().strip()
        return f"cookies.txt: {Path(chosen).name}" if chosen else "Selecionar cookies.txt"

    def _choose_chrome_cookie_file(self) -> None:
        current = self.chrome_cookie_file.get().strip()
        initial = str(Path(current).parent) if current else str(Path.home())
        chosen = filedialog.askopenfilename(
            title="Selecione o cookies.txt exportado do Chrome",
            initialdir=initial,
            filetypes=(("Cookies do Chrome", "*.txt"), ("Todos os arquivos", "*.*")),
        )
        if not chosen:
            return
        self.chrome_cookie_file.set(chosen)
        self.use_chrome_session.set(True)
        self.chrome_cookie_button.configure(text=self._chrome_cookie_label())
        _save_settings({**_load_settings(), "chrome_cookie_file": chosen})

    def _open_folder(self) -> None:
        folder = Path(self.download_dir.get())
        folder.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(folder))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError as exc:
            messagebox.showerror("Não foi possível abrir a pasta", str(exc), parent=self.root)

    def _check_updates(self) -> None:
        if self.update_working:
            return
        self.update_working = True
        self.update_check_button.configure(state="disabled")
        self.update_install_button.configure(state="disabled")
        self.update_status_label.configure(text="Consultando o canal de atualizações…", fg=MUTED)
        threading.Thread(target=self._check_updates_worker, daemon=True).start()

    def _check_updates_worker(self) -> None:
        try:
            manifest = _read_update_manifest()
            latest = str(manifest["version"])
            if _version_tuple(latest) <= _version_tuple(APP_VERSION):
                message = f"Você já está usando a versão mais recente ({APP_VERSION})."
                self.root.after(0, lambda: self._update_check_finished(message, None))
                return
            message = f"Versão {latest} disponível. Baixe e instale sobre esta mesma instalação."
            self.root.after(0, lambda: self._update_check_finished(message, manifest))
        except Exception as exc:
            message = str(exc).strip() or "Não foi possível verificar atualizações."
            self.root.after(0, lambda msg=message: self._update_check_finished(msg, None, error=True))

    def _update_check_finished(self, message: str, manifest: dict[str, Any] | None, error: bool = False) -> None:
        self.update_working = False
        self.update_manifest = manifest
        self.update_check_button.configure(state="normal")
        self.update_install_button.configure(state="normal")
        self.update_status_label.configure(text=message, fg=RED if error else TEXT)

    def _install_latest(self) -> None:
        """Check the channel and install the newest version from this button."""
        if self.update_working:
            return
        if self.update_manifest and _version_tuple(str(self.update_manifest.get("version", "0"))) > _version_tuple(APP_VERSION):
            self._install_update()
            return
        self.update_working = True
        self.update_check_button.configure(state="disabled")
        self.update_install_button.configure(state="disabled")
        self.update_status_label.configure(text="Verificando a versão mais recente…", fg=MUTED)
        threading.Thread(target=self._check_then_prompt_update, daemon=True).start()

    def _check_then_prompt_update(self) -> None:
        try:
            manifest = _read_update_manifest()
            latest = str(manifest["version"])
            if _version_tuple(latest) <= _version_tuple(APP_VERSION):
                message = f"Você já está usando a versão mais recente ({APP_VERSION})."
                self.root.after(0, lambda: self._update_check_finished(message, None))
                return
            message = f"Versão {latest} disponível. Preparando a atualização…"
            self.root.after(0, lambda: self._prompt_update_from_manifest(message, manifest))
        except Exception as exc:
            message = str(exc).strip() or "Não foi possível verificar atualizações."
            self.root.after(0, lambda msg=message: self._update_check_finished(msg, None, error=True))

    def _prompt_update_from_manifest(self, message: str, manifest: dict[str, Any]) -> None:
        self.update_working = False
        self.update_manifest = manifest
        self.update_status_label.configure(text=message, fg=TEXT)
        self._install_update()

    def _install_update(self) -> None:
        if self.update_working or not self.update_manifest:
            return
        if not messagebox.askyesno(
            "Atualizar ClipLink",
            f"Baixar a versão {self.update_manifest['version']} e atualizar a instalação atual?",
            parent=self.root,
        ):
            return
        self.update_working = True
        self.update_check_button.configure(state="disabled")
        self.update_install_button.configure(state="disabled")
        self.update_status_label.configure(text="Baixando o instalador da atualização…", fg=MUTED)
        threading.Thread(target=self._install_update_worker, args=(self.update_manifest,), daemon=True).start()

    def _install_update_worker(self, manifest: dict[str, Any]) -> None:
        try:
            installer = _download_update_installer(manifest)
            app_dir = Path(sys.executable).resolve().parent
            subprocess.Popen(
                [str(installer), "--silent", "--target", str(app_dir), "--open-after"],
                cwd=str(app_dir),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
            self.root.after(0, self.root.destroy)
        except Exception as exc:
            message = str(exc).strip() or "Não foi possível instalar a atualização."
            self.root.after(0, lambda msg=message: self._update_install_failed(msg))

    def _update_install_failed(self, message: str) -> None:
        self.update_working = False
        self.update_check_button.configure(state="normal")
        self.update_install_button.configure(state="normal" if self.update_manifest else "disabled")
        self.update_status_label.configure(text=message, fg=RED)

    @staticmethod
    def _ffmpeg_available() -> bool:
        return bool(media_tool("ffmpeg.exe" if os.name == "nt" else "ffmpeg"))

    def _inspect(self) -> None:
        if self.working:
            return
        raw_url = self.url.get().strip()
        if not raw_url:
            messagebox.showinfo("Cole um link", "Adicione um link público para começar.", parent=self.root)
            return
        if len(_split_links(raw_url)) >= 2:
            messagebox.showinfo(
                "Vários links detectados",
                "Você colou vários links. Clique em \u201cBaixar arquivo\u201d para baixá-los em fila "
                "com o formato e a qualidade escolhidos.",
                parent=self.root,
            )
            return
        try:
            safe_url = validate_url(raw_url)
        except ValueError as exc:
            messagebox.showerror("Link inválido", str(exc), parent=self.root)
            return
        self._start_work("Analisando link…")
        threading.Thread(
            target=self._inspect_worker,
            args=(
                safe_url,
                self.lab_mode.get(),
                self.use_chrome_session.get(),
                self.chrome_cookie_file.get().strip(),
            ),
            daemon=True,
        ).start()

    def _inspect_worker(
        self,
        safe_url: str,
        lab_mode: bool = False,
        use_chrome_session: bool = False,
        chrome_cookie_file: str = "",
    ) -> None:
        session_warning = ""
        try:
            import yt_dlp
            from yt_dlp.utils import DownloadError

            use_chrome_session, chrome_cookie_file, session_warning = _resolve_chrome_session(
                safe_url, use_chrome_session, chrome_cookie_file
            )
            session_source = None
            if chrome_cookie_file:
                session_source = "Chrome (cookies.txt)"
            elif use_chrome_session:
                session_source = "Chrome"
            with yt_dlp.YoutubeDL(_base_options(safe_url, use_chrome_session, chrome_cookie_file)) as ydl:
                info = _extract_public_info(ydl, safe_url)
            if not isinstance(info, dict):
                raise DownloadError("Não encontrei um vídeo neste link.")
            _check_content_scope(info, safe_url)
            metadata = _safe_metadata(info, safe_url)
            metadata["preview_urls"] = _preview_urls(info)
            report_path = (
                _write_lab_report(safe_url, info, metadata, session_source)
                if lab_mode else None
            )
            self.root.after(
                0,
                lambda report=report_path, note=session_warning: self._inspect_success(metadata, report, note),
            )
        except ImportError:
            self.root.after(0, lambda: self._work_error("O motor de download não foi carregado. Reinstale o ClipLink."))
        except Exception as exc:
            message = self._friendly_error(exc)
            if session_warning:
                message = f"{session_warning}\n\n{message}"
            self.root.after(0, lambda msg=message: self._work_error(msg))

    def _inspect_success(
        self,
        metadata: dict[str, Any],
        report_path: Path | None = None,
        session_warning: str = "",
    ) -> None:
        self.working = False
        self.current_metadata = metadata
        self.session_warning = session_warning
        self.lab_report_path = report_path
        if report_path:
            self.lab_report.set(f"Relatório do laboratório salvo em: {report_path}")
        elif self.lab_mode.get():
            self.lab_report.set("Modo laboratório ativo, mas não foi possível salvar o relatório local.")
        else:
            self.lab_report.set("")
        preview_urls = [url for url in metadata.get("preview_urls", []) if isinstance(url, str)]
        self._show_remote_preview(preview_urls, self.url.get().strip())
        kind_labels = {
            "video": "Tipo detectado: v\u00eddeo",
            "story": "Tipo detectado: story",
            "image": "Tipo detectado: imagem original",
        }
        if metadata.get("is_collection"):
            self.detected_type.set(f"Tipo detectado: carrossel ({metadata.get('item_count', 0)} itens)")
            self._show_carousel_selection(int(metadata.get("item_count", 0)))
        else:
            self.detected_type.set(kind_labels.get(metadata.get("media_kind"), "Tipo detectado: conte\u00fado"))
            self._hide_carousel_selection()
        if metadata.get("media_kind") == "image":
            self.format.set("Imagem")
            self._update_format_buttons()
            self.quality_combo.configure(state="disabled")
        qualities = _quality_values(metadata.get("available_heights", []))
        self.quality_combo.configure(values=qualities)
        if self.quality.get() not in qualities:
            self.quality.set("Melhor disponível")
        self.result_title.configure(text=metadata["title"])
        height = f"Até {metadata['max_height']}p" if metadata["max_height"] else "Resolução variável"
        self.result_subtitle.configure(
            text=f"{metadata['platform']}     ·     {_duration_label(metadata['duration'])}     ·     {height}"
        )
        if metadata.get("is_collection"):
            self.result_subtitle.configure(
                text=f"{metadata['platform']}     ·     Carrossel     ·     {metadata.get('item_count', 0)} itens"
            )
        elif metadata.get("media_kind") == "image":
            self.result_subtitle.configure(text=f"{metadata['platform']}     ·     Imagem original")
        elif metadata.get("media_kind") == "story":
            self.result_subtitle.configure(
                text=f"{metadata['platform']}     ·     Story     ·     {_duration_label(metadata['duration'])}"
            )
        for child in self.result_title.master.winfo_children():
            if isinstance(child, tk.Frame):
                for item in child.winfo_children():
                    if isinstance(item, tk.Label):
                        item.configure(text="LINK PÚBLICO IDENTIFICADO", fg=ACCENT)
        self.status.set("Link pronto para download")
        self.download_detail.set(
            session_warning or "A pasta escolhida será usada para salvar o arquivo."
        )
        self.progress.configure(value=0)
        self.progress_percent.configure(text="")
        self._sync_buttons()
        if session_warning:
            messagebox.showwarning("Sessão do Chrome não usada", session_warning, parent=self.root)

    def _download(self) -> None:
        if self.working:
            return
        if not self.legal_confirmed.get():
            return
        links = _split_links(self.url.get())
        if len(links) >= 2:
            self._download_many(links)
            return
        if not self.current_metadata:
            return
        if self.format.get() == "MP3" and not self._ffmpeg_available():
            messagebox.showwarning("FFmpeg necessário", "Instale o FFmpeg ou adicione ffmpeg.exe à pasta tools antes de extrair MP3.", parent=self.root)
            return
        try:
            safe_url = validate_url(self.url.get().strip())
            folder = Path(self.download_dir.get())
            _save_settings({**_load_settings(), "download_dir": str(folder)})
            folder.mkdir(parents=True, exist_ok=True)
            if not folder.is_dir():
                raise OSError("A pasta escolhida não está disponível.")
        except (ValueError, OSError) as exc:
            messagebox.showerror("Verifique o link ou a pasta", str(exc), parent=self.root)
            return
        self.cancel_requested = False
        self._last_source_url = safe_url
        if self.current_metadata and self.current_metadata.get("is_collection"):
            self._carousel_selection = _parse_item_selection(
                self.carousel_selection_var.get(), self.carousel_count
            )
        else:
            self._carousel_selection = None
        self._start_work("Preparando download…", allow_cancel=True)
        threading.Thread(
            target=self._download_worker,
            args=(
                safe_url,
                folder,
                self.quality.get(),
                self.format.get(),
                self.use_chrome_session.get(),
                self.chrome_cookie_file.get().strip(),
            ),
            daemon=True,
        ).start()

    def _download_many(self, links: list[str]) -> None:
        """Validate a pasted list of links and download them one after another."""
        if self.format.get() == "MP3" and not self._ffmpeg_available():
            messagebox.showwarning(
                "FFmpeg necessário",
                "Instale o FFmpeg ou adicione ffmpeg.exe à pasta tools antes de extrair MP3.",
                parent=self.root,
            )
            return
        valid: list[str] = []
        invalid = 0
        for link in links:
            try:
                valid.append(validate_url(link))
            except ValueError:
                invalid += 1
        if not valid:
            messagebox.showerror(
                "Nenhum link válido",
                "A lista não tinha nenhum link público válido para baixar.",
                parent=self.root,
            )
            return
        try:
            folder = Path(self.download_dir.get())
            _save_settings({**_load_settings(), "download_dir": str(folder)})
            folder.mkdir(parents=True, exist_ok=True)
            if not folder.is_dir():
                raise OSError("A pasta escolhida não está disponível.")
        except OSError as exc:
            messagebox.showerror("Verifique a pasta", str(exc), parent=self.root)
            return
        if invalid:
            messagebox.showinfo(
                "Alguns links ignorados",
                f"{invalid} item(ns) da lista não eram links válidos e foram ignorados. "
                f"{len(valid)} link(s) serão baixados.",
                parent=self.root,
            )
        self.cancel_requested = False
        self._start_work(f"Baixando 1 de {len(valid)}…", allow_cancel=True)
        threading.Thread(
            target=self._download_batch_worker,
            args=(
                valid,
                folder,
                self.quality.get(),
                self.format.get(),
                self.use_chrome_session.get(),
                self.chrome_cookie_file.get().strip(),
            ),
            daemon=True,
        ).start()

    def _download_batch_worker(
        self,
        links: list[str],
        folder: Path,
        quality: str,
        media_format: str,
        use_chrome_session: bool = False,
        chrome_cookie_file: str = "",
    ) -> None:
        all_outputs: list[Path] = []
        failures: list[str] = []
        total = len(links)
        for index, link in enumerate(links, start=1):
            if self.cancel_requested:
                break
            self.root.after(
                0,
                lambda i=index: (
                    self.status.set(f"Baixando {i} de {total}…"),
                    self.download_detail.set(f"Link {i} de {total}"),
                    self.progress.configure(value=0),
                    self.progress_percent.configure(text=""),
                ),
            )
            started_at = time.time()
            try:
                safe_link = validate_url(link)
                session, cookie_file, _warning = _resolve_chrome_session(
                    safe_link, use_chrome_session, chrome_cookie_file
                )
                options = self._build_download_options(
                    safe_link, folder, quality, media_format, session, cookie_file
                )
                outputs = self._download_single(safe_link, folder, quality, media_format, options, started_at)
                all_outputs.extend(outputs)
                for path in outputs:
                    self._last_source_url = safe_link
                    self.root.after(0, lambda p=path: self._remember_download(p))
            except Exception as exc:
                self._cleanup_partial_files(folder, started_at)
                if self.cancel_requested:
                    break
                failures.append(f"• {link}\n   {self._friendly_error(exc)}")
        self.root.after(
            0,
            lambda done=all_outputs, failed=failures: self._batch_finished(done, failed),
        )

    def _batch_finished(self, outputs: list[Path], failures: list[str]) -> None:
        self.working = False
        self.cancel_button.pack_forget()
        self.cancel_button.configure(state="normal")
        self.progress.configure(value=100 if outputs else 0)
        self.progress_percent.configure(text="100%" if outputs else "")
        saved = len(outputs)
        failed = len(failures)
        if self.cancel_requested and not outputs:
            self.status.set("Fila cancelada")
            self.download_detail.set("Nenhum arquivo foi baixado.")
        else:
            self.status.set(f"Fila concluída · {saved} arquivo(s)")
            self.download_detail.set(
                f"{saved} baixado(s)" + (f", {failed} com erro" if failed else "")
            )
        if outputs:
            self._show_preview(outputs)
        self._sync_buttons()
        summary = f"{saved} arquivo(s) baixado(s) com sucesso."
        if failures:
            summary += f"\n\n{failed} link(s) não baixaram:\n" + "\n".join(failures[:12])
            if failed > 12:
                summary += f"\n… e mais {failed - 12}."
        if outputs:
            messagebox.showinfo("Fila concluída", summary, parent=self.root)
        else:
            messagebox.showerror("Fila sem downloads", summary, parent=self.root)

    def _build_download_options(
        self,
        safe_url: str,
        folder: Path,
        quality: str,
        media_format: str,
        use_chrome_session: bool,
        chrome_cookie_file: str,
    ) -> dict[str, Any]:
        options = _base_options(safe_url, use_chrome_session, chrome_cookie_file)
        options.update({
            "format": "bestaudio/best" if media_format == "MP3" else _format_selector(quality, media_format),
            "paths": {"home": str(folder)},
            "outtmpl": {"default": "%(title).90B [%(id)s].%(ext)s"},
            "merge_output_format": "mp4",
            "progress_hooks": [self._progress_hook],
        })
        if media_format == "MP3":
            options["postprocessors"] = [{
                "key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"
            }]
        return options

    def _download_single(
        self,
        safe_url: str,
        folder: Path,
        quality: str,
        media_format: str,
        options: dict[str, Any],
        started_at: float,
        selected_items: set[int] | None = None,
    ) -> list[Path]:
        """Download one link and return the saved files, raising on failure.

        ``selected_items`` limits an Instagram carousel to the given 1-based
        positions; ``None`` downloads every item.
        """
        import yt_dlp
        from yt_dlp.utils import DownloadError

        with yt_dlp.YoutubeDL(options) as ydl:
            info = _extract_public_info(ydl, safe_url)
            if not isinstance(info, dict):
                raise DownloadError("Não encontrei um vídeo neste link.")
            _check_content_scope(info, safe_url)
            metadata = _safe_metadata(info, safe_url)
            effective_format = "Imagem" if metadata["media_kind"] == "image" else media_format
            entries = _media_entries(info)
            outputs: list[Path] = []
            if metadata.get("is_collection"):
                # yt-dlp downloads video entries in a carousel. Photo
                # entries have no video format, so download their best
                # public thumbnail directly using the original post as
                # the referrer.
                if effective_format != "Imagem" and any(entry.get("formats") for entry in entries):
                    if selected_items:
                        video_options = dict(options)
                        video_options["playlist_items"] = ",".join(str(i) for i in sorted(selected_items))
                        with yt_dlp.YoutubeDL(video_options) as video_ydl:
                            video_ydl.extract_info(safe_url, download=True)
                    else:
                        ydl.extract_info(safe_url, download=True)
                    outputs.extend(_new_download_files(folder, started_at))
                for index, entry in enumerate(entries, start=1):
                    if selected_items and index not in selected_items:
                        continue
                    if not _looks_like_image(entry, safe_url):
                        continue
                    image_url = _best_thumbnail_url(entry)
                    if not image_url:
                        continue
                    entry_id = str(entry.get("id") or index)
                    title = str(entry.get("title") or metadata.get("title") or "Instagram")
                    outputs.append(_download_image_url(
                        image_url,
                        safe_url,
                        folder,
                        f"{index:02d} - {_safe_image_name(title)} [{entry_id}]",
                    ))
                outputs = list(dict.fromkeys(outputs))
                if not outputs:
                    raise DownloadError("Não encontrei arquivos neste carrossel.")
            elif metadata["media_kind"] == "image":
                image_url = _best_thumbnail_url(info)
                if not image_url:
                    raise DownloadError("O Instagram não forneceu a imagem deste post.")
                post_id = str(info.get("id") or "post")
                outputs = [_download_image_url(
                    image_url,
                    safe_url,
                    folder,
                    f"{_safe_image_name(info.get('title') or 'Instagram')} [{post_id}]",
                )]
            elif info.get("_cliplink_direct_url"):
                direct_options = dict(options)
                direct_options.update({
                    "paths": {"home": str(folder)},
                    "outtmpl": {"default": f"{_safe_image_name(metadata['title'], 'ClipLink')} [%(id)s].%(ext)s"},
                    "http_headers": {
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/146 Safari/537.36",
                        "Referer": safe_url,
                    },
                })
                direct_url = _select_direct_media_url(info, quality)
                if not direct_url:
                    raise DownloadError("O site não forneceu um arquivo de mídia pública.")
                if info.get("_cliplink_generic_adapter"):
                    try:
                        direct_url = validate_url(direct_url)
                    except ValueError as exc:
                        raise DownloadError("O site forneceu um endereço de mídia pública inválido.") from exc
                else:
                    direct_host = _site_host(direct_url)
                    if direct_host not in {_PRIVATE_PLAYER_HOST, _PRIVATE_CDN_PLAYER_HOST} and not direct_host.endswith(f".{_PRIVATE_CDN_SUFFIX}"):
                        raise DownloadError("O site forneceu um endereço de mídia não autorizado.")
                with yt_dlp.YoutubeDL(direct_options) as direct_ydl:
                    downloaded_info = direct_ydl.extract_info(direct_url, download=True)
                    if not isinstance(downloaded_info, dict):
                        raise DownloadError("O download não foi concluído.")
                    output = _confine_output_path(Path(direct_ydl.prepare_filename(downloaded_info)), folder)
                if effective_format == "MP3":
                    output = _confine_output_path(output.with_suffix(".mp3"), folder)
                elif output.suffix.lower() not in {".mp4", ".m4v"}:
                    merged = output.with_suffix(".mp4")
                    if merged.exists():
                        output = _confine_output_path(merged, folder)
                if not output.exists():
                    candidates = _new_download_files(folder, started_at)
                    if not candidates:
                        raise DownloadError("Não encontrei o arquivo final na pasta escolhida.")
                    output = _confine_output_path(candidates[-1], folder)
                outputs = [output]
            else:
                info = ydl.extract_info(safe_url, download=True)
                if not isinstance(info, dict):
                    raise DownloadError("O download não foi concluído.")
                output = _confine_output_path(Path(ydl.prepare_filename(info)), folder)
                if effective_format == "MP3":
                    output = _confine_output_path(output.with_suffix(".mp3"), folder)
                elif output.suffix.lower() not in {".mp4", ".m4v"}:
                    merged = output.with_suffix(".mp4")
                    if merged.exists():
                        output = _confine_output_path(merged, folder)
                if not output.exists():
                    candidates = _new_download_files(folder, started_at)
                    if not candidates:
                        raise DownloadError("Não encontrei o arquivo final na pasta escolhida.")
                    output = _confine_output_path(candidates[-1], folder)
                outputs = [output]
        return outputs

    def _download_worker(
        self,
        safe_url: str,
        folder: Path,
        quality: str,
        media_format: str,
        use_chrome_session: bool = False,
        chrome_cookie_file: str = "",
    ) -> None:
        started_at = time.time()
        session_warning = ""
        try:
            # Resolve again at the point of download to avoid relying on the earlier inspection.
            safe_url = validate_url(safe_url)
            use_chrome_session, chrome_cookie_file, session_warning = _resolve_chrome_session(
                safe_url, use_chrome_session, chrome_cookie_file
            )
            options = self._build_download_options(
                safe_url, folder, quality, media_format, use_chrome_session, chrome_cookie_file
            )
            selected = getattr(self, "_carousel_selection", None)
            outputs = self._download_single(
                safe_url, folder, quality, media_format, options, started_at, selected
            )
            self.root.after(0, lambda paths=outputs: self._download_success(paths))
        except Exception as exc:
            self._cleanup_partial_files(folder, started_at)
            if self.cancel_requested:
                self.root.after(0, lambda: self._work_error("Download cancelado."))
            else:
                message = self._friendly_error(exc)
                if session_warning:
                    message = f"{session_warning}\n\n{message}"
                self.root.after(0, lambda msg=message: self._work_error(msg))

    @staticmethod
    def _cleanup_partial_files(folder: Path, started_at: float) -> None:
        """Remove only partial files created by the current download attempt."""
        try:
            for path in folder.iterdir():
                if not path.is_file() or path.suffix.lower() not in {".part", ".ytdl"}:
                    continue
                try:
                    if path.stat().st_mtime >= started_at:
                        path.unlink()
                except OSError:
                    continue
        except OSError:
            return

    def _progress_hook(self, data: dict[str, Any]) -> None:
        if self.cancel_requested:
            from yt_dlp.utils import DownloadError
            raise DownloadError("Download cancelado.")
        if data.get("status") == "downloading":
            now = time.monotonic()
            if now - self._last_progress_update < 0.12:
                return
            self._last_progress_update = now
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            downloaded = data.get("downloaded_bytes", 0)
            value = round(min(99, (downloaded / total) * 100)) if total else 0
            speed = data.get("speed")
            eta = data.get("eta")
            detail = f"{_size_label(downloaded)}"
            if total:
                detail += f" de {_size_label(total)}"
            if speed:
                detail += f"  ·  {_size_label(speed)}/s"
            if eta is not None:
                detail += f"  ·  ETA {_eta_label(eta)}"
            self.root.after(0, lambda progress=value, text=detail: self._set_progress(progress, detail=text))
        elif data.get("status") == "finished":
            self._last_progress_update = time.monotonic()
            self.root.after(0, lambda: self._set_progress(99, "Finalizando arquivo…", "Verificando e preparando o arquivo final…"))

    def _set_progress(self, value: int, status: str | None = None, detail: str | None = None) -> None:
        self.progress.configure(value=value)
        self.progress_percent.configure(text=f"{value}%" if value < 100 else "")
        if status:
            self.status.set(status)
        elif value < 100:
            self.status.set("Baixando arquivo…")
        if detail:
            self.download_detail.set(detail)

    def _download_success(self, paths: Path | list[Path]) -> None:
        saved_paths = [paths] if isinstance(paths, Path) else list(paths)
        if not saved_paths:
            self._work_error("O download não gerou arquivos.")
            return
        self.working = False
        self.cancel_button.pack_forget()
        self.progress.configure(value=100)
        self.progress_percent.configure(text="100%")
        self.download_detail.set("Arquivo salvo e pronto para abrir.")
        self.status.set("Download concluído" if len(saved_paths) == 1 else f"{len(saved_paths)} arquivos concluídos")
        self._show_preview(saved_paths)
        for path in saved_paths:
            self._remember_download(path)
            if self.lab_report_path and _append_lab_evidence(self.lab_report_path, path):
                self.lab_report.set(f"Evidências adicionadas ao relatório: {len(saved_paths)} arquivo(s)")
        self._sync_buttons()
        self._show_completion_dialog(saved_paths)

    def _show_completion_dialog(self, saved_paths: list[Path]) -> None:
        """Confirm the save and offer to open the file or its folder directly."""
        folder = saved_paths[0].parent
        if len(saved_paths) == 1:
            headline = "Download concluído"
            detail = str(saved_paths[0])
        else:
            headline = f"{len(saved_paths)} arquivos concluídos"
            detail = f"Salvos em:\n{folder}"

        dialog = tk.Toplevel(self.root, bg=PANEL)
        dialog.title("ClipLink")
        dialog.configure(padx=22, pady=20)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        tk.Label(dialog, text=headline, bg=PANEL, fg=ACCENT,
                 font=("Segoe UI", 11, "bold")).pack(anchor="w")
        tk.Label(dialog, text=detail, bg=PANEL, fg=TEXT, justify="left",
                 font=("Segoe UI", 9), wraplength=420).pack(anchor="w", pady=(8, 16))

        buttons = tk.Frame(dialog, bg=PANEL)
        buttons.pack(fill="x")

        def close() -> None:
            dialog.destroy()

        def open_file() -> None:
            close()
            self._open_path(saved_paths[0])

        def open_folder() -> None:
            close()
            self._open_path(folder)

        tk.Button(buttons, text="Fechar", command=close, relief="flat", bd=0,
                  cursor="hand2", bg=PANEL_SOFT, fg=MUTED, activebackground=PANEL_SOFT,
                  font=("Segoe UI", 9, "bold"), padx=14, pady=8).pack(side="right")
        tk.Button(buttons, text="Abrir pasta", command=open_folder, relief="flat", bd=0,
                  cursor="hand2", bg=PANEL_SOFT, fg=TEXT, activebackground=PANEL_SOFT,
                  activeforeground=ACCENT, font=("Segoe UI", 9, "bold"),
                  padx=14, pady=8).pack(side="right", padx=(0, 8))
        if len(saved_paths) == 1:
            tk.Button(buttons, text="Abrir arquivo", command=open_file, relief="flat", bd=0,
                      cursor="hand2", bg=ACCENT, fg=BG, activebackground=ACCENT_HOVER,
                      activeforeground=BG, font=("Segoe UI", 9, "bold"),
                      padx=14, pady=8).pack(side="right", padx=(0, 8))

        dialog.bind("<Escape>", lambda _event: close())
        dialog.update_idletasks()
        try:
            px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
            pw, ph = self.root.winfo_width(), self.root.winfo_height()
            w, h = dialog.winfo_width(), dialog.winfo_height()
            dialog.geometry(f"+{px + (pw - w) // 2}+{py + (ph - h) // 2}")
        except tk.TclError:
            pass
        dialog.focus_set()

    def _start_work(self, text: str, allow_cancel: bool = False) -> None:
        self.working = True
        self.status.set(text)
        self.download_detail.set("Preparando a conexão…")
        self._last_progress_update = 0.0
        self.progress.configure(value=0)
        self.progress_percent.configure(text="")
        if allow_cancel:
            self.cancel_button.pack(side="right", padx=(0, 8))
        else:
            self.cancel_button.pack_forget()
        self.cancel_button.configure(state="normal")
        self._sync_buttons()

    def _cancel_download(self) -> None:
        self.cancel_requested = True
        self.status.set("Cancelando download…")
        self.cancel_button.configure(state="disabled")

    def _work_error(self, message: str) -> None:
        self.working = False
        self.cancel_button.pack_forget()
        self.cancel_button.configure(state="normal")
        self.status.set("Não foi possível concluir")
        self.download_detail.set("Confira o link e tente novamente.")
        self._sync_buttons()
        messagebox.showerror("ClipLink", message, parent=self.root)

    @staticmethod
    def _friendly_error(exc: Exception) -> str:
        if isinstance(exc, ClipLinkMessage):
            return str(exc).strip()
        text = str(exc).strip()
        lowered = text.lower()
        if "unexpected response from webpage request" in lowered or "unable to extract webpage" in lowered:
            return (
                "O site não enviou os dados do vídeo em um formato reconhecido. "
                "Plataformas podem mudar ou limitar esse acesso. Tente novamente mais tarde; "
                "se o erro persistir, atualize o ClipLink ou teste outro link."
            )
        if "there is no video in this post" in lowered:
            return "Este post não contém um vídeo disponível. Selecione Imagem para salvar a foto ou o carrossel."
        if "failed to decrypt with dpapi" in lowered or "app-bound" in lowered:
            return (
                "O Chrome bloqueou a leitura direta dos cookies pela proteção DPAPI/App-Bound. "
                "Exporte os cookies do Instagram para um cookies.txt no Chrome e selecione esse arquivo no ClipLink."
            )
        if "could not copy" in lowered and "cookie" in lowered:
            return (
                "O Chrome está aberto e mantém os cookies bloqueados pelo Windows. "
                "Feche todas as janelas do Chrome, encerre os processos chrome.exe que continuam em segundo plano "
                "(Gerenciador de Tarefas) e tente novamente — ou selecione um cookies.txt exportado do Chrome."
            )
        if "could not find" in lowered and "cookie" in lowered:
            return (
                "Não encontrei o banco de cookies do Chrome neste computador. "
                "Exporte os cookies do Instagram para um cookies.txt e selecione esse arquivo no ClipLink."
            )
        if "failed to load cookies" in lowered or "no cookies" in lowered or ("cookie" in lowered and "decrypt" in lowered):
            return (
                "Não foi possível ler a sessão do Chrome. Feche o Chrome e tente novamente, "
                "ou selecione um cookies.txt exportado do Chrome."
            )
        if "FFmpeg" in text or "ffmpeg" in text.lower():
            return "Este formato precisa do FFmpeg. Instale o FFmpeg ou coloque ffmpeg.exe na pasta tools."
        if "requested format is not available" in lowered:
            return "A plataforma não disponibilizou a resolução escolhida neste link. Selecione ‘Melhor disponível’ ou uma resolução menor e tente novamente."
        if "javascript runtime" in lowered or "no supported javascript runtime" in lowered:
            return "Este vídeo precisa do componente JavaScript do ClipLink. Reinstale a versão mais recente para ativar o suporte ao YouTube."
        if "sign in to confirm" in lowered or "not a bot" in lowered:
            return "O YouTube bloqueou esta solicitação automática. Tente outro link público ou novamente mais tarde."
        if "unsupported url" in lowered:
            return (
                "Este endereço não é compatível com um extrator disponível. "
                "Cole um link público de vídeo ou imagem, não uma página de busca."
            )
        if "403" in text or "429" in text or "too many requests" in text.lower():
            return "O site recusou a solicitação ou limitou tentativas. Tente novamente mais tarde."
        if "cancelado" in text.lower():
            return "Download cancelado."
        return (text[:360] if text else "O site não disponibilizou este vídeo para download.")

    def _close(self) -> None:
        if self.working:
            answer = messagebox.askyesno("Fechar ClipLink", "Um processo está em andamento. Deseja fechar o aplicativo?", parent=self.root)
            if not answer:
                return
            self.cancel_requested = True
        self.root.destroy()


def _set_windows_app_id() -> None:
    """Give the window a ClipLink identity so Windows uses its own taskbar icon."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ClipLink.Desktop")
    except (AttributeError, OSError):
        pass


def main() -> None:
    _set_windows_app_id()
    root = tk.Tk()
    ClipLinkApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
