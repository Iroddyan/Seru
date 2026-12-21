"""Safe external playback backends for Seru."""
from __future__ import annotations

import json
import logging
import math
import queue
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

logger = logging.getLogger(__name__)
ProgressCallback = Callable[[int, int | None, bool], None]
ErrorCallback = Callable[[str], None]


class PlayerBackend(Protocol):
    """The intentionally small contract Seru needs from an external player."""

    def launch(self, media_path: Path, *, resume_ms: int = 0,
               on_progress: ProgressCallback | None = None,
               on_error: ErrorCallback | None = None,
               title_ref: object | None = None,
               episode_ref: object | None = None, restart: bool = False) -> subprocess.Popen[object] | None:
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

    def flush(self, *, completed: bool = False, force: bool = False) -> None:
        if (self.position is not None and (self.matches or self.unloading_match)
                and (self.dirty or completed or force)):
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


@dataclass(frozen=True)
class PlaybackSnapshot:
    """The app-visible state of its one tracked Celluloid session."""

    state: str = "none"
    media_path: Path | None = None
    title_ref: object | None = None
    episode_ref: object | None = None
    position_ms: int | None = None
    duration_ms: int | None = None


@dataclass(frozen=True)
class _PlaybackRequest:
    media_path: Path
    title_ref: object | None
    episode_ref: object | None
    on_progress: ProgressCallback | None
    on_error: ErrorCallback | None
    restart: bool = False


class _IpcFailure(RuntimeError):
    pass


class _SessionWorker:
    """Own one Celluloid process, socket, current item, and progress tracker."""

    def __init__(self, backend: "CelluloidBackend", process: subprocess.Popen[object],
                 directory: Path, request: _PlaybackRequest, *, connect_timeout: float,
                 command_timeout: float):
        self.backend, self.process = backend, process
        self.directory, self.socket_path = directory, directory / "mpv.sock"
        self.current = request
        self.tracker = _ProgressState(request.media_path, request.on_progress or (lambda *_args: None))
        self.connect_timeout, self.command_timeout = connect_timeout, command_timeout
        self.actions: queue.Queue[tuple[_PlaybackRequest, int]] = queue.Queue()
        self.finished = threading.Event()
        self.stopping = threading.Event()
        self.connection: socket.socket | None = None
        self.buffer = b""
        self.request_id = 0
        self.responses: dict[int, dict[str, object]] = {}
        self.active_path: Path | None = None
        self.state = "none"
        self.position_ms: int | None = None
        self.duration_ms: int | None = None
        self.paused = False
        self.switching = False
        self.thread = threading.Thread(target=self._run, daemon=True,
                                       name="seru-celluloid-session")

    def start(self) -> None:
        self.thread.start()

    def is_alive(self) -> bool:
        return not self.finished.is_set() and self.process.poll() is None

    def submit(self, request: _PlaybackRequest, resume_ms: int) -> None:
        self.actions.put((request, max(0, int(resume_ms))))

    def detach(self) -> None:
        self.stopping.set()

    def _publish(self, *, state: str | None = None, request: _PlaybackRequest | None = None,
                 position_ms: int | None | object = ..., duration_ms: int | None | object = ...) -> None:
        if state is not None:
            self.state = state
        if request is not None:
            self.current = request
        if position_ms is not ...:
            self.position_ms = position_ms  # type: ignore[assignment]
        if duration_ms is not ...:
            self.duration_ms = duration_ms  # type: ignore[assignment]
        self.backend._publish(self, PlaybackSnapshot(
            self.state, self.current.media_path, self.current.title_ref, self.current.episode_ref,
            self.position_ms, self.duration_ms,
        ))

    def _send(self, command: list[object]) -> int:
        if self.connection is None:
            raise _IpcFailure("Celluloid IPC is not connected")
        self.request_id += 1
        request_id = self.request_id
        message = json.dumps({"command": command, "request_id": request_id}) + "\n"
        try:
            self.connection.sendall(message.encode("utf-8"))
        except OSError as error:
            raise _IpcFailure(str(error)) from error
        return request_id

    def _read_once(self) -> bool:
        if self.connection is None:
            return False
        try:
            chunk = self.connection.recv(65536)
        except socket.timeout:
            return True
        except OSError as error:
            raise _IpcFailure(str(error)) from error
        if not chunk:
            return False
        self.buffer += chunk
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            if not line:
                continue
            try:
                message = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                logger.warning("Ignoring invalid Celluloid IPC message")
                continue
            if isinstance(message, dict):
                self._handle_message(message)
        if len(self.buffer) > 1024 * 1024:
            raise _IpcFailure("Celluloid IPC message too large")
        return True

    def _command(self, command: list[object]) -> dict[str, object]:
        request_id = self._send(command)
        deadline = time.monotonic() + self.command_timeout
        while time.monotonic() < deadline:
            response = self.responses.pop(request_id, None)
            if response is not None:
                if response.get("error") != "success":
                    raise _IpcFailure(f"Celluloid rejected {command[0]}: {response.get('error')}")
                return response
            if self.process.poll() is not None:
                raise _IpcFailure("Celluloid exited while handling an IPC command")
            if not self._read_once():
                raise _IpcFailure("Celluloid IPC socket closed")
        raise _IpcFailure(f"Celluloid did not answer {command[0]} before timeout")

    def _connect(self) -> None:
        if self.backend._socket_connector is not None:
            try:
                self.connection = self.backend._socket_connector(self.socket_path)
                self.connection.settimeout(0.2)
            except OSError as error:
                raise _IpcFailure(str(error)) from error
            for number, name in enumerate(("path", "time-pos", "duration", "pause"), 1):
                self._command(["observe_property", number, name])
            return
        deadline = time.monotonic() + self.connect_timeout
        while time.monotonic() < deadline and self.process.poll() is None:
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                connection.connect(str(self.socket_path))
                connection.settimeout(0.2)
                self.connection = connection
                break
            except OSError:
                connection.close()
                time.sleep(0.1)
        if self.connection is None:
            raise _IpcFailure("Could not connect to Celluloid to control playback.")
        for number, name in enumerate(("path", "time-pos", "duration", "pause"), 1):
            self._command(["observe_property", number, name])

    def _path_matches(self, path: Path | None, request: _PlaybackRequest | None = None) -> bool:
        if path is None:
            return False
        expected = request or self.current
        try:
            return path.resolve() == expected.media_path.resolve()
        except (OSError, ValueError):
            return False

    @staticmethod
    def _media_path(value: object) -> Path | None:
        if not isinstance(value, str):
            return None
        try:
            return Path(value).resolve()
        except (OSError, ValueError):
            return None

    def _handle_message(self, message: dict[str, object]) -> None:
        request_id = message.get("request_id")
        if isinstance(request_id, int):
            self.responses[request_id] = message
            return
        event = message.get("event")
        if event == "property-change":
            self._property_changed(message)
        elif event == "file-loaded":
            if self._path_matches(self.active_path):
                self._publish(state="paused" if self.paused else "playing")
        elif event == "end-file":
            if not self._path_matches(self.active_path):
                return
            reason = message.get("reason")
            completed = reason == "eof"
            self.tracker.event(message)
            if completed or (reason in {"stop", "quit"} and not self.switching):
                self._publish(state="ended")

    def _property_changed(self, message: dict[str, object]) -> None:
        name, value = message.get("name"), message.get("data")
        if name == "path":
            self.active_path = self._media_path(value)
            self.tracker.event(message)
            if self._path_matches(self.active_path):
                self.position_ms, self.duration_ms = self.tracker.position, self.tracker.duration
                self._publish(position_ms=self.position_ms, duration_ms=self.duration_ms)
            elif value is None and not self.switching:
                self._publish(state="ended", position_ms=self.tracker.position,
                              duration_ms=self.tracker.duration)
            return
        if not self._path_matches(self.active_path):
            return
        self.tracker.event(message)
        if name == "time-pos":
            self.position_ms = self.tracker.position
            self._publish(position_ms=self.position_ms)
        elif name == "duration":
            self.duration_ms = self.tracker.duration
            self._publish(duration_ms=self.duration_ms)
        elif name == "pause" and isinstance(value, bool):
            self.paused = value
            if value or self.state != "ended":
                self._publish(state="paused" if value else "playing")

    def _capture_current(self) -> None:
        if not self._path_matches(self.active_path):
            return
        try:
            path = self._media_path(self._command(["get_property", "path"]).get("data"))
            position = self._command(["get_property", "time-pos"]).get("data")
            duration = self._command(["get_property", "duration"]).get("data")
        except _IpcFailure:
            raise
        if not self._path_matches(path):
            return
        if isinstance(position, (int, float)) and not isinstance(position, bool):
            self.tracker.event({"event": "property-change", "name": "time-pos", "data": position})
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            self.tracker.event({"event": "property-change", "name": "duration", "data": duration})
        self.position_ms, self.duration_ms = self.tracker.position, self.tracker.duration
        self.tracker.flush(force=True)
        self._publish(position_ms=self.position_ms, duration_ms=self.duration_ms)

    def _replace(self, request: _PlaybackRequest, resume_ms: int) -> None:
        same_file = self._path_matches(self.active_path, request)
        if same_file and not request.restart and (resume_ms > 0 or self.paused):
            self._capture_current()
            self.current = request
            self.tracker.callback = request.on_progress or (lambda *_args: None)
            self._publish(request=request)
            paused = self._command(["get_property", "pause"]).get("data") is True
            self.backend._raise_window(request.on_error)
            if paused:
                self._command(["set_property", "pause", False])
            return

        if self._path_matches(self.active_path):
            self._capture_current()
        self.switching = True
        self.current = request
        self.tracker = _ProgressState(request.media_path, request.on_progress or (lambda *_args: None))
        self.position_ms = self.duration_ms = None
        self._publish(state="none", request=request, position_ms=None, duration_ms=None)
        start = f"start={max(0, resume_ms) / 1000:.3f}"
        self._command(["loadfile", str(request.media_path), "replace", -1, start])
        self.switching = False
        # A replacement always begins playing, even if the previous item was paused.
        if self._command(["get_property", "pause"]).get("data") is True:
            self._command(["set_property", "pause", False])

    def _handle_action(self, request: _PlaybackRequest, resume_ms: int) -> None:
        try:
            self._replace(request, resume_ms)
        except _IpcFailure as error:
            self.backend._ipc_failed(self, request, resume_ms, str(error))
            self.stopping.set()

    def _run(self) -> None:
        try:
            self._connect()
            while not self.stopping.is_set():
                if self.process.poll() is not None:
                    break
                if self.stopping.is_set():
                    break
                try:
                    request, resume_ms = self.actions.get_nowait()
                except queue.Empty:
                    request = None
                if request is not None:
                    if self.stopping.is_set():
                        break
                    self._handle_action(request, resume_ms)
                    continue
                if not self._read_once():
                    break
                self.tracker.flush()
        except _IpcFailure as error:
            self.backend._report_error(self.current, str(error))
        finally:
            try:
                if self.connection is not None and self.process.poll() is None:
                    # The socket may still be usable after the process was asked to close.
                    try:
                        self._capture_current()
                    except _IpcFailure:
                        pass
                self.tracker.flush(force=True)
            except Exception:
                logger.exception("Could not flush the last Celluloid position")
            if self.connection is not None:
                self.connection.close()
            shutil.rmtree(self.directory, ignore_errors=True)
            self._publish(state="ended", position_ms=self.tracker.position,
                          duration_ms=self.tracker.duration)
            self.finished.set()
            self.backend._worker_finished(self)

class CelluloidBackend:
    """Own one monitored Celluloid session and load later files over mpv IPC."""

    # Its worker flushes the old callback before replacing it with the next request.
    serializes_progress_callbacks = True

    def __init__(self, *, dispatch: Callable[[Callable[[], object]], object] | None = None,
                 on_state: Callable[[PlaybackSnapshot], None] | None = None,
                 process_factory: Callable[..., subprocess.Popen[object]] | None = None,
                 socket_connector: Callable[[Path], socket.socket] | None = None,
                 directory_factory: Callable[[], Path] | None = None,
                 raise_player: Callable[[], object] | None = None,
                 connect_timeout: float = 10.0, command_timeout: float = 3.0):
        self._lock = threading.RLock()
        self._worker: _SessionWorker | None = None
        self._snapshot = PlaybackSnapshot()
        self._dispatch = dispatch or (lambda callback: callback())
        self._on_state = on_state
        self._process_factory = process_factory or subprocess.Popen
        self._socket_connector = socket_connector
        self._directory_factory = directory_factory or (
            lambda: Path(tempfile.mkdtemp(prefix="seru-player-")))
        self._raise_player = raise_player or (lambda: self._process_factory(["celluloid"]))
        self._connect_timeout, self._command_timeout = connect_timeout, command_timeout
        self._shutdown_callbacks: list[Callable[[], object]] = []

    @property
    def snapshot(self) -> PlaybackSnapshot:
        with self._lock:
            return self._snapshot

    @property
    def has_session(self) -> bool:
        with self._lock:
            return self._worker is not None and not self._worker.finished.is_set()

    def _publish(self, worker: _SessionWorker, snapshot: PlaybackSnapshot) -> None:
        with self._lock:
            if self._worker is not worker:
                return
            previous = self._snapshot
            self._snapshot = snapshot
            notify = (previous.state != snapshot.state
                      or previous.media_path != snapshot.media_path
                      or previous.title_ref != snapshot.title_ref
                      or previous.episode_ref != snapshot.episode_ref)
            callback = self._on_state if notify else None
        if callback is not None:
            self._dispatch(lambda: callback(snapshot))

    def _start(self, request: _PlaybackRequest, resume_ms: int) -> subprocess.Popen[object]:
        directory = self._directory_factory()
        socket_path = directory / "mpv.sock"
        arguments = ["celluloid", "--no-existing-session", f"--mpv-input-ipc-server={socket_path}"]
        if request.restart or resume_ms > 0:
            arguments.append(f"--mpv-start={int(resume_ms) / 1000:.3f}")
        arguments.append(str(request.media_path))
        try:
            process = self._process_factory(arguments)
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        worker = _SessionWorker(self, process, directory, request,
                                connect_timeout=self._connect_timeout,
                                command_timeout=self._command_timeout)
        with self._lock:
            self._worker = worker
            self._snapshot = PlaybackSnapshot("none", request.media_path,
                                              request.title_ref, request.episode_ref)
        worker.start()
        return process

    def launch(self, media_path: Path, *, resume_ms: int = 0,
               on_progress: ProgressCallback | None = None,
               on_error: ErrorCallback | None = None,
               title_ref: object | None = None,
               episode_ref: object | None = None, restart: bool = False) -> subprocess.Popen[object] | None:
        if restart:
            resume_ms = 0
        request = _PlaybackRequest(Path(media_path), title_ref, episode_ref, on_progress, on_error, restart)
        with self._lock:
            worker = self._worker
            if worker is not None and worker.is_alive():
                worker.submit(request, resume_ms)
                return worker.process
            return self._start(request, resume_ms)

    def _raise_window(self, on_error: ErrorCallback | None) -> None:
        try:
            self._raise_player()
        except OSError as error:
            if on_error:
                on_error(f"Could not raise Celluloid: {error}")

    def _ipc_failed(self, worker: _SessionWorker, request: _PlaybackRequest,
                    resume_ms: int, message: str) -> None:
        self._report_error(request, f"Celluloid control failed; opening a fresh session: {message}")
        with self._lock:
            if (self._worker is not worker or worker.stopping.is_set()
                    or self._shutdown_callbacks):
                return
            try:
                self._start(request, resume_ms)
            except OSError as error:
                self._report_error(request, f"Could not start Celluloid: {error}")

    def _worker_finished(self, worker: _SessionWorker) -> None:
        with self._lock:
            if self._worker is worker:
                self._worker = None
                callbacks, self._shutdown_callbacks = self._shutdown_callbacks, []
            else:
                callbacks = []
        for callback in callbacks:
            self._dispatch(callback)

    def _report_error(self, request: _PlaybackRequest, message: str) -> None:
        logger.warning("Celluloid playback error: %s", message)
        if request.on_error:
            self._dispatch(lambda: request.on_error(message))

    def shutdown(self, on_done: Callable[[], object] | None = None) -> None:
        """Flush and detach monitoring while leaving Celluloid as an external player."""
        with self._lock:
            worker = self._worker
            active = worker is not None and not worker.finished.is_set()
            if active and on_done is not None:
                self._shutdown_callbacks.append(on_done)
        if active and worker is not None:
            worker.detach()
        elif on_done is not None:
            self._dispatch(on_done)
