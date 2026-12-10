"""Keep the desktop user's team selection in their local Map profile."""

import json
import os
from pathlib import Path
import stat
import tempfile


COLORS = ("blue", "red")


def load_team(directory):
    path = directory / "team.json"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError(f"Expected a regular team profile in {path}")
            data = source.read(257)
    except FileNotFoundError:
        return None
    try:
        if len(data) > 256:
            raise ValueError
        record = json.loads(data)
        if not isinstance(record, dict) or set(record) != {"teamColor"} or record["teamColor"] not in COLORS:
            raise ValueError
    except ValueError:
        raise ValueError(f"Expected a red or blue team selection in {path}") from None
    return record["teamColor"]


def save_team(directory, color):
    if color not in COLORS:
        raise ValueError("Choose red or blue for this Map profile.")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        staged = Path(tmp) / "team.json"
        staged.write_text(json.dumps({"teamColor": color}), encoding="utf-8")
        os.replace(staged, directory / "team.json")
