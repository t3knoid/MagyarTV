# Configuration

Settings come from environment variables prefixed `MAGYARTV_`, or a `.env` file in the working directory. Copy [`.env.example`](../.env.example) to start.

## Environment variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `MAGYARTV_ACCESS_TOKEN` | *(none)* | If set, every request except `/healthz` and static files needs it. Send as `Authorization: Bearer …`, `?token=…`, or sign in once via the web UI (sets a cookie). |
| `MAGYARTV_SIGNING_KEY` | random per start | Key for signing proxied stream URLs. Set it so playlists cached by IPTV apps keep working across restarts. |
| `MAGYARTV_PROXY_MODE` | `always` | `always`: video flows through the server (needed for the web player). `never`: `/stream/{id}/index.m3u8` redirects to the upstream URL. |
| `MAGYARTV_SEGMENT_CACHE_MB` | `256` | Memory for the proxy's [read-ahead cache](architecture.md#read-ahead-segment-cache), which downloads new live segments before players ask for them and shares downloads between viewers. One HD channel uses roughly 30 MB. `0` turns it off. |
| `MAGYARTV_RESOLVE_TTL_SECONDS` | `1800` | How long a resolved upstream URL is reused. |
| `MAGYARTV_HTTP_TIMEOUT` | `15` | Seconds for upstream requests. |
| `MAGYARTV_USER_AGENT` | desktop Chrome | User-Agent sent upstream. |
| `MAGYARTV_HEALTH_CHECK_MINUTES` | `10` | How often to check that every enabled channel's stream is reachable (fetches the playlist only, no video). Drives the up/down dot in the web player. `0` turns the background checks off; the proxy still reports what it sees while people watch. |
| `MAGYARTV_HEALTH_CHECK_TIMEOUT` | `8` | Seconds a channel gets to answer a check before it counts as down. |
| `MAGYARTV_HDHR_ENABLED` | `true` | Act as an [HDHomeRun tuner](clients.md#plex-and-embyjellyfin-as-an-hdhomerun-tuner) for Plex, Emby and Jellyfin. |
| `MAGYARTV_HDHR_TUNERS` | `4` | How many channels the tuner plays at once. Each runs one ffmpeg. |
| `MAGYARTV_HDHR_NAME` | `MagyarTV` | Device name shown in Plex. |
| `MAGYARTV_HDHR_DEVICE_ID` | from the host name | 8 hex digits identifying the tuner to Plex. Set it if the host name changes (e.g. a new container) so Plex keeps the same device. |
| `MAGYARTV_EPG_URLS` | `[]` | Extra XMLTV URLs (`.xml` or `.xml.gz`), JSON list, for channels without a native guide. See [epg.md](epg.md). |
| `MAGYARTV_EPG_REFRESH_HOURS` | `6` | How often to re-import the guide. |
| `MAGYARTV_EPG_DAYS` | `3` | How many days ahead to fetch, keep and export. |
| `MAGYARTV_CHANNELS_FILE` | `channels.yaml` | Path to the channel registry. |
| `MAGYARTV_DATA_DIR` | `data` (`/data` in Docker) | Database and default recordings location. |
| `MAGYARTV_RECORDINGS_DIR` | `<data>/recordings` | Where recordings are written. |
| `MAGYARTV_FFMPEG_PATH` | `ffmpeg` | ffmpeg binary: a name on `PATH` or a full path. See [ffmpeg](#ffmpeg). |
| `MAGYARTV_SCHEDULER_INTERVAL_SECONDS` | `30` | How often the recorder checks schedules. |
| `TZ` | container default | Time zone for recording schedules. |

Generate a token:

```bash
python -c "import secrets; print(secrets.token_urlsafe(24))"
```

## ffmpeg

Recording and the [HDHomeRun tuner](clients.md#plex-and-embyjellyfin-as-an-hdhomerun-tuner) run ffmpeg (stream copy, no re-encode). Watching, the playlist and the guide work without it; without it `/tuner/{id}` returns `503`.

- **Docker:** already installed in the image. Nothing to do.
- **Running from Python:** install it yourself, then either put it on `PATH` or set `MAGYARTV_FFMPEG_PATH` to the full path.

  | OS | Install |
  | --- | --- |
  | Debian/Ubuntu | `sudo apt install ffmpeg` |
  | macOS | `brew install ffmpeg` |
  | Windows | `winget install Gyan.FFmpeg` |

  On Windows, a full path looks like `MAGYARTV_FFMPEG_PATH=C:\ffmpeg\bin\ffmpeg.exe`.

If ffmpeg can't be found, the server still runs and everything except recording works:

- The web UI disables the **● REC** button and the new-recording form, and shows a short note saying to install ffmpeg.
- `POST /api/recordings` and `POST /api/schedules` return `503` with the same hint.
- `GET /api/recorder` returns `"available": false`, and `/healthz` shows `"ffmpeg": false`.
- Schedules created earlier still run, but each recording ends as `failed` with a "file not found" error.

After installing ffmpeg or changing `MAGYARTV_FFMPEG_PATH`, restart the server. Run `ffmpeg -version` from the same shell or container to confirm it's reachable.

## channels.yaml

```yaml
channels:
  - id: m1              # slug used in URLs and as the XMLTV channel id
    name: M1            # display name
    number: 1           # channel number in IPTV apps
    source: mediaklikk  # which source plug-in resolves it
    video: mtv1live     # option for that source
    logo: m1.png        # file in src/magyartv/web/static/icons/channels/, or an image URL
    group: News         # category; a list for several: [Culture, Education]
    hd: true            # force the HD tag on or off; normally detected
    guide: { source: mediaklikk, id: 1 }   # native guide scraper (see epg.md)
    epg_id: M1.hu       # or: channel id in an external XMLTV feed
    enabled: true       # false hides it without deleting
    geo_note: ...       # shown in docs; why it's disabled
```

Options per source:

| source | options |
| --- | --- |
| `mediaklikk` | `video`: the `?video=` value of the MTVA player page (`mtv1live`, `dunalive`, …) |
| `direct` | `url`: fixed HLS URL; `headers`: optional mapping of headers to send |
| `html_video` | `page`: web page with a `<video>`/`<source src=…>` tag |

**Logos.** `logo` is optional for every source. It shows on the channel tile and in the player's on-screen overlay, and goes to IPTV apps as `tvg-logo` in the playlist and `<icon>` in the guide. Give either:

- a file name in `src/magyartv/web/static/icons/channels/`. These are bundled with the app, so in Docker a new file means a rebuild, or
- an `http://` or `https://` image URL. This suits channels you add yourself, such as `direct` streams, because it needs no rebuild: copy the logo's address from the channel's own website. Viewers' browsers and IPTV apps load it straight from that site. If you open the web player over HTTPS, use an `https://` logo, because browsers block `http://` images on HTTPS pages.

Anything else (a path with `/`, another URL scheme) is rejected when the file loads. If a logo URL stops working, the web player shows the channel name in its place.

**Categories.** `group` is optional and free text: News, Sports, Kids, Movies, Local, whatever suits you. Give one name, or several as a list (`[Culture, Education]`) or M3U-style (`"Culture;Education"`).

- The web player shows a row of category buttons above the channels: *All*, then each category in the order it first appears in the file, then *Other* for channels without a group. It remembers the last choice. Channel up/down in the player stays inside the selected category.
- The playlist sends it as `group-title` (several joined with `;`), so TiviMate, Kodi and the like show the same categories. Channels without a group get `group-title="Magyar"`.

The buttons only appear once at least one channel has a group.

**HD tag.** The web player shows an *HD* tag on the tile and in the player for channels of 720p or more. It's detected, so you normally don't set anything:

1. The server reads the best `RESOLUTION` the stream's playlist lists, each time it checks the stream ([stream availability](architecture.md#stream-availability)) and whenever someone watches through the proxy.
2. Many streams don't list one (a single-quality playlist, or variants without `RESOLUTION`). For those, the browser notes the picture height it actually plays and remembers it per channel, so the tag appears once you've watched the channel in that browser.

Set `hd: true` or `hd: false` on a channel to override both.

`magyartv discover <page or stream URL> --add` tests a stream and appends its entry for you; see [sources.md](sources.md#adding-a-channel-with-magyartv-discover).

To override the file in Docker without rebuilding, mount it: `./channels.yaml:/app/channels.yaml` (commented out in `docker-compose.yml`). Add `:ro` if you don't use `discover --add` inside the container.

### Reloading without a restart

After editing `channels.yaml`, load it into the running server with either of:

```bash
curl -X POST -H "Authorization: Bearer TOKEN" http://SERVER/api/channels/reload
docker compose kill -s HUP magyartv     # or kill -HUP <pid> outside Docker (not on Windows)
```

The endpoint answers with what changed, e.g. `{"channels": 7, "added": ["max4"], "removed": [], "changed": ["m1"]}`. A file that doesn't parse or validate is rejected (`400` with the reason, or an error in the log for SIGHUP) and the old channels stay in use.

What happens on reload:

- Changed and removed channels lose their cached stream URL, so the next play resolves them from the new entry. Viewers already watching carry on until their player reloads.
- Added and changed channels get a guide refresh straight away instead of waiting up to `epg_refresh_hours`.
- Recordings already running carry on. A schedule for a channel that no longer exists fails when it's due.
- IPTV apps keep their copy of the playlist until they refresh it, so refresh the playlist in the app to see new channels.

Changing environment variables still needs a restart.

In Docker, a single-file bind mount follows the file's inode. Editors that save by writing a new file and renaming it (vim, many GUI editors) leave the container seeing the old version. Edit the file in place (`nano` works), or mount a directory and point `MAGYARTV_CHANNELS_FILE` at the file inside it.
