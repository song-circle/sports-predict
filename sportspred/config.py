"""설정: 환경 변수와 저장소 루트의 .env (있으면). 외부 라이브러리 없이 읽는다."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"'))


_load_dotenv()

DEFAULT_URL = "postgresql://sports:sports-local-dev@127.0.0.1:5432/sports"


def database_url() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_URL)


def get(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)
