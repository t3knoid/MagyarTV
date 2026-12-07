# Sources

A *source* turns a channel from `channels.yaml` into a playable HLS URL plus any headers upstream needs. Each site has its own module in `src/magyartv/sources/`.

| Source | Channels | How it works |
| --- | --- | --- |
| `mediaklikk` | M1, M2, M4, M5, Duna, Duna World | Fetches `player.mediaklikk.hu/playernew/player.php?video=<video>` with Referer `https://player.mediaklikk.hu/`, then finds the `"file": "...m3u8"` entry (currently in `var playData = [...]`; earlier in a JW Player setup). Falls back to any quoted `.m3u8` URL (the 2018-era page layout). Unescapes `\/` and adds `https:` to `//host/...` URLs. |
| `direct` | City TV | Returns the configured `url` as is. |
| `html_video` | none at the moment | Fetches `page` and returns the first `<video src>` or `<source src>` pointing at `.m3u8`, `.mp4` or `.ts`. |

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
