"""Read-only historical C/N0 trend data, independent of device control."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sqlite3

from .satellite_cn0 import CONSTELLATIONS, ranked_satellites

BEIJING = timezone(timedelta(hours=8))


def timestamp(value):
    try:
        dt = datetime.fromisoformat(value)
        return dt.timestamp() if dt.tzinfo is not None else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def satellite_label(key):
    constellation, svid = key
    return f"{CONSTELLATIONS.get(constellation, f'U{constellation}-')}{svid:02d}"


def frame_values(entries):
    return {(s["constellation"], s["svid"]): s["cn0_db_hz"]
            for s in ranked_satellites(entries)}


def read_audit(path):
    """Index frames by exact phone t0 via ATTEMPT_RESULT, never by row order."""
    frames = defaultdict(list)
    matches = defaultdict(set)
    if not path.is_file():
        return frames, matches, "无原始卫星事件数据库"
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            for run, attempt, kind, utc, mono, payload in db.execute(
                """SELECT run_id, attempt_id, event_type, utc_timestamp, monotonic_ns, payload
                   FROM event WHERE source='phone' AND event_type IN
                   ('SATELLITE_STATUS', 'ATTEMPT_RESULT') ORDER BY id"""):
                if not attempt:
                    continue
                data = json.loads(payload)
                if not isinstance(data, dict):
                    continue
                key = (run, attempt)
                if kind == "ATTEMPT_RESULT":
                    t0 = data.get("t0_monotonic_ns")
                    if type(t0) is int and t0 >= 0:
                        matches[t0].add(key)
                else:
                    t = timestamp(utc)
                    if t is not None and type(mono) is int and mono >= 0:
                        frames[key].append((mono, t, frame_values(data.get("satellites"))))
    except (sqlite3.Error, ValueError, OSError, TypeError) as exc:
        return {}, {}, f"原始卫星事件数据库不可读：{exc}"
    return frames, matches, ""


def load_history(path):
    """Return per-power trial snapshots and available archived event segments."""
    path = Path(path)
    task = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(task, dict) or not isinstance(task.get("levels"), list):
        raise ValueError("不是有效的 GNSS task.json")
    frames, matches, note = read_audit(path.parent / "phone-audit.sqlite")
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
            end = timestamp(row.get("utc"))
            t0 = raw.get("t0_monotonic_ns", row.get("t0_monotonic_ns"))
            candidates = matches.get(t0, ()) if type(t0) is int else ()
            snapshot = frame_values(raw.get("cn0_satellites"))
            has_snapshot = isinstance(raw.get("cn0_satellites"), list)
            events = []
            if len(candidates) == 1:
                key = next(iter(candidates))
                available = sorted(frames.get(key, ()), key=lambda f: f[0])
                anchor = raw.get("cn0_frame_elapsed_ns")
                # If a saved snapshot has an anchor, require the same archived frame.
                if anchor is None or any(m == anchor and v == snapshot for m, _, v in available):
                    events = [(t, v) for m, t, v in available if m >= t0]
            trials.append({"number": row.get("number"), "end": end,
                           "status": str(row.get("status", "UNKNOWN")),
                           "reason": str(row.get("reason", "")),
                           "snapshot": snapshot, "has_snapshot": has_snapshot,
                           "events": events})
    for trials in levels.values():
        trials.sort(key=lambda x: (x["end"] is None, x["end"] or 0))
    return {"levels": levels, "mock": task.get("mock") is True,
            "version": str(task.get("software_version", "未知")), "note": note}


def plot_data(trials, full=False):
    """Each segment is one run of observations; absent satellites are gaps."""
    segments = []
    markers = []
    if not full:
        segments.append([])
    for trial in trials:
        end = trial["end"]
        if end is not None:
            markers.append((end, trial["status"], trial["reason"], trial["number"]))
        if full and trial["events"]:
            segments.append(sorted(trial["events"], key=lambda f: f[0]))
        elif full:
            if end is not None and trial["has_snapshot"]:
                segments.append([(end, trial["snapshot"])])
        elif end is not None:
            segments[0].append((end, trial["snapshot"]))
        else:
            # Unknown timestamp must not connect two measured observations.
            segments.append([])
    satellites = sorted({key for segment in segments for _, values in segment for key in values})
    return segments, markers, satellites
