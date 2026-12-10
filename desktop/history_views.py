"""Historical archive discovery and measured-only report series."""
import json
from collections import Counter
from math import isfinite
from statistics import mean

from PySide6.QtCore import QThread, Signal

from .satellite_cn0 import average_cn0


class HistoryScan(QThread):
    completed = Signal(object, object)

    def __init__(self, roots, preferred, parent=None):
        super().__init__(parent)
        self.roots, self.preferred = roots, preferred

    def run(self):
        tasks = {}
        for root in self.roots:
            for pattern in ("*/*/task.json", "*/task.json"):
                for path in root.glob(pattern):
                    if self.isInterruptionRequested():
                        return
                    try:
                        task = json.loads(path.read_text(encoding="utf-8-sig"))
                    except (OSError, ValueError):
                        continue
                    if isinstance(task, dict) and isinstance(task.get("run_id"), str) and isinstance(task.get("levels"), list):
                        tasks[path.parent.resolve()] = task
        entries = sorted(tasks.items(), key=lambda entry: str(entry[1].get("started_utc") or ""), reverse=True)
        self.completed.emit(entries, self.preferred)


def measured_series(task, kind):
    levels = [level for level in task.get("levels", [])
              if isinstance(level, dict) and finite(level.get("power_dbm"))]
    attempts = [item for level in levels for item in level.get("attempts", []) if isinstance(item, dict)]
    if kind == "reasons":
        counts = Counter(str(row.get("reason") or "未知原因") for row in attempts if row.get("status") in ("FAIL", "INVALID"))
        return [], "", "\n".join(f"{reason} · {amount} 次" for reason, amount in counts.most_common()) or "暂无失败或无效样本"
    if kind == "distribution":
        data = sorted(item["ttff_s"] for item in attempts if finite(item.get("ttff_s")))
        return [("LINK", list(enumerate(data, 1)))], "TTFF 排序样本 · 秒", f"共 {len(data)} 个实测 TTFF"
    points = []
    for level in levels:
        rows = [row for row in level.get("attempts", []) if isinstance(row, dict)]
        if kind == "rate":
            valid = sum(row.get("status") in ("PASS", "FAIL") for row in rows)
            passed = sum(row.get("status") == "PASS" for row in rows)
            value = 100 * passed / valid if valid else None
            points.append((level["power_dbm"], value))
        else:
            values = [(row.get("ttff_s") if kind == "ttff" else average_cn0((row.get("raw") or {}).get("cn0_satellites")))
                      for row in rows if row.get("status") in ("PASS", "FAIL")]
            valid = [value for value in values if finite(value)]
            points.append((level["power_dbm"], mean(valid) if valid else None))
    title = {"rate": "实测有效样本通过率 (%)", "ttff": "实测平均 TTFF (s)", "cn0": "实测平均 C/N₀ (dB-Hz)"}[kind]
    note = "同一功率的复测批次分别保留。提前判定的档位仅使用已执行的有效样本。"
    return [("LINK", sorted(points, key=lambda point: point[0]))], "目标功率 (dBm) · " + title, note


def finite(value):
    return type(value) in (int, float) and isfinite(value)
