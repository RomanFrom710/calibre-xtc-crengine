"""calibre-xtc-crengine plugin package.

Stage 1 keeps this module free of Calibre imports so the encoder, orientation
model, and verification tools can be imported and tested in standard Python.
Stage 3 will expose the Calibre OutputFormatPlugin subclass here.
"""

from .constants import PLUGIN_VERSION

__all__ = ["PLUGIN_VERSION"]
