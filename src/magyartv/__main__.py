"""``python -m magyartv`` / ``magyartv`` entry point."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys


def main() -> None:
    parser = argparse.ArgumentParser(prog="magyartv")
    sub = parser.add_subparsers(dest="cmd")
    serve = sub.add_parser("serve", help="run the web server (default)")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true")
    check = sub.add_parser("check", help="resolve every channel once and report")
    check.add_argument("channels", nargs="*", help="channel ids (default: all)")
    guide = sub.add_parser("guide", help="fetch the program guide once and print a summary")
    guide.add_argument("--days", type=int, default=None, help="days ahead (default: settings)")
    disc = sub.add_parser(
        "discover",
        help="find and test the stream on a web page or playlist URL; print or add its entry",
    )
    disc.add_argument("url", help="a web page with a player, or an .m3u8 URL")
    disc.add_argument("--name", help="channel name (default: page title or URL)")
    disc.add_argument("--id", dest="channel_id", help="channel id (default: from the name)")
    disc.add_argument("--number", type=int, help="channel number (default: next free)")
    disc.add_argument("--logo", help="logo: image URL, or a file in web/static/icons/channels/")
    disc.add_argument("--group", help='category, e.g. News; several as "Culture;Education"')
    disc.add_argument("--add", action="store_true", help="append the entry to channels.yaml")
    disc.add_argument(
        "--allow-slow",
        action="store_true",
        help="accept a stream that works but downloads too slowly to play smoothly",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    if args.cmd == "check":
        sys.exit(asyncio.run(_check(args.channels)))
    if args.cmd == "guide":
        sys.exit(asyncio.run(_guide(args.days)))
    if args.cmd == "discover":
        logging.getLogger("httpx").setLevel(logging.WARNING)  # keep the report readable
        sys.exit(asyncio.run(_discover(args)))

    import uvicorn

    uvicorn.run(
        "magyartv.main:create_app",
        factory=True,
        host=getattr(args, "host", "0.0.0.0"),
        port=getattr(args, "port", 8000),
        reload=getattr(args, "reload", False),
        proxy_headers=True,
        forwarded_allow_ips="*",
        # Live streams (tuner, pass-through segments) never finish on their own; without a
        # limit Ctrl+C / docker stop waits for every viewer to hang up.
        timeout_graceful_shutdown=5,
    )


async def _check(ids: list[str]) -> int:
    import httpx

    from .channels import ChannelRegistry
    from .config import get_settings
    from .resolver import Resolver
    from .sources import SourceError

    s = get_settings()
    registry = ChannelRegistry.from_file(s.channels_file)
    failures = 0
    async with httpx.AsyncClient(timeout=s.http_timeout, headers={"User-Agent": s.user_agent}) as c:
        resolver = Resolver(registry, c, s.resolve_ttl_seconds)
        for ch in registry.all():
            if ids and ch.id not in ids:
                continue
            try:
                stream = await resolver.resolve(ch.id)
                r = await c.get(stream.url, headers=stream.headers)
                ok = r.is_success and "#EXTM3U" in r.text
                print(f"{'OK ' if ok else 'BAD'} {ch.id:15} {r.status_code} {stream.url}")
                failures += not ok
            except (SourceError, httpx.HTTPError) as e:
                print(f"ERR {ch.id:15} {e}")
                failures += 1
    return 1 if failures else 0


async def _guide(days: int | None) -> int:
    """Run one guide refresh into the real database and show now/next per channel."""
    import httpx

    from .channels import ChannelRegistry
    from .config import get_settings
    from .db import Database
    from .epg import EPG

    s = get_settings()
    registry = ChannelRegistry.from_file(s.channels_file)
    db = Database(s.db_path)
    async with httpx.AsyncClient(timeout=s.http_timeout, headers={"User-Agent": s.user_agent}) as c:
        epg = EPG(db, registry, c)
        total = await epg.refresh(s.epg_urls, days or s.epg_days)
    guide = epg.now_next()
    for ch in registry.all():
        st = epg.channel_status.get(ch.id, {})
        progs = guide.get(ch.id, [])
        now = f"{progs[0].start.astimezone():%H:%M} {progs[0].title}" if progs else "-"
        err = f"  ERROR: {st['error']}" if st.get("error") else ""
        print(f"{ch.id:15} {st.get('programs', '-'):>5}  now: {now}{err}")
    print(f"\n{total} programs stored in {s.db_path}")
    if epg.last_error:
        print(f"errors: {epg.last_error}")
    db.close()
    return 1 if epg.last_error else 0


def _describe(p) -> list[str]:
    """Human-readable lines for one probe result."""
    if not p.ok and not p.slow:
        return [p.reason]
    lines = [p.reason] if p.slow else []
    if p.variants:
        qualities = ", ".join(
            f"{v.resolution or '?'} {v.bandwidth / 1e6:.1f} Mbps" for v in p.variants
        )
        n = len(p.variants)
        lines.append(f"{n} {'quality' if n == 1 else 'qualities'}: {qualities}")
    kind = "live" if p.live else "on demand (playlist ends)"
    lines.append(f"{kind}, {p.segments} segments, segment format: {p.segment_format}")
    if p.ok and p.download_mbps is not None:
        need = f", stream needs {p.needed_mbps:.1f} Mbps" if p.needed_mbps else ""
        speed = (
            f"speed: a {p.segment_seconds:g}s segment took {p.download_seconds:.1f}s"
            f" ({p.download_mbps:.1f} Mbps{need})"
        )
        if p.variant:
            speed += f" at {p.variant.resolution or 'the tested quality'}"
        lines.append(speed + (" - little headroom, may stutter" if p.tight else ""))
    if p.ok and p.best_too_slow:
        lines.append(
            f"the best quality ({p.best_too_slow.resolution or '?'}) is too slow from here;"
            " players switch to a lower one automatically, but recordings use the best"
            " and may have gaps"
        )
    if p.headers:
        lines.append("needs " + ", ".join(f"{k}: {v}" for k, v in p.headers.items()))
    return lines


async def _discover(args) -> int:
    import httpx

    from .channels import ChannelConfigError, load_channels
    from .config import get_settings
    from .discover import (
        append_entry,
        channel_with_url,
        discover,
        entry_yaml,
        looks_signed,
        make_entry,
        suggest_name,
    )

    s = get_settings()
    async with httpx.AsyncClient(timeout=s.http_timeout, headers={"User-Agent": s.user_agent}) as c:
        d = await discover(c, args.url)

    if d.kind == "page":
        print(f"Page: {d.input_url}" + (f"  ({d.title})" if d.title else ""))
        if d.found:
            more = f", testing the first {len(d.candidates)}" if d.found > len(d.candidates) else ""
            print(f"Found {d.found} stream URL(s){more}.")
    if d.error:
        print(f"ERR {d.error}")
        return 1
    for p in d.candidates:
        label = "OK  " if p.ok else "SLOW" if p.slow else "BAD "
        print(f"\n{label} {p.url}")
        for line in _describe(p):
            print(f"     {line}")

    best = d.best(args.allow_slow)
    if best is None:
        if any(p.slow for p in d.candidates):
            print(
                "\nThe stream works but its server is too slow to play smoothly from here."
                " Try again later or from another network, or use --allow-slow to accept it."
            )
        else:
            print("\nNo working stream found.")
        return 1

    path = s.channels_file
    channels = load_channels(path)
    if existing := channel_with_url(channels, args.url, best.url):
        print(f"\nAlready in {path} as '{existing.id}' ({existing.name}, {existing.source}).")
        return 0
    signed = d.kind == "page" and looks_signed(best.url)
    if signed:
        print(
            "\nNote: this URL looks signed and will probably expire, so a fixed `direct` entry"
            " will stop working. A channel like this needs its own source module"
            " (see docs/sources.md)."
        )
    try:
        entry = make_entry(
            channels,
            args.name or suggest_name(d, best.url),
            best.url,
            best.headers,
            args.channel_id,
            args.number,
            args.logo,
            args.group,
        )
    except ChannelConfigError as e:
        print(f"\nERR {e}")
        return 1
    print(f"\nchannels.yaml entry:\n\n{entry_yaml(entry)}")

    if not args.add:
        print(f"Paste it under 'channels:' in {path}, or re-run with --add.")
        return 0
    if signed:
        print("Not added: the URL would expire. Paste it by hand if you still want it.")
        return 1
    try:
        append_entry(path, entry)
    except (ChannelConfigError, OSError) as e:
        print(f"ERR couldn't add it: {e}")
        return 1
    print(f"Added '{entry['id']}' to {path}. Restart the server to load it.")
    return 0


if __name__ == "__main__":
    main()
