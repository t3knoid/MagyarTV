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

## Native install on Ubuntu (no Docker)

MagyarTV is a plain Python package, so it runs fine without Docker: a virtualenv, ffmpeg and a systemd unit. These steps use Ubuntu Server 24.04 LTS. Any distribution works if it has **Python 3.12 or newer** (Ubuntu 22.04 and Debian 12 ship older versions; Debian 13 is fine).

### Where things go

| Path | What | Owner |
| --- | --- | --- |
| `/opt/magyartv` | the code (git checkout) and its virtualenv in `.venv` | `root`, read-only to the service |
| `/etc/magyartv/magyartv.env` | settings and secrets | `root:magyartv`, mode `0640` |
| `/var/lib/magyartv` | database (`magyartv.sqlite3`) and recordings | `magyartv` |

The service runs as an unprivileged `magyartv` system user that can only write to its data directory.

### 1. Packages and user

```bash
sudo apt update
sudo apt install -y git python3 python3-venv ffmpeg
python3 --version                  # must be 3.12 or newer

sudo useradd --system --home /var/lib/magyartv --create-home --shell /usr/sbin/nologin magyartv
```

### 2. Code

```bash
sudo git clone https://github.com/t3knoid/MagyarTV.git /opt/magyartv
sudo python3 -m venv /opt/magyartv/.venv
sudo /opt/magyartv/.venv/bin/pip install /opt/magyartv
```

### 3. Time zone

Recording schedules use the server's local time. Set the machine's zone instead of passing `TZ`:

```bash
sudo timedatectl set-timezone America/New_York     # your zone
```

### 4. Settings and secrets

Generate the two secrets:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(24))"   # access token
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # signing key
```

Create `/etc/magyartv/magyartv.env`:

```bash
sudo install -d -m 0750 -o root -g magyartv /etc/magyartv
sudo install -m 0640 -o root -g magyartv /dev/null /etc/magyartv/magyartv.env
sudoedit /etc/magyartv/magyartv.env
```

```ini
# --- Secrets -------------------------------------------------------------
# Needed by every client: web UI sign-in, ?token= in IPTV app URLs, /hdhr/<token>.
MAGYARTV_ACCESS_TOKEN=paste-the-access-token
# Keeps signed stream links valid across restarts.
MAGYARTV_SIGNING_KEY=paste-the-signing-key

# --- Paths ---------------------------------------------------------------
MAGYARTV_CHANNELS_FILE=/opt/magyartv/channels.yaml
MAGYARTV_DATA_DIR=/var/lib/magyartv
# MAGYARTV_RECORDINGS_DIR=/mnt/media/recordings   # e.g. a NAS share; see below
MAGYARTV_FFMPEG_PATH=/usr/bin/ffmpeg

# --- Optional ------------------------------------------------------------
# Single-quote JSON values so both systemd and a shell read them the same way.
# MAGYARTV_EPG_URLS='["https://example.org/guide.xml.gz"]'
# MAGYARTV_HDHR_TUNERS=4
```

The secrets live only in this file. Back it up with the data directory. If you change the access token, update every client that uses it.

| Setting | Must you set it? | Notes |
| --- | --- | --- |
| `MAGYARTV_ACCESS_TOKEN` | Yes, unless the server is reachable only from a trusted LAN | Without it, anyone who can reach the port can watch and schedule recordings. |
| `MAGYARTV_SIGNING_KEY` | Yes | Unset means a new random key at every start, so IPTV apps and Jellyfin must reload the playlist after each restart. |
| `MAGYARTV_DATA_DIR` | Yes | The default `data` is relative to the working directory. |
| `MAGYARTV_CHANNELS_FILE` | Yes | Same reason. Point it elsewhere if you keep your own list (see [Updating](#updating)). |
| `MAGYARTV_RECORDINGS_DIR` | If recordings go somewhere other than `/var/lib/magyartv/recordings` | Must be writable by `magyartv` and listed in `ReadWritePaths=` in the unit. |
| `MAGYARTV_FFMPEG_PATH` | No | `ffmpeg` on `PATH` works too. Needed for recordings and the HDHomeRun tuner. |

Every other setting is in [configuration.md](configuration.md).

### 5. systemd unit

`/etc/systemd/system/magyartv.service`:

```ini
[Unit]
Description=MagyarTV
Wants=network-online.target
After=network-online.target

[Service]
User=magyartv
Group=magyartv
WorkingDirectory=/var/lib/magyartv
EnvironmentFile=/etc/magyartv/magyartv.env
# --host 127.0.0.1 if only a reverse proxy on this machine should reach it
ExecStart=/opt/magyartv/.venv/bin/magyartv serve --host 0.0.0.0 --port 8000
# Re-reads channels.yaml without dropping viewers
ExecReload=/bin/kill -HUP $MAINPID
Restart=on-failure
TimeoutStopSec=15

# Hardening: read-only system, writes only to the data directory
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
ReadWritePaths=/var/lib/magyartv
# ReadWritePaths=/var/lib/magyartv /mnt/media/recordings

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now magyartv
systemctl status magyartv
journalctl -u magyartv -f              # logs
curl -s http://127.0.0.1:8000/healthz
```

Open the port if the host runs a firewall. Allow it from the LAN only, or only from the reverse proxy:

```bash
sudo ufw allow from 192.168.0.0/16 to any port 8000 proto tcp
```

### Running the CLI

`magyartv check`, `guide` and `discover` need the same settings as the service. Run them as the service user with the env file loaded:

```bash
sudo -u magyartv bash -c 'set -a; . /etc/magyartv/magyartv.env; cd /var/lib/magyartv; exec /opt/magyartv/.venv/bin/magyartv check'
```

`discover --add` writes to the channels file, which the service user can't write in `/opt`. Run it as root with the same env, or keep your own channels file (below).

### Updating

```bash
cd /opt/magyartv
sudo git pull
sudo .venv/bin/pip install .
sudo systemctl restart magyartv
```

`git pull` also updates `channels.yaml`. If you edit the list yourself, copy it to `/etc/magyartv/channels.yaml` and point `MAGYARTV_CHANNELS_FILE` at the copy. Pulls then won't conflict with your edits, but you have to merge new upstream channels by hand. After editing the file, run `sudo systemctl reload magyartv`.

### Recordings on a NAS

Mount the share with an `/etc/fstab` entry (NFS or SMB) and make it writable by the `magyartv` user. Set `MAGYARTV_RECORDINGS_DIR` to the mount point and add it to `ReadWritePaths=`. Add `RequiresMountsFor=/mnt/media/recordings` under `[Unit]` so the service waits for the mount.

## Proxmox: use an LXC, not a VM

For a native install you don't need a full VM. An **unprivileged LXC container** is enough, and it uses a fraction of a VM's memory and disk:

- **Template:** Ubuntu 24.04 (`ubuntu-24.04-standard`). Then follow [Native install on Ubuntu](#native-install-on-ubuntu-no-docker) inside the container.
- **Resources:** 1 vCPU, 512 MB–1 GB RAM, 4 GB disk plus whatever recordings need. The proxy only copies bytes. Each tuner or recording runs one ffmpeg, in stream copy.
- **Options:** unprivileged. No `nesting` or special features are needed, because nothing runs containers.
- **Network:** a static IP or a DHCP reservation. Plex, Jellyfin and IPTV apps keep the server's address in their settings. Set `MAGYARTV_HDHR_DEVICE_ID` too, so a rebuilt container keeps the same tuner identity.
- **NAS storage:** an unprivileged container can't mount NFS or SMB itself. Mount the share on the Proxmox host and bind-mount it in, e.g. `pct set <vmid> -mp0 /mnt/pve/nas/recordings,mp=/mnt/media/recordings`. Inside the container, user ids are shifted by 100000 on the host. Make the host directory owned by `100000 + <magyartv uid in the container>` (`id -u magyartv` shows it).

Use a VM only if you want Docker Compose with full isolation. Docker also runs in an LXC with `nesting=1`, but the native install avoids that layer.

## Bandwidth

With the proxy on, each viewer pulls the stream through the server: roughly 2–5 Mbit/s per HD stream out. Coming in, the read-ahead cache fetches each segment once however many devices watch the same channel at the same quality. Recordings pull one more copy each. The cache needs memory: about 30 MB per channel being watched, capped by `MAGYARTV_SEGMENT_CACHE_MB` (256 by default). `MAGYARTV_PROXY_MODE=never` removes the server from the video path for IPTV apps, but the web player then can't play.

## Access from outside the house

Don't expose the port directly to the internet. Options, best first:

1. **VPN** (WireGuard, Tailscale) to your home network, then use the LAN address.
2. **Reverse proxy with auth** (Caddy, Traefik, Nginx Proxy Manager) and `MAGYARTV_ACCESS_TOKEN` set. HTTPS is required for the service worker and app install. MagyarTV trusts `X-Forwarded-*` headers, so generated playlist URLs use the public host.

Caddy example (`magyartv:8000` is the Compose service; use `127.0.0.1:8000` for a native install on the same machine):

```
tv.example.home {
    reverse_proxy magyartv:8000
}
```

Nginx example. Pass `Host` through so generated links use the public name, and turn buffering off so live streams and tuner output flow straight through:

```nginx
server {
    listen 443 ssl;
    server_name tv.example.com;
    ssl_certificate     /etc/letsencrypt/live/tv.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/tv.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;
        proxy_read_timeout 1h;
    }
}
```

The proxy needs no MagyarTV secrets of its own. Its only secret is the TLS certificate and key, and the Chromecast refuses self-signed certificates. MagyarTV still checks `MAGYARTV_ACCESS_TOKEN`, so don't strip the `Authorization` header or the `?token=` query.

## Geo-restrictions

Some MTVA channels have at times only played from Hungarian IP addresses (M4 Sport from 2018; it plays from the US again as of Dec 2026). Upstream sees the server's IP, not the viewer's. If you need those channels, the server's outbound traffic has to leave from Hungary. Check that this is allowed by the broadcaster's terms first.

## Health checks

`GET /healthz` returns JSON with the version, channel count, last guide refresh, and the most recent resolve error per channel. The Docker image has a `HEALTHCHECK` on it. `magyartv check` exits non-zero if any channel fails, so it works in cron or a monitoring script.
