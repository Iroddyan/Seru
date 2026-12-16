"""Safe external playback backends for Seru."""
from __future__ import annotations

import json
import logging
import math
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Protocol

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[int, int | None, bool], None]
ErrorCallback = Callable[[str], None]


class PlayerBackend(Protocol):
    """The intentionally small contract Seru needs from an external player."""

    def launch(self, media_path: Path, *, resume_ms: int = 0,
               on_progress: ProgressCallback | None = None,
               on_error: ErrorCallback | None = None) -> subprocess.Popen[object]:
        """Start playback without waiting for the player to exit."""


class _ProgressState:
    """Interpret mpv events without ever attributing another file to this one."""

    def __init__(self, path: Path, callback: ProgressCallback, interval: float = 5.0):
        self.path = path.resolve()
        self.callback = callback
        self.interval = interval
        self.matches = False
        self.unloading_match = False
        self.position: int | None = None
        self.duration: int | None = None
        self.last_saved = 0.0
        self.dirty = False
        self.ended = False
        self.pending: tuple[int, int | None, bool] | None = None

    @staticmethod
    def _milliseconds(value: object) -> int | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(value) or value < 0:
            return None
        return round(value * 1000)

    def flush(self, *, completed: bool = False) -> None:
        if (self.position is not None and (self.matches or self.unloading_match)
                and (self.dirty or completed)):
            position = min(self.position, self.duration) if self.duration else self.position
            self.pending = (position, self.duration, completed)
        if self.pending is None:
            return
        try:
            self.callback(*self.pending)
        except Exception:
            # A transient database error must not permanently stop monitoring.
            logger.exception("Could not save playback progress")
            return
        self.pending = None
        self.dirty = False
        self.last_saved = time.monotonic()

    def event(self, event: dict[str, object]) -> None:
        kind = event.get("event")
        if kind == "start-file":
            self.flush()
            self.ended = False
            self.matches = self.unloading_match = False
            self.position = self.duration = None
            self.dirty = False
        elif kind == "end-file":
            self.flush(completed=event.get("reason") == "eof")
            self.ended = True
            self.matches = self.unloading_match = False
            self.position = self.duration = None
            self.dirty = False
        elif kind == "property-change":
            name, value = event.get("name"), event.get("data")
            if name == "path":
                try:
                    matches = isinstance(value, str) and Path(value).resolve() == self.path
                except (OSError, ValueError):
                    matches = False
                if self.matches and not matches:
                    self.flush()
                    self.unloading_match = value is None
                    if value is not None:
                        self.position = self.duration = None
                        self.dirty = False
                elif matches:
                    self.unloading_match = False
                elif value is not None:
                    self.unloading_match = False
                    self.position = self.duration = None
                    self.dirty = False
                self.matches = matches
            elif self.matches and name == "time-pos":
                position = self._milliseconds(value)
                if position is not None:
                    self.position = position
                    self.dirty = True
                    if time.monotonic() - self.last_saved >= self.interval:
                        self.flush()
            elif self.matches and name == "duration":
                duration = self._milliseconds(value)
                if duration is not None and duration > 0:
                    self.duration = duration
                    self.dirty = True
            elif self.matches and name == "pause" and value is True:
                self.flush()


def _monitor(socket_path: Path, directory: Path, media_path: Path,
             callback: ProgressCallback, on_error: ErrorCallback | None,
             connect_timeout: float = 10.0) -> None:
    """Observe one player window until it closes or Seru exits."""
    state = _ProgressState(media_path, callback)
    connection: socket.socket | None = None
    try:
        deadline = time.monotonic() + connect_timeout
        while time.monotonic() < deadline:
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                connection.connect(str(socket_path))
                break
            except OSError:
                connection.close()
                connection = None
                time.sleep(0.1)
        if connection is None:
            message = "Could not connect to Celluloid to track progress."
            logger.warning(message)
            if on_error:
                on_error(message)
            return
        connection.settimeout(1.0)
        for number, name in enumerate(("path", "time-pos", "duration", "pause"), 1):
            connection.sendall((json.dumps({"command": ["observe_property", number, name]}) + "\n").encode())
        pending = b""
        while True:
            try:
                chunk = connection.recv(65536)
            except socket.timeout:
                if time.monotonic() - state.last_saved >= state.interval:
                    state.flush()
                continue
            if not chunk:
                if not state.ended and (state.matches or state.unloading_match):
                    message = "Celluloid progress monitoring stopped unexpectedly."
                    logger.warning(message)
                    if on_error:
                        on_error(message)
                break
            pending += chunk
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                try:
                    event = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    logger.warning("Ignoring invalid Celluloid IPC message")
                    continue
                if isinstance(event, dict):
                    state.event(event)
            if len(pending) > 1024 * 1024:
                raise ValueError("Celluloid IPC message too large")
    except (OSError, ValueError):
        logger.exception("Celluloid progress monitoring stopped")
        if on_error:
            on_error("Celluloid progress monitoring stopped unexpectedly.")
    finally:
        state.flush()
        if connection is not None:
            connection.close()
        shutil.rmtree(directory, ignore_errors=True)


class CelluloidBackend:
    """Launch Celluloid and optionally monitor this window while Seru is open."""

    def launch(self, media_path: Path, *, resume_ms: int = 0,
               on_progress: ProgressCallback | None = None,
               on_error: ErrorCallback | None = None) -> subprocess.Popen[object]:
        if on_progress is None:
            return subprocess.Popen(["celluloid", str(media_path)])
        # mpv's JSON IPC permits control of playback. Restrict socket access to
        # this user; never put the socket directly in a shared temporary folder.
        directory = Path(tempfile.mkdtemp(prefix="seru-player-"))
        socket_path = directory / "mpv.sock"
        # Celluloid forwards a normal launch to its existing application and
        # drops these per-player mpv options. Its non-unique session flag gives
        # each monitored launch its own libmpv instance and private socket.
        arguments = ["celluloid", "--no-existing-session", f"--mpv-input-ipc-server={socket_path}"]
        if resume_ms > 0:
            arguments.append(f"--mpv-start={int(resume_ms) / 1000:.3f}")
        arguments.append(str(media_path))
        try:
            process = subprocess.Popen(arguments)
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        threading.Thread(target=_monitor, args=(socket_path, directory, media_path,
                                                on_progress, on_error), daemon=True,
                         name="seru-playback-monitor").start()
        return process
