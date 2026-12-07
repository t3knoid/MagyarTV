# Configuration

Settings come from environment variables prefixed `MAGYARTV_`, or a `.env` file in the working directory. Copy [`.env.example`](../.env.example) to start.

## Environment variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `MAGYARTV_ACCESS_TOKEN` | *(none)* | If set, every request except `/healthz` and static files needs it. Send as `Authorization: Bearer …`, `?token=…`, or sign in once via the web UI (sets a cookie). |
| `MAGYARTV_SIGNING_KEY` | random per start | Key for signing proxied stream URLs. Set it so playlists cached by IPTV apps keep working across restarts. |
| `MAGYARTV_PROXY_MODE` | `always` | `always`: video flows through the server (needed for the web player). `never`: `/stream/{id}/index.m3u8` redirects to the upstream URL. |
| `MAGYARTV_RESOLVE_TTL_SECONDS` | `1800` | How long a resolved upstream URL is reused. |
| `MAGYARTV_HTTP_TIMEOUT` | `15` | Seconds for upstream requests. |
| `MAGYARTV_USER_AGENT` | desktop Chrome | User-Agent sent upstream. |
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

Recording runs ffmpeg (stream copy, no re-encode). Watching, the playlist and the guide work without it.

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
    logo: m1.png        # file in src/magyartv/web/static/icons/channels/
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

`magyartv discover <page or stream URL> --add` tests a stream and appends its entry for you; see [sources.md](sources.md#adding-a-channel-with-magyartv-discover).

To override the file in Docker without rebuilding, mount it: `./channels.yaml:/app/channels.yaml` (commented out in `docker-compose.yml`). Add `:ro` if you don't use `discover --add` inside the container. Restart after changing it.
