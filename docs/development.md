# Development

## Setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
magyartv serve --reload
```

Python 3.12+. ffmpeg is needed only to record for real; the tests use a fake one (a Python script run with the test interpreter), so they pass on Linux and Windows without ffmpeg installed. See [configuration.md](configuration.md#ffmpeg) to install it.

## Checks

```bash
pytest -q             # offline; upstream is mocked with respx
ruff check .          # lint
ruff format .         # format
magyartv check        # live check against the real sites (needs network access to Hungary's CDNs)
```

CI (`.github/workflows/ci.yml`) runs ruff and pytest on Python 3.12 and 3.13 and builds the Docker image on every push and pull request. ruff is pinned to an exact version in `pyproject.toml` so local and CI formatting agree; after bumping it, run `ruff format .` and commit the result together with the bump.

## Test layout

| File | Covers |
| --- | --- |
| `test_sources.py` | stream extraction against real and sample player pages (one test per mediaklikk channel), Referer handling, error paths |
| `test_guide_mediaklikk.py` | mediaklikk guide scraper against a real captured response, guide refresh and storage, guide config |
| `test_discover.py` | `magyartv discover`: finding URLs in pages (real City TV page), stream checks, channels.yaml entries and `--add` |
| `test_segcache.py` | read-ahead cache: sharing, expiry, size cap, read-ahead window, watcher polling and idle stop, proxy integration and pass-through |
| `test_hls_playlist.py` | variant selection, URL signing, playlist rewriting, M3U output |
| `test_epg_schedule.py` | XMLTV parse/render, schedule time maths |
| `test_api.py` | endpoints, auth, full proxy chain with mocked upstream, recording disabled without ffmpeg |
| `test_recorder.py` | recorder with a fake ffmpeg script: success, failure, cancel, scheduler tick |

## Writing tests and fixtures

Tests never touch the network. Anything that comes from an upstream site is a saved file in `tests/fixtures/`, and HTTP calls are mocked with [respx](https://lundberg.github.io/respx/).

### Fixtures

- Save real responses unchanged, straight from `curl` (see [sources.md](sources.md#when-a-channel-breaks) and [epg.md](epg.md#when-it-breaks) for the exact commands). A real capture beats a hand-written sample: it proves the code handles what the site actually serves.
- Name them `<site>_<kind>_<detail>_<date>.html`, e.g. `mediaklikk_player_mtv1live_202612.html` or `mediaklikk_guide_duna_20221028.html`. When a refreshed capture has the same format, replace the old one. When the format changed, keep the old capture with its own test so the extractor keeps handling both.
- **Scrub personal data before committing.** mediaklikk player pages embed the viewer's public IP address (in the stream URL and a debug comment); replace it with `203.0.113.7`, a documentation address. Guide responses don't contain it. Check any new site's pages for IPs, cookies or session ids the same way.
- Signed stream URLs in fixtures expire, so assert on their shape (host, path, `index.m3u8`), not the exact token. One exact-value test per format is fine, since the fixture never changes.
- Record in [tests/fixtures/README.md](../tests/fixtures/README.md) where a fixture came from and whether it is a real capture or a reconstructed sample.

### Tests

- `fixture_text("name.html")` from `tests/conftest.py` reads a fixture. Other shared fixtures there: `settings` (temp data dir, no token, a stand-in ffmpeg) and `client` (a `TestClient` for the whole app).
- Test parsing as pure functions where possible (`extract_stream_url(html)`, `parse_guide(html, id)`): no mocking needed.
- To test a source end to end, mock the upstream request with respx. `async def` tests need no decorator (`asyncio_mode = "auto"`):

  ```python
  @respx.mock
  async def test_mysite_resolves():
      respx.get("https://mysite.hu/live").mock(
          return_value=httpx.Response(200, text=fixture_text("mysite_player_202612.html"))
      )
      ch = Channel(
          id="x", name="X", number=1, source="mysite", options={"page": "https://mysite.hu/live"}
      )
      async with httpx.AsyncClient() as c:
          stream = await MySiteSource(c).resolve(ch)
      assert stream.url.endswith(".m3u8")
  ```

- When fixing a broken site, add the new fixture and its test first and watch it fail, then fix the parser until every fixture test passes, old ones included.

## Frontend

`src/magyartv/web/static/` is served as is: no bundler and no npm. `app.js` is an ES module; `vendor/hls.min.js` is hls.js 1.7.4 (Apache-2.0, license alongside). To update hls.js:

```bash
npm pack hls.js@<version> && tar xzf hls.js-*.tgz
cp package/dist/hls.min.js src/magyartv/web/static/vendor/
```

UI strings live in `STRINGS` at the top of `app.js` (Hungarian and English). Elements with `data-i18n` get their text from there.

Remote-control support: anything with class `focusable` takes part in arrow-key navigation (`moveFocus` picks the nearest element in that direction).

## Roadmap

The roadmap is tracked in [GitHub issues](https://github.com/t3knoid/MagyarTV/issues).

## Releasing

1. Bump `version` in `pyproject.toml` and `__version__` in `src/magyartv/__init__.py`.
2. Update the README status section if needed.
3. Tag `vX.Y.Z`.
