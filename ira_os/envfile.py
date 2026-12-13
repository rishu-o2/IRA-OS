"""Settings from a KEY=value file, for setups without Docker (an old phone in Termux, a Windows task)."""
from __future__ import annotations

import os
from pathlib import Path


def load_env_file(path: str | Path | None = None) -> None:
    """Read IRA_ENV_FILE (default ./.env). Real environment variables always win."""
    path = Path(path or os.environ.get("IRA_ENV_FILE", ".env"))
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
