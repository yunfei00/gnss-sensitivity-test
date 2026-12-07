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
