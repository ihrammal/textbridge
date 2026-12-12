"""A persistent client for the offline PaddleOCR worker.

The worker is the bundled Python in runtime/paddle. It reads one JSON request per line on stdin
and writes one JSON answer per line on stdout, so the expensive model load happens once per job.
If the worker crashes, the next request starts a new one. Cancelling a request stops the worker,
because a half-read answer would otherwise be paired with the next request.

No document text or image is ever written to a log by this module.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
from pathlib import Path
from typing import Optional

from ..paths import paddle_folder, paddle_python
from .cancellation import CancellationToken, OperationCancelled
from .ocr_types import OcrPageResult
from ..i18n import tr

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_END = object()


class OcrEngineError(RuntimeError):
    """The OCR engine could not be started or failed on one page."""


class PaddleEngine:
    """Runs the bundled PaddleOCR worker and keeps it warm between pages."""

    def __init__(self, python: Optional[Path] = None, worker: Optional[Path] = None,
                 startup_timeout: float = 300.0, request_timeout: float = 180.0) -> None:
        folder = paddle_folder()
        self.python = Path(python) if python else paddle_python()
        self.worker = Path(worker) if worker else folder / "worker.py"
        self.cwd = folder
        self.startup_timeout = startup_timeout
        self.request_timeout = request_timeout
        self._process: Optional[subprocess.Popen] = None
        self._lines: "queue.Queue[object]" = queue.Queue()
        self._reader: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._first_request = True

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        with self._lock:
            self._start_locked()

    def _start_locked(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        if not self.python.is_file():
            raise OcrEngineError(tr("The offline OCR engine is missing. Reinstall TextBridge with its OCR "
                                    "components, then try again."))
        if not self.worker.is_file():
            raise OcrEngineError(tr("The offline OCR worker file is missing. Reinstall TextBridge."))
        env = os.environ.copy()
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        # Keep the OCR cache in the Alpha's own local folder, apart from the published app.
        from ..paths import local_data_dir
        env["TEXTBRIDGE_OCR_CACHE"] = str(local_data_dir() / "OcrCache")
        try:
            self._process = subprocess.Popen(
                [str(self.python), str(self.worker)],
                cwd=str(self.cwd),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                creationflags=_NO_WINDOW,
            )
        except OSError as error:
            self._process = None
            raise OcrEngineError(tr("The offline OCR engine could not start. Reinstall TextBridge and try "
                                    "again.")) from error
        self._lines = queue.Queue()
        self._reader = threading.Thread(target=self._read_lines, name="TextBridgeOcrReader", daemon=True)
        self._reader.start()
        self._first_request = True

    def _read_lines(self) -> None:
        process = self._process
        if process is None or process.stdout is None:
            self._lines.put(_END)
            return
        try:
            for line in process.stdout:
                if line.strip():
                    self._lines.put(line)
        except Exception:
            pass
        finally:
            self._lines.put(_END)

    def _terminate(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        try:
            if process.stdin:
                process.stdin.close()
        except Exception:
            pass
        try:
            process.terminate()
        except Exception:
            pass
        try:
            process.wait(timeout=5)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass
        self._first_request = True

    def close(self) -> None:
        with self._lock:
            self._terminate()

    def __enter__(self) -> "PaddleEngine":
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # ------------------------------------------------------------------ requests

    def recognize(self, image: Path, languages: str = "ara+eng+fra", rotate: bool = False,
                  preserve_layout: bool = False, token: Optional[CancellationToken] = None,
                  timeout: Optional[float] = None) -> OcrPageResult:
        """Recognizes one page image and returns its text, lines and word boxes."""
        with self._lock:
            self._start_locked()
            assert self._process is not None and self._process.stdin is not None
            request = {
                "image": str(Path(image).resolve()),
                "languages": languages,
                "rotate": bool(rotate),
                "preserveLayout": bool(preserve_layout),
            }
            limit = self.startup_timeout if self._first_request else (timeout or self.request_timeout)
            self._first_request = False
            try:
                self._process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
                self._process.stdin.flush()
            except (OSError, ValueError) as error:
                self._terminate()
                raise OcrEngineError(tr("The offline OCR engine stopped unexpectedly. Try the page again.")) from error
            line = self._wait_for_line(limit, token)
        if token is not None:
            token.raise_if_cancelled()
        try:
            answer = json.loads(line)
        except ValueError as error:
            self._terminate()
            raise OcrEngineError(tr("The offline OCR engine returned an unreadable answer. Try again.")) from error
        if not answer.get("ok"):
            message = str(answer.get("error") or tr("The offline OCR engine reported an error."))
            raise OcrEngineError(message)
        result = answer.get("result") or {}
        return OcrPageResult.from_dict(result)

    def _wait_for_line(self, timeout: float, token: Optional[CancellationToken]) -> str:
        elapsed = 0.0
        step = 0.25
        while True:
            if token is not None and token.is_cancelled:
                # A result already on its way would be paired with the next request, so stop the worker.
                self._terminate()
                raise OperationCancelled()
            try:
                item = self._lines.get(timeout=step)
            except queue.Empty:
                elapsed += step
                if elapsed >= timeout:
                    self._terminate()
                    raise OcrEngineError(tr("The OCR engine did not answer in time. The page was stopped. "
                                            "Try again, or close other programs to free memory."))
                continue
            if item is _END:
                self._terminate()
                raise OcrEngineError(tr("The offline OCR engine stopped unexpectedly. Try again."))
            return str(item)
