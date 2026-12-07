# Sources

A *source* turns a channel from `channels.yaml` into a playable HLS URL plus any headers
upstream needs. Each site has its own module in `src/magyartv/sources/`.

| Source | Channels | How it works |
| --- | --- | --- |
| `mediaklikk` | M1, M2, M4, M5, Duna, Duna World | Fetches `player.mediaklikk.hu/playernew/player.php?video=<video>` with Referer `https://player.mediaklikk.hu/`, then finds the JW Player `"file": "...m3u8"` entry. Falls back to any quoted `.m3u8` URL (the 2018-era page layout). Unescapes `\/` and adds `https:` to `//host/...` URLs. |
| `direct` | City TV | Returns the configured `url` as is. |
| `html_video` | Hatoscsatorna | Fetches `page` and returns the first `<video src>` or `<source src>` pointing at `.m3u8`, `.mp4` or `.ts`. |

## When a channel breaks

Symptoms: the tile shows "⚠ …", `/healthz` lists a resolve error, or `magyartv check` prints
`ERR`/`BAD`.

1. Run `magyartv check <id>` from the server. `ERR` means the page couldn't be parsed or
   fetched. `BAD` means a URL was found but the playlist didn't load (expired, geo-blocked,
   or wrong Referer).
2. Save the current page as a fixture:

   ```bash
   curl -sL -H 'Referer: https://player.mediaklikk.hu/' \
     'https://player.mediaklikk.hu/playernew/player.php?video=mtv1live' \
     > tests/fixtures/mediaklikk_player_$(date +%Y%m).html
   ```

3. Add a test in `tests/test_sources.py` that expects the right URL from that fixture, and
   watch it fail.
4. Fix the extractor in the source module until all fixture tests pass, old ones included.
5. `magyartv check` again, then restart the server.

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
3. Add fixtures and tests (no network in tests).
4. Add the channel to `channels.yaml` and document the options in
   [configuration.md](configuration.md#channelsyaml).

Keep parsing in pure functions (like `extract_stream_url(html)`) so tests can call them
directly.
