"""Read private settings (API keys) from backend/.env before anything else is imported.

Each line is NAME=value; blank lines and # comments are ignored. Values already set in the
real environment win, so `BRAVE_API_KEY=... uvicorn ...` still overrides the file.
The .env file is listed in .gitignore and must never be committed; .env.example shows the names.
"""
import os
from pathlib import Path

ENV_FILE = Path(__file__).with_name(".env")


def load(path=ENV_FILE):
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    loaded = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name and name not in os.environ:
            os.environ[name] = value
            loaded[name] = value
    return loaded


load()
