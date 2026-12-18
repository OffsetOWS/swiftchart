"""Read-only import bridge to reuse existing SwiftChart backend modules without code duplication."""

from __future__ import annotations

from pathlib import Path
import sys


def ensure_backend_importable() -> Path:
    """Ensure `<repo>/backend` is on `sys.path` so `app.*` modules can be imported cleanly."""
    repo_root = Path(__file__).resolve().parents[1]
    backend_dir = repo_root / "backend"
    backend_str = str(backend_dir)
    if backend_dir.is_dir() and backend_str not in sys.path:
        sys.path.insert(0, backend_str)
    return backend_dir
