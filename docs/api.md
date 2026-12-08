# HTTP API

Interactive docs: `/docs` (Swagger UI) and `/openapi.json`.

If `MAGYARTV_ACCESS_TOKEN` is set, every endpoint below except `/healthz` needs the token: `Authorization: Bearer <token>`, `?token=<token>`, or the cookie set by `GET /login?token=<token>&next=/`.

## Playback

| Method | Path | Returns |
| --- | --- | --- |
| GET | `/playlist.m3u` | M3U playlist of enabled channels, with `url-tvg`, `tvg-id`, `tvg-chno`, `tvg-logo`, `group-title`. `?quality=` is passed on to every stream URL |
| GET | `/stream/{id}/index.m3u8?quality=` | Optional `quality`: `best`, or a picture height (`720`) for the best variant up to it. The playlist then lists only that variant and its audio, no subtitles. For ffmpeg-based clients; `400` for other values |
| GET | `/epg.xml` | XMLTV for enabled channels, next `epg_days` days |
| GET | `/stream/{id}/index.m3u8` | Rewritten upstream playlist (or 302 to upstream when `proxy_mode=never`) |
| GET | `/stream/{id}/playlist?u&s` | Rewritten variant playlist (signed) |
| GET | `/stream/{id}/segment?u&s`, `/stream/{id}/segment.{ext}?u&s` | Proxied segment/key bytes (signed; passes `Range`). The extension copies the upstream file's, for ffmpeg-based clients |

Unsigned or tampered `u`/`s` → `403`. Unknown channel → `404`. Upstream failure → `502`.

## Channels and guide

`GET /api/channels`

```json
[{
  "id": "m1", "name": "M1", "number": 1, "groups": ["News"], "hd": true, "height": 1080,
  "logo": "http://host/static/icons/channels/m1.png",
  "stream": "http://host/stream/m1/index.m3u8",
  "now":  {"title": "Híradó", "start": "2026-12-07T18:00:00+00:00", "stop": "…", "description": null, "category": null},
  "next": {"title": "…", "start": "…", "stop": "…", "description": null, "category": null},
  "error": null,
  "health": {"status": "ok", "detail": null, "checked_at": "2026-12-07T18:06:32+00:00"},
  "geo_note": null
}]
```

`groups` is the channel's `group` from `channels.yaml` as a list (empty when it has none). `height` is the best picture height the stream's master playlist lists (`null` until checked, or when it doesn't say); `hd` is `true` from 720 up, `false` below, `null` when unknown, or the channel's `hd` setting if it has one. `logo` is `null` when the channel has none, and is the URL from `channels.yaml` unchanged when that's an image URL rather than a bundled file.

`health` says whether the stream was reachable at the last check: `status` is `ok`, `down` (with the reason in `detail`) or `unknown` (not checked yet). See [architecture.md](architecture.md#stream-availability).

`GET /api/channels/{id}/cast`: what the web player sends a Chromecast. → `{"url": "https://host/stream/m1/index.m3u8?token=…", "content_type": "application/x-mpegURL", "title": "M1", "logo": "…"}`. The URL is absolute and, when an access token is set, carries it, because the Chromecast fetches the stream itself and has no cookie.

`/stream/…` responses carry `Access-Control-Allow-Origin: *` (and answer `OPTIONS` preflights), so cast receivers on Google's origin can read them. No cookies are sent cross-origin; the token still has to be in the URL.

`POST /api/channels/{id}/check`: check that channel now. → `{"id": "atv", "status": "down", "detail": "no answer within 8 s", "checked_at": "…"}`

`POST /api/channels/reload`: re-read `channels.yaml` without restarting. → `{"channels": 7, "added": ["max4"], "removed": [], "changed": ["m1"]}` (`channels` counts enabled channels). If the file is missing or invalid → `400` with the reason, and the old channels stay. Sending `SIGHUP` to the process does the same thing. See [configuration.md](configuration.md#reloading-without-a-restart).

`POST /api/channels/{id}/refresh`: re-resolve now, ignoring the cache. → `{"id": "m1", "upstream": "https://…/index.m3u8"}` or `502` with the reason.

`GET /api/epg/{id}?hours=24`: programs for one channel (max 168 hours).

## Recording

`GET /api/recorder` → `{"available": true, "detail": null}`. `available` is false when ffmpeg isn't found (see [configuration.md](configuration.md#ffmpeg)); `detail` then says how to fix it. While it's false, `POST /api/schedules` and `POST /api/recordings` return `503`.

`GET /api/schedules` → list of schedules with `next_start`.

`POST /api/schedules`

```json
// one-off (server-local time)
{"channel_id": "m1", "title": "Film", "start_time": "2026-12-24T20:00", "duration_minutes": 120}
// weekly
{"channel_id": "duna", "title": "Hazajáró", "start_time": "19:30", "duration_minutes": 45, "weekdays": ["sat"]}
```

`DELETE /api/schedules/{id}`

`GET /api/recordings` → latest 200 recordings: `status` is `recording | done | failed | cancelled`, plus `size_bytes`, `error`, and `download` (URL or null).

`POST /api/recordings` `{"channel_id": "m1", "duration_minutes": 60, "title": ""}`: start now.

`POST /api/recordings/{id}/cancel`, `GET /api/recordings/{id}/file`, `DELETE /api/recordings/{id}` (also deletes the file).

## HDHomeRun tuner

For Plex, Emby and Jellyfin; see [clients.md](clients.md#plex-and-embyjellyfin-as-an-hdhomerun-tuner). Off with `MAGYARTV_HDHR_ENABLED=false`. Each route also exists under `/hdhr/{token}/…`, which takes the access token from the path for clients that can only be given an address (it's `404` when no token is set or the token is wrong). URLs in the answers stay under the prefix the client used.

| Method | Path | Returns |
| --- | --- | --- |
| GET | `/discover.json` | Device info: `FriendlyName`, `DeviceID`, `TunerCount`, `BaseURL`, `LineupURL` |
| GET | `/lineup.json` | `[{"GuideNumber": "1", "GuideName": "M1", "URL": "http://host/tuner/m1", "HD": 1}]` for enabled channels (`HD` only when the channel is HD) |
| GET | `/lineup_status.json` | `{"ScanInProgress": 0, "ScanPossible": 1, "Source": "Cable", "SourceList": ["Cable"]}` |
| POST | `/lineup.post` | `200`; there's nothing to scan |
| GET | `/device.xml` | UPnP device description |
| GET | `/tuner/{id}` | The channel as continuous MPEG-TS (`video/mp2t`) until the client disconnects |

`/tuner/{id}`: `404` unknown channel, `502` the stream couldn't be resolved or ffmpeg got no data from it (its error in `detail`), `503` ffmpeg isn't installed or all `MAGYARTV_HDHR_TUNERS` are in use.

## Health

`GET /healthz` (never needs a token)

```json
{"status": "ok", "version": "0.2.0", "channels": 7,
 "epg_last_refresh": "2026-12-07T11:00:02+00:00", "epg_error": null,
 "guide": {"m1": {"source": "mediaklikk", "programs": 212, "error": null}},
 "resolve_errors": {"m1": "no .m3u8 URL found in mediaklikk player page"},
 "streams": {"ok": 44, "down": 28, "unknown": 0, "last_round": "2026-12-07T18:06:32+00:00"},
 "ffmpeg": true, "tuners_in_use": 0,
 "segment_cache": {"enabled": true, "segments": 9, "mb": 3.7, "max_mb": 256, "watching": ["m1"],
                   "hits": 6, "misses": 10, "joined": 1, "prefetched": 9}}
```

`segment_cache` describes the [read-ahead cache](architecture.md#read-ahead-segment-cache): `misses` counts upstream downloads, `prefetched` how many of those the read-ahead made, `hits` segment requests answered from memory, and `joined` requests that waited for a download already under way.
