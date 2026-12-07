"""Run scripts/create_github_issues.py against a fake `gh` on PATH."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "create_github_issues.py"

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
log = os.environ["GH_LOG"]
state = json.load(open(os.environ["GH_STATE"]))
with open(log, "a") as f:
    stdin = None if sys.stdin.isatty() else sys.stdin.read()
    f.write(json.dumps({"args": args, "stdin": stdin}) + "\n")
if args[:2] == ["auth", "status"]:
    sys.exit(0)
if args[0] == "api" and args[2] == "GET":
    path = args[3]
    if "/labels" in path: print(json.dumps(state["labels"]))
    elif "/milestones" in path: print(json.dumps(state["milestones"]))
    elif "/issues" in path: print(json.dumps(state["issues"]))
    sys.exit(0)
if args[0] == "api" and args[2] == "POST":
    print(json.dumps({"number": 9}))
    sys.exit(0)
if args[:2] == ["issue", "create"]:
    print("https://github.com/o/r/issues/42")
    sys.exit(0)
sys.exit(0)
"""


def run(tmp_path, *extra, state=None):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    gh = bindir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    st = tmp_path / "state.json"
    st.write_text(json.dumps(state or {"labels": [], "milestones": [], "issues": []}))
    log = tmp_path / "gh.log"
    log.write_text("")
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "GH_LOG": str(log),
        "GH_STATE": str(st),
    }
    out = subprocess.run(
        [sys.executable, str(SCRIPT), "--repo", "o/r", *extra],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    ).stdout
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    return out, calls


def roadmap():
    return yaml.safe_load((ROOT / "scripts" / "issues.yaml").read_text())


def test_dry_run_only_reads(tmp_path):
    out, calls = run(tmp_path)
    assert "DRY RUN" in out
    n = len([i for i in roadmap()["issues"] if not i.get("github")])
    assert f"{n} to create" in out
    mutating = [
        c
        for c in calls
        if c["args"][0] == "issue" or (c["args"][0] == "api" and c["args"][2] != "GET")
    ]
    assert mutating == []


def test_apply_creates_with_marker_and_closes_done(tmp_path):
    out, calls = run(tmp_path, "--apply", "--only", "rewrite-proxy", "verify-mediaklikk-live")
    creates = [c for c in calls if c["args"][:2] == ["issue", "create"]]
    assert len(creates) == 2
    assert all("<!-- roadmap-id: " in c["stdin"] for c in creates)
    closes = [c for c in calls if c["args"][:2] == ["issue", "close"]]
    assert len(closes) == 1  # rewrite-proxy is status: done
    labels_posted = [
        c
        for c in calls
        if c["args"][:3] == ["api", "-X", "POST"] and c["args"][3].endswith("/labels")
    ]
    assert len(labels_posted) == len(roadmap()["labels"])


def test_existing_marker_is_skipped(tmp_path):
    state = {
        "labels": [{"name": lb["name"]} for lb in roadmap()["labels"]],
        "milestones": [
            {"title": m["title"], "number": i} for i, m in enumerate(roadmap()["milestones"], 1)
        ],
        "issues": [{"number": 7, "title": "renamed", "body": "x\n<!-- roadmap-id: epg-source -->"}],
    }
    out, calls = run(tmp_path, "--apply", "--only", "epg-source", state=state)
    assert "= exists    #7" in out
    assert not [c for c in calls if c["args"][:2] == ["issue", "create"]]
    assert not [c for c in calls if c["args"][0] == "api" and c["args"][2] == "POST"]


def test_tracking_issue_lists_all(tmp_path):
    _, calls = run(tmp_path, "--apply", "--milestone", "v0.4 TV and mobile", "--tracking")
    tracking = [
        c for c in calls if c["args"][:2] == ["issue", "create"] and "MagyarTV roadmap" in c["args"]
    ]
    assert len(tracking) == 1
    body = tracking[0]["stdin"]
    assert "### v0.2 Web rewrite" in body and "- [x]" in body and "- [ ]" in body
    assert "<!-- roadmap-id: _tracking -->" in body


def test_linked_github_issue_is_not_created(tmp_path):
    out, calls = run(tmp_path, "--apply", "--only", "epg-native-source", "--tracking")
    assert "= tracked   #5" in out
    creates = [c for c in calls if c["args"][:2] == ["issue", "create"]]
    assert len(creates) == 1 and "MagyarTV roadmap" in creates[0]["args"]
    assert "- [ ] #5" in creates[0]["stdin"]
