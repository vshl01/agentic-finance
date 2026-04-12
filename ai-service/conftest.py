"""Ensures `main` and `app` resolve when running `pytest` from this folder."""
import os
import sys

ROOT = os.path.dirname(__file__)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# Force the heuristic provider in tests so no network is attempted.
os.environ.setdefault("LLM_PROVIDER", "heuristic")
