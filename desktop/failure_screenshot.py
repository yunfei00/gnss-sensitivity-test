"""Best-effort local evidence for failed attempts; never changes the verdict."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

BEIJING = timezone(timedelta(hours=8))
# Only simple, task-relative generated PNG names may be linked by a report.
SCREENSHOT_PATH = re.compile(r"screenshots/[0-9A-Za-z_.+-]+\.png\Z")


def screenshot_path(row):
    evidence = row.get("failure_screenshot")
    if not isinstance(evidence, dict) or evidence.get("status") != "SAVED":
        return None
    value = evidence.get("path")
    return value if isinstance(value, str) and SCREENSHOT_PATH.fullmatch(value) else None


def record_failure_screenshot(directory, batch, row, phone, stop):
    """Capture after verdict and before the next trial, never wake/unlock the phone."""
    if row["status"] not in ("FAIL", "INVALID"):
        return
    capture = getattr(phone, "capture_failure_screenshot", None)
    if stop.is_set():
        row["failure_screenshot"] = {"status": "SKIPPED", "reason": "任务已停止"}
        return
    if capture is None:
        row["failure_screenshot"] = {"status": "SKIPPED", "reason": "当前适配器不支持真实截图"}
        return
    now = datetime.now(timezone.utc)
    stamp = now.astimezone(BEIJING).strftime("%Y%m%d_%H%M%S_%f")
    relative = f"screenshots/{stamp}_B{batch:03d}_T{row['number']:03d}_{row['power_dbm']:g}dBm_{row['status']}.png"
    target = Path(directory) / relative
    temporary = target.with_suffix(".png.tmp")
    try:
        png = capture()
        target.parent.mkdir(parents=True, exist_ok=True)
        # Store exact binary bytes, no remote file and no fabricated placeholder.
        with temporary.open("xb") as stream:
            stream.write(png)
        if target.exists():
            raise FileExistsError("截图目标已存在")
        temporary.replace(target)
        row["failure_screenshot"] = {"status": "SAVED", "path": relative,
                                     "capture_utc": now.isoformat(),
                                     "completed_utc": datetime.now(timezone.utc).isoformat()}
    except Exception as exc:
        row["failure_screenshot"] = {"status": "ERROR", "reason": str(exc),
                                     "capture_utc": now.isoformat()}
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
