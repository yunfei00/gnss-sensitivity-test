import csv
import json
from desktop.stage4_fixed import run_task
from desktop.stage45_reports import export_stage45
from test_stage4_fixed import Gss, Phone, plan


def test_report_keeps_raw_results_and_separates_quick_runs(tmp_path):
    quick = tmp_path / "quick"
    fixed = tmp_path / "fixed"
    for mode, folder in (("quick", quick), ("fixed", fixed)):
        result = run_task(plan(mode=mode), Gss(), Phone(), folder, evidence={"ephemeris": "RINEX", "cold_reset_verification": "NOT_VERIFIED"})
        html, csv_file = export_stage45(folder)
        report = html.read_text(encoding="utf8")
        assert "RINEX" in report and "task.json" in report
        assert "不代表正式冷启动条件已验收" in report
        archived = json.loads((folder / "task.json").read_text(encoding="utf8"))
        assert archived["run_id"] == result["run_id"]
        assert archived["levels"][0]["attempts"][0]["raw"]["source"] == "GPS_PROVIDER"
        with csv_file.open(encoding="utf-8-sig") as fd:
            rows = list(csv.DictReader(fd))
        assert len(rows) == (1 if mode == "quick" else 19)
        if mode == "fixed":
            assert "最多20个有效样本" in report
            assert "免测次数" in report and "达到19次PASS" in report


def test_report_labels_command_only_power_as_nominal(tmp_path):
    run_task(plan(mode="quick"), Gss(), Phone(), tmp_path)
    task_file = tmp_path / "task.json"
    task = json.loads(task_file.read_text(encoding="utf8"))
    task["levels"][0]["power_evidence"] = {"source": "COMMAND_ACCEPTED_NO_READBACK",
        "target_dbm": -120, "actual_dbm": None, "actual_power_verified": False}
    task_file.write_text(json.dumps(task), encoding="utf8")
    html, _ = export_stage45(tmp_path)
    assert "实际 RF 功率未独立测量或回读" in html.read_text(encoding="utf8")


def test_dated_task_directory_uses_beijing_and_never_reuses_name(tmp_path):
    from datetime import datetime, timezone
    from desktop.stage45_reports import dated_task_directory, beijing_time
    now = datetime(2026, 12, 7, 16, 0, 1, tzinfo=timezone.utc)
    first = dated_task_directory(tmp_path, "quick", now)
    second = dated_task_directory(tmp_path, "quick", now)
    assert first.parent.name == "2026-12-08"
    assert first.name.startswith("00-00-01_快速试验_")
    assert first != second
    assert beijing_time(now.isoformat()) == "2026-12-08 00:00:01"


def test_compact_report_satellites_span_table_and_beijing_time(tmp_path):
    from desktop.stage45_reports import render_stage45_html, satellite_inline
    run_task(plan(mode="quick"), Gss(), Phone(), tmp_path)
    task_file = tmp_path / "task.json"
    task = json.loads(task_file.read_text(encoding="utf8"))
    row = task["levels"][0]["attempts"][0]
    row["utc"] = "2026-12-07T16:02:03+00:00"
    row["raw"].update(cn0_basis="ASSOCIATED_FRAME",
                      cn0_satellites=[{"constellation": 1, "svid": i, "cn0_db_hz": 24 - i,
                                       "used_in_fix": i <= 4} for i in range(8, 0, -1)])
    task_file.write_text(json.dumps(task), encoding="utf8")
    original = task_file.read_bytes()
    html, csv_file = export_stage45(tmp_path)
    report = html.read_text(encoding="utf8")
    assert '<td colspan="8"' in report
    assert "<th>北京时间</th>" in report and "<th>UTC</th>" not in report
    assert "2026-12-08 00:02:03" in report
    assert "G01&nbsp;23.0*" in report and "G08&nbsp;16.0" in report
    assert report.index("G01&nbsp;23.0*") < report.index("G08&nbsp;16.0")
    assert "C/N₀ (dB-Hz) 降序" in report
    preview = render_stage45_html(task, preview=True)
    assert '<details>' not in preview and '<pre>' not in preview
    assert task_file.read_bytes() == original
    with csv_file.open(encoding="utf-8-sig") as fd:
        record = next(csv.DictReader(fd))
    assert record["utc"] == row["utc"]
    assert record["beijing_time"] == "2026-12-08 00:02:03"
    assert "G01" in record["cn0_satellites_detail"]
    assert "无卫星回调" in satellite_inline({})
    assert satellite_inline({"cn0_satellites": []}) == "无信号"


def test_report_links_failure_screenshot_and_csv_path(tmp_path):
    from desktop.stage45_reports import render_stage45_html
    result = run_task(plan(mode="quick"), Gss(), Phone(["FAIL"]), tmp_path)
    row = result["levels"][0]["attempts"][0]
    path = "screenshots/20261209_123000_000001_B001_T001_-120dBm_FAIL.png"
    row["failure_screenshot"] = {"status": "SAVED", "path": path,
                                 "capture_utc": "2026-12-09T04:30:00+00:00"}
    (tmp_path / "task.json").write_text(json.dumps(result), encoding="utf8")
    html, csv_file = export_stage45(tmp_path)
    report = html.read_text(encoding="utf8")
    assert f'href="{path}"' in report and "查看手机截图" in report
    assert "2026-12-09 12:30:00" in report
    with csv_file.open(encoding="utf-8-sig") as fd:
        record = next(csv.DictReader(fd))
    assert record["failure_screenshot_path"] == path
    assert record["failure_screenshot_status"] == "SAVED"
    assert record["failure_screenshot_beijing_time"] == "2026-12-09 12:30:00"
    row["failure_screenshot"]["path"] = "../private.png"
    assert "href=\"../private.png\"" not in render_stage45_html(result, preview=True)
