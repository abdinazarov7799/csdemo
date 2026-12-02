"""CS2 demo parsing: demo path -> structured dict (see core.py)."""

from .core import PARSER_VERSION, TICKRATE, DemoParseError, parse_demo

__all__ = ["PARSER_VERSION", "TICKRATE", "DemoParseError", "parse_demo"]
