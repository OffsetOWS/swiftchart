"""Offline SQLite lock tracer for contention diagnosis; never imported by production code.

Records, per process, how long each connection holds a write reservation (from
BEGIN IMMEDIATE or the first implicit DML transaction to commit/rollback/close),
every ``database is locked`` failure with the time it waited, and any SQLite call
made on the main thread (the asyncio event-loop thread under uvicorn and the bot).

Only SQL statement *shapes* and code sites are logged: no bound values or rows.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import threading
import time

_WRITE = re.compile(r"^\s*(INSERT|UPDATE|DELETE|REPLACE|CREATE|ALTER|DROP)\b", re.I)
_BEGIN_WRITE = re.compile(r"^\s*BEGIN\s+(IMMEDIATE|EXCLUSIVE)\b", re.I)
_LOCK = threading.Lock()
_STATE = {"path": None, "process": None, "file": None}
SUMMARY = {"holds": 0, "hold_seconds_max": 0.0, "busy_failures": 0, "main_thread_sql_seconds_max": 0.0,
           "main_thread_sql_calls": 0}


def _site() -> str:
    frame = sys._getframe(2)
    fallback = None
    while frame is not None:
        name = frame.f_code.co_filename.replace(os.sep, "/")
        if ("/app/" in name or "/bot/" in name) and not name.endswith(("/utils/database.py", "/contextlib.py")):
            return f"{name.split('/app/')[-1] if '/app/' in name else 'bot/' + name.split('/bot/')[-1]}:{frame.f_code.co_name}"
        if fallback is None and not name.endswith(("sqlite_lock_trace.py", "/contextlib.py")) and "sqlite3" not in name:
            fallback = f"{os.path.basename(name)}:{frame.f_code.co_name}"
        frame = frame.f_back
    return fallback or "unknown"


def _emit(record: dict) -> None:
    if _STATE["file"] is None:
        return
    record.update(process=_STATE["process"], thread=threading.current_thread().name,
                  main_thread=threading.current_thread() is threading.main_thread(), at=time.time())
    with _LOCK:
        _STATE["file"].write(json.dumps(record, sort_keys=True) + "\n")
        _STATE["file"].flush()


def _shape(sql: str) -> str:
    return re.sub(r"'[^']*'", "?", " ".join(str(sql).split()))[:160]


class TracedConnectionMixin:
    _hold_started: float | None = None
    _hold_site: str | None = None

    def _timed(self, method, sql, *args):
        started = time.monotonic()
        write_start = self._hold_started is None and (_BEGIN_WRITE.match(sql) or _WRITE.match(sql))
        try:
            result = method(sql, *args)
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc) or "busy" in str(exc):
                SUMMARY["busy_failures"] += 1
                _emit({"kind": "busy", "waited_seconds": time.monotonic() - started, "site": _site(), "sql": _shape(sql)})
            raise
        finally:
            self._main_thread(started)
        if write_start and self.in_transaction:
            # The reservation is held from the moment the write statement returned.
            self._hold_started, self._hold_site = time.monotonic(), _site()
            acquired_after = self._hold_started - started
            if acquired_after > 0.05:
                _emit({"kind": "acquire_wait", "waited_seconds": acquired_after, "site": self._hold_site, "sql": _shape(sql)})
        return result

    def _main_thread(self, started):
        if threading.current_thread() is threading.main_thread():
            elapsed = time.monotonic() - started
            SUMMARY["main_thread_sql_calls"] += 1
            SUMMARY["main_thread_sql_seconds_max"] = max(SUMMARY["main_thread_sql_seconds_max"], elapsed)
            if elapsed > 0.02:
                _emit({"kind": "main_thread_sql", "seconds": elapsed, "site": _site()})

    def _end_hold(self, how):
        if self._hold_started is not None:
            held = time.monotonic() - self._hold_started
            SUMMARY["holds"] += 1
            SUMMARY["hold_seconds_max"] = max(SUMMARY["hold_seconds_max"], held)
            if held > 0.05:
                _emit({"kind": "hold", "seconds": held, "site": self._hold_site, "end": how})
            self._hold_started = self._hold_site = None

    def execute(self, sql, parameters=()):
        return self._timed(super().execute, sql, parameters)

    def executemany(self, sql, parameters):
        return self._timed(super().executemany, sql, parameters)

    def executescript(self, script):
        self._end_hold("script-commit")  # executescript commits any open transaction first
        started = time.monotonic()
        try:
            return super().executescript(script)
        finally:
            self._main_thread(started)

    def commit(self):
        started = time.monotonic()
        try:
            super().commit()
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc):
                SUMMARY["busy_failures"] += 1
                _emit({"kind": "busy", "waited_seconds": time.monotonic() - started, "site": self._hold_site or _site(), "sql": "COMMIT"})
            raise
        finally:
            self._main_thread(started)
        self._end_hold("commit")

    def rollback(self):
        try:
            super().rollback()
        finally:
            self._end_hold("rollback")

    def close(self):
        try:
            super().close()
        finally:
            self._end_hold("close")


_FACTORIES: dict[type, type] = {}


def install(path: str | os.PathLike, process: str) -> None:
    """Wrap sqlite3.connect for this process; composes with any existing factory."""
    if _STATE["file"] is not None:
        return
    _STATE.update(path=str(path), process=process, file=open(path, "a", buffering=1))
    original = sqlite3.connect

    def traced_connect(*args, **kwargs):
        base = kwargs.get("factory") or sqlite3.Connection
        if base not in _FACTORIES:
            _FACTORIES[base] = type("Traced" + base.__name__, (TracedConnectionMixin, base), {})
        kwargs["factory"] = _FACTORIES[base]
        return original(*args, **kwargs)

    sqlite3.connect = traced_connect


def summarize(path: str | os.PathLike) -> dict:
    """Aggregate a trace file into per-site hold/busy/main-thread statistics."""
    out: dict = {"holds": {}, "busy": {}, "main_thread_sql": {}, "acquire_wait": {}}
    try:
        lines = open(path).read().splitlines()
    except FileNotFoundError:
        return out
    for line in lines:
        row = json.loads(line)
        key = f"{row['process']}|{row['site']}"
        bucket = {"hold": "holds", "busy": "busy", "main_thread_sql": "main_thread_sql", "acquire_wait": "acquire_wait"}[row["kind"]]
        seconds = row.get("seconds", row.get("waited_seconds", 0.0))
        entry = out[bucket].setdefault(key, {"count": 0, "max_seconds": 0.0, "total_seconds": 0.0})
        entry["count"] += 1
        entry["max_seconds"] = max(entry["max_seconds"], seconds)
        entry["total_seconds"] += seconds
    for bucket in out.values():
        for entry in bucket.values():
            entry["max_seconds"] = round(entry["max_seconds"], 4)
            entry["total_seconds"] = round(entry["total_seconds"], 4)
    return out
