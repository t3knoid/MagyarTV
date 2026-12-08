# CLAUDE.md

Guidance for AI assistants (and humans) working in this repo.

## What this is

MagyarTV is a self-hosted FastAPI service that resolves Hungarian live TV channels to HLS URLs and serves them as a web player, an M3U playlist + XMLTV guide, and scheduled ffmpeg recordings. Python 3.12+, no frontend build step. Runs in Docker on the owner's homelab.

`legacy/winforms/` is the old Windows client, kept only for reference (e.g. the tv.animare.hu guide scraper in `TVGuide.cs`). Don't modify or build it.

## Working rules

- **Never commit or push.** Leave changes uncommitted for the owner to review and commit.
- Run `ruff check . && ruff format --check . && pytest -q` before saying you're done.
- Keep dependencies minimal (fastapi, uvicorn, httpx, pydantic-settings, pyyaml; tzdata on Windows only). Ask before adding one. The frontend is plain ES modules plus vendored `hls.min.js`; no npm build.
- Tests must not touch the network. Mock upstream with `respx` and save real pages as fixtures under `tests/fixtures/`.
- Update `docs/` when behaviour, config or endpoints change. The roadmap is tracked in GitHub issues.

## Commands

```bash
pip install -e ".[dev]"
pytest -q                       # all tests, ~2s, offline
ruff check . && ruff format .   # lint + format
magyartv serve --reload         # dev server on :8000
magyartv check [ids...]         # resolve channels against the live sites (needs network)
magyartv guide                  # one guide refresh into the real DB, prints now per channel
magyartv discover <url> [--add] # test the stream on a page/playlist URL; print or append its entry
docker compose up -d --build
```

## Layout

```
channels.yaml                 channel registry (id, name, number, source + source options)
src/magyartv/
  config.py                   Settings (env MAGYARTV_*), get_settings()
  models.py                   Channel, ResolvedStream, Program dataclasses
  channels.py                 load/validate channels.yaml → ChannelRegistry
  sources/                    one module per upstream site; SOURCES registry in __init__
  resolver.py                 channel → ResolvedStream, TTL cache, per-channel lock
  hls.py                      variant parsing, HMAC signing, playlist URI rewriting
  health.py                   stream up/down per channel: background playlist checks + what the proxy sees
  segcache.py                 proxy read-ahead: follows live playlists, prefetches + shares segments in memory
  tuner.py                    HDHomeRun tuner streams: one ffmpeg per channel, stream copy to MPEG-TS on stdout
  playlist.py                 M3U rendering
  discover.py                 `magyartv discover`: find .m3u8 URLs, test them end to end, write channels.yaml entries
  epg/                        EPG store/refresh (__init__), native scrapers (mediaklikk.py), XMLTV parse/render (xmltv.py)
  recordings/                 Recorder (ffmpeg subprocesses, scheduler loop); schedule.py = pure time maths
  db.py                       SQLite wrapper; MIGRATIONS list is append-only
  api/                        FastAPI routers: channels (+playlist/epg), stream (proxy), recordings, hdhr (HDHomeRun emulation); deps.py = state/auth/url helpers
  main.py                     create_app(settings, background=True): lifespan wiring
  web/static/                 index.html, app.js, styles.css, sw.js, manifest, icons, vendor/hls.min.js
tests/                        pytest; fixtures/ holds sample upstream pages and playlists
docs/                         user and developer docs
```

## Key design points

- **Sources are isolated.** Each site's parsing lives in its own `Source` subclass. When a site changes, fix only that module, starting from a saved fixture and a failing test.
- **The proxy signs URLs.** `hls.rewrite_playlist` turns every URI into `/stream/{id}/(playlist|segment)?u=<b64url>&s=<hmac>`. Routes verify the signature *before* resolving or fetching anything. Never add a route that fetches an unsigned URL.
- **The proxy reads ahead.** When `_proxy_playlist` serves a live media playlist it calls `segments.watch()`, which polls that playlist upstream and prefetches new segments into `SegmentCache`; `/segment` serves from it (Range requests and `segment_cache_mb=0` pass through). The watcher only fetches the playlist the proxy was already serving and segments listed in it, the same URLs the proxy would sign. Keep it that way.
- **Upstream URLs expire.** The resolver caches for `resolve_ttl_seconds`. A 401/403/404/410 from upstream calls `resolver.invalidate()`; the web player then calls `POST /api/channels/{id}/refresh` and reloads.
- **Channels reload live.** `AppState.reload_channels()` (`POST /api/channels/reload`, SIGHUP) swaps the list inside the one `ChannelRegistry` that the resolver, EPG and routes share. Never cache channels or copy the registry elsewhere; look channels up through it each time.
- **Auth is optional but global.** If `MAGYARTV_ACCESS_TOKEN` is set, every router depends on `require_auth` (Bearer header, `?token=`, or cookie from `/login`). `/healthz` and static files stay open. When the caller used `?token=`, generated links repeat it, because IPTV apps can't hold cookies.
- **Times.** EPG rows are stored as UTC ISO strings. Recording schedules use server-local time (`TZ` in Docker): one-off = ISO datetime, repeating = `HH:MM` + weekday bitmask (Mon=1 … Sun=64).
- **DB migrations** are SQL strings in `db.MIGRATIONS`, applied by `PRAGMA user_version`. Append a new string; never edit an old one.

## Gotchas

- The shell sandbox used for development may not reach Hungarian sites; `magyartv check` is the live test and must be run from a network that can.
- mediaklikk wants `Referer: https://player.mediaklikk.hu/` on both the page and the HLS requests. `ResolvedStream.headers` carries that through to the proxy and ffmpeg.
- Some channels are geo-blocked outside Hungary. Disable them with `enabled: false` and a `geo_note` rather than deleting them.
- Guide: MTVA channels use `guide: {source: mediaklikk, id: N}` (native scraper, ids in docs/epg.md). `epg_id` is only for external XMLTV feeds. Guide scrapers register in `epg.GUIDE_SOURCES` and must return `Program`s with UTC times; `EPG.replace_channel` replaces anything still running when the new data starts.
- mafab.hu blocks automated access; tv.animare.hu is gone. Don't target either.
- Bump `CACHE` in `sw.js` only if you change the list of shell files; the worker is network-first, and `/`, `/sw.js` and `/static/` are served with `Cache-Control: no-cache` so browsers revalidate them (an old `app.js` otherwise lingers in the HTTP cache).
