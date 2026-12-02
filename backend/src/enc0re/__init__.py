"""Enc0re: self-hosted release claims for encoding groups."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("enc0re")
except PackageNotFoundError:  # running from a source tree that was never installed
    __version__ = "0+unknown"
