"""``TerrainSession`` mixin: server process lifecycle (start, stop, context manager). Part of ``app.session.terrain_session`` (split by concern); the class is assembled there."""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from typing import Self

import requests

from ._constants import (
    _MAP2STL_DIR,
    _VENV_PYTHON,
)

logger = logging.getLogger("app.session.terrain_session")


def _kill_tree(proc) -> None:
    """Kill a process and all its children. Accepts Popen or psutil.Process."""
    try:
        import psutil
        parent = proc if isinstance(
            proc, psutil.Process) else psutil.Process(proc.pid)
        for child in parent.children(recursive=True):
            child.kill()
        parent.kill()
    except Exception:  # noqa: BLE001 reason: best-effort process-tree kill during shutdown
        pass


class _LifecycleMixin:
    """Methods of ``TerrainSession``: server process lifecycle (start, stop, context manager)."""

    def _kill_stale_server(self) -> None:
        """Find and kill any existing server on our port."""
        try:
            import psutil
        except ImportError:
            logger.warning("Warning: psutil not installed, cannot kill stale server")
            return
        killed = False
        try:
            for conn in psutil.net_connections():
                if conn.laddr.port == self._port and conn.status == "LISTEN":
                    try:
                        stale = psutil.Process(conn.pid)
                        pid_info = stale.exe()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                    logger.info(f"Killing server on port {self._port} "
                                f"(PID {conn.pid}, {pid_info})")
                    _kill_tree(stale)
                    killed = True
        except psutil.AccessDenied:
            logger.warning("Warning: access denied scanning ports (try running as admin)")
        if killed:
            time.sleep(0.5)

    def _launch_server_process(self, reload: bool = False,
                               visible: bool = False) -> subprocess.Popen:
        """Start uvicorn server subprocess.

        Auto-reload is disabled by default because notebook-driven workflows do
        not need a file watcher, and the extra reloader process is less stable on
        Windows/Jupyter.

        Parameters
        ----------
        visible : bool
            If True, open the server in a new console window so you can
            watch its log output.  On Windows this uses ``CREATE_NEW_CONSOLE``;
            on other platforms ``start_new_session`` is used instead.
        """
        python_exe = str(
            _VENV_PYTHON) if _VENV_PYTHON.exists() else sys.executable
        cmd = [python_exe, "-m", "uvicorn", "app.server.server:app",
               "--host", "127.0.0.1", "--port", str(self._port)]
        if reload:
            cmd.append("--reload")

        if visible:
            # Let output flow to a new console window
            kwargs: dict = {"cwd": str(_MAP2STL_DIR)}
            if sys.platform == "win32":
                kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
            else:
                kwargs["start_new_session"] = True
            return subprocess.Popen(cmd, **kwargs)

        return subprocess.Popen(
            cmd,
            cwd=str(_MAP2STL_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _wait_for_server_ready(self, max_attempts: int = 60) -> bool:
        """Poll server until responsive."""
        for _ in range(max_attempts):
            try:
                requests.get(f"{self._base}/api/regions", timeout=1)
                return True
            except Exception:  # noqa: BLE001 reason: readiness poll; any failure means not ready yet
                time.sleep(0.5)
        return False

    # ================================================================== #
    # ─────────────────────── Server lifecycle ─────────────────────── #
    # ================================================================== #

    def start(self, force_restart: bool = False, reload: bool = False,
              visible: bool = False) -> Self:
        """Launch the uvicorn server and wait until it responds.

        Parameters
        ----------
        force_restart : bool
            If True, kill any existing server on the port and start fresh.
            Use this when you've edited server code and want to guarantee
            the new code is loaded.
        reload : bool
            If True, enable uvicorn's file-watching reloader. Leave this False
            for notebook use; it is mainly useful during active server-side
            development outside Jupyter.
        visible : bool
            If True, open the server in its own console window so you can
            watch the uvicorn log output live.
        """
        if not force_restart and self._wait_for_server_ready(max_attempts=1):
            logger.info(f"Server already running at {self._base}")
            logger.info("  (use s.start(force_restart=True) or s.restart() to force reload)")
            return self

        self._kill_stale_server()
        self._server_proc = self._launch_server_process(
            reload=reload, visible=visible)
        python_exe = str(
            _VENV_PYTHON) if _VENV_PYTHON.exists() else sys.executable
        if self._wait_for_server_ready():
            logger.info(f"Server running (PID {self._server_proc.pid}, python: {python_exe}, reload={reload})")
        else:
            logger.warning("Warning: server may not be ready yet")
        return self

    def restart(self, reload: bool = False,
                visible: bool = False) -> Self:
        """Kill any server on the port and start a fresh one.

        Shorthand for ``s.start(force_restart=True, ...)``.
        Use after editing server-side code to guarantee the new code is loaded.
        """
        return self.start(force_restart=True, reload=reload, visible=visible)

    def stop(self) -> None:
        """Kill the server process and all its children.

        Also kills any server listening on the port even if it wasn't
        started by this session (e.g. leftover from a previous notebook run).
        """
        if self._server_proc is not None:
            _kill_tree(self._server_proc)
            try:
                self._server_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            self._server_proc = None
            logger.info("Server stopped.")
        else:
            # No _server_proc — but there may be a server we adopted on start().
            # Kill whatever is on the port.
            self._kill_stale_server()
            logger.info("Server stopped (external process).")

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_) -> None:
        self.stop()
