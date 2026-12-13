import json

import pytest

from shared.logger import EventLogger, read_events


def test_jsonl_format(tmp_path):
    with EventLogger("method_b", log_dir=tmp_path, run_id="t1") as log:
        log.log("card_seen", title="iPad 9 บาท", score=0.97)
        log.log("aborted", reason="dry_run")
    path = tmp_path / "method_b_t1.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert set(first) == {"ts_ms", "method", "event", "detail"}
    assert first["method"] == "method_b"
    assert first["detail"]["title"] == "iPad 9 บาท"
    assert "บาท" in lines[0]  # stored as UTF-8, not \u escapes
    evs = read_events(path)
    assert evs[0]["ts_ms"] <= evs[1]["ts_ms"]
    assert isinstance(evs[0]["ts_ms"], int) and evs[0]["ts_ms"] > 1_600_000_000_000


def test_unknown_event_rejected(tmp_path):
    with EventLogger("x", log_dir=tmp_path) as log:
        with pytest.raises(ValueError):
            log.log("tap_whatever")
