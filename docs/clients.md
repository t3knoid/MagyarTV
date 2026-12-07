# Watching: apps and devices

Replace `SERVER` with your server's address (e.g. `192.168.1.20:8000`) and `TOKEN` with `MAGYARTV_ACCESS_TOKEN` (leave `?token=…` off if you didn't set one).

- Playlist: `http://SERVER/playlist.m3u?token=TOKEN`
- Guide: `http://SERVER/epg.xml?token=TOKEN`

The playlist already points apps at the guide (`url-tvg`), so many apps pick it up on their own.

## Web player (any phone, tablet, laptop, TV browser)

Open `http://SERVER/`. If a token is set, enter it once.

- **iPhone/iPad:** Safari → Share → *Add to Home Screen*. Plays with the native player, and AirPlay works from the player controls.
- **Android:** Chrome → menu → *Install app*.
- **Availability:** the dot on each tile is green when the stream answered at the last check (every 10 minutes), red when it didn't (hover for the reason), grey before the first check. Red channels are dimmed; clicking one re-checks it and only plays it if it's back. The *Available only* button above the grid hides the red ones (grey, not yet checked, stay visible); it works together with the categories, the browser remembers it, and hidden channels come back within a minute of turning green.
- **HD:** channels of 720p or more get an *HD* tag on the tile and in the player. Streams that don't state their resolution get it once you've watched them in that browser.
- **Categories:** if channels have a `group` in `channels.yaml`, buttons above the grid filter by category, and channel up/down stays inside it.
- **TV browser / keyboard:** arrow keys move between channels, Enter plays, Back/Esc returns. While watching, Up/Down (after the overlay hides) or Channel +/− switch channels, and F toggles full screen.

Installing as an app needs HTTPS when you're not on `localhost`; see [deployment.md](deployment.md#access-from-outside-the-house).

## TiviMate (Android TV, Google TV, Fire TV)

1. *Add playlist* → *Enter URL* → the playlist URL.
2. TiviMate reads the guide from the playlist. If not: *Settings → EPG → Add source* → the guide URL.

## Kodi

1. Add-ons → *PVR IPTV Simple Client* → Configure.
2. *General* → Location: Remote path → M3U playlist URL.
3. *EPG* → XMLTV URL.
4. Restart Kodi; channels appear under TV.

## VLC

*Media → Open Network Stream* → the playlist URL. Or a single channel: `http://SERVER/stream/m1/index.m3u8?token=TOKEN`.

## Jellyfin / Emby

Dashboard → Live TV → *Add tuner device* → M3U tuner → playlist URL. Then *Add TV guide data provider* → XMLTV → guide URL. Map channels if the ids don't line up automatically.

## Plex

Plex Live TV only accepts HDHomeRun-style tuners. Run [Threadfin](https://github.com/Threadfin/Threadfin) (or xTeVe) next to MagyarTV, give it the playlist and guide URLs, and add Threadfin as a tuner in Plex. Built-in HDHomeRun emulation is on the roadmap.

## Tested devices

Record results here as devices get tested (tracked in [GitHub issues](https://github.com/t3knoid/MagyarTV/issues)).

| Device / app | Status | Notes |
| --- | --- | --- |
| Chromium desktop, web UI | UI tested; live playback not yet | |
| iOS Safari | not yet tested | |
| Android TV + TiviMate | not yet tested | |
| Kodi | not yet tested | |
