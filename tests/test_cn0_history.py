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


def test_daily_absolute_time_merges_same_power_across_tasks(tmp_path):
    from desktop.cn0_history import day_window, history_days, load_history_group
    dirs = [tmp_path / n for n in ("morning", "afternoon", "nextday", "mock", "copy")]
    for folder in dirs:
        folder.mkdir()
    def save(folder, run, utc, cn0, mock=False):
        (folder / "task.json").write_text(json.dumps({"run_id": run, "mock": mock,
            "levels": [{"power_dbm": -140.5, "attempts": [row(1, utc, "FAIL",
                 {"cn0_satellites": [sat(3, cn0)]})]},
                       {"power_dbm": -141, "attempts": [row(1, utc, "PASS",
                 {"cn0_satellites": [sat(3, 99)]})]}]}), encoding="utf-8")
    save(dirs[0], "a", "2026-12-08T01:00:00Z", 20)
    save(dirs[1], "b", "2026-12-08T08:00:00Z", 29)
    save(dirs[2], "c", "2026-12-08T16:01:00Z", 21)
    save(dirs[3], "d", "2026-12-08T06:00:00Z", 50, True)
    save(dirs[4], "a", "2026-12-08T01:00:00Z", 20)
    history = load_history_group([d / "task.json" for d in dirs], mock=False)
    assert history["count"] == 3
    assert history_days(history) == ["2026-12-09", "2026-12-08"]
    window = day_window("2026-12-08")
    assert window[1] - window[0] == 86400
    segments, markers, keys = plot_data(history["levels"][-140.5], window=window)
    assert keys == [(1, 3)]
    assert [v[(1, 3)] for _, v in segments[0]] == [20, 29]
    assert segments[0][1][0] - segments[0][0][0] == 7 * 3600
    assert segments[0][0][0] - window[0] == 9 * 3600
    assert len(markers) == 2
    assert len(plot_data(history["levels"][-140.5], window=day_window("2026-12-09"))[0][0]) == 1


def test_snapshot_prefers_exact_satellite_event_wall_time(tmp_path):
    path = write_task(tmp_path)
    with sqlite3.connect(tmp_path / "phone-audit.sqlite") as db:
        db.execute("CREATE TABLE event(id INTEGER PRIMARY KEY, run_id, attempt_id, source, "
                   "event_type, utc_timestamp, monotonic_ns, payload)")
        for kind, ts, mono, payload in (
            ("SATELLITE_STATUS", "2026-12-08T06:59:50Z", 110, {"satellites": [sat(3, 22), sat(3, 24, 6)]}),
            ("ATTEMPT_RESULT", "2026-12-08T06:59:51Z", 111, {"t0_monotonic_ns": 100})):
            db.execute("INSERT INTO event VALUES(NULL,?,?,?,?,?,?,?)",
                       ("run", "a", "phone", kind, ts, mono, json.dumps(payload)))
    trials = load_history(path)["levels"][-140.5]
    assert trials[0]["sample_time_source"] == "satellite_event"
    assert trials[0]["end"] - trials[0]["sample_time"] == 10
    assert plot_data(trials)[0][0][0][0] == trials[0]["sample_time"]
    assert trials[1]["sample_time_source"] == "attempt_end"
