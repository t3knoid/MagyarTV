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
from urllib.parse import urlencode, urljoin

_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')
_URI_ATTR_RE = re.compile(r'URI="([^"]+)"')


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


def rewrite_playlist(
    text: str, base_url: str, *, key: str, channel_id: str, proxy_base: str, extra: dict[str, str]
) -> str:
    """Point every URI in a playlist (segments, variants, keys, maps) at the proxy."""

    def proxied(uri: str) -> str:
        absolute = urljoin(base_url, uri)
        kind = "playlist" if ".m3u8" in absolute.split("?", 1)[0] else "segment"
        query = urlencode({**encode_url(key, channel_id, absolute), **extra})
        return f"{proxy_base}/{kind}?{query}"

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
