"""HLS playlist helpers: variant selection and URL rewriting for the proxy.

Proxied URLs carry an HMAC over (channel, upstream URL) so the proxy only
fetches URLs that came from a playlist we served, never arbitrary ones.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from dataclasses import dataclass
from urllib.parse import urlencode, urljoin, urlsplit

_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')
_URI_ATTR_RE = re.compile(r'URI="([^"]+)"')
_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,6}$")  # .ts .aac .m4s .webvtt


@dataclass(frozen=True)
class Variant:
    url: str
    bandwidth: int
    resolution: str | None


def is_master(text: str) -> bool:
    return "#EXT-X-STREAM-INF" in text


def parse_variants(text: str, base_url: str) -> list[Variant]:
    variants: list[Variant] = []
    pending: dict[str, str] | None = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-STREAM-INF:"):
            pending = {k: v.strip('"') for k, v in _ATTR_RE.findall(line.split(":", 1)[1])}
        elif line and not line.startswith("#") and pending is not None:
            variants.append(
                Variant(
                    url=urljoin(base_url, line),
                    bandwidth=int(pending.get("BANDWIDTH", "0") or 0),
                    resolution=pending.get("RESOLUTION"),
                )
            )
            pending = None
    return variants


def best_variant(variants: list[Variant]) -> Variant | None:
    return max(variants, key=lambda v: v.bandwidth, default=None)


def _height(resolution: str | None) -> int | None:
    w, _, h = (resolution or "").lower().partition("x")
    return int(h) if w.isdigit() and h.isdigit() else None


def _attrs(line: str) -> dict[str, str]:
    return {k: v.strip('"') for k, v in _ATTR_RE.findall(line.split(":", 1)[1])}


@dataclass(frozen=True)
class Pick:
    """One variant of a master playlist and the audio rendition that goes with it."""

    stream_inf: str  # the #EXT-X-STREAM-INF line
    url: str
    audio_media: str | None  # the #EXT-X-MEDIA line of its audio, URI made absolute
    audio_url: str | None


def pick_variant(text: str, base_url: str, max_height: int | None = None) -> Pick | None:
    """The highest-bandwidth variant (at most ``max_height`` tall, if given) and its audio.

    Some channels (all of MTVA's) carry sound only in a separate audio rendition, so a
    variant on its own is silent. None if ``text`` isn't a master playlist.
    """
    variants: list[tuple[str, dict[str, str], str]] = []
    media: list[tuple[str, dict[str, str]]] = []
    pending: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#EXT-X-STREAM-INF:"):
            pending = line
        elif line.startswith("#EXT-X-MEDIA:"):
            media.append((line, _attrs(line)))
        elif line and not line.startswith("#") and pending is not None:
            variants.append((pending, _attrs(pending), urljoin(base_url, line)))
            pending = None
    if not variants:
        return None

    def bandwidth(v) -> int:
        return int(v[1].get("BANDWIDTH", "0") or 0)

    fitting = variants
    if max_height:
        fitting = [v for v in variants if (_height(v[1].get("RESOLUTION")) or 0) <= max_height]
    chosen = max(fitting, key=bandwidth) if fitting else min(variants, key=bandwidth)
    line, attrs, url = chosen

    audio_line = audio_url = None
    group = attrs.get("AUDIO")
    if group:
        renditions = [
            (ml, ma)
            for ml, ma in media
            if ma.get("TYPE") == "AUDIO" and ma.get("GROUP-ID") == group and ma.get("URI")
        ]
        default = next((r for r in renditions if r[1].get("DEFAULT") == "YES"), None)
        if renditions:
            ml, ma = default or renditions[0]
            audio_url = urljoin(base_url, ma["URI"])
            audio_line = _URI_ATTR_RE.sub(f'URI="{audio_url}"', ml)
    return Pick(line, url, audio_line, audio_url)


def single_variant(text: str, base_url: str, max_height: int | None = None) -> str | None:
    """A master playlist with only the picked variant and its audio (no subtitles).

    For players that open every variant they're offered, as ffmpeg does while it probes
    (Jellyfin, Emby): one quality is all a slow connection can feed. URIs are absolute.
    """
    pick = pick_variant(text, base_url, max_height)
    if pick is None:
        return None
    keep = [
        ln.strip()
        for ln in text.splitlines()
        if ln.strip().startswith(("#EXT-X-VERSION", "#EXT-X-INDEPENDENT-SEGMENTS"))
    ]
    stream_inf = re.sub(r',(SUBTITLES|CLOSED-CAPTIONS)=("[^"]*"|[^,]*)', "", pick.stream_inf)
    out = ["#EXTM3U", *keep]
    if pick.audio_media:
        out.append(pick.audio_media)
    out += [stream_inf, pick.url]
    return "\n".join(out) + "\n"


HD_HEIGHT = 720  # 720p and up counts as HD


def max_height(text: str) -> int | None:
    """Picture height of the best variant a master playlist lists, from RESOLUTION=WxH.

    None for a media playlist or when no variant gives a resolution.
    """
    heights = []
    for v in parse_variants(text, ""):
        w, _, h = (v.resolution or "").lower().partition("x")
        if w.isdigit() and h.isdigit():
            heights.append(int(h))
    return max(heights, default=None)


# --- signing -------------------------------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(key: str, channel_id: str, url: str) -> str:
    mac = hmac.new(key.encode(), f"{channel_id}\n{url}".encode(), hashlib.sha256).digest()
    return _b64(mac[:16])


def encode_url(key: str, channel_id: str, url: str) -> dict[str, str]:
    return {"u": _b64(url.encode()), "s": sign(key, channel_id, url)}


def decode_url(key: str, channel_id: str, u: str, s: str) -> str | None:
    try:
        url = _unb64(u).decode()
    except (ValueError, UnicodeDecodeError):
        return None
    return url if hmac.compare_digest(sign(key, channel_id, url), s) else None


# --- rewriting -----------------------------------------------------------------------------


def segment_path(url: str) -> str:
    """``segment`` plus the upstream file's extension (``segment.ts``, ``segment.aac``).

    ffmpeg 7.1+ (and so Jellyfin, Emby, Plex) only reads HLS segments whose URL ends in a
    media extension, so the proxied URL keeps it. Extension-less upstream URLs stay plain.
    """
    m = _EXT_RE.search(urlsplit(url).path)
    return f"segment{m.group(0).lower()}" if m else "segment"


def rewrite_playlist(
    text: str, base_url: str, *, key: str, channel_id: str, proxy_base: str, extra: dict[str, str]
) -> str:
    """Point every URI in a playlist (segments, variants, keys, maps) at the proxy."""

    def proxied(uri: str) -> str:
        absolute = urljoin(base_url, uri)
        query = urlencode({**encode_url(key, channel_id, absolute), **extra})
        if ".m3u8" in absolute.split("?", 1)[0]:
            return f"{proxy_base}/playlist?{query}"
        return f"{proxy_base}/{segment_path(absolute)}?{query}"

    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            out.append(raw)
        elif line.startswith("#"):
            out.append(_URI_ATTR_RE.sub(lambda m: f'URI="{proxied(m.group(1))}"', raw))
        else:
            out.append(proxied(line))
    return "\n".join(out) + "\n"
