import json
import sqlite3
from pathlib import Path

from desktop.cn0_history import load_history, plot_data, satellite_label


def sat(svid, value, constellation=1):
    return {"svid": svid, "constellation": constellation, "cn0_db_hz": value}


def row(number, utc, status, raw):
    return {"number": number, "utc": utc, "status": status, "raw": raw,
            "reason": "TIMEOUT" if status == "FAIL" else ""}


def write_task(folder):
    path = folder / "task.json"
    path.write_text(json.dumps({"software_version": "0.2.0", "mock": False, "levels": [
        {"power_dbm": -140.5, "attempts": [
            row(1, "2026-12-08T07:00:00Z", "PASS", {"t0_monotonic_ns": 100,
                "cn0_frame_elapsed_ns": 110, "cn0_satellites": [sat(3, 22), sat(3, 24, 6)]}),
            row(2, "2026-12-08T07:02:00Z", "FAIL", {"t0_monotonic_ns": 200,
                "cn0_frame_elapsed_ns": 210, "cn0_satellites": [sat(3, 19)]}),
            row(3, "2026-12-08T07:04:00Z", "FAIL", {"cn0_satellites": []}),
            row(4, "2026-12-08T07:06:00Z", "INVALID", None)]},
        {"power_dbm": -141, "attempts": []}]}), encoding="utf-8")
    return path


def test_history_snapshot_timeout_missing_and_read_only(tmp_path):
    path = write_task(tmp_path)
    before = path.read_bytes()
    history = load_history(path)
    assert set(history["levels"]) == {-140.5, -141}
    trials = history["levels"][-140.5]
    segments, markers, keys = plot_data(trials)
    assert keys == [(1, 3), (6, 3)]
    assert satellite_label(keys[0]) == "G03"
    assert segments[0][1][1] == {(1, 3): 19}
    assert segments[0][2][1] == segments[0][3][1] == {}
    assert markers[1][0] - markers[0][0] == 120
    assert markers[1][1:3] == ("FAIL", "TIMEOUT")
    assert path.read_bytes() == before
    assert not (tmp_path / "phone-audit.sqlite").exists()


def test_audit_exact_t0_match_and_fallback(tmp_path):
    path = write_task(tmp_path)
    with sqlite3.connect(tmp_path / "phone-audit.sqlite") as db:
        db.execute("CREATE TABLE event(id INTEGER PRIMARY KEY, run_id, attempt_id, source, "
                   "event_type, utc_timestamp, monotonic_ns, payload)")
        def put(attempt, kind, mono, payload):
            db.execute("INSERT INTO event VALUES(NULL,?,?,?,?,?,?,?)",
                       ("run", attempt, "phone", kind, "2026-12-08T06:59:58Z", mono, json.dumps(payload)))
        put("a", "SATELLITE_STATUS", 105, {"satellites": [sat(3, 20)]})
        put("a", "SATELLITE_STATUS", 110, {"satellites": [sat(3, 22), sat(3, 24, 6)]})
        put("a", "ATTEMPT_RESULT", 111, {"t0_monotonic_ns": 100})
        put("wrong", "ATTEMPT_RESULT", 211, {"t0_monotonic_ns": 201})
    history = load_history(path)
    trials = history["levels"][-140.5]
    assert len(trials[0]["events"]) == 2
    assert not trials[1]["events"]
    segments, markers, keys = plot_data(trials, full=True)
    assert len(segments[0]) == 2 and segments[0][0][1] == {(1, 3): 20}
    assert segments[1][0][1] == {(1, 3): 19}
    assert segments[2][0][1] == {}


def test_invalid_json_and_corrupt_audit(tmp_path):
    import pytest
    path = write_task(tmp_path)
    (tmp_path / "phone-audit.sqlite").write_text("not sqlite")
    assert "不可读" in load_history(path)["note"]
    path.write_text("[]")
    with pytest.raises(ValueError):
        load_history(path)
