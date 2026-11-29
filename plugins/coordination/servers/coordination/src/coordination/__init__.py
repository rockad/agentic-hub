"""A2A 1.0.1 coordination server."""

from importlib.metadata import PackageNotFoundError, version

# One source of truth (B22): `version` in pyproject.toml, which equals the plugin version in every
# manifest (tests/test_version_agreement.py). `a2a_hello`, the MCP server info, the agent cards and
# `a2a-coord status` print this value, so a rebuilt server can be told from an old one.
try:
    __version__ = version("coordination")
except PackageNotFoundError:  # run from a bare source tree: say so, never invent a number
    __version__ = "0+unknown"
