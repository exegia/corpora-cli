"""Local conversion jobs and the desktop sidecar protocol."""

from .jobs import EpubJobManager, run_epub_conversion
from .models import JobError
from .server import serve

__all__ = ["EpubJobManager", "JobError", "run_epub_conversion", "serve"]
