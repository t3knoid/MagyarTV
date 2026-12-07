# Test fixtures

## Real captures

`mediaklikk_player_<video>_YYYYMM.html` are real player pages from player.mediaklikk.hu, one per mediaklikk channel in `channels.yaml` (captured Dec 2026 from the US). They are saved unchanged except that the viewer's IP address, which mediaklikk embeds in the stream URL and in a debug comment, is replaced with `203.0.113.7` (a documentation address). The signed stream URLs in them expired long ago; tests check only their shape.

To refresh them, from a network that can reach mediaklikk:

```bash
for v in mtv1live mtv2live mtv4live mtv5live dunalive dunaworldlive; do
  curl -s -H 'Referer: https://player.mediaklikk.hu/' \
    "https://player.mediaklikk.hu/playernew/player.php?video=$v" \
    | sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/203.0.113.7/g' \
    > "tests/fixtures/mediaklikk_player_${v}_$(date +%Y%m).html"
done
grep -lE 'ip:[0-9.]+' tests/fixtures/mediaklikk_player_* | xargs grep -L 'ip:203.0.113.7'  # should print nothing
```

Tests use the newest file per channel, so delete the old month's files after checking the new ones pass. A channel added to `channels.yaml` with `source: mediaklikk` needs a page here, or `test_mediaklikk_live_page` fails.

`mediaklikk_guide_duna_20221028.html` is a real guide response.

`citytv_home_202612.html` is the real citytv.hu home page, saved unchanged (it contains no visitor data: the email addresses are the station's public contacts and the nonces are WordPress's anonymous form tokens). `discover` tests use it to find the stream URL hidden HTML- and JSON-escaped in a player's `data-item` attribute.

## Reconstructed samples

`mediaklikk_player_jw.html` and `mediaklikk_player_2018.html` are **reconstructed samples**, not live captures: the shape follows what the mediaklikk pages used to look like (a JW Player `"file"` entry and the older `index.m3u8` script line). They keep the extractor's fallbacks covered. `html_video_sample.html` is a minimal made-up page for the generic `html_video` source. When a source page changes, save the real page here, add a test case, then update the extractor.
