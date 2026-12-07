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
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    if args.cmd == "check":
        sys.exit(asyncio.run(_check(args.channels)))
    if args.cmd == "guide":
        sys.exit(asyncio.run(_guide(args.days)))

    import uvicorn

    uvicorn.run(
        "magyartv.main:create_app",
        factory=True,
        host=getattr(args, "host", "0.0.0.0"),
        port=getattr(args, "port", 8000),
        reload=getattr(args, "reload", False),
        proxy_headers=True,
        forwarded_allow_ips="*",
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


if __name__ == "__main__":
    main()
