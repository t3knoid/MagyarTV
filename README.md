# MagyarTV

Self-hosted Hungarian live TV for your home network. MagyarTV finds the current stream
URLs for M1, M2, M5, Duna, Duna World and a few local channels, and serves them three ways:

- **A web player** for phones, tablets, laptops and TV browsers, installable as an app
  ("Add to Home Screen"), with a channel grid, now/next guide and TV-remote navigation.
- **An M3U playlist + XMLTV guide** for IPTV apps on a TV box: TiviMate, Kodi,
  Jellyfin, VLC, and Plex through Threadfin.
- **Scheduled recording** to `.ts` files with ffmpeg, one-off or weekly.

It replaces two older projects: the Windows-only WinForms app that used to live in this
repo (now in [`legacy/winforms/`](legacy/winforms/)) and
[genmagyartvm3u](https://github.com/t3knoid/genmagyartvm3u), the Django M3U generator.

> **Personal use only.** The streams belong to their broadcasters (mainly MTVA). Run this on
> your own network or behind a VPN, set an access token, and don't publish it on the internet.
> Some channels are only available from Hungary.

## Quick start (Docker)

```bash
git clone https://github.com/t3knoid/MagyarTV.git
cd MagyarTV
cp .env.example .env        # set MAGYARTV_ACCESS_TOKEN at least
docker compose up -d --build
```

Then open `http://<server>:8000/`. If you set a token, sign in once in the browser, or add
`?token=…` to playlist URLs for IPTV apps.

Check that the channels resolve:

```bash
docker compose exec magyartv magyartv check
```

## Quick start (Python)

Requires Python 3.12+ and ffmpeg (ffmpeg is only needed for recording).

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
magyartv check            # resolve every channel once
magyartv guide            # fetch the program guide once
magyartv serve --reload   # http://localhost:8000
```

## Watching on a TV

| Device | Best option |
|---|---|
| Android TV / Google TV / Fire TV | TiviMate or Kodi with `http://<server>:8000/playlist.m3u?token=…` |
| Plex | Threadfin/xTeVe pointing at the playlist and `/epg.xml` |
| Jellyfin / Emby | Live TV → M3U tuner + XMLTV guide |
| Smart-TV browser | Open the web UI; arrow keys, OK and Back work |
| Chromecast / AirPlay | Cast from the web player on your phone (AirPlay works now, Chromecast is planned) |

See [docs/clients.md](docs/clients.md) for step-by-step setup.

## Endpoints

| URL | What |
|---|---|
| `/` | Web player |
| `/playlist.m3u` | M3U playlist for IPTV apps |
| `/epg.xml` | XMLTV guide for the same channels |
| `/stream/{id}/index.m3u8` | Proxied live stream for one channel |
| `/api/...` | JSON API used by the web player ([docs/api.md](docs/api.md)) |
| `/healthz` | Health and per-channel errors |
| `/docs` | Interactive OpenAPI docs |

## Documentation

- [Configuration](docs/configuration.md): environment variables and `channels.yaml`
- [Deployment](docs/deployment.md): Docker, Proxmox LXC/VM, reverse proxy, VPN
- [IPTV clients](docs/clients.md): TiviMate, Kodi, Jellyfin, Plex, VLC, iOS/Android
- [Program guide](docs/epg.md): getting XMLTV data in
- [Sources](docs/sources.md): how stream URLs are found, and fixing one that broke
- [Architecture](docs/architecture.md): how the pieces fit
- [API](docs/api.md): HTTP endpoints
- [Development](docs/development.md): tests, linting, the roadmap issue script

## Status

Version 0.2 is a full rewrite. The program guide for the MTVA channels comes from
mediaklikk.hu and is tested against a real captured response. The stream extractors are
tested against reconstructed sample pages and **have not yet been confirmed against the live
site**; that is the first roadmap item. Run
`scripts/create_github_issues.py` to see the roadmap ([docs/development.md](docs/development.md#roadmap-issues)).

## Channels

| # | Channel | Stream | Guide | Notes |
|---|---|---|---|---|
| 1 | M1 | mediaklikk | mediaklikk | |
| 2 | M2 | mediaklikk | mediaklikk | |
| 4 | M4 Sport | mediaklikk | mediaklikk | disabled: geo-restricted to Hungary |
| 5 | M5 | mediaklikk | mediaklikk | |
| 6 | Duna | mediaklikk | mediaklikk | |
| 7 | Duna World | mediaklikk | mediaklikk | |
| 8 | City TV | direct | XMLTV feed (optional) | |
| 9 | Hatoscsatorna | html_video | XMLTV feed (optional) | |

Add or change channels in [`channels.yaml`](channels.yaml).
