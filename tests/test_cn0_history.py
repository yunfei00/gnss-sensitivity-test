import json
from datetime import datetime, timedelta, timezone

import pytest

from desktop.cn0_history import (attempt_plot_data, load_history, satellite_label,
                                 satellite_runs, time_label)


def sat(svid, value, constellation=1):
    return {"svid": svid, "constellation": constellation, "cn0_db_hz": value}


def test_twenty_attempts_one_value_each_actual_time_and_power(tmp_path):
    start = datetime(2026, 12, 8, 7, 0, tzinfo=timezone.utc)
    rows = []
    for i in range(20):
        rows.append({"number": i + 1, "utc": (start + timedelta(seconds=i * 61)).isoformat(),
                     "status": "FAIL" if i == 5 else "PASS",
                     "reason": "TIMEOUT" if i == 5 else "",
                     "raw": {"cn0_satellites": [sat(3, 20 + i / 10), sat(3, 26, 6)]
                             if i != 8 else [sat(3, 26, 6)]}})
    path = tmp_path / "task.json"
    path.write_text(json.dumps({"software_version": "0.2.0", "levels": [
        {"power_dbm": -140.5, "attempts": rows},
        {"power_dbm": -141, "attempts": [dict(rows[0], raw={"cn0_satellites": [sat(3, 99)]})]}]}),
        encoding="utf-8")
    before = path.read_bytes()
    # Even if raw event data exists, the report view must not expand a trial into frames.
    (tmp_path / "phone-audit.sqlite").write_text("not used by the snapshot chart")
    history = load_history(path)
    points, keys = attempt_plot_data(history["levels"][-140.5])
    assert len(points) == 20
    assert [p["index"] for p in points] == list(range(20))
    assert keys == [(1, 3), (6, 3)]
    assert satellite_label(keys[0]) == "G03"
    assert time_label(points[0]) == "15:00:00"
    assert time_label(points[19]) == "15:19:19"
    assert points[5]["status"] == "FAIL" and points[5]["reason"] == "TIMEOUT"
    assert points[5]["values"][(1, 3)] == 20.5
    assert (1, 3) not in points[8]["values"]
    runs = list(satellite_runs(points, (1, 3)))
    assert [len(run) for run in runs] == [8, 11]
    assert runs[1][0][0] == 9
    assert len(attempt_plot_data(history["levels"][-141])[0]) == 1
    assert path.read_bytes() == before


def test_invalid_and_missing_data_remain_visible_without_inventing_values(tmp_path):
    path = tmp_path / "task.json"
    path.write_text(json.dumps({"levels": [{"power_dbm": -140, "attempts": [
        {"number": 1, "utc": "2026-12-08T15:59:59Z", "status": "PASS",
         "raw": {"cn0_satellites": [sat(1, 23), sat(1, 22)]}},
        {"number": 2, "utc": "2026-12-08T16:00:00Z", "status": "INVALID", "raw": None},
        {"number": 3, "utc": None, "status": "FAIL", "raw": {"cn0_satellites": []}},
        {"number": 4, "utc": "2026-12-08T16:01:00Z", "status": "FAIL",
         "raw": {"cn0_satellites": [sat(1, 19)]}}]}]}), encoding="utf-8")
    points, keys = attempt_plot_data(load_history(path)["levels"][-140])
    assert len(points) == 4 and keys == [(1, 1)]
    assert time_label(points[0], full=True) == "2026-12-08 23:59:59"
    assert time_label(points[1], full=True) == "2026-12-09 00:00:00"
    assert time_label(points[2]) == "—"
    assert list(satellite_runs(points, (1, 1))) == [[(0, 23)], [(3, 19)]]
    assert points[1]["has_snapshot"] is False
    assert points[2]["has_snapshot"] is True
    path.write_text("[]")
    with pytest.raises(ValueError):
        load_history(path)
