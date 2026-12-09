"""Small JSON stores written atomically: alert state survives restarts."""

import json
import os
import stat
import tempfile
from pathlib import Path


def write_json(path, data, private=False):
    """Write to a temp file in the same folder, then rename over the target."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
        if private:
            os.chmod(temp, stat.S_IRUSR | stat.S_IWUSR)
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


def read_json(path, default):
    path = Path(path)
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def load(path):
    """{"<chat>|<device key>": {"type": ..., "state": {...}}}."""
    data = read_json(path, {})
    return data if isinstance(data, dict) else {}


def save(path, entries):
    write_json(path, entries)
