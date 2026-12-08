"""CSV and HTML views over the persistently stored task evidence."""
import csv
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from html import escape
import json
from pathlib import Path

from .presentation import reason_text
from .satellite_cn0 import cn0_display

MODES = {"quick": "快速试验", "fixed": "固定功率", "search": "临界点搜索"}
COLUMNS = ("number", "power_dbm", "elapsed_s", "ttff_s", "horizontal_error_m",
           "visible_satellites", "used_in_fix", "status", "reason", "utc")
SCREEN_COLUMNS = ("display_during_sample", "wake_lock_held", "battery_level", "charging")
BEIJING = timezone(timedelta(hours=8))


def beijing_time(value):
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is None:
            return "—"
        return moment.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return "—"


def dated_task_directory(root, mode, now=None):
    moment = (now or datetime.now(timezone.utc)).astimezone(BEIJING)
    name = f"{moment:%H-%M-%S}_{MODES[mode]}_{uuid4().hex}"
    return Path(root) / moment.strftime("%Y-%m-%d") / name


def screen_columns(row):
    screen = row.get("screen") or {}
    states = screen.get("states") or []
    end = states[-1]["state"] if states else screen.get("last_status") or {}
    return (screen.get("display", "UNKNOWN"), end.get("wake_lock_held"), end.get("battery_level"), end.get("charging"))


def export_stage45(directory):
    directory = Path(directory)
    task = json.loads((directory / "task.json").read_text(encoding="utf-8"))
    rows = [item for level in task["levels"] for item in level["attempts"]]
    csv_path = directory / "report.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow((*COLUMNS, *SCREEN_COLUMNS, "cn0_db_hz_desc", "cn0_satellites_detail"))
        for row in rows:
            values = (*(row.get(key) for key in COLUMNS), *screen_columns(row),
                      cn0_display(row.get("raw")), cn0_display(row.get("raw"), detailed=True))
            writer.writerow([("'" + value if isinstance(value, str) and value.lstrip().startswith(
                ("=", "+", "-", "@")) else value) for value in values])
    def cells(values, kind="td"):
        return "<tr>" + "".join(f"<{kind}>{escape(str('—' if value is None else value))}</{kind}>" for value in values) + "</tr>"
    powers = ("档位 (dBm)", "PASS", "FAIL", "INVALID", "成功率", "档位结论")
    power_rows = "".join(cells((level["power_dbm"], level["passed"], level["failed"], level["invalid"],
                                 f"{level['success_rate']:.1%}" if level.get("success_rate") is not None else None,
                                 level.get("verdict"))) for level in task["levels"])
    details = {**task, "levels": [{k: v for k, v in level.items() if k != "attempts"} for level in task["levels"]]}
    command_only = any((level.get("power_evidence") or {}).get("source") == "COMMAND_ACCEPTED_NO_READBACK"
                       for level in task["levels"])
    power_note = ("<p>功率为按校准关系换算的设定档位；实际 RF 功率未独立测量或回读。"
                  "临界点仅代表设定功率下的测试结果。</p>" if command_only else "")
    explanation = escape(reason_text(task.get("reason")))
    attempt_rows = "".join(cells([*(reason_text(row.get(k)) if k == 'reason' else row.get(k) for k in COLUMNS),
                                  *screen_columns(row), cn0_display(row.get("raw")), cn0_display(row.get("raw"), detailed=True)]) for row in rows)
    screen_headers = ("屏幕期间状态", "最后 WakeLock", "最后电量 %", "最后充电状态")
    heading = MODES[task["mode"]]
    threshold = task.get("confirmed_threshold_dbm")
    threshold_text = "未确认" if threshold is None else f"{threshold:g} dBm"
    sample_info = "快速试验独立记录" if task["mode"] == "quick" else "每档 20 个有效样本，至少 19 PASS"
    if task.get("plan", {}).get("quick_sweep"):
        sample_info = "快速粗细搜索（每档有效样本全部通过才判定该档PASS，非正式验收）"
        candidate = task.get("quick_candidate_dbm")
        failed = task.get("quick_failed_dbm")
        width = task.get("quick_bracket_width_db")
        label = "快速临界区间已找到" if task.get("quick_boundary_found") else "快速临界区间未确认"
        threshold_text = f"正式未确认；{label}：通过档 {candidate if candidate is not None else '—'} dBm，失败档 {failed if failed is not None else '—'} dBm，区间 {width if width is not None else '—'} dB"
    qualification = ("<p>底层 GNSS HAL 冷启动清理效果及实际辅助数据注入尚未实机核验；"
                     "以下 PASS/FAIL 仅为测量指标判定，不代表正式冷启动条件已验收。</p>"
                     if task.get("environment", {}).get("cold_reset_verification") == "NOT_VERIFIED" else "")
    html = f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>GNSS · {heading}</title><style>
body{{margin:0;background:#eef2f7;color:#17283e;font:15px/1.6 system-ui,sans-serif}}
header{{background:#142941;color:#fff;padding:20px 5vw}}main{{margin:20px auto;width:90%}}
section{{background:white;padding:18px;margin:12px 0;border:1px solid #d6e0eb;border-radius:10px;overflow:auto}}
table{{width:100%;border-collapse:collapse}}th,td{{padding:7px 9px;text-align:left;border-bottom:1px solid #d6e0eb}}
th{{background:#e6eef7;white-space:nowrap}}td:last-child{{white-space:pre-line}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}
</style><header><h1>GNSS 灵敏度测试 · {heading}</h1>
<p>{'MOCK 合成数据' if task['mock'] else '现场测试'} · {sample_info} · {escape(task['run_id'])}</p>
<p>开始：{beijing_time(task.get('started_utc'))} · 结束：{beijing_time(task.get('finished_utc'))}（北京时间）</p></header>
<main><section><strong>{escape(task['status'])}</strong> · {explanation} · 确认临界点 {threshold_text}
{qualification}{power_note}<p><a href="report.csv">逐次 CSV</a> · <a href="task.json">任务 JSON 与原始结果</a></p></section>
<section><h2>档位汇总</h2><table><thead>{cells(powers, 'th')}</thead><tbody>{power_rows}</tbody></table></section>
<section><h2>试验明细</h2><table><thead>{cells(('序号','功率 (dBm)','耗时 (s)','TTFF (s)','误差 (m)','可见卫星','解算卫星','判定','原因','UTC', *screen_headers, 'C/N₀ (dB-Hz) 降序', '卫星明细'), 'th')}</thead>
<tbody>{attempt_rows}</tbody></table></section>
<section><details><summary>版本、环境、统计与审计</summary><pre>{escape(json.dumps(details, ensure_ascii=False, indent=2))}</pre></details></section>
</main></html>"""
    html_path = directory / "report.html"
    html_path.write_text(html, encoding="utf-8")
    return html_path, csv_path
