from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from magyartv.config import Settings
from magyartv.main import create_app

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).parent.parent


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        channels_file=ROOT / "channels.yaml",
        data_dir=tmp_path,
        signing_key="test-key",
        access_token=None,
        epg_urls=[],
        # Any real executable, so "is ffmpeg installed?" checks pass without ffmpeg.
        ffmpeg_path=sys.executable,
        _env_file=None,
    )


@pytest.fixture
def client(settings: Settings):
    app = create_app(settings, background=False)
    with TestClient(app) as c:
        yield c
