"""Vercel entry point: the same app as web/backend.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "web"))
from backend import app  # noqa: E402,F401
