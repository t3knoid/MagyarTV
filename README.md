# MagyarTV

Self-hosted Hungarian live TV for your home network. MagyarTV finds the current stream URLs for M1, M2, M5, Duna, Duna World and a few local channels, and serves them three ways:

- **A web player** for phones, tablets, laptops and TV browsers, installable as an app ("Add to Home Screen"), with a channel grid, now/next guide and TV-remote navigation.
- **An M3U playlist + XMLTV guide** for IPTV apps on a TV box: TiviMate, Kodi, Jellyfin, VLC, and Plex, which can add MagyarTV directly as an HDHomeRun tuner.
- **Scheduled recording** to `.ts` files with ffmpeg, one-off or weekly.

It replaces two older projects: the Windows-only WinForms app that used to live in this repo (now in [`legacy/winforms/`](legacy/winforms/)) and [genmagyartvm3u](https://github.com/t3knoid/genmagyartvm3u), the Django M3U generator.

> **Personal use only.** The streams belong to their broadcasters (mainly MTVA). Run this on your own network or behind a VPN, set an access token, and don't publish it on the internet. Some channels are only available from Hungary.

## Quick start (Docker)

```bash
git clone https://github.com/t3knoid/MagyarTV.git
cd MagyarTV
cp .env.example .env        # set MAGYARTV_ACCESS_TOKEN at least
docker compose up -d --build
```

Then open `http://<server>:8000/`. If you set a token, sign in once in the browser, or add `?token=…` to playlist URLs for IPTV apps.

Check that the channels resolve:

```bash
docker compose exec magyartv magyartv check
```

## Quick start (native)

Run it directly with Python instead of Docker.

### Linux/macOS

Requires Python 3.12+, Git, and ffmpeg (ffmpeg is only needed for recording). It must be on `PATH`, or set `MAGYARTV_FFMPEG_PATH`; without it, recording is disabled but everything else works. See [docs/configuration.md](docs/configuration.md#ffmpeg) for install commands.

```bash
git clone https://github.com/t3knoid/MagyarTV.git
cd MagyarTV
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # optional: set MAGYARTV_ACCESS_TOKEN
magyartv check              # resolve every channel once
magyartv guide              # fetch the program guide once
magyartv serve              # http://localhost:8000
```

### Windows

Requires Python 3.12+ from [python.org](https://www.python.org/downloads/) or `winget install Python.Python.3.12`, and Git. In PowerShell:

```powershell
winget install Gyan.FFmpeg          # optional, only needed for recording; reopen the shell after
git clone https://github.com/t3knoid/MagyarTV.git
cd MagyarTV
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env         # optional: set MAGYARTV_ACCESS_TOKEN
magyartv check                      # resolve every channel once
magyartv guide                      # fetch the program guide once
magyartv serve                      # http://localhost:8000
```

If `Activate.ps1` is blocked, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once. To reach the server from other devices, allow the port through Windows Firewall when prompted. Docker Desktop also works with the Docker quick start above.

## Watching on a TV

| Device | Best option |
| --- | --- |
| Android TV / Google TV / Fire TV | TiviMate or Kodi with `http://<server>:8000/playlist.m3u?token=…` |
| Plex | Live TV & DVR → add `<server>:8000` (or `<server>:8000/hdhr/<token>`) as an HDHomeRun tuner, guide `/epg.xml` |
| Jellyfin / Emby | Live TV → M3U tuner + XMLTV guide |
| Smart-TV browser | Open the web UI; arrow keys, OK and Back work |
| Chromecast / AirPlay | Cast from the web player on your phone (Chromecast needs Chrome and the web UI over HTTPS) |

See [docs/clients.md](docs/clients.md) for step-by-step setup.

## Endpoints

| URL | What |
| --- | --- |
| `/` | Web player |
| `/playlist.m3u` | M3U playlist for IPTV apps |
| `/epg.xml` | XMLTV guide for the same channels |
| `/stream/{id}/index.m3u8` | Proxied live stream for one channel |
| `/api/...` | JSON API used by the web player ([docs/api.md](docs/api.md)) |
| `/healthz` | Health and per-channel errors |
| `/docs` | Interactive OpenAPI docs |

## Documentation

- [Configuration](docs/configuration.md): environment variables and `channels.yaml`
- [Deployment](docs/deployment.md): Docker, native Ubuntu with systemd, Proxmox LXC, reverse proxy, VPN
- [IPTV clients](docs/clients.md): TiviMate, Kodi, Jellyfin, Plex, VLC, iOS/Android
- [Program guide](docs/epg.md): getting XMLTV data in
- [Sources](docs/sources.md): how stream URLs are found, and fixing one that broke
- [Architecture](docs/architecture.md): how the pieces fit
- [API](docs/api.md): HTTP endpoints
- [Development](docs/development.md): tests, linting, frontend, releasing

## Status

Version 0.2 is a full rewrite. The program guide for the MTVA channels comes from mediaklikk.hu and is tested against a real captured response. The mediaklikk stream extractor is tested against real player pages for every MTVA channel (captured Dec 2026). The roadmap is tracked in [GitHub issues](https://github.com/t3knoid/MagyarTV/issues).

## Channels

| # | Channel | Stream | Guide | Notes |
| --- | --- | --- | --- | --- |
| 1 | M1 | mediaklikk | mediaklikk | |
| 2 | M2 | mediaklikk | mediaklikk | |
| 4 | M4 Sport | mediaklikk | mediaklikk | |
| 5 | M5 | mediaklikk | mediaklikk | |
| 6 | Duna | mediaklikk | mediaklikk | |
| 7 | Duna World | mediaklikk | mediaklikk | |
| 8 | City TV | direct | XMLTV feed (optional) | |

Add or change channels in [`channels.yaml`](channels.yaml). To add one from a web page or a stream URL you already have, `magyartv discover <url> --add` checks that it really plays and writes the entry for you ([docs/sources.md](docs/sources.md#adding-a-channel-with-magyartv-discover)). `POST /api/channels/reload` (or `SIGHUP`) picks up the edited file without a restart ([docs/configuration.md](docs/configuration.md#reloading-without-a-restart)).
