"""Source registry. To add a site: write a ``Source`` subclass and list it in ``SOURCES``."""

from .base import Source, SourceError
from .direct import DirectSource
from .html_video import HtmlVideoSource
from .mediaklikk import MediaklikkSource

SOURCES: dict[str, type[Source]] = {
    cls.name: cls for cls in (MediaklikkSource, DirectSource, HtmlVideoSource)
}

__all__ = ["SOURCES", "Source", "SourceError"]
