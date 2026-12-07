"""Find and test HLS streams for new channels (``magyartv discover``).

Give it a web page or a playlist URL. It finds candidate ``.m3u8`` URLs, checks that each
one really streams (playlist, then the best variant, then one media segment whose bytes
look like video), and turns a working one into a ``channels.yaml`` entry, which it can
append to the file.
"""

from __future__ import annotations

import html as htmllib
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
import yaml

from .channels import ChannelConfigError, parse_channels
from .hls import Variant, best_variant, is_master, parse_variants
from .models import Channel
from .sources.mediaklikk import PLAYER_URL as MEDIAKLIKK_PLAYER

MAX_CANDIDATES = 5  # stream URLs tested per page
HEADROOM = 0.8  # a segment downloading in more than 80% of its play time is "tight"
GRACE_SECONDS = 2.0  # stop timing a slow segment this long after its play time
_QUOTED_M3U8 = re.compile(r"""["']([^"'\s<>]+?\.m3u8[^"'\s<>]*)["']""")
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
# Long hex hashes or token-style query parameters: the URL is probably signed and expires.
_SIGNED = re.compile(r"/[0-9a-f]{24,}/|[?&](token|expires?|signature|sig|hash|auth|st|e)=", re.I)
_GENERIC_PATH = {"index", "playlist", "live", "hls", "stream", "master", "chunklist", "media"}


@dataclass
class Probe:
    """Result of testing one stream URL end to end."""

    url: str
    ok: bool = False
    reason: str = ""
    headers: dict[str, str] = field(default_factory=dict)  # headers that made it work
    variants: list[Variant] = field(default_factory=list)
    media_url: str | None = None
    live: bool | None = None
    segments: int = 0
    segment_format: str | None = None
    encrypted: bool = False
    # Speed check: one segment must download faster than it plays.
    segment_seconds: float | None = None  # play time of the tested segment
    download_seconds: float | None = None
    download_mbps: float | None = None
    needed_mbps: float | None = None  # the stream's bitrate, when known
    slow: bool = False  # everything worked, but too slow to play smoothly
    tight: bool = False  # fast enough, with little headroom
    variant: Variant | None = None  # quality the checks ran on (master playlists)
    best_too_slow: Variant | None = None  # set when a lower quality was needed to keep up


@dataclass
class Discovery:
    input_url: str
    kind: str  # "playlist" or "page"
    title: str | None = None
    candidates: list[Probe] = field(default_factory=list)
    found: int = 0  # stream URLs found on the page (may exceed what was tested)
    error: str | None = None

    def best(self, allow_slow: bool = False) -> Probe | None:
        """First working stream; with ``allow_slow``, a slow one if nothing else works."""
        ok = next((p for p in self.candidates if p.ok), None)
        if ok or not allow_slow:
            return ok
        return next((p for p in self.candidates if p.slow), None)


# --- finding ---------------------------------------------------------------------------------


def find_stream_urls(page: str, page_url: str) -> list[str]:
    """Every quoted .m3u8 URL in a page, absolute, in page order, without duplicates.

    Undoes HTML (``&quot;``) and JSON (``\\/``) escaping first, so URLs inside player
    settings and ``data-*`` attributes are found too.
    """
    text = htmllib.unescape(page).replace("\\/", "/")
    urls: list[str] = []
    for m in _QUOTED_M3U8.finditer(text):
        url = urljoin(page_url, m.group(1))
        if url.startswith(("http://", "https://")) and url not in urls:
            urls.append(url)
    return urls


def page_title(page: str) -> str | None:
    m = _TITLE.search(page)
    if not m:
        return None
    title = " ".join(htmllib.unescape(m.group(1)).split())
    # "City TV – A belváros televíziója" -> "City TV"
    return re.split(r"\s[-–—|:]\s", title)[0].strip() or None


def looks_signed(url: str) -> bool:
    return bool(_SIGNED.search(url))


# --- testing ---------------------------------------------------------------------------------


def sniff_media(head: bytes) -> str | None:
    """Name the container from a segment's first bytes, or None if it isn't media."""
    if head[:1] == b"\x47" and (len(head) <= 188 or head[188:189] == b"\x47"):
        return "MPEG-TS"
    if head[4:8] in (b"ftyp", b"styp", b"moof", b"sidx"):
        return "fragmented MP4"
    if head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xF0 == 0xF0):
        return "AAC audio (no video)"
    return None


async def _get_playlist(
    client: httpx.AsyncClient, url: str, headers: dict[str, str]
) -> tuple[str | None, str | None]:
    try:
        r = await client.get(url, headers=headers, follow_redirects=True)
    except httpx.HTTPError as e:
        return None, f"fetch failed: {e}"
    if r.status_code >= 400:
        return None, f"HTTP {r.status_code}"
    if "#EXTM3U" not in r.text[:1024]:
        return None, "not an HLS playlist"
    return r.text, None


async def _probe_once(client: httpx.AsyncClient, url: str, headers: dict[str, str]) -> Probe:
    p = Probe(url=url, headers=headers)
    text, err = await _get_playlist(client, url, headers)
    if err:
        p.reason = f"playlist: {err}"
        return p
    if not is_master(text or ""):
        await _check_media(client, p, url, text or "", headers)
        return p

    p.variants = sorted(parse_variants(text or "", url), key=lambda v: -v.bandwidth)
    best = best_variant(p.variants)
    if best is None:
        p.reason = "master playlist lists no variants"
        return p
    if not await _check_variant(client, p, best, headers) or not p.slow:
        return p

    # The best quality can't keep up. Players (hls.js, VLC, IPTV apps) drop to a lower
    # quality on their own, so the stream is fine if one of those keeps up: try the highest
    # that fits the measured speed, then the lowest.
    lower = [v for v in p.variants if v.bandwidth and v.bandwidth < best.bandwidth]
    fits = [v for v in lower if v.bandwidth / 1e6 <= (p.download_mbps or 0) * HEADROOM]
    tries = fits[:1] + [v for v in lower[-1:] if v not in fits[:1]]
    for variant in tries:
        alt = Probe(url=url, headers=headers, variants=p.variants)
        if await _check_variant(client, alt, variant, headers) and alt.ok:
            alt.best_too_slow = best
            return alt
    if lower:
        p.reason += "; lower qualities too slow as well"
    return p


async def _check_variant(
    client: httpx.AsyncClient, p: Probe, variant: Variant, headers: dict[str, str]
) -> bool:
    """Test one quality of a master playlist. False if its playlist couldn't be fetched."""
    text, err = await _get_playlist(client, variant.url, headers)
    if err:
        p.reason = f"variant {variant.resolution or variant.url}: {err}"
        return False
    p.variant = variant
    await _check_media(client, p, variant.url, text or "", headers, variant.bandwidth / 1e6)
    return True


async def _check_media(
    client: httpx.AsyncClient,
    p: Probe,
    media_url: str,
    media_text: str,
    headers: dict[str, str],
    declared_mbps: float | None = None,
) -> None:
    """Fetch one segment of a media playlist, check it's media, and time the download."""
    p.media_url = media_url
    segments = _segments(media_text, media_url)
    if not segments:
        p.reason = "playlist has no segments"
        return
    p.segments = len(segments)
    p.live = "#EXT-X-ENDLIST" not in media_text
    p.encrypted = bool(re.search(r"#EXT-X-KEY:.*METHOD=(AES-128|SAMPLE-AES)", media_text))
    segment, seconds = segments[-1] if p.live else segments[0]  # newest live one is still there
    p.segment_seconds = seconds

    # Download the whole segment against the clock: a player fetches segments one after
    # another, so it only keeps up if each one arrives faster than it plays.
    head, size, complete, length = b"", 0, False, None
    start = time.monotonic()
    deadline = start + seconds + GRACE_SECONDS
    try:
        async with client.stream("GET", segment, headers=headers, follow_redirects=True) as r:
            if r.status_code >= 400:
                p.reason = f"segment: HTTP {r.status_code}"
                return
            length = int(r.headers.get("content-length") or 0) or None
            complete = True
            async for chunk in r.aiter_bytes():
                if len(head) < 4096:
                    head += chunk[: 4096 - len(head)]
                size += len(chunk)
                if time.monotonic() > deadline:
                    complete = length is not None and size >= length
                    break
    except httpx.HTTPError as e:
        p.reason = f"segment: fetch failed: {e}"
        return
    elapsed = max(time.monotonic() - start, 1e-6)
    if not head:
        p.reason = "segment is empty"
        return
    if p.encrypted:  # can't look inside; downloading it is as far as we can check
        p.segment_format = "encrypted"
    else:
        p.segment_format = sniff_media(head)
        if p.segment_format is None:
            p.reason = "segment is not audio/video data"
            return

    p.download_seconds = elapsed
    p.download_mbps = size * 8 / elapsed / 1e6
    if complete:
        p.needed_mbps = size * 8 / seconds / 1e6
    elif length:
        p.needed_mbps = length * 8 / seconds / 1e6
    elif declared_mbps:
        p.needed_mbps = declared_mbps
    if not complete or elapsed > seconds:
        p.slow = True
        need = f", needs about {p.needed_mbps:.1f} Mbps" if p.needed_mbps else ""
        took = f"{elapsed:.1f}s" if complete else f"over {elapsed:.0f}s"
        p.reason = (
            f"too slow to play smoothly: a {seconds:g}s segment took {took}"
            f" ({p.download_mbps:.1f} Mbps{need})"
        )
        return
    p.tight = elapsed > seconds * HEADROOM
    p.ok = True


def _segments(media_text: str, media_url: str) -> list[tuple[str, float]]:
    """(absolute URL, play time in seconds) for each segment of a media playlist."""
    target = re.search(r"#EXT-X-TARGETDURATION:\s*([\d.]+)", media_text)
    default = float(target.group(1)) if target else 6.0
    out: list[tuple[str, float]] = []
    pending: float | None = None
    for line in (ln.strip() for ln in media_text.splitlines()):
        if line.startswith("#EXTINF:"):
            try:
                pending = float(line[8:].split(",")[0])
            except ValueError:
                pending = None
        elif line and not line.startswith("#"):
            out.append((urljoin(media_url, line), pending if pending and pending > 0 else default))
            pending = None
    return out


async def probe(client: httpx.AsyncClient, url: str, referer: str | None = None) -> Probe:
    """Test a stream URL without extra headers, then with ``referer`` if that fails.

    A slow stream isn't retried: a Referer won't make the server faster.
    """
    result = await _probe_once(client, url, {})
    if not result.ok and not result.slow and referer:
        retry = await _probe_once(client, url, {"Referer": referer})
        if retry.ok:
            return retry
    return result


async def discover(client: httpx.AsyncClient, url: str) -> Discovery:
    """Test ``url`` directly if it is a playlist, else find and test the streams on the page."""
    try:
        r = await client.get(url, follow_redirects=True)
    except httpx.HTTPError as e:
        return Discovery(url, "page", error=f"fetch failed: {e}")
    if r.status_code >= 400:
        return Discovery(url, "page", error=f"HTTP {r.status_code}")
    body = r.text
    if "#EXTM3U" in body[:1024]:
        return Discovery(url, "playlist", candidates=[await probe(client, url)], found=1)
    d = Discovery(url, "page", title=page_title(body))
    urls = find_stream_urls(body, str(r.url))
    d.found = len(urls)
    if not urls:
        d.error = "no .m3u8 URLs in the page (the player may build the URL with JavaScript)"
        return d
    for stream_url in urls[:MAX_CANDIDATES]:
        d.candidates.append(await probe(client, stream_url, referer=str(r.url)))
    return d


# --- channels.yaml entry ---------------------------------------------------------------------


def slugify(name: str) -> str:
    """'City TV' -> 'citytv', 'Duna Wörld' -> 'dunaworld' (the style channels.yaml uses)."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", ascii_name.lower())


def suggest_name(d: Discovery, stream_url: str) -> str:
    if d.title:
        return d.title
    # http://host/MAX4_HD/index.m3u8 -> "MAX4 HD"
    parts = [p for p in urlparse(stream_url).path.split("/") if p]
    for part in reversed(parts):
        stem = part.rsplit(".", 1)[0]
        if stem.lower() not in _GENERIC_PATH and not re.fullmatch(r"[0-9a-f]{8,}|\d+", stem):
            return stem.replace("_", " ").replace("-", " ")
    host = urlparse(stream_url).hostname or "channel"
    return host.removeprefix("www.").split(".")[0]


def _channel_urls(c: Channel) -> set[str]:
    """URLs a channel is configured with: its stream, its page, or its mediaklikk player."""
    urls = {str(c.options[k]) for k in ("url", "page") if c.options.get(k)}
    if c.source == "mediaklikk" and c.options.get("video"):
        urls.add(MEDIAKLIKK_PLAYER.format(video=c.options["video"]))
    return urls


def channel_with_url(channels: list[Channel], *urls: str) -> Channel | None:
    """The configured channel that already uses any of ``urls``, if one does."""
    wanted = {u.rstrip("/") for u in urls}
    for c in channels:
        if wanted & {u.rstrip("/") for u in _channel_urls(c)}:
            return c
    return None


def make_entry(
    channels: list[Channel],
    name: str,
    url: str,
    headers: dict[str, str] | None = None,
    channel_id: str | None = None,
    number: int | None = None,
    logo: str | None = None,
    group: str | None = None,
) -> dict:
    """A ``direct`` channel entry with a unique id and, by default, the next free number."""
    ids = {c.id for c in channels}
    if channel_id:
        if channel_id in ids:
            raise ChannelConfigError(f"channel id '{channel_id}' already exists")
        cid = channel_id
    else:
        base = slugify(name) or "channel"
        cid, n = base, 2
        while cid in ids:
            cid, n = f"{base}{n}", n + 1
    entry: dict = {
        "id": cid,
        "name": name,
        "number": number or max((c.number for c in channels), default=0) + 1,
        "source": "direct",
        "url": url,
    }
    if headers:
        entry["headers"] = dict(headers)
    if logo:
        entry["logo"] = logo
    if group:
        entry["group"] = group
    return entry


def entry_yaml(entry: dict) -> str:
    """The entry as an indented list item, ready to paste under ``channels:``."""
    dumped = yaml.safe_dump([entry], sort_keys=False, allow_unicode=True, width=1000)
    return "".join("  " + ln if ln.strip() else ln for ln in dumped.splitlines(keepends=True))


def append_entry(path: Path, entry: dict) -> None:
    """Append ``entry`` to channels.yaml, keeping its comments and layout.

    The result is parsed before writing; if it isn't exactly the old channels plus this
    one (for example because ``channels:`` isn't the last key), nothing is written.
    """
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    nl = "\r\n" if "\r\n" in text else "\n"
    block = entry_yaml(entry).replace("\n", nl)
    new = (text if text.endswith(nl) or not text else text + nl) + nl + block
    before = parse_channels(text)
    after = parse_channels(new)
    if [c.id for c in after] != [c.id for c in before] + [entry["id"]]:
        raise ChannelConfigError(
            f"couldn't append to {path} safely (is 'channels:' the last section?); "
            "paste the entry by hand"
        )
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(new)
