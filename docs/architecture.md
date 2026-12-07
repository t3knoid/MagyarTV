# Architecture

```
            ┌──────────────── MagyarTV (FastAPI, one process) ────────────────┐
 phone /    │                                                                  │
 TV browser ─▶ /  (static PWA) ── /api/channels ──┐                           │
            │                                     │                           │
 TiviMate / ─▶ /playlist.m3u  /epg.xml ───────────┤                           │
 Kodi / VLC │                                     ▼                           │
            │   /stream/{id}/index.m3u8 ──▶ Resolver ──▶ Source plug-in ──────┼──▶ player.mediaklikk.hu
            │   /stream/{id}/playlist   ─┐   (TTL cache)  (mediaklikk, direct, │    citytv.hu, …
            │   /stream/{id}/segment    ─┴─▶ HLS proxy (signed URLs) ─────────┼──▶ CDN (m3u8 + .ts)
            │                                                                  │
            │   Recorder loop (30 s) ──▶ ffmpeg -c copy ──▶ /data/recordings   │
            │   EPG loop (6 h) ──▶ mediaklikk guide + XMLTV URLs ──▶ programs │
            └──────────────────────────── SQLite /data/magyartv.sqlite3 ───────┘
```

## Request flow: watching a channel

1. The browser loads `/` and calls `GET /api/channels` (list + now/next from SQLite).
2. Picking a channel sets the `<video>` source to `/stream/m1/index.m3u8`.
3. The stream router asks the **Resolver** for `m1`. On a cache miss it runs the channel's **Source** (`MediaklikkSource`), which fetches the player page and extracts the HLS URL and the headers upstream wants (Referer).
4. The router fetches that upstream playlist and **rewrites** every URI (variant playlists, segments, keys) to `/stream/m1/playlist?u=…&s=…` or `/stream/m1/segment?u=…&s=…`, where `u` is the base64 URL and `s` an HMAC over channel + URL.
5. hls.js (or Safari's native player) follows those URLs. Each request is signature-checked, then fetched from upstream with the stored headers and streamed back.

Because everything is same-origin, the browser never needs CORS from the broadcaster and never has to send a Referer it isn't allowed to set.

## Why a proxy

The mediaklikk CDN URLs are signed and time-limited, want a specific Referer, and don't send CORS headers. IPTV apps can usually cope (Kodi and VLC can send headers), but browsers can't. `MAGYARTV_PROXY_MODE=never` turns the proxy off and redirects to upstream, which suits a setup that only uses IPTV apps on a weak server.

## Caching and expiry

- Resolved URLs are cached for `MAGYARTV_RESOLVE_TTL_SECONDS` (30 min by default).
- When upstream answers 401/403/404/410, the cache entry is dropped.
- Each tile has a dot: green if the stream answered at the last check, red if not, grey if it hasn't been checked yet (see [stream availability](#stream-availability)). Clicking a red channel checks it again first and only opens the player if it's back; channel up/down skips red channels, and the *Available only* toggle hides them.
- When the web player gets a fatal network error, it calls `POST /api/channels/{id}/refresh` and reloads the stream.

## Stream availability

`health.py` keeps an up/down status per channel. A check resolves the channel and fetches its playlist with a short timeout (`MAGYARTV_HEALTH_CHECK_TIMEOUT`, 8 s); it's up if that returns an HLS playlist that lists qualities or segments. Some servers keep answering with a bare `#EXTM3U` header for a channel that's off air or gone, and that counts as down. That's a few KB per channel, so checking 70 channels every `MAGYARTV_HEALTH_CHECK_MINUTES` (10) costs almost nothing, and it catches dead servers, timeouts, geo-blocks (403, or an HTML page instead of a playlist) and expired URLs. It doesn't download video, so a stream whose playlist answers but whose segments don't still shows as up.

The same fetch gives the HD tag: `hls.max_height` reads the tallest `RESOLUTION` in a master playlist, and the checker keeps it per channel (the proxy notes it too). Media playlists and variants without `RESOLUTION` don't say, so the web player also remembers `video.videoHeight` per channel in `localStorage`.

Statuses also update between rounds: `/stream/{id}/index.m3u8` records whatever the proxy gets from upstream, `POST /api/channels/{id}/check` checks one channel on demand, and a channels reload checks the added and changed channels. Statuses live in memory and start as `unknown` after a restart; the first round runs straight away.
## Read-ahead segment cache

`segcache.SegmentCache` sits between `/stream/{id}/segment` and upstream. Players stay a few segments behind the live edge, so when the proxy hands out a live media playlist, a *watcher* starts polling that playlist upstream (every half target duration) and downloads each new segment as soon as it appears, two at a time, in order. The player's request for that segment is then answered from memory, and a short slow patch upstream is absorbed by that head start.

- **Shared downloads.** Every segment download is shared: several devices on one channel, or a player catching up with the read-ahead, cause one upstream fetch. A player that disconnects doesn't cancel a download others are waiting for.
- **Bounds.** Segments expire after `max(60 s, 6 × target duration)`; total size is capped by `MAGYARTV_SEGMENT_CACHE_MB` (least recently used goes first); a watcher stops when no player has fetched its playlist for `max(30 s, 3 × target duration)`, or after three upstream errors in a row. On first sight only the newest four segments are read ahead, and on-demand playlists (`#EXT-X-ENDLIST`) never are.
- **Pass-through.** Range requests, responses over 64 MB, and everything when `MAGYARTV_SEGMENT_CACHE_MB=0` are streamed straight through as before.
- **Limits.** It smooths a connection that is fast enough on average but uneven. It can't help one that is too slow on average: a buffer drains however large it is. `magyartv discover` flags those as SLOW. Recordings use ffmpeg directly, not the proxy.
- `/healthz` → `segment_cache` shows its size, the channels being watched, and hit/miss counts.

## Recording

`Recorder.run_scheduler()` wakes every `scheduler_interval_seconds`, finds schedules whose slot is active now and hasn't been started (`last_run`), and starts `ffmpeg -i <best variant> -t <remaining> -c copy -f mpegts`. A recording that starts late records only the remaining time. One-off schedules disable themselves after starting. Recordings still marked `recording` at startup are marked failed (the process died).

## Storage

One SQLite file (`/data/magyartv.sqlite3`, WAL mode):

| Table | Holds |
| --- | --- |
| `programs` | EPG rows, UTC, pruned 12 h after they end |
| `schedules` | recording schedules |
| `recordings` | recording history and file paths |

Migrations are SQL strings in `db.MIGRATIONS`, tracked with `PRAGMA user_version`.

## What came from the old projects

| Old | New |
| --- | --- |
| `MediaKlikk.cs` channel list + `script[3]` parsing | `channels.yaml` + `sources/mediaklikk.py` |
| Hourly HTML cache in `%TEMP%` | `Resolver` TTL cache |
| genmagyartvm3u Django view building an M3U string | `playlist.py` + `/playlist.m3u` |
| Hard-coded `02.m3u8` "high res" variant | `hls.best_variant` by bandwidth |
| `TVGuide.cs` scraping tv.animare.hu into SQLite | `epg/mediaklikk.py` scraping MTVA's own guide into SQLite, plus optional XMLTV import |
| Recording schedules in the Windows registry + Quartz | `schedules` table + `Recorder` loop |
| VLC.DotNet WinForms player | hls.js web player |
