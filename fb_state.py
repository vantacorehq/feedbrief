"""Remembers which articles were already posted."""

import json
import os
from pathlib import Path

SEEN_LIMIT = 500  # how many posted links to remember (the most recent ones)


def _write_json_atomic(path: Path, data) -> None:
    """Write through a unique same-directory temporary file and fsync before replace."""
    import tempfile

    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
        if os.name == "posix":
            directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    except BaseException:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def _preserve_corrupt(path: Path) -> None:
    backup = path.with_name(path.name + ".corrupt")
    suffix = 1
    while backup.exists():
        backup = path.with_name(f"{path.name}.corrupt.{suffix}")
        suffix += 1
    os.replace(path, backup)


class StateStore:
    def __init__(self, data_dir: str = "data"):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "state.json"

    def load(self) -> dict:
        state = {}
        if self.path.is_symlink():
            raise ValueError("state file must not be a symlink")
        if self.path.exists():
            if not self.path.is_file():
                raise ValueError("state path must be a regular file")
            try:
                with open(self.path, "r", encoding="utf-8") as stream:
                    state = json.load(stream)
            except (json.JSONDecodeError, UnicodeDecodeError):
                _preserve_corrupt(self.path)
                state = {}
            if not isinstance(state, dict):
                _preserve_corrupt(self.path)
                state = {}
        if not isinstance(state.get("seen"), list):
            state["seen"] = []
        if not isinstance(state.get("failures"), dict):
            state["failures"] = {}
        if not isinstance(state.get("baselined"), list):
            state["baselined"] = []
        return state

    def save(self, state: dict) -> None:
        if not isinstance(state, dict):
            raise ValueError("state must be a dictionary")
        normalized = dict(state)
        seen = normalized.get("seen", [])
        # "seen" is ordered, so trimming drops the oldest links, not random ones.
        normalized["seen"] = list(seen)[-SEEN_LIMIT:] if isinstance(seen, list) else []
        if not isinstance(normalized.get("failures"), dict):
            normalized["failures"] = {}
        if not isinstance(normalized.get("baselined"), list):
            normalized["baselined"] = []
        _write_json_atomic(self.path, normalized)
