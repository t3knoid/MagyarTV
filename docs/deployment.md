# Deployment

## Docker Compose (recommended)

```bash
cp .env.example .env    # set MAGYARTV_ACCESS_TOKEN and MAGYARTV_SIGNING_KEY
docker compose up -d --build
docker compose logs -f
docker compose exec magyartv magyartv check
```

Data (database and recordings) lives in `./data`, mounted at `/data`. Set `TZ` in `.env` so weekly recordings start at the right local time.

Upgrading:

```bash
git pull
docker compose up -d --build
```

## Proxmox

Either of these works on a homelab Proxmox cluster:

- **Docker in an LXC** (Debian 12, unprivileged, `nesting=1`) or a small VM, then use Compose as above. 1 vCPU and 512 MB RAM are plenty; the proxy only copies bytes.
- **Plain Python in an LXC** with a systemd unit:

  ```ini
  # /etc/systemd/system/magyartv.service
  [Unit]
  Description=MagyarTV
  After=network-online.target

  [Service]
  User=magyartv
  WorkingDirectory=/opt/magyartv
  EnvironmentFile=/opt/magyartv/.env
  ExecStart=/opt/magyartv/.venv/bin/magyartv serve --port 8000
  Restart=on-failure

  [Install]
  WantedBy=multi-user.target
  ```

Put recordings on NAS storage if you want them in a media library: set `MAGYARTV_RECORDINGS_DIR` to a mounted share.

## Bandwidth

With the proxy on, each viewer pulls the stream through the server: roughly 2–5 Mbit/s per HD stream out. Coming in, the read-ahead cache fetches each segment once however many devices watch the same channel at the same quality. Recordings pull one more copy each. The cache needs memory: about 30 MB per channel being watched, capped by `MAGYARTV_SEGMENT_CACHE_MB` (256 by default). `MAGYARTV_PROXY_MODE=never` removes the server from the video path for IPTV apps, but the web player then can't play.

## Access from outside the house

Don't expose the port directly to the internet. Options, best first:

1. **VPN** (WireGuard, Tailscale) to your home network, then use the LAN address.
2. **Reverse proxy with auth** (Caddy, Traefik, Nginx Proxy Manager) and `MAGYARTV_ACCESS_TOKEN` set. HTTPS is required for the service worker and app install. MagyarTV trusts `X-Forwarded-*` headers, so generated playlist URLs use the public host.

Caddy example:

```
tv.example.home {
    reverse_proxy magyartv:8000
}
```

## Geo-restrictions

Some MTVA channels have at times only played from Hungarian IP addresses (M4 Sport from 2018; it plays from the US again as of Dec 2026). Upstream sees the server's IP, not the viewer's. If you need those channels, the server's outbound traffic has to leave from Hungary. Check that this is allowed by the broadcaster's terms first.

## Health checks

`GET /healthz` returns JSON with the version, channel count, last guide refresh, and the most recent resolve error per channel. The Docker image has a `HEALTHCHECK` on it. `magyartv check` exits non-zero if any channel fails, so it works in cron or a monitoring script.
