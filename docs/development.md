# Development

## Setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
magyartv serve --reload
```

Python 3.12+. ffmpeg is needed only to record for real; the tests use a fake one
(a Python script run with the test interpreter), so they pass on Linux and Windows without
ffmpeg installed. See [configuration.md](configuration.md#ffmpeg) to install it.

## Checks

```bash
pytest -q             # offline; upstream is mocked with respx
ruff check .          # lint
ruff format .         # format
magyartv check        # live check against the real sites (needs network access to Hungary's CDNs)
```

CI (`.github/workflows/ci.yml`) runs ruff and pytest on Python 3.12 and 3.13 and builds the
Docker image on every push and pull request. ruff is pinned to an exact version in
`pyproject.toml` so local and CI formatting agree; after bumping it, run `ruff format .` and
commit the result together with the bump.

## Test layout

| File | Covers |
| --- | --- |
| `test_sources.py` | page parsing against fixtures, Referer handling, error paths |
| `test_hls_playlist.py` | variant selection, URL signing, playlist rewriting, M3U output |
| `test_epg_schedule.py` | XMLTV parse/render, schedule time maths |
| `test_api.py` | endpoints, auth, full proxy chain with mocked upstream |
| `test_recorder.py` | recorder with a fake ffmpeg script: success, failure, cancel, scheduler tick |
| `test_issue_script.py` | the roadmap script against a fake `gh` |

## Frontend

`src/magyartv/web/static/` is served as is: no bundler and no npm. `app.js` is an ES module;
`vendor/hls.min.js` is hls.js 1.7.4 (Apache-2.0, license alongside). To update hls.js:

```bash
npm pack hls.js@<version> && tar xzf hls.js-*.tgz
cp package/dist/hls.min.js src/magyartv/web/static/vendor/
```

UI strings live in `STRINGS` at the top of `app.js` (Hungarian and English). Elements with
`data-i18n` get their text from there.

Remote-control support: anything with class `focusable` takes part in arrow-key navigation
(`moveFocus` picks the nearest element in that direction).

## Roadmap issues

`scripts/issues.yaml` is the roadmap. `scripts/create_github_issues.py` turns it into GitHub
labels, milestones and issues through the `gh` CLI.

```bash
gh auth login                                   # once
scripts/create_github_issues.py                 # dry run: prints what it would do
scripts/create_github_issues.py --apply         # create everything missing
scripts/create_github_issues.py --apply --tracking          # plus a checklist issue
scripts/create_github_issues.py --apply --only epg-source   # just one
scripts/create_github_issues.py --apply --milestone "v0.3 Live verification"
scripts/create_github_issues.py --apply --skip-done         # skip already-finished items
```

- Every issue body ends with `<!-- roadmap-id: <id> -->`. Re-runs match on that, so editing
  titles on GitHub is fine and nothing is duplicated.
- `github: N` links an item to an issue that already exists (e.g. #5); it is never created and the checklist links #N.
- `status: done` items are created and closed immediately, so the history shows what the
  rewrite delivered. Use `--skip-done` if you don't want those.
- Add new work at the end of `issues.yaml` with a new `id`.
- The script never edits existing issues, except the tracking issue when `--tracking` is used.

## Releasing

1. Bump `version` in `pyproject.toml` and `__version__` in `src/magyartv/__init__.py`.
2. Update the README status section if needed.
3. Tag `vX.Y.Z`.
