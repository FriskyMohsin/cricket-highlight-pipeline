"""Cricket Highlight Compilation & Clipping Pipeline.

Ingest match footage, detect key moments (audio excitement + scoreboard
OCR), rank and curate them into a 2-3 minute highlight reel, and render
standard (16:9) and vertical (9:16) cuts with ffmpeg.
"""

__version__ = "0.1.0"
__all__ = ["__version__"]
