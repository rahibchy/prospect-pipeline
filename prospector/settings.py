"""Loads target.toml into a simple settings object."""
import os
import tomllib
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _ns(d):
    return SimpleNamespace(**{k: _ns(v) if isinstance(v, dict) else v for k, v in d.items()})


def load(path=None):
    path = path or os.path.join(ROOT, "target.toml")
    with open(path, "rb") as f:
        s = _ns(tomllib.load(f))
    s.path = path
    if not s.storage.database:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        old = os.path.join(base, "TechGarlic Prospector", "prospects.db")     # the folder's name before December 2026
        s.storage.database = old if os.path.exists(old) else os.path.join(base, "Prospect Pipeline", "prospects.db")
    s.storage.database = os.path.join(ROOT, s.storage.database)      # an absolute path stays as it is
    os.makedirs(os.path.dirname(s.storage.database), exist_ok=True)
    out = s.storage.output_folder
    s.storage.output_folder = out if os.path.isabs(out) else os.path.join(ROOT, out)
    os.makedirs(s.storage.output_folder, exist_ok=True)
    s.ranking.anthropic_api_key = s.ranking.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY", "")
    s.search.serper_api_key = s.search.serper_api_key or os.environ.get("SERPER_API_KEY", "")
    s.search.brave_api_key = s.search.brave_api_key or os.environ.get("BRAVE_API_KEY", "")
    s.target.country_code = s.target.country_code.lower()
    return s
