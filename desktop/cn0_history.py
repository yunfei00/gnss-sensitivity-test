"""Read-only, per-attempt C/N0 trend for one saved test report."""
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path

from .satellite_cn0 import CONSTELLATIONS, ranked_satellites

BEIJING = timezone(timedelta(hours=8))


def timestamp(value):
    try:
        dt = datetime.fromisoformat(value)
        return dt.astimezone(BEIJING) if dt.tzinfo is not None else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def satellite_label(key):
    constellation, svid = key
    return f"{CONSTELLATIONS.get(constellation, f'U{constellation}-')}{svid:02d}"


def frame_values(entries):
    return {(s["constellation"], s["svid"]): s["cn0_db_hz"]
            for s in ranked_satellites(entries)}


def time_label(trial, *, full=False):
    dt = trial["time"]
    return dt.strftime("%Y-%m-%d %H:%M:%S" if full else "%H:%M:%S") if dt else "—"


def load_history(path):
    """Use only the archived report snapshots, never merge tasks or expand raw frames."""
    return parse_history(json.loads(Path(path).read_text(encoding="utf-8-sig")))


def parse_history(task):
    if not isinstance(task, dict) or not isinstance(task.get("levels"), list):
        raise ValueError("不是有效的 GNSS task.json")
    levels = {}
    for level in task["levels"]:
        if not isinstance(level, dict) or not isinstance(level.get("attempts"), list):
            raise ValueError("功率档位或试验列表格式错误")
        power = level.get("power_dbm")
        if type(power) not in (int, float) or not math.isfinite(power):
            raise ValueError("功率档位无效")
        trials = levels.setdefault(float(power), [])
        for row in level["attempts"]:
            if not isinstance(row, dict):
                raise ValueError("试验记录格式错误")
            raw = row.get("raw")
            raw = raw if isinstance(raw, dict) else {}
            number = row.get("number")
            trials.append({
                "number": number if type(number) is int and number > 0 else len(trials) + 1,
                "time": timestamp(row.get("utc")),
                "status": str(row.get("status", "UNKNOWN")),
                "reason": str(row.get("reason") or ""),
                "values": frame_values(raw.get("cn0_satellites")),
                "has_snapshot": isinstance(raw.get("cn0_satellites"), list),
                "basis": raw.get("cn0_basis"),
            })
    return {"levels": levels, "mock": task.get("mock") is True,
            "version": str(task.get("software_version", "未知")),
            "run_id": task.get("run_id")}


def attempt_plot_data(trials):
    """Exactly one categorical x position per archived attempt, including INVALID."""
    points = [{**trial, "index": index} for index, trial in enumerate(trials)]
    keys = sorted({key for point in points for key in point["values"]})
    return points, keys


def satellite_runs(points, key):
    """Consecutive measured points; missing signals break the line, never become zero."""
    run = []
    for point in points:
        value = point["values"].get(key)
        if value is None:
            if run:
                yield run
                run = []
        else:
            run.append((point["index"], value))
    if run:
        yield run
