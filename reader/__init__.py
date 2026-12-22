"""Voz: drop a PDF, hear the story."""

import os

__version__ = "0.1.0"


def env(name: str, default=None):
    """A VOZ_<name> environment setting. The STORY_READER_<name> spelling of
    earlier versions is still read."""
    return os.environ.get(f"VOZ_{name}") or os.environ.get(f"STORY_READER_{name}") or default
