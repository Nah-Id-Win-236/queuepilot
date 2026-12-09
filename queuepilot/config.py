import json
import os
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 25 * 1024 * 1024
MAX_ROWS = 500_000
MAX_COLUMNS = 100
DISK_BUDGET = 2 * 1024**3


@dataclass
class Settings:
    root: Path
    dsn: str
    lease_seconds: int = 30
    heartbeat_seconds: float = 5
    attempt_timeout: float = 300

    @classmethod
    def load(cls):
        root = Path(os.environ.get("QUEUEPILOT_HOME", ".local")).resolve()
        config = root / "runtime.json"
        data = json.loads(config.read_text()) if config.exists() else {}
        dsn = os.environ.get("QUEUEPILOT_DSN", data.get("dsn", ""))
        if not dsn:
            raise RuntimeError("Run queuepilot init --pg-bin PATH before starting the app.")
        return cls(root, dsn)

    def prepare(self):
        for name in ("inputs", "attempts", "logs", "models"):
            (self.root / name).mkdir(parents=True, exist_ok=True)


def disk_usage(root: Path) -> int:
    return sum(
        p.stat().st_size
        for name in ("inputs", "attempts", "models", "benchmark-data")
        for p in (root / name).rglob("*")
        if p.is_file()
    )
