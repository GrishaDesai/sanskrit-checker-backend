"""Whole-sentence scholar pass.

Runs only when SANSKRIT_LLM=1. Qwen reads the printed sentence and returns
findings. This process does not import torch. If the worker cannot load,
review returns nothing and the check result is unchanged.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
from pathlib import Path

from app.segment_proposer import segmenter_requested

_LLM_DIR = Path(__file__).resolve().parents[2] / "llm-experiments"
_WORKER = _LLM_DIR / "scholar_worker.py"
_PYTHON = _LLM_DIR / "venv" / "Scripts" / "python.exe"

# A direct download of the weight file lands here. Hugging Face's own client
# was stalling before the first byte, so the file is fetched beside the cache
# and linked in once it is complete.
_WEIGHT_BYTES = 3087467144
_WEIGHT_HASH = "dd924a11b4c220f385b51ffa522daea7c9f3d850e31b162bb5661df483c6d3ee"
_WEIGHT_COMMIT = "989aa7980e4cf806f80c7fef2b1adb7bc71aa306"

# The weight file is about 3 GB. On a slow link the download itself is the wait,
# so the loader is allowed several hours. A check does not block on this.
_LOAD_TIMEOUT_S = 6 * 60 * 60
_REQUEST_TIMEOUT_S = 180


def _link_finished_weights() -> None:
    """Point the model cache at a finished weight file, if one is already here."""
    root = Path.home() / ".cache" / "huggingface" / "hub" / "models--Qwen--Qwen2.5-1.5B-Instruct"
    blob = root / "blobs" / _WEIGHT_HASH
    part = root / "blobs" / f"{_WEIGHT_HASH}.part"
    snap = root / "snapshots" / _WEIGHT_COMMIT / "model.safetensors"
    if part.is_file() and part.stat().st_size >= _WEIGHT_BYTES and not blob.is_file():
        part.replace(blob)
    if blob.is_file() and blob.stat().st_size >= _WEIGHT_BYTES and not snap.exists():
        snap.parent.mkdir(parents=True, exist_ok=True)
        os.link(blob, snap)


class ScholarProposer:
    def __init__(self) -> None:
        self._requested = segmenter_requested()
        self._failed = False
        self._ready = False
        self._status = "off"
        self._error = ""
        self._proc: subprocess.Popen | None = None
        self._lines: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._next_id = 0
        self._boot_started = False
        self._log = None

    @property
    def enabled(self) -> bool:
        return self._requested and not self._failed

    @property
    def status(self) -> str:
        """off, loading, ready, or failed. A check never waits on loading."""
        return self._status

    def start(self) -> None:
        """Load Qwen in the background. The first check does not pay for it."""
        if not self._requested or self._boot_started:
            return
        self._boot_started = True
        self._status = "loading"
        threading.Thread(target=self._ensure_worker, name="scholar-boot", daemon=True).start()

    def review(self, text: str) -> list[dict]:
        """Findings for the whole sentence, or nothing if Qwen is not ready."""
        if not self._ready or not text.strip():
            return []
        if self._proc is None or self._proc.poll() is not None:
            self._fail()
            return []
        with self._lock:
            if not self._ensure_worker():
                return []
            self._next_id += 1
            req_id = self._next_id
            assert self._proc is not None and self._proc.stdin is not None
            try:
                self._proc.stdin.write(
                    json.dumps({"id": req_id, "text": text}, ensure_ascii=False) + "\n"
                )
                self._proc.stdin.flush()
            except Exception:
                self._fail()
                return []
            try:
                line = self._lines.get(timeout=_REQUEST_TIMEOUT_S)
            except queue.Empty:
                return []
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            return []
        if payload.get("error") or payload.get("id") != req_id:
            return []
        findings = payload.get("findings") or []
        return [item for item in findings if isinstance(item, dict)]

    def _ensure_worker(self) -> bool:
        _link_finished_weights()
        if self._proc is not None and self._proc.poll() is None:
            return True
        if not _PYTHON.is_file() or not _WORKER.is_file():
            self._error = "scholar worker is missing"
            self._fail()
            return False
        env = os.environ.copy()
        env.setdefault("SANSKRIT_QWEN_MODEL", "Qwen/Qwen2.5-1.5B-Instruct")
        # The xet transfer left the weight file at 0 bytes on this machine.
        env["HF_HUB_DISABLE_XET"] = "1"
        env["HF_HUB_DOWNLOAD_TIMEOUT"] = "300"
        env["HF_HUB_ETAG_TIMEOUT"] = "60"
        log_path = _LLM_DIR / "scholar.log"
        try:
            self._log = open(log_path, "a", encoding="utf-8")
            self._proc = subprocess.Popen(
                [str(_PYTHON), "-u", str(_WORKER)],
                cwd=str(_LLM_DIR),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self._log,
                text=True,
                encoding="utf-8",
                bufsize=1,
                env=env,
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
            self._error = ready.strip()[:300]
            self._fail()
            return False
        self._ready = True
        self._status = "ready"
        self._error = ""
        return True

    def _pump(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            self._lines.put(line)

    def _fail(self) -> None:
        self._failed = True
        self._ready = False
        self._status = "failed"
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            proc.kill()
