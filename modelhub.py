"""Model downloads for the Xync apps: status, resumable download, SHA-256 check, progress.

Shared by Xync-image-upscale, Xync-image-3d and Xync-swap-character (identical copy in each).

    hub = ModelHub(models_dir, entries)          # entries: {"path", "url", "size", "sha256"}
    hub.status()   -> dict for GET /models
    hub.start()    -> begin downloading whatever is missing (background thread)

Files are written to <models_dir>/<path> through a ".download" file, so a half-finished
download never looks like a finished model, and a stopped download resumes where it left off.
"""
import hashlib
import shutil
import threading
import time
import urllib.request
from pathlib import Path

CHUNK = 4 * 1024 * 1024
HEADROOM = 1024 ** 3  # keep 1 GB free on the disk


def partial_path(target):
    return target.with_name(target.name + ".download")


def remaining_bytes(entry, target):
    size = entry.get("size") or 0
    try:
        offset = partial_path(target).stat().st_size
    except FileNotFoundError:
        return size
    return size - offset if offset <= size else size


class ModelHub:
    def __init__(self, models_dir, entries, target=None, present=None):
        """target(entry) -> Path to write; present(entry) -> bool. Both default to <models_dir>/<path>."""
        self.models_dir = Path(models_dir)
        self.entries = entries
        self._target = target or (lambda entry: self.models_dir / entry["path"])
        self._present = present or self._default_present
        self.lock = threading.Lock()
        self.thread = None
        self.state = {"state": "idle", "file": None, "done": 0, "total": 0, "message": ""}

    def _default_present(self, entry):
        path = self.models_dir / entry["path"]
        return path.is_file() and (not entry.get("size") or path.stat().st_size == entry["size"])

    def missing(self):
        return [entry for entry in self.entries if not self._present(entry)]

    def status(self):
        missing = self.missing()
        with self.lock:
            state = dict(self.state)
        if state["state"] == "done" and missing:
            state["state"] = "idle"
        return {
            **state,
            "models": [{"name": Path(e["path"]).name, "size": e.get("size"), "present": e not in missing} for e in self.entries],
            "missing": len(missing),
            "missing_bytes": sum(remaining_bytes(e, self._target(e)) for e in missing),
        }

    def start(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            todo = self.missing()
            if not todo:
                self.state = {"state": "done", "file": None, "done": 0, "total": 0, "message": "All models are installed."}
                return
            total = sum(e.get("size") or 0 for e in todo)
            by_drive = {}
            for entry in todo:
                target = Path(self._target(entry)).resolve()
                by_drive[target.anchor] = by_drive.get(target.anchor, 0) + remaining_bytes(entry, target)
            for drive, need in by_drive.items():
                free = shutil.disk_usage(drive).free
                if need and free < need + HEADROOM:
                    self.state = {"state": "error", "file": None, "done": 0, "total": total,
                                  "message": f"Not enough disk space on {drive}. Need {(need + HEADROOM) / 1e9:.1f} GB, {free / 1e9:.1f} GB free."}
                    return
            self.state = {"state": "downloading", "file": None, "done": 0, "total": total, "message": ""}
            self.thread = threading.Thread(target=self._run, args=(todo,), daemon=True)
            self.thread.start()

    def _set(self, **changes):
        with self.lock:
            self.state.update(changes)

    def _run(self, todo):
        finished = 0
        try:
            for entry in todo:
                target = Path(self._target(entry))
                self._set(file=target.name)
                finished += self._download(entry, target, finished)
            self._set(state="done", file=None, message="All models are installed.")
        except Exception as error:  # noqa: BLE001 - report any failure to the page, never crash the server
            self._set(state="error", message=str(error))

    def _download(self, entry, target, finished):
        target.parent.mkdir(parents=True, exist_ok=True)
        part = partial_path(target)
        offset = part.stat().st_size if part.is_file() else 0
        if entry.get("size") and offset > entry["size"]:
            part.unlink()
            offset = 0
        if not offset or offset != entry.get("size"):
            self._transfer(entry, part, finished, offset)
        size = part.stat().st_size
        if entry.get("size") and size != entry["size"]:
            raise ValueError(f"{target.name}: downloaded {size} bytes, expected {entry['size']}. Try again to resume.")
        sha = (entry.get("sha256") or "").lower()
        if len(sha) == 64:
            self._set(message=f"Checking {target.name}…")
            with part.open("rb") as data:
                digest = hashlib.file_digest(data, "sha256")
            if digest.hexdigest() != sha:
                part.unlink()
                raise ValueError(f"{target.name} failed its SHA-256 check and was deleted. Try again.")
        part.replace(target)
        self._set(message="", done=finished + size)
        return size

    def _transfer(self, entry, part, finished, offset):
        request = urllib.request.Request(entry["url"], headers={"User-Agent": "xync-model-download"})
        if offset:
            request.add_header("Range", f"bytes={offset}-")
        with urllib.request.urlopen(request, timeout=60) as response:
            if offset and response.status != 206:
                offset = 0  # server ignored the resume request: start over
            mode = "ab" if offset else "wb"
            last = 0.0
            with part.open(mode) as out:
                done = offset
                while chunk := response.read(CHUNK):
                    out.write(chunk)
                    done += len(chunk)
                    if time.monotonic() - last > 0.5:
                        self._set(done=finished + done)
                        last = time.monotonic()
