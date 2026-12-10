"""Shared preparation and attempt loop for rapid, fixed and search workflows."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import uuid4
import json
import math

from . import __version__
from .core import DeviceError, LinkError, PASS_COUNT, RunConfig, SAMPLES, UserStop, evaluate
from .stage5_sweep import next_power, next_quick_power, quick_bracket, FORMAL_PRECISION_DB
from .failure_screenshot import record_failure_screenshot


MAX_QUICK_COUNT = 1000


def quick_step_value(value):
    try:
        step = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("快速测试步长须为正数") from exc
    if not math.isfinite(step) or step < 0.0001 or round(step, 4) != step:
        raise ValueError("快速测试步长须为正数，最小0.0001 dB，最多四位小数")
    return step


def quick_count_value(value):
    try:
        count = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("快速测试次数须为正整数") from exc
    if not 1 <= count <= MAX_QUICK_COUNT:
        raise ValueError(f"快速测试次数须在1到{MAX_QUICK_COUNT}之间")
    return count


@dataclass(frozen=True)
class TestPlan:
    __test__ = False
    power_dbm: float
    reference_lat: float
    reference_lon: float
    scenario_id: str
    calibration_ref: str
    mode: str = "fixed"
    minimum_dbm: float = -140
    maximum_dbm: float = -110
    maximum_levels: int = 25
    quick_count: int = 1
    observation_s: float = 30
    settle_s: float = 2
    consecutive_invalid: int = 3
    maximum_invalid: int = 8
    task_timeout_s: float = 7200
    mock: bool = False
    quick_sweep: bool = False
    quick_step_db: float = 1.0
    quick_minimum_dbm: float = -140.0
    quick_maximum_dbm: float = -110.0
    search_precision_db: float = FORMAL_PRECISION_DB

    def __post_init__(self):
        numbers = (self.power_dbm, self.settle_s, self.task_timeout_s)
        if not all(math.isfinite(value) for value in numbers):
            raise ValueError("功率和时间必须为有限值")
        if self.mode not in {"quick", "fixed", "search"}:
            raise ValueError("测试模式无效")
        if type(self.quick_count) is not int or not 1 <= self.quick_count <= MAX_QUICK_COUNT:
            raise ValueError(f"快速测试次数须为1到{MAX_QUICK_COUNT}之间的整数")
        if self.quick_sweep:
            quick_step_value(self.quick_step_db)
            if (self.mode != "quick"
                    or not math.isfinite(self.quick_minimum_dbm)
                    or not math.isfinite(self.quick_maximum_dbm)
                    or not self.quick_minimum_dbm <= self.power_dbm <= self.quick_maximum_dbm
                    or not 1 <= self.maximum_levels <= 200):
                raise ValueError("快速下探步长、功率下限或档数无效")
        if self.mode == "search":
            if (not all(math.isfinite(v) and round(v, 4) == v for v in
                        (self.power_dbm, self.minimum_dbm, self.maximum_dbm, self.search_precision_db))
                    or not self.minimum_dbm <= self.power_dbm <= self.maximum_dbm):
                raise ValueError("自动搜索功率须为范围内的有限值，最多四位小数")
            if not 0.0001 <= self.search_precision_db <= self.maximum_dbm - self.minimum_dbm:
                raise ValueError("搜索精度须为正数且不超过搜索范围（最小 0.0001 dB）")
            if not 1 <= self.maximum_levels <= 200:
                raise ValueError("最大搜索档数须在 1 到 200 之间")
        if not 1 <= self.consecutive_invalid <= self.maximum_invalid or not 1 <= self.task_timeout_s or not 0 <= self.settle_s <= 300:
            raise ValueError("时间或 INVALID 限制无效")
        self.evaluation_config()

    def evaluation_config(self):
        return RunConfig(-200, 1, scenario_id=self.scenario_id, scenario_hash=self.scenario_id,
                         reference_lat=self.reference_lat, reference_lon=self.reference_lon,
                         calibration_ref=self.calibration_ref, startup_mode="COLD",
                         observation_s=self.observation_s, scenario_signals="8 GPS",
                         power_definition="calibrated DUT reference plane dBm", mock=self.mock)


class TaskStop:
    def __init__(self, event, timeout):
        self.event = event
        self.deadline = monotonic() + timeout

    def is_set(self):
        return self.event.is_set() or monotonic() >= self.deadline

    def check(self):
        if self.event.is_set():
            raise UserStop("USER_STOP")
        if monotonic() >= self.deadline:
            raise UserStop("TASK_TIMEOUT")

    def wait(self, seconds):
        self.event.wait(max(0, min(seconds, self.deadline - monotonic())))
        return self.is_set()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _persist(path, record):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def _progress(phone, stage, **kwargs):
    callback = getattr(phone, "progress", None)
    if callback is not None:
        callback(stage, **kwargs)


def _progress_context(phone, power, number, total, valid, batch):
    callback = getattr(phone, "progress_context_for", None)
    if callback is not None:
        callback(power, number, total, valid, batch)


def _attempt(config, power, gss, phone, stop):
    """Return the verdict, raw telemetry and any fault requiring immediate stop."""
    raw = None
    gss_operation = True
    try:
        stop.check()
        _progress(phone, "POWER", detail="核验本轮仪表功率")
        if not gss.verify_power_dbm(power):
            raise DeviceError("本轮采集前功率未核验")
        gss_operation = False
        phone.prepare("COLD")
        stop.check()
        raw = phone.attempt(config.reference, config.observation_s)
        stop.check()
        gss_operation = True
        _progress(phone, "RESULT", detail="核验功率与定位结果")
        if not gss.verify_power_dbm(power):
            raise DeviceError("本轮采集后场景或功率异常")
        gss_operation = False
        if not isinstance(raw, dict):
            raise DeviceError("手机未返回有效的原始遥测")
        try:
            json.dumps(raw, allow_nan=False)
        except (ValueError, TypeError) as exc:
            raw = None
            raise DeviceError("手机原始遥测无法归档") from exc
        return evaluate(config, raw), raw, None
    except (DeviceError, OSError, ValueError, TypeError, UserStop) as exc:
        fatal = exc if gss_operation or isinstance(exc, (LinkError, OSError, UserStop)) else None
        return {"status": "INVALID", "reason": str(exc)}, raw, fatal


def _statistics(level):
    for prefix, key in (("ttff", "ttff_s"), ("error", "horizontal_error_m")):
        values = [item[key] for item in level["attempts"]
                  if item["status"] in {"PASS", "FAIL"} and item.get(key) is not None]
        if values:
            level[prefix + "_statistics"] = {
                "min": min(values), "max": max(values), "mean": sum(values) / len(values),
            }
    level["success_rate"] = level["passed"] / level["valid"] if level["valid"] else None


def formal_decision(level):
    """A fixed 19-of-20 outcome is irrevocable after 19 PASS or 2 FAIL."""
    if level["passed"] >= PASS_COUNT:
        return "PASS"
    if level["failed"] > SAMPLES - PASS_COUNT:
        return "FAIL"
    return None


def run_task(plan, gss, phone, directory, stop=None, notify=None, evidence=None):
    """Each trial is journaled before progressing, including interrupted attempts."""
    stop = stop if isinstance(stop, TaskStop) else TaskStop(stop or Event(), plan.task_timeout_s)
    notify = notify or (lambda *_: None)
    directory = Path(directory)
    if directory.exists() and any(directory.iterdir()):
        raise FileExistsError("任务目录非空，禁止覆盖原始记录")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "task.json"
    record = {"run_id": str(uuid4()), "started_utc": _now(), "software_version": __version__,
              "mode": plan.mode, "mock": plan.mock, "status": "RUNNING", "plan": asdict(plan),
              "environment": evidence or {}, "levels": [], "confirmed_threshold_dbm": None}
    if plan.mode != "quick":
        record["formal_sample_policy"] = {"maximum_valid": SAMPLES, "required_pass": PASS_COUNT,
                                          "failure_limit": SAMPLES - PASS_COUNT + 1,
                                          "early_decision": True}
    config = plan.evaluation_config()
    _persist(path, record)
    gss_touched = phone_touched = False
    power = plan.power_dbm
    phase = "仪表预检"
    try:
        stop.check()
        notify("PHASE", {"stage": "POWER", "detail": phase})
        record["instrument"] = gss.preflight()
        stop.check()
        phase = "初始化手机任务"
        notify("PHASE", {"stage": "CHECK", "detail": phase})
        phone_touched = True
        record["phone"] = phone.preflight()
        _persist(path, record)
        stop.check()
        gss_touched = True
        phase = "场景准备与时间对齐"
        notify("PHASE", {"stage": "ALIGN", "detail": phase})
        _progress_context(phone, power, None, plan.quick_count if plan.mode == "quick" else SAMPLES, 0, 1)
        _progress(phone, "POWER", detail="准备仪表场景与时间对齐")
        gss.start_scenario(plan.scenario_id)
        alignment = getattr(gss, "time_evidence", None)
        if alignment:
            record["scenario_time_alignment"] = alignment
            record["environment"]["scenario_time"] = alignment["readback_utc"]
            record["environment"]["scenario_time_source"] = alignment["source"]
            _persist(path, record)
            notify("TIME_SYNC", alignment)
        completed = {}
        formal_visits = {}
        formal_fine = False
        quick_step = plan.quick_step_db
        while power is not None:
            stop.check()
            level = {"power_dbm": power, "status": "RUNNING", "valid": 0,
                     "passed": 0, "failed": 0, "invalid": 0, "attempts": []}
            if plan.quick_sweep:
                level["search_step_db"] = quick_step
            if plan.mode == "search":
                visits = formal_visits.setdefault(power, [])
                level["power_visit"] = len(visits) + 1
                level["search_batch"] = len(record["levels"]) + 1
                level["boundary_recheck"] = bool(visits)
            record["levels"].append(level)
            _persist(path, record)
            notify("LEVEL", level.copy())
            try:
                phase = "设定及核验功率"
                notify("PHASE", {"stage": "POWER", "detail": phase})
                _progress_context(phone, power, None, plan.quick_count if plan.mode == "quick" else SAMPLES,
                                  0, len(record["levels"]))
                _progress(phone, "POWER", detail="设置仪表功率")
                gss.set_power_dbm(power)
                _progress(phone, "POWER", detail="等待功率稳定", wait_s=plan.settle_s)
                getattr(phone, "wait_with_heartbeat", stop.wait)(plan.settle_s)
                stop.check()
                verified = gss.verify_power_dbm(power)
                if verified is not True:
                    raise DeviceError("设定功率未核验")
                level["power_evidence"] = getattr(gss, "power_evidence", None)
                notify("POWER", {"power_dbm": power, "evidence": level["power_evidence"]})
            except (DeviceError, OSError, ValueError, UserStop) as exc:
                item = {"number": 1, "utc": _now(), "power_dbm": power, "elapsed_s": 0,
                        "status": "INVALID", "reason": str(exc)}
                level["attempts"].append(item)
                level["invalid"] += 1
                _persist(path, record)
                record_failure_screenshot(directory, len(record["levels"]), item, phone, stop)
                _persist(path, record)
                notify("ATTEMPT", item)
                raise
            consecutive = 0
            while ((level["valid"] if plan.quick_sweep else len(level["attempts"])) < plan.quick_count
                   if plan.mode == "quick" else formal_decision(level) is None and level["valid"] < SAMPLES):
                stop.check()
                started = monotonic()
                number = len(level["attempts"]) + 1
                begin_sample = getattr(phone, "begin_sample", None)
                if begin_sample is not None:
                    begin_sample()
                _progress_context(phone, power, number, plan.quick_count if plan.mode == "quick" else SAMPLES,
                                  level["valid"], len(record["levels"]))
                notify("TRIAL", {"power_dbm": power, "number": number, "started_monotonic": started})
                phase = "执行单轮采集与判定"
                notify("PHASE", {"stage": "ACQUIRE", "detail": phase})
                verdict, raw, fault = _attempt(config, power, gss, phone, stop)
                item = {**verdict, "number": number, "power_dbm": power, "utc": _now(),
                        "elapsed_s": round(monotonic() - started, 3), "raw": raw,
                        "visible_satellites": raw.get("visible_satellites") if isinstance(raw, dict) else None}
                if begin_sample is not None:
                    item["screen"] = phone.screen_evidence()
                level["attempts"].append(item)
                if verdict["status"] == "INVALID":
                    consecutive += 1
                    level["invalid"] += 1
                else:
                    consecutive = 0
                    level["valid"] += 1
                    level["passed"] += int(verdict["status"] == "PASS")
                    level["failed"] += int(verdict["status"] == "FAIL")
                _statistics(level)
                if verdict["status"] == "INVALID":
                    _progress(phone, "ERROR", detail=verdict.get("reason", "本轮无效"), verdict="INVALID", terminal=True)
                else:
                    _progress(phone, "SAVE", detail="保存本轮结果与必要截图", verdict=verdict["status"], terminal=True)
                _persist(path, record)
                if item["status"] in ("FAIL", "INVALID"):
                    record_failure_screenshot(directory, len(record["levels"]), item, phone, stop)
                    _persist(path, record)
                notify("ATTEMPT", item)
                if verdict["status"] != "INVALID":
                    _progress_context(phone, power, number, plan.quick_count if plan.mode == "quick" else SAMPLES,
                                      level["valid"], len(record["levels"]))
                    _progress(phone, "ROUND_DONE", detail="本轮已保存", verdict=verdict["status"], terminal=True)
                if fault is not None:
                    raise fault
                if consecutive >= plan.consecutive_invalid or level["invalid"] >= plan.maximum_invalid:
                    raise DeviceError("INVALID_LIMIT")
            stop.check()
            level["status"] = "FINISHED"
            if plan.quick_sweep:
                level["verdict"] = "PASS" if level["passed"] == plan.quick_count else "FAIL"
                completed[power] = level["verdict"]
                passed, failed = quick_bracket(completed)
                candidate, reason, next_step = next_quick_power(
                    completed, power, plan.quick_minimum_dbm, plan.quick_maximum_dbm,
                    plan.quick_step_db, plan.maximum_levels)
                width = round(passed - failed, 8) if passed is not None and failed is not None else None
                record.update(quick_candidate_dbm=passed, quick_failed_dbm=failed,
                              quick_bracket_width_db=width,
                              quick_boundary_found=reason == "QUICK_BOUNDARY", reason=reason)
                _persist(path, record)
                notify("QUICK_LEVEL", {"power_dbm": power, "verdict": level["verdict"],
                                      "candidate_dbm": passed, "failed_dbm": failed,
                                      "width_db": width, "next_power_dbm": candidate,
                                      "next_step_db": next_step})
                stop.check()
                power, quick_step = candidate, next_step
                continue
            if plan.mode != "quick":
                level["verdict"] = formal_decision(level)
                level["completion_reason"] = ("PASS_TARGET_REACHED" if level["verdict"] == "PASS"
                                              else "FAIL_LIMIT_REACHED")
                level["skipped_valid"] = SAMPLES - level["valid"]
                completed[power] = level["verdict"]
            _persist(path, record)
            if plan.mode != "quick":
                notify("FORMAL_LEVEL", {key: level[key] for key in
                       ("power_dbm", "verdict", "valid", "passed", "failed", "invalid",
                        "completion_reason", "skipped_valid")})
            if plan.mode != "search":
                record["reason"] = "QUICK_COMPLETE" if plan.mode == "quick" else "FIXED_COMPLETE"
                break
            formal_visits[power].append(level["verdict"])
            unstable = sorted(p for p, results in formal_visits.items() if len(set(results)) > 1)
            passed, failed = quick_bracket(completed)
            formal_fine = formal_fine or (passed is not None and failed is not None)
            candidate, reason = next_power(completed, power, plan.minimum_dbm, plan.maximum_dbm,
                                           plan.maximum_levels, plan.search_precision_db, plan.power_dbm,
                                           fine=formal_fine)
            width = round(passed - failed, 8) if passed is not None and failed is not None else None
            # A neighboring PASS/FAIL pair warrants one independent repeat of the
            # failed batch. If it passes, keep walking at fine resolution.
            recheck = False
            if reason == "ADJACENT_BOUNDARY" and len(formal_visits[failed]) == 1:
                if len(record["levels"]) < plan.maximum_levels:
                    candidate, reason, recheck = failed, None, True
                else:
                    reason = "MAX_LEVELS_REACHED"
            elif reason == "ADJACENT_BOUNDARY" and unstable:
                reason = "UNSTABLE_BOUNDARY"
            if candidate is not None and len(record["levels"]) >= plan.maximum_levels:
                candidate, reason, recheck = None, "MAX_LEVELS_REACHED", False
            record.update(search_pass_dbm=passed, search_fail_dbm=failed, search_bracket_width_db=width,
                          search_unstable_powers_dbm=unstable, reason=reason)
            _persist(path, record)
            notify("SEARCH_LEVEL", {"power_dbm": power, "verdict": level["verdict"],
                                    "pass_dbm": passed, "fail_dbm": failed, "width_db": width,
                                    "precision_db": plan.search_precision_db, "next_power_dbm": candidate,
                                    "boundary_recheck": recheck, "unstable_powers_dbm": unstable})
            stop.check()
            power = candidate
        passes = [power for power, verdict in completed.items() if verdict == "PASS"]
        record["weakest_tested_pass_dbm"] = min(passes, default=None)
        if record.get("reason") == "ADJACENT_BOUNDARY":
            record["confirmed_threshold_dbm"] = record["weakest_tested_pass_dbm"]
        if plan.mode == "fixed":
            record["verdict"] = record["levels"][0]["verdict"]
        record["status"] = "FINISHED"
        _progress(phone, "FINISHED", detail="测试任务结束，正在安全停止", terminal=True)
    except Exception as exc:
        reason = "TASK_TIMEOUT" if isinstance(exc, UserStop) and not stop.event.is_set() and stop.is_set() else str(exc)
        record["status"] = "STOPPED" if isinstance(exc, UserStop) and reason == "USER_STOP" else "PAUSED"
        record["reason"] = reason
        if record["status"] == "PAUSED":
            record["failure_stage"] = getattr(phone, "progress_stage", None) if phase == "执行单轮采集与判定" else phase
            record["failure_stage"] = record["failure_stage"] or phase
            notify("PHASE", {"stage": "ERROR", "detail": f"{record['failure_stage']} · {reason}"})
        _progress(phone, "STOPPED" if record["status"] == "STOPPED" else "ERROR",
                  detail=reason, terminal=True)
        if plan.quick_sweep:
            record["quick_boundary_found"] = False
        if record["levels"] and record["levels"][-1]["status"] == "RUNNING":
            record["levels"][-1]["status"] = record["status"]
    finally:
        issues = []
        for name, touched, cleanup in (("phone", phone_touched, phone.stop_run),
                                       ("GSS7000", gss_touched, gss.safe_stop)):
            if not touched:
                continue
            try:
                if cleanup() is not True:
                    raise DeviceError("安全停止未确认")
            except Exception as exc:
                issues.append(f"{name}: {exc}")
        if issues:
            record["status"] = "PAUSED"
            record["shutdown_issues"] = issues
            record.pop("verdict", None)
            record["confirmed_threshold_dbm"] = None
            if plan.quick_sweep:
                record["quick_boundary_found"] = False
        if phone_touched and getattr(phone, "last_status", None) is not None:
            record["phone_last_power"] = phone.last_status
        record["finished_utc"] = _now()
        _persist(path, record)
    return record
