# Test fixtures

The `mediaklikk_*` and `hatoscsatorna_*` pages are **reconstructed samples**, not live captures: the shape follows what the player pages looked like (a JW Player `"file"` entry and the older `index.m3u8` script line). When a real source page changes, save it here (`curl -H 'Referer: https://player.mediaklikk.hu/' <url> > mediaklikk_player_YYYYMM.html`), add a test case, then update the extractor.
