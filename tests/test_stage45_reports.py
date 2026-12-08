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
        assert len(rows) == (1 if mode == "quick" else 20)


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
