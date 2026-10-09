"""Optional compound segmentation.

The checker calls this only for a word the lexicon did not recognize, and
only when SANSKRIT_LLM=1. A split is a review note. It is never an error,
and it is never written over a suggestion the grammar engine already made.

The model runs in the llm-experiments interpreter, which already has the
checkpoint. This process does not import torch. If the worker is missing
or too slow, split_words returns nothing and the check result is unchanged.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
from pathlib import Path

_LLM_DIR = Path(__file__).resolve().parents[2] / "llm-experiments"
_WORKER = _LLM_DIR / "segment_worker.py"
_PYTHON = _LLM_DIR / "venv" / "Scripts" / "python.exe"

_LOAD_TIMEOUT_S = 180
_REQUEST_TIMEOUT_S = 60


def segmenter_requested() -> bool:
    return os.environ.get("SANSKRIT_LLM", "").strip().lower() in {"1", "true", "yes", "on"}


class SegmentProposer:
    def __init__(self) -> None:
        self._requested = segmenter_requested()
        self._failed = False
        self._proc: subprocess.Popen | None = None
        self._lines: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._next_id = 0

    @property
    def enabled(self) -> bool:
        return self._requested and not self._failed

    def split_words(self, iast_words: list[str]) -> list[list[str] | None]:
        """One split list per input word, or None where the model gave nothing."""
        if not self.enabled or not iast_words:
            return [None] * len(iast_words)
        # Loading the model inside the check takes a minute. If it is not
        # already running, leave the fast result in place.
        if self._proc is None or self._proc.poll() is not None:
            return [None] * len(iast_words)
        with self._lock:
            if not self._ensure_worker():
                return [None] * len(iast_words)
            self._next_id += 1
            req_id = self._next_id
            assert self._proc is not None and self._proc.stdin is not None
            try:
                self._proc.stdin.write(
                    json.dumps({"id": req_id, "texts": iast_words}, ensure_ascii=False) + "\n"
                )
                self._proc.stdin.flush()
            except Exception:
                self._fail()
                return [None] * len(iast_words)
            try:
                line = self._lines.get(timeout=_REQUEST_TIMEOUT_S)
            except queue.Empty:
                self._fail()
                return [None] * len(iast_words)
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            return [None] * len(iast_words)
        if payload.get("error") or payload.get("id") != req_id:
            return [None] * len(iast_words)
        splits = payload.get("splits") or []
        out: list[list[str] | None] = []
        for i in range(len(iast_words)):
            parts = splits[i] if i < len(splits) else None
            out.append(parts if isinstance(parts, list) and parts else None)
        return out

    def _ensure_worker(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        if not _PYTHON.is_file() or not _WORKER.is_file():
            self._failed = True
            return False
        try:
            self._proc = subprocess.Popen(
                [str(_PYTHON), "-u", str(_WORKER)],
                cwd=str(_LLM_DIR),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        except Exception:
            self._fail()
            return False
        threading.Thread(target=self._pump, daemon=True).start()
        try:
            ready = self._lines.get(timeout=_LOAD_TIMEOUT_S)
        except queue.Empty:
            self._fail()
            return False
        if ready.strip() != "READY":
            self._fail()
            return False
        return True

    def _pump(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            self._lines.put(line)

    def _fail(self) -> None:
        self._failed = True
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            proc.kill()
