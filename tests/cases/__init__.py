import json
from pathlib import Path

_DIR = Path(__file__).parent


def load(name: str) -> dict:
    return json.loads((_DIR / name).read_text(encoding="utf-8"))
