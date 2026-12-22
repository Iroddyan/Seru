"""A single Celluloid window switches items through its private mpv socket."""
from __future__ import annotations

import json
import queue
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Callable

from seru.media.player import CelluloidBackend


class FakeProcess:
    def __init__(self) -> None:
        self.returncode: int | None = None

    def poll(self) -> int | None:
        return self.returncode

    def exit(self) -> None:
        self.returncode = 0


class FakeIpcSocket:
    def __init__(self, server: "FakeCelluloid") -> None:
        self.server = server
        self.timeout = 0.2

    def settimeout(self, timeout: float) -> None:
        self.timeout = timeout

    def sendall(self, payload: bytes) -> None:
        for line in payload.splitlines():
            if line:
                self.server._handle(json.loads(line))

    def recv(self, _size: int) -> bytes:
        try:
            message = self.server.outgoing.get(timeout=self.timeout)
        except queue.Empty as error:
            raise socket.timeout() from error
        return b"" if message is None else message

    def close(self) -> None:
        self.server.disconnect()


class FakeCelluloid:
    def __init__(self, socket_path: Path, initial_path: Path) -> None:
        self.socket_path = socket_path
        self.process = FakeProcess()
        self.properties: dict[str, Any] = {
            "path": str(initial_path.resolve()), "time-pos": 12.0,
            "duration": 100.0, "pause": False,
        }
        self.commands: list[list[Any]] = []
        self.loadfiles: list[list[Any]] = []
        self.fail_load = False
        self.outgoing: queue.Queue[bytes | None] = queue.Queue()
        self._closed = threading.Event()
        self.client = FakeIpcSocket(self)

    def _write(self, payload: dict[str, Any]) -> None:
        if self._closed.is_set():
            return
        self.outgoing.put((json.dumps(payload) + "\n").encode())

    def _event(self, name: str, value: Any) -> None:
        self._write({"event": "property-change", "name": name, "data": value})

    def set_properties(self, **properties: Any) -> None:
        self.properties.update(properties)
        for name, value in properties.items():
            self._event(name, value)

    def end_file(self, reason: str) -> None:
        self._write({"event": "end-file", "reason": reason})

    def close_socket(self) -> None:
        self.process.exit()
        self.disconnect()

    def disconnect(self) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        self.outgoing.put(None)

    def _handle(self, message: dict[str, Any]) -> None:
        command = message["command"]
        self.commands.append(command)
        name, *args = command
        response: dict[str, Any] = {"request_id": message["request_id"], "error": "success"}
        if name == "observe_property":
            self._event(args[1], self.properties.get(args[1]))
        elif name == "get_property":
            response["data"] = self.properties.get(args[0])
        elif name == "set_property":
            self.properties[args[0]] = args[1]
            self._event(args[0], args[1])
        elif name == "loadfile":
            self.loadfiles.append(command)
            if self.fail_load:
                response["error"] = "command-unavailable"
                self._write(response)
                return
            options = args[3:] if len(args) > 3 else []
            start = next((float(value.split("=", 1)[1]) for value in options
                          if isinstance(value, str) and value.startswith("start=")), 0.0)
            self.properties.update({"path": str(Path(args[0]).resolve()), "time-pos": start,
                                    "duration": 200.0, "pause": False})
            self._write({"event": "end-file", "reason": "stop"})
            for prop in ("path", "time-pos", "duration", "pause"):
                self._event(prop, self.properties[prop])
            self._write({"event": "file-loaded"})
        self._write(response)


class CelluloidSessionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="seru-session-test-")
        self.root = Path(self.temp.name)
        self.servers: list[FakeCelluloid] = []
        self.directories: list[Path] = []

        def directory_factory() -> Path:
            path = self.root / f"session-{len(self.directories) + 1}"
            path.mkdir()
            self.directories.append(path)
            return path

        def process_factory(arguments: list[str]) -> FakeProcess:
            socket_path = Path(arguments[2].split("=", 1)[1])
            server = FakeCelluloid(socket_path, Path(arguments[-1]))
            self.servers.append(server)
            return server.process

        def socket_connector(_path: Path) -> socket.socket:
            client = self.servers[-1].client
            self.servers[-1].client = None  # type: ignore[assignment]
            return client

        self.scheduled: queue.Queue[Callable[[], object]] = queue.Queue()
        self.state_threads: list[tuple[int, str]] = []
        self.backend = CelluloidBackend(
            process_factory=process_factory,
            socket_connector=socket_connector,
            directory_factory=directory_factory,
            dispatch=lambda callback: self.scheduled.put(callback),
            on_state=lambda snapshot: self.state_threads.append(
                (threading.get_ident(), snapshot.state)),
            raise_player=lambda: None,
            connect_timeout=2,
            command_timeout=1,
        )

    def tearDown(self) -> None:
        # A playing snapshot can precede the final IPC reply. Closing the socket
        # first would turn that pending command into a request for a new session.
        session_count = len(self.servers)
        finished = threading.Event()
        self.backend.shutdown(on_done=finished.set)
        try:
            deadline = time.monotonic() + 3
            while not finished.is_set() and time.monotonic() < deadline:
                try:
                    self.scheduled.get(timeout=0.05)()
                except queue.Empty:
                    pass
            self.assertTrue(finished.is_set(), "Celluloid monitoring did not detach")
            self.assertFalse(self.backend.has_session)
            self.assertEqual(len(self.servers), session_count)
            # A previous worker can still be finishing after an IPC fallback.
            self.wait_for(lambda: all(not path.exists() for path in self.directories))
        finally:
            for server in self.servers:
                server.close_socket()
            self.temp.cleanup()

    def wait_for(self, condition, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.01)
        self.fail("condition did not become true before timeout")

    def wait_snapshot(self, state: str, path: Path | None = None) -> None:
        self.wait_for(lambda: self.backend.snapshot.state == state
                      and (path is None or self.backend.snapshot.media_path == path))

    def test_switch_flushes_old_item_then_tracks_new_item_in_same_process(self) -> None:
        first = self.root / "episode-a.mkv"
        second = self.root / "episode-b.mkv"
        saved_a: list[tuple[int, int | None, bool]] = []
        saved_b: list[tuple[int, int | None, bool]] = []
        main_thread = threading.get_ident()

        process = self.backend.launch(first, on_progress=lambda *row: saved_a.append(row),
                                      title_ref=("anime", "show"), episode_ref=1)
        self.wait_snapshot("playing", first)
        server = self.servers[0]
        server.set_properties(**{"time-pos": 52.75, "duration": 100.0})
        self.backend.launch(second, resume_ms=2000,
                            on_progress=lambda *row: saved_b.append(row),
                            title_ref=("anime", "show"), episode_ref=2)
        self.wait_snapshot("playing", second)
        self.assertEqual(self.backend.snapshot.title_ref, ("anime", "show"))
        self.assertEqual(self.backend.snapshot.episode_ref, 2)

        self.assertIs(process, server.process)
        self.assertEqual(len(self.servers), 1)
        self.assertEqual(saved_a[-1], (52750, 100000, False))
        self.assertEqual(server.loadfiles[0][1:3], [str(second), "replace"])
        self.assertIn("start=2.000", server.loadfiles[0])

        server.set_properties(**{"time-pos": 3.0, "duration": 200.0})
        server.end_file("stop")
        self.wait_snapshot("ended", second)
        self.assertIn((3000, 200000, False), saved_b)
        self.assertFalse(any(completed for _position, _duration, completed in saved_b))

        third = self.root / "episode-c.mkv"
        saved_c: list[tuple[int, int | None, bool]] = []
        self.backend.launch(third, on_progress=lambda *row: saved_c.append(row),
                            title_ref=("anime", "show"), episode_ref=3)
        self.wait_snapshot("playing", third)
        server.set_properties(**{"time-pos": 199.0, "duration": 200.0})
        server.end_file("eof")
        self.wait_snapshot("ended", third)
        self.assertEqual(saved_c[-1], (199000, 200000, True))

        # Worker state notifications are marshalled through the injected dispatcher.
        callbacks = []
        while not self.scheduled.empty():
            callbacks.append(self.scheduled.get_nowait())
        self.assertTrue(callbacks)
        for callback in callbacks:
            callback()
        self.assertTrue(self.state_threads)
        self.assertTrue(all(thread_id == main_thread for thread_id, _state in self.state_threads))

    def test_resume_of_paused_current_item_raises_and_unpauses_without_reload(self) -> None:
        item = self.root / "episode.mkv"
        saved: list[tuple[int, int | None, bool]] = []
        raised: list[bool] = []
        self.backend._raise_player = lambda: raised.append(True)
        self.backend.launch(item, on_progress=lambda *row: saved.append(row),
                            title_ref=("anime", "show"), episode_ref=1)
        self.wait_snapshot("playing", item)
        server = self.servers[0]
        server.set_properties(**{"time-pos": 25.0, "duration": 100.0, "pause": True})
        self.wait_snapshot("paused", item)

        self.backend.launch(item, resume_ms=25000, on_progress=lambda *row: saved.append(row),
                            title_ref=("anime", "show"), episode_ref=1)
        self.wait_snapshot("playing", item)
        self.assertEqual(len(self.servers), 1)
        self.assertEqual(server.loadfiles, [])
        self.assertTrue(raised)
        self.assertIn((25000, 100000, False), saved)
        self.assertIn(["set_property", "pause", False], server.commands)

    def test_resume_of_paused_item_at_zero_unpauses_without_reloading(self) -> None:
        item = self.root / "episode-at-start.mkv"
        self.backend.launch(item, title_ref=("anime", "show"), episode_ref=1)
        self.wait_snapshot("playing", item)
        server = self.servers[0]
        server.set_properties(**{"time-pos": 0.0, "pause": True})
        self.wait_snapshot("paused", item)

        self.backend.launch(item, resume_ms=0, title_ref=("anime", "show"), episode_ref=1)
        self.wait_snapshot("playing", item)
        self.assertEqual(len(self.servers), 1)
        self.assertEqual(server.loadfiles, [])
        self.assertIn(["set_property", "pause", False], server.commands)

    def test_explicit_start_over_reloads_even_when_paused(self) -> None:
        item = self.root / "paused.mkv"
        self.backend.launch(item, title_ref=("anime", "show"), episode_ref=1)
        self.wait_snapshot("playing", item)
        server = self.servers[0]
        server.set_properties(**{"time-pos": 45.0, "pause": True})
        self.wait_snapshot("paused", item)
        self.backend.launch(item, resume_ms=45000, restart=True, title_ref=("anime", "show"), episode_ref=1)
        self.wait_for(lambda: bool(server.loadfiles))
        self.wait_snapshot("playing", item)
        self.assertEqual(len(self.servers), 1)
        self.assertIn("start=0.000", server.loadfiles[0])
        self.assertEqual(server.properties["time-pos"], 0.0)
        self.assertFalse(server.properties["pause"])

    def test_process_exit_flushes_last_position_and_next_launch_is_fresh(self) -> None:
        first, second = self.root / "first.mkv", self.root / "second.mkv"
        saved: list[tuple[int, int | None, bool]] = []
        self.backend.launch(first, on_progress=lambda *row: saved.append(row))
        self.wait_snapshot("playing", first)
        self.servers[0].set_properties(**{"time-pos": 44.5, "duration": 90.0})
        self.wait_for(lambda: self.backend.snapshot.position_ms == 44500
                      and self.backend.snapshot.duration_ms == 90000)
        self.servers[0].close_socket()
        self.wait_for(lambda: not self.backend.has_session)
        self.assertEqual(self.backend.snapshot.state, "ended")
        self.assertIn((44500, 90000, False), saved)

        self.backend.launch(second, on_progress=lambda *_row: None)
        self.wait_snapshot("playing", second)
        self.assertEqual(len(self.servers), 2)

    def test_ipc_load_failure_falls_back_to_a_fresh_celluloid_session(self) -> None:
        first, second = self.root / "first.mkv", self.root / "second.mkv"
        errors: list[str] = []
        self.backend.launch(first, on_progress=lambda *_row: None)
        self.wait_snapshot("playing", first)
        self.servers[0].fail_load = True

        self.backend.launch(second, resume_ms=5000, on_progress=lambda *_row: None,
                            on_error=errors.append)
        self.wait_for(lambda: len(self.servers) == 2)
        self.wait_snapshot("playing", second)
        self.assertEqual(self.servers[0].loadfiles[0][1], str(second))
        self.assertEqual(self.servers[1].properties["path"], str(second.resolve()))

        while not self.scheduled.empty():
            self.scheduled.get_nowait()()
        self.assertTrue(any("opening a fresh session" in message for message in errors))


if __name__ == "__main__":
    unittest.main()
