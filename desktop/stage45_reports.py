"""CSV and HTML views over the persistently stored task evidence."""
import csv
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from html import escape
import json
from pathlib import Path

from .presentation import reason_text
from .failure_screenshot import screenshot_path
from .satellite_cn0 import cn0_display, ranked_satellites, CONSTELLATIONS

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
        writer.writerow((*COLUMNS, *SCREEN_COLUMNS, "cn0_db_hz_desc", "cn0_satellites_detail", "beijing_time",
                         "failure_screenshot_path", "failure_screenshot_status", "failure_screenshot_reason",
                         "failure_screenshot_beijing_time"))
        for row in rows:
            shot = row.get("failure_screenshot") or {}
            values = (*(row.get(key) for key in COLUMNS), *screen_columns(row),
                      cn0_display(row.get("raw")), cn0_display(row.get("raw"), detailed=True), beijing_time(row.get("utc")),
                      screenshot_path(row), shot.get("status"), shot.get("reason"),
                      beijing_time(shot.get("capture_utc")) if shot.get("capture_utc") else None)
            writer.writerow([("'" + value if isinstance(value, str) and value.lstrip().startswith(
                ("=", "+", "-", "@")) else value) for value in values])
    html_path = write_stage45_html(directory, task)
    return html_path, csv_path


def write_stage45_html(directory, task=None):
    directory = Path(directory)
    if task is None:
        task = json.loads((directory / "task.json").read_text(encoding="utf-8"))
    html_path = directory / "report.html"
    temporary = directory / "report.html.tmp"
    temporary.write_text(render_stage45_html(task), encoding="utf-8")
    temporary.replace(html_path)
    return html_path


def satellite_inline(raw):
    if not isinstance(raw, dict) or "cn0_satellites" not in raw:
        return "—（无卫星回调）"
    satellites = ranked_satellites(raw["cn0_satellites"])
    if not satellites:
        return "无信号"
    basis = {"ASSOCIATED_FRAME": "关联帧", "LAST_STATUS_FRAME": "末帧"}.get(raw.get("cn0_basis"), "状态帧")
    if raw.get("synthetic"):
        basis += " · MOCK"
    tokens = []
    for sat in satellites:
        prefix = CONSTELLATIONS.get(sat["constellation"], f"U{sat['constellation']}-")
        token = f"{prefix}{sat['svid']:02d} {sat['cn0_db_hz']:.1f}" + ("*" if sat["used_in_fix"] else "")
        tokens.append(escape(token).replace(" ", "&nbsp;"))
    return escape(basis) + "： " + "　".join(tokens)


def render_stage45_html(task, *, preview=False):
    rows = [item for level in task["levels"] for item in level.get("attempts", [])]
    def cells(values, kind="td"):
        return "<tr>" + "".join(f"<{kind}>{escape(str('—' if value is None else value))}</{kind}>" for value in values) + "</tr>"
    early = task.get("formal_sample_policy", {}).get("early_decision") is True
    powers = ("档位 (dBm)", "PASS", "FAIL", "INVALID", "实测成功率", "档位结论")
    if early:
        powers += ("有效次数", "免测次数", "结束原因")
    def power_values(level):
        power = level["power_dbm"]
        if level.get("power_visit", 1) > 1:
            power = f"{power:g}（第{level['power_visit']}批·复测）"
        values = (power, level["passed"], level["failed"], level["invalid"],
                  f"{level['success_rate']:.1%}" if level.get("success_rate") is not None else None,
                  level.get("verdict"))
        if early:
            reason = {"PASS_TARGET_REACHED": "达到19次PASS", "FAIL_LIMIT_REACHED": "累计2次FAIL"}.get(
                level.get("completion_reason"), "未完成")
            values += (level.get("valid"), level.get("skipped_valid"), reason)
        return values
    power_rows = "".join(cells(power_values(level)) for level in task["levels"])
    details = {**task, "levels": [{k: v for k, v in level.items() if k != "attempts"} for level in task["levels"]]}
    command_only = any((level.get("power_evidence") or {}).get("source") == "COMMAND_ACCEPTED_NO_READBACK"
                       for level in task["levels"])
    power_note = ("<p>功率为按校准关系换算的设定档位；实际 RF 功率未独立测量或回读。"
                  "临界点仅代表设定功率下的测试结果。</p>" if command_only else "")
    explanation = escape(reason_text(task.get("reason")))
    def shown(value, digits=None):
        return "—" if value is None else f"{value:.{digits}f}" if digits is not None else str(value)

    def boolean(value):
        return "是" if value is True else "否" if value is False else "—"

    def attempt_row(row):
        display, lock, battery, charging = screen_columns(row)
        values = (shown(row.get("number")), shown(row.get("power_dbm")),
                  shown(row.get("elapsed_s"), 1), shown(row.get("ttff_s"), 3),
                  shown(row.get("horizontal_error_m"), 2),
                  f"{shown(row.get('visible_satellites'))}/{shown(row.get('used_in_fix'))}",
                  shown(row.get("status")), beijing_time(row.get("utc")))
        columns = "".join(f'<td style="white-space:nowrap">{escape(value)}</td>' for value in values)
        screen = {"ON": "亮屏", "OFF": "灭屏", "MIXED": "混合", "AMBIENT": "息屏显示", "UNKNOWN": "未知"}.get(display, display)
        status = escape(f"屏幕 {screen} · WakeLock {boolean(lock)} · 电量 {shown(battery)}% · 充电 {boolean(charging)}")
        reason = escape(reason_text(row.get("reason")))
        shot = row.get("failure_screenshot") or {}
        shot_path = screenshot_path(row)
        if shot_path:
            shot_note = (f'<br><b>失败现场：</b><a href="{escape(shot_path, quote=True)}">查看手机截图</a>'
                         f' · {escape(beijing_time(shot.get("capture_utc")))}（北京时间）')
        elif shot:
            shot_note = f'<br><b>失败现场截图：</b>{escape(str(shot.get("reason") or "不可用"))}'
        else:
            shot_note = ""
        return (f'<tr class="trial">{columns}</tr>'
                f'<tr class="trial-detail"><td colspan="8" style="background-color:#f4f7fb; padding:4px 8px;">'
                f'<b>原因：</b>{reason}<br><b>卫星明细：</b>{satellite_inline(row.get("raw"))}'
                f'<br><span style="color:#607185">{status}</span>{shot_note}</td></tr>')

    attempt_rows = "".join(attempt_row(row) for row in rows)
    audit = ('<p>完整版本、环境、统计与审计请查看 <a href="task.json">任务 JSON</a>。</p>' if preview
             else f'<details><summary>版本、环境、统计与审计</summary><pre>{escape(json.dumps(details, ensure_ascii=False, indent=2))}</pre></details>')
    heading = MODES[task["mode"]]
    threshold = task.get("confirmed_threshold_dbm")
    threshold_text = "未确认" if threshold is None else f"{threshold:g} dBm"
    sample_info = "快速试验独立记录" if task["mode"] == "quick" else "每档 20 个有效样本，至少 19 PASS"
    if early and task["mode"] != "quick":
        sample_info = "每档最多20个有效样本；19次PASS或累计2次FAIL即完成判定。成功率仅按实测样本计算，免测不计入"
    if task.get("plan", {}).get("quick_sweep"):
        sample_info = "快速粗细搜索（每档有效样本全部通过才判定该档PASS，非正式验收）"
        candidate = task.get("quick_candidate_dbm")
        failed = task.get("quick_failed_dbm")
        width = task.get("quick_bracket_width_db")
        label = "快速临界区间已找到" if task.get("quick_boundary_found") else "快速临界区间未确认"
        threshold_text = f"正式未确认；{label}：通过档 {candidate if candidate is not None else '—'} dBm，失败档 {failed if failed is not None else '—'} dBm，区间 {width if width is not None else '—'} dB"
    if task["mode"] == "search" and "search_precision_db" in task.get("plan", {}):
        passed, failed, width = (task.get(key) for key in ("search_pass_dbm", "search_fail_dbm", "search_bracket_width_db"))
        sample_info += f"；搜索精度 {task['plan']['search_precision_db']:g} dB"
        if task.get("search_unstable_powers_dbm"):
            unstable = ", ".join(f"{power:g}" for power in task["search_unstable_powers_dbm"])
            threshold_text += f"；复测结果不一致档位 {unstable} dBm（保留所有批次，不作稳定临界点确认）"
        if task.get("reason") == "POWER_BOUND_REACHED":
            threshold_text += (f"；已到允许功率边界（{shown(task['plan'].get('minimum_dbm'))}"
                               f"～{shown(task['plan'].get('maximum_dbm'))} dBm）")
        threshold_text += f"；已测通过档 {shown(passed)} dBm，失败档 {shown(failed)} dBm，区间 {shown(width)} dB"
    qualification = ("<p>底层 GNSS HAL 冷启动清理效果及实际辅助数据注入尚未实机核验；"
                     "以下 PASS/FAIL 仅为测量指标判定，不代表正式冷启动条件已验收。</p>"
                     if task.get("environment", {}).get("cold_reset_verification") == "NOT_VERIFIED" else "")
    html = f"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>GNSS · {heading}</title><style>
body{{margin:0;background:#eef2f7;color:#17283e;font:13px/1.35 system-ui,sans-serif}}
header{{background:#142941;color:#fff;padding:12px 2vw}}header h1{{margin:0 0 5px;font-size:20px}}header p{{margin:4px 0}}main{{margin:10px auto;width:97%}}
section{{background:white;padding:10px;margin:8px 0;border:1px solid #d6e0eb;border-radius:6px;overflow:auto}}
h2{{font-size:16px;margin:0 0 6px}}p{{margin:5px 0}}
table{{width:100%;border-collapse:collapse}}th,td{{padding:4px 6px;text-align:left;border-bottom:1px solid #d6e0eb}}
th{{background:#e6eef7;white-space:nowrap}}.trial td{{white-space:nowrap}}.trial-detail td{{font-size:12px;line-height:1.35;white-space:normal;overflow-wrap:anywhere}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}
</style><header><h1>GNSS 灵敏度测试 · {heading}</h1>
<p>{'MOCK 合成数据' if task['mock'] else '现场测试'} · {sample_info} · {escape(task['run_id'])}</p>
<p>开始：{beijing_time(task.get('started_utc'))} · 结束：{beijing_time(task.get('finished_utc'))}（北京时间）</p></header>
<main><section><strong>{escape(task['status'])}</strong> · {explanation} · 确认临界点 {threshold_text}
{qualification}{power_note}<p><a href="report.csv">逐次 CSV</a> · <a href="task.json">任务 JSON 与原始结果</a></p></section>
<section><h2>档位汇总</h2><table><thead>{cells(powers, 'th')}</thead><tbody>{power_rows}</tbody></table></section>
<section><h2>试验明细</h2><p>卫星明细按 C/N₀ (dB-Hz) 降序排列，* 表示参与定位。可见/解算为卫星数量。</p>
<table width="100%" cellspacing="0" cellpadding="4"><thead>{cells(('序号','功率 dBm','耗时 s','TTFF s','误差 m','可见/解算','判定','北京时间'), 'th')}</thead>
<tbody>{attempt_rows}</tbody></table></section>
<section>{audit}</section>
</main></html>"""
    return html
