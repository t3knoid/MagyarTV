# Program guide (EPG)

The guide drives now/next on the channel tiles and in the player overlay, `/epg.xml` for IPTV apps, and `/api/epg/{id}`. Data is stored in SQLite (`programs` table, UTC) and refreshed at startup and every `MAGYARTV_EPG_REFRESH_HOURS` (default 6).

There are two ways to fill it, and they can be combined.

## 1. Native scraper: mediaklikk (default for MTVA channels)

M1, M2, M4 Sport, M5, Duna and Duna World get their guide straight from mediaklikk.hu, MTVA's own site. This is configured per channel in `channels.yaml`:

```yaml
  - id: duna
    ...
    guide: { source: mediaklikk, id: 3 }
```

| Channel | mediaklikk guide id |
| --- | --- |
| M1 | 1 |
| M2 | 2 |
| Duna | 3 |
| Duna World | 4 |
| M3 | 26 |
| M4 Sport | 30 |
| M5 | 33 |
| M4 Sport + | 34 |

How it works: the guide widget on mediaklikk.hu POSTs `ChannelIds=<id>,` and `Date=YYYY-MM-DD` to `/wp-content/plugins/hms-global-widgets/widgets/programGuide/programGuideInterface.php` and gets back an HTML list. Each `<li class="program_body">` carries `data-from` and `data-till` timestamps, the title in `.program_info h1`, an episode line in `.program_info p`, and a description in `.program_description p`.

MagyarTV fetches yesterday through `MAGYARTV_EPG_DAYS` ahead (Budapest dates) for each channel. Days are merged so that a program with no end time gets the next program's start. A new scrape replaces stored programs for that channel from the point where the new data begins.

Endpoint and ids match the [iptv-org/epg mediaklikk.hu config](https://github.com/iptv-org/epg/tree/master/sites/mediaklikk.hu). The test fixture `tests/fixtures/mediaklikk_guide_duna_20221028.html` is a real response captured by that project (public domain).

### Check it

```bash
magyartv guide           # fetch once, print program count and what's on now per channel
```

`/healthz` shows `guide` (per-channel count and last error) and `epg_error`.

### When it breaks

1. Save a fresh response:

   ```bash
   curl -s -X POST -H 'Referer: https://mediaklikk.hu/' \
     --data-urlencode 'ChannelIds=1,' --data-urlencode "Date=$(date +%F)" \
     https://mediaklikk.hu/wp-content/plugins/hms-global-widgets/widgets/programGuide/programGuideInterface.php \
     > tests/fixtures/mediaklikk_guide_m1_$(date +%Y%m%d).html
   ```

2. Add a test for it in `tests/test_guide_mediaklikk.py` and watch it fail, then fix `src/magyartv/epg/mediaklikk.py`. Guide responses don't contain the viewer's IP, so they can be committed as saved. See [Writing tests and fixtures](development.md#writing-tests-and-fixtures).

## 2. External XMLTV feeds (for other channels)

City TV, Hatoscsatorna and anything else without a native scraper can take their guide from an XMLTV file:

1. Find a feed. For example, run the [iptv-org/epg](https://github.com/iptv-org/epg) grabber on the homelab for `musor.tv` or `port.hu`, which both cover Hungarian channels.
2. Find each channel's `<channel id="…">` in the feed and set it as `epg_id` in `channels.yaml`.
3. Set `MAGYARTV_EPG_URLS=["http://…/guide.xml"]` (a JSON list; `.xml.gz` works too).

Only programs for channels with a matching `epg_id` are kept, and Hungarian titles (`lang="hu"`) are preferred. If a channel has both `guide` and `epg_id`, the feed is imported after the scraper, so its rows win where they overlap. Normally use one or the other.

## History

The WinForms app scraped `tv.animare.hu`, which no longer responds (checked Dec 2026). mafab.hu was considered but blocks automated access. See [#5](https://github.com/t3knoid/MagyarTV/issues/5).
