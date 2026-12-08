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
- **Chromecast / Google TV:** in Chrome (Android or desktop), a *Cast* button appears in the player when a Chromecast is on the network. Press it, pick the TV, and the channel plays there; channel up/down then switches the TV, and the button turns into *Play here* (*Lejátszás itt*): press it to stop casting and carry on watching on the phone or laptop. Requirements:
  - **HTTPS.** Chrome only offers casting on secure pages, so open the web UI through your HTTPS reverse proxy (see [deployment.md](deployment.md#access-from-outside-the-house)), not `http://192.168…`. The certificate must be a real one (e.g. Let's Encrypt); the Chromecast refuses self-signed ones.
  - **The Chromecast must reach the address you're using.** It fetches the stream itself from the same host name the browser used, so that name has to resolve on your network.
  - The page loads Google's Cast library from `gstatic.com`, only in Chrome-based browsers on HTTPS. With an access token set, the stream URL sent to the TV contains it.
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

Dashboard → Live TV → *Add tuner device* → M3U tuner → playlist URL **with `?quality=720`** (or `?quality=best`), e.g. `http://SERVER/playlist.m3u?quality=720&token=TOKEN`. Then *Add TV guide data provider* → XMLTV → guide URL. Map channels if the ids don't line up automatically, and run *Scheduled Tasks → Refresh Guide*.

Why `quality`: Jellyfin and Emby play live TV through ffmpeg, which downloads every quality a stream offers while it starts (six for M1, about 12 Mbps together), so on an ordinary connection the TV never gets a picture. With `quality` each channel offers one: `best`, or the best up to that height (`720`, `1080`). Jellyfin still transcodes to whatever the TV needs.

## Plex (and Emby/Jellyfin as an HDHomeRun tuner)

MagyarTV pretends to be an HDHomeRun network tuner, so Plex can add it directly; no Threadfin or xTeVe needed. Each channel you watch through the tuner runs one ffmpeg on the server (stream copy, no re-encoding), so ffmpeg must be installed (see [configuration.md](configuration.md#ffmpeg)).

1. Plex → *Settings → Live TV & DVR → Set up Plex DVR*.
2. If MagyarTV isn't found automatically, choose *enter its network address manually* and type the address **with the port**; without it Plex tries port 80 and finds nothing:
   - no access token set: `SERVER` (e.g. `192.168.1.20:8000`)
   - with `MAGYARTV_ACCESS_TOKEN`: `SERVER/hdhr/TOKEN`. Plex can't send a token any other way, so it goes in the path. Anyone who sees this address can watch, the same as with a `?token=` link.
3. Plex next offers its own guide by country or postal code; it has no Hungarian lineup for these channels, so don't pick one. Click the small link *Have an XMLTV guide on your server? Click here to use that instead* on that screen and enter the guide URL (`http://SERVER/epg.xml?token=TOKEN`). The guide lists each channel's number, which Plex uses to match it to the tuner's channels.
4. Check the channel mapping and finish.

Plex may not discover the server on its own: HDHomeRun discovery uses a UDP broadcast that MagyarTV doesn't answer, so entering the address is the normal route. The emulated device has `MAGYARTV_HDHR_TUNERS` tuners (default 4): that many channels can play or record through Plex at once, and the next one gets *all tuners in use*. Give channels distinct `number`s in `channels.yaml`, since Plex identifies them by number.

Emby and Jellyfin accept the same address as an *HDHomeRun* tuner, but their M3U tuner (above) is lighter: it plays the HLS stream without an ffmpeg per viewer.

Prefer Threadfin anyway (e.g. to merge other sources)? Give it the playlist and guide URLs and add Threadfin as the tuner in Plex. Set `MAGYARTV_HDHR_ENABLED=false` if you don't want the built-in tuner.

## Tested devices

Record results here as devices get tested (tracked in [GitHub issues](https://github.com/t3knoid/MagyarTV/issues)).

| Device / app | Status | Notes |
| --- | --- | --- |
| Chromium desktop, web UI | UI tested; live playback not yet | |
| iOS Safari | not yet tested | |
| Android TV + TiviMate | not yet tested | |
| Kodi | not yet tested | |
| Plex, built-in HDHomeRun tuner | not yet tested | |
