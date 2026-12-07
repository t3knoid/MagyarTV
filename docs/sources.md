# Sources

A *source* turns a channel from `channels.yaml` into a playable HLS URL plus any headers upstream needs. Each site has its own module in `src/magyartv/sources/`.

| Source | Channels | How it works |
| --- | --- | --- |
| `mediaklikk` | M1, M2, M4, M5, Duna, Duna World | Fetches `player.mediaklikk.hu/playernew/player.php?video=<video>` with Referer `https://player.mediaklikk.hu/`, then finds the `"file": "...m3u8"` entry (currently in `var playData = [...]`; earlier in a JW Player setup). Falls back to any quoted `.m3u8` URL (the 2018-era page layout). Unescapes `\/` and adds `https:` to `//host/...` URLs. |
| `direct` | City TV | Returns the configured `url` as is. |
| `html_video` | none at the moment | Fetches `page` and returns the first `<video src>` or `<source src>` pointing at `.m3u8`, `.mp4` or `.ts`. |

## Adding a channel with `magyartv discover`

`discover` takes either a web page with a player or a stream URL you already have, checks that the stream really plays, and writes the `channels.yaml` entry for you:

```bash
magyartv discover https://citytv.hu/                                 # a page with a player
magyartv discover http://203.0.113.5/MAX4_HD/index.m3u8              # a stream URL
magyartv discover http://203.0.113.5/MAX4_HD/index.m3u8 --add        # also append the entry
magyartv discover <url> --add --name "MAX4" --id max4 --number 12    # choose the details
magyartv discover <url> --add --logo https://example.hu/logo.png     # with a logo
magyartv discover <url> --add --group News                           # in a category
magyartv discover <url> --add --allow-slow                           # add even if too slow
```

On Windows, use `python -m magyartv discover …` if Smart App Control blocks `magyartv.exe`. In Docker: `docker compose exec magyartv magyartv discover …`.

**What it checks.** For a page, it finds every `.m3u8` URL in the HTML, including ones inside player settings and `data-*` attributes (HTML- and JSON-escaped), and tests up to five. For each stream it fetches the playlist, picks the best quality if there are several, fetches that quality's playlist, then downloads one video segment and checks its first bytes are really MPEG-TS, fragmented MP4 or AAC. If it fails without headers, it tries again with the page as `Referer` and, if that works, puts the header in the entry.

**Speed.** It also times that segment download. A player fetches segments one after another, so a stream only plays smoothly if each segment downloads faster than it plays (a 5-second segment in under 5 seconds). Under 80% of the play time is OK; 80–100% passes with a "may stutter" warning; slower is **SLOW**. Timing stops 2 seconds after the play time, so a slow server costs a few seconds, not minutes. If the best quality is too slow but the stream offers lower ones, it tests the highest lower quality that fits the measured speed: players switch down on their own, so that still passes, with a note that recordings (which use the best quality) may have gaps.

```text
Page: https://citytv.hu/  (City TV)
Found 1 stream URL(s).

OK   https://citytv.hu/playlist.m3u8
     live, 10 segments, segment format: MPEG-TS
     speed: a 11s segment took 0.9s (31.0 Mbps, stream needs 2.5 Mbps)

SLOW http://203.0.113.5/MAX4_HD/index.m3u8
     too slow to play smoothly: a 5s segment took over 7s (1.0 Mbps, needs about 3.9 Mbps)
```

Speed depends on the network and the time of day, so test from the machine that will run MagyarTV (the homelab, not a laptop elsewhere), and re-test a SLOW stream later before giving up on it.

**The entry.** It's a `direct` channel. The name comes from `--name`, else the page title, else the stream URL (`…/MAX4_HD/index.m3u8` gives "MAX4 HD"). The id is the name in lower case without spaces, made unique if needed; the number is one more than the highest in use. `--logo` adds a `logo` (an image URL or a bundled file name) and `--group` a `group` (category); see [configuration.md](configuration.md#channelsyaml). Without `--add` it only prints the entry for you to paste. With `--add` it appends it to the end of `channels.yaml`, keeping your comments and layout, and checks the file still loads before saving. Then load it into the running server with `POST /api/channels/reload` or a restart ([configuration.md](configuration.md#reloading-without-a-restart)).

**When it won't add.**

- The stream failed a check.
- The stream works but is SLOW. `--allow-slow` adds it anyway.
- The URL is already in `channels.yaml`, or the page is one an existing channel uses (it names the channel).
- The URL looks signed (a long hash or a `token=`-style parameter). Those expire, so a fixed `direct` entry would stop working; a site like that needs its own source module (see [Adding a site](#adding-a-site)). The entry is still printed.
- It finds nothing when the player builds the URL with JavaScript or loads it from a separate API call. That also needs a source module.

**In Docker**, `channels.yaml` is baked into the image and not writable, so `--add` fails. Mount the file from the host without `:ro` (see the comment in `docker-compose.yml`) to let `--add` update it and keep it across rebuilds. The container runs as uid 1000, so the host file must be writable by that user.

## When a channel breaks

Symptoms: the tile shows "⚠ …", `/healthz` lists a resolve error, or `magyartv check` prints `ERR`/`BAD`.

1. Run `magyartv check <id>` from the server. `ERR` means the page couldn't be parsed or fetched. `BAD` means a URL was found but the playlist didn't load (expired, geo-blocked, or wrong Referer).
2. Save the current page as a fixture, named after the channel's `video` id. The `sed` replaces the viewer's IP address, which mediaklikk embeds in the page, with a documentation address so it isn't committed:

   ```bash
   v=mtv1live
   curl -sL -H 'Referer: https://player.mediaklikk.hu/' \
     "https://player.mediaklikk.hu/playernew/player.php?video=$v" \
     | sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/203.0.113.7/g' \
     > "tests/fixtures/mediaklikk_player_${v}_$(date +%Y%m).html"
   ```

   [tests/fixtures/README.md](../tests/fixtures/README.md) has a loop that refreshes every channel at once.

3. Run `pytest tests/test_sources.py`. For mediaklikk, saving the page is enough: `test_mediaklikk_live_page` runs against the newest page for every mediaklikk channel in `channels.yaml`, so a changed layout shows up as a failure there. For other sites, add a test in `tests/test_sources.py` that expects the right URL from the new fixture, and watch it fail.
4. Fix the extractor in the source module until all fixture tests pass, old ones included. If the page format changed, keep the previous capture and a test for it; otherwise delete the older capture.
5. `magyartv check` again, then restart the server.

See [Writing tests and fixtures](development.md#writing-tests-and-fixtures) for the conventions.

## Adding a site

1. Create `src/magyartv/sources/<name>.py`:

   ```python
   from ..models import Channel, ResolvedStream
   from .base import Source, SourceError


   class MySiteSource(Source):
       name = "mysite"

       async def resolve(self, channel: Channel) -> ResolvedStream:
           page = self.require(channel, "page")  # option from channels.yaml
           html = await self.fetch_text(page)  # raises SourceError on HTTP errors
           url = ...  # parse it; raise SourceError if not found
           return ResolvedStream(url=url, headers={"Referer": page})
   ```

2. Register it in `sources/__init__.py` (`SOURCES`).
3. Save a real page from the site in `tests/fixtures/`, scrubbed of personal data, and add tests for both the parser and `resolve()`. See [Writing tests and fixtures](development.md#writing-tests-and-fixtures).
4. Add the channel to `channels.yaml` and document the options in [configuration.md](configuration.md#channelsyaml).

Keep parsing in pure functions (like `extract_stream_url(html)`) so tests can call them directly.
