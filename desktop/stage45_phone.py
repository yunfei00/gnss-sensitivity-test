"""Real USB/ADB phone adapter for P4/P5 using protocol v1 and SQLite event audit."""
from pathlib import Path
import json
from datetime import datetime, timezone
from .adb import capture_screenshot, run_adb
from time import monotonic, sleep
from uuid import uuid4

from .core import DeviceError, LinkError, RunConfig, UserStop
from .phone import PhoneSession
from .satellite_cn0 import ranked_satellites, attach_satellite_frame
from .storage import Store
from .transports import AdbTransport


LOCATION_OFF_S = 2.0
ASSISTANCE_WAIT_S = 30.0
HEARTBEAT_S = 3.0
CELLULAR_RETRY_INTERVAL_S = 2.0
CELLULAR_RECOVERY_TIMEOUT_S = 30.0
LOCATION_READY_TIMEOUT_S = 5.0
LOCATION_READY_POLL_S = 0.5
POWER_FIELDS = ("screen_interactive", "display_state", "wake_lock_held", "power_save_mode",
                "device_idle_mode", "battery_optimization_exempt", "charging", "battery_level",
                "last_gnss_callback_elapsed_ns")


class UsbGnssAdapter:
    def __init__(self, usb, adb, db_path, preparation, log=None, stop=None,
                 *, startup_mode="HOT", observation_s=30.0,
                 location_off_s=LOCATION_OFF_S, assistance_wait_s=ASSISTANCE_WAIT_S,
                 require_screen_off=False, notify=None):
        self.usb, self.adb = usb, adb
        self.db_path = Path(db_path)
        self.preparation = preparation
        self.startup_mode = startup_mode
        self.observation_s = observation_s
        self.location_off_s = location_off_s
        self.assistance_wait_s = assistance_wait_s
        self.stop = stop
        self.log = log or (lambda *_: None)
        self.transport = None
        self.store = None
        self.phone = None
        self.run_id = None
        self.prepared = None
        self.instance_id = None
        self.restore_location = False
        self.require_screen_off = require_screen_off
        self.notify = notify or (lambda *_: None)
        self.monitor_power = False
        self.configured = False
        self.last_contact = 0
        self.last_status = None
        self.power_trace = []
        self.power_anchor = None
        self.sample_attempt = None
        self.sample_complete = False
        self.progress_supported = False
        self.progress_context = {}
        self.progress_stage = None
        self.progress_sequence = 0

    def progress_context_for(self, power, number=None, total=None, valid=0, batch=None):
        self.progress_context = {"power_dbm": power, "number": number, "total": total,
                                 "valid": valid, "batch": batch}

    def progress(self, stage, *, detail="", wait_s=None, verdict=None, terminal=False):
        """Negotiated display-only PING payload; no extra socket or GNSS request."""
        self.notify("PHASE", {"stage": stage, "detail": detail, "wait_s": wait_s})
        if not self.progress_supported or not self.configured or self.phone is None:
            return
        self.progress_sequence += 1
        if stage in ("ERROR", "STOPPED"):
            failed_stage = self.progress_stage
        else:
            failed_stage = None
            self.progress_stage = stage
        data = {**self.progress_context, "sequence": self.progress_sequence, "stage": stage,
                "detail": str(detail)[:500], "wait_s": wait_s, "verdict": verdict,
                "failed_stage": failed_stage}
        try:
            try:
                status = self.phone.command("PING", payload={"test_progress": data})
            except LinkError:
                raise
            except DeviceError as exc:
                # A correlated ERROR may only reject the optional display payload.
                self.log(f"手机阶段展示被拒绝 [{stage}]: {exc}；使用普通 PING 复核")
                status = self.phone.command("PING")
                self.progress_supported = False
            self._record_status(status)
            if self.monitor_power:
                self._check_status(status)
            elif (status.get("instance_id") != self.instance_id or status.get("active_run") != self.run_id
                  or status.get("local_stop") is True):
                raise LinkError("手机服务实例或任务状态变化")
        except (DeviceError, OSError) as exc:
            self.log(f"手机进度同步失败 [{stage}]: {exc}")
            if not terminal:
                raise

    def preflight(self):
        self.usb.check()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.store = Store(self.db_path)
        self.store.__enter__()
        try:
            config = RunConfig(-200, 1, scenario_id="field-gnss",
                               scenario_hash="field-gnss-audit",
                               calibration_ref="external-calibration",
                               scenario_signals="GPS", mock=False,
                               startup_mode=self.startup_mode, observation_s=self.observation_s)
            self.run_id = self.store.create_run(config)
            self.transport = AdbTransport(self.usb, self.adb)
            self.transport.connect()
            self.phone = PhoneSession(self.transport, self.store, self.run_id, self._event)
            hello = self.phone.command("HELLO")
            if hello.get("ready") is not True or not hello.get("instance_id"):
                raise DeviceError("手机定位服务未准备好")
            if hello.get("active_attempt") is not None:
                raise DeviceError("手机已有其他活动试验")
            self.instance_id = hello["instance_id"]
            self.monitor_power = hello.get("screen_off_monitor") is True
            self.progress_supported = hello.get("test_progress_v1") is True
            self.progress_sequence = 0
            self.progress_context = {}
            self.progress_stage = None
            if self.require_screen_off and not self.monitor_power:
                raise DeviceError("手机 APP 不支持灭屏运行保障，请升级至 Android APP v0.2.0")
            arguments = {"startup_mode": self.startup_mode}
            if self.monitor_power:
                arguments["screen_off_monitor"] = True
            configured = self.phone.command("CONFIGURE_RUN", payload=arguments)
            self.configured = True
            if self.monitor_power:
                self._check_status(configured)
                self._record_status(configured)
            self.log("手机 HELLO: " + str(hello.get("model")))
            return {**hello, **({"power_at_configure": self.last_status} if self.monitor_power else {})}
        except Exception:
            self.stop_run()
            raise

    def _check_stop(self):
        if self.stop is not None and self.stop.is_set():
            raise UserStop("USER_STOP")

    def _wait_preparation(self, seconds):
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            self._check_stop()
            self.usb.check()
            self.heartbeat()
            delay = min(0.2, max(0, deadline - monotonic()))
            if self.stop is not None:
                self.stop.wait(delay)
            else:
                sleep(delay)
        self._check_stop()

    def wait_with_heartbeat(self, seconds):
        self._wait_preparation(seconds)

    def _check_status(self, status):
        if (status.get("instance_id") != self.instance_id or status.get("active_run") != self.run_id
                or status.get("local_stop") is True):
            raise LinkError("手机服务实例或任务状态变化: " + str(status.get("last_error") or "RUN_CHANGED"))
        if status.get("wake_lock_held") is not True:
            raise LinkError("手机 WakeLock 未持有，灭屏运行保障失败: " + str(status.get("last_error") or "WAKE_LOCK_UNAVAILABLE"))

    def _record_status(self, status):
        self.last_contact = monotonic()
        if self.monitor_power:
            self.last_status = {key: status.get(key) for key in POWER_FIELDS}
            self.notify("PHONE_POWER", self.last_status)
            time = status.get("power_sample_elapsed_ns")
            self._append_power(self.last_status, time, "PING_SNAPSHOT")

    def heartbeat(self):
        if not self.configured or monotonic() - self.last_contact < HEARTBEAT_S:
            return
        self.last_contact = monotonic()
        if self.monitor_power:
            status = self.phone.command("PING")
            self._record_status(status)
            self._check_status(status)

    def begin_sample(self):
        self.power_trace = []
        self.sample_attempt = None
        self.sample_complete = False
        self.power_anchor = None

    def _append_power(self, state, time, event, utc=None):
        if self.power_anchor is None or type(time) is not int or time < self.power_anchor:
            return
        fields = {key: state.get(key) for key in POWER_FIELDS if key != "last_gnss_callback_elapsed_ns"}
        if event != "PING_SNAPSHOT" or not self.power_trace or self.power_trace[-1]["state"] != fields:
            self.power_trace.append({"elapsed_ns": time, "utc": utc, "event": event, "state": fields})

    def _event(self, kind, event):
        self.log(kind + " " + str(event.get("seq")))
        payload = event["payload"]
        if (kind == "DEVICE_STATUS" and payload.get("power_event")
                and event["attempt_id"] in (None, self.sample_attempt)):
            self._append_power(payload, event.get("monotonic_ns"), payload["power_event"], event.get("utc_timestamp"))

    def screen_evidence(self):
        trace = sorted(self.power_trace, key=lambda item: item["elapsed_ns"])
        states = {item["state"]["display_state"] for item in trace}
        boundaries = {item["event"] for item in trace}
        if len(states - {None}) > 1 or {"INTERACTIVE_ON", "INTERACTIVE_OFF"} & boundaries:
            display = "MIXED"
        elif (not self.sample_complete or not {"ATTEMPT_START", "ATTEMPT_END"}.issubset(boundaries)
              or not states or None in states):
            display = "UNKNOWN"
        else:
            display = next(iter(states))
        return {"display": display, "states": trace, "last_status": self.last_status,
                "supported": self.monitor_power}

    def _shell(self, *args, cleanup=False):
        if not cleanup:
            self._check_stop()
            self.heartbeat()
        self.usb.check()
        started = monotonic()
        timestamp = datetime.now(timezone.utc).isoformat()
        outcome = "ERROR"
        response = None
        try:
            response = run_adb(self.adb, "shell", *args, serial=self.usb.device.serial)
            if any(word in response.lower() for word in
                   ("exception", "permission denial", "unknown command", "error:", "not supported")):
                raise DeviceError("ADB 命令未成功: " + response)
            outcome = "OK"
            return response
        except Exception as exc:
            response = str(exc)
            raise
        finally:
            if self.store is not None:
                self.store.device_log(self.run_id, "phone_adb", args[0], list(args),
                                      response, monotonic() - started, outcome, timestamp)
            self.log("ADB " + " ".join(args) + ": " + outcome + " " + str(response))

    def _location(self, mode, cleanup=False):
        self._shell("settings", "put", "secure", "location_mode", str(mode), cleanup=cleanup)
        actual = self._shell("settings", "get", "secure", "location_mode", cleanup=cleanup)
        if actual != str(mode):
            raise DeviceError(f"location_mode 回读失败: 期望 {mode}, 实际 {actual}")
        enabled = self._shell("cmd", "location", "is-location-enabled", cleanup=cleanup)
        if enabled.lower() != ("false" if mode == 0 else "true"):
            raise DeviceError("位置服务实际开关状态与配置不一致")
        return actual

    def _idle_status(self, mode, *, stage="启动准备检查", ready_wait_s=0):
        # Only a temporary readiness failure immediately after enabling location may be retried.
        # Never retry or repair a changed session, active/prepared attempt, manual task or local stop.
        started = monotonic()
        deadline = started + ready_wait_s
        waiting = False
        while True:
            self._check_stop()
            status = self.phone.command("PING")
            self._record_status(status)
            context = {
                key: status.get(key, "MISSING") for key in (
                    "ready", "location_fault", "manual_active", "active_attempt",
                    "prepared_attempt", "active_run", "instance_id", "local_stop",
                    "wake_lock_held", "last_error", "app_version")
            }
            context.update(expected_run=self.run_id, expected_instance=self.instance_id)
            detail = json.dumps(context, ensure_ascii=False, sort_keys=True)
            prefix = f"{stage}（{mode}）："
            if self.monitor_power:
                try:
                    self._check_status(status)
                except LinkError as exc:
                    self.log(prefix + str(exc) + "；" + detail)
                    raise LinkError(prefix + str(exc) + "；" + detail) from exc
            if self.instance_id is not None and status.get("instance_id") != self.instance_id:
                reason = "手机服务实例变化"
            elif self.run_id is not None and status.get("active_run") != self.run_id:
                reason = "手机测试会话变化"
            elif status.get("local_stop") is True:
                reason = "手机端已停止测试"
            elif status.get("active_attempt") is not None:
                reason = "上一轮试验尚未结束"
            elif status.get("prepared_attempt") is not None:
                reason = "手机仍有已准备但未执行的试验"
            elif status.get("manual_active") is True:
                reason = "手机仍在独立采集"
            elif status.get("ready") is not True:
                fault = status.get("location_fault")
                reason = {"GPS_DISABLED": "系统定位或 GPS 尚未开启",
                          "LOCATION_PERMISSION_LOST": "精确定位权限不可用"}.get(
                              fault, "手机定位服务未就绪")
                remaining = deadline - monotonic()
                # Older APPs do not report location_fault. A literal false readiness with
                # the same idle session is the only legacy case allowed to wait here.
                if (status.get("ready") is False and fault in (None, "GPS_DISABLED")
                        and remaining > 0 and ready_wait_s > 0):
                    if not waiting:
                        self.log(prefix + "等待定位服务恢复；" + detail)
                    waiting = True
                    self._wait_preparation(min(LOCATION_READY_POLL_S, remaining))
                    continue
                if waiting:
                    reason += f"（恢复等待已达 {ready_wait_s:g} 秒）"
            else:
                if waiting:
                    self.log(prefix + f"定位服务已恢复，等待 {monotonic() - started:.1f} 秒")
                return status
            self.log(prefix + reason + "；" + detail)
            raise DeviceError(prefix + reason + "；" + detail)

    @staticmethod
    def _network_evidence(status):
        return {key: status[key] if key in status else "MISSING" for key in
                ("cellular_default_network", "wifi_connected", "app_version")}

    def _require_cellular(self, status, stage):
        network = self._network_evidence(status)
        detail = json.dumps(network, ensure_ascii=False, sort_keys=True)
        self.log(stage + " · 手机网络状态: " + detail)
        if status.get("cellular_default_network") is True and status.get("wifi_connected") is False:
            return
        if any(type(status.get(key)) is not bool for key in
               ("cellular_default_network", "wifi_connected")):
            cause = "网络状态字段缺失或类型异常，请核查实际安装的 APP 与协议"
        elif status["wifi_connected"]:
            cause = "默认网络为 Wi-Fi，请检查 Wi-Fi 或自动切换设置"
        else:
            cause = "蜂窝数据不是默认网络或当前默认网络不可用，请检查 SIM/LTE 及屏蔽箱内网络"
        raise DeviceError(stage + "蜂窝网络状态无法确认：" + cause + "；" + detail)

    def _wait_cellular(self, status, stage, mode, evidence):
        """Retry only network availability, not missing protocol fields or broken sessions."""
        started = monotonic()
        deadline = started + CELLULAR_RECOVERY_TIMEOUT_S
        attempts = []
        recovered = False
        try:
            while True:
                self._check_stop()
                elapsed = monotonic() - started
                attempts.append({"elapsed_s": round(elapsed, 3), **self._network_evidence(status)})
                try:
                    self._require_cellular(status, stage)
                except DeviceError as exc:
                    if any(type(status.get(key)) is not bool for key in
                           ("cellular_default_network", "wifi_connected")):
                        raise
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        self.notify("CELLULAR_TIMEOUT", {"stage": stage, "elapsed_s": round(monotonic() - started, 1)})
                        raise DeviceError(f"{exc}；网络恢复等待已达 {CELLULAR_RECOVERY_TIMEOUT_S:g} 秒") from exc
                    if len(attempts) == 1:
                        self.progress("NETWORK", detail=stage + "：等待 LTE 恢复", wait_s=CELLULAR_RECOVERY_TIMEOUT_S)
                    self.notify("CELLULAR_WAIT", {"stage": stage, "elapsed_s": round(elapsed, 1),
                                                 "timeout_s": CELLULAR_RECOVERY_TIMEOUT_S})
                    self._wait_preparation(min(CELLULAR_RETRY_INTERVAL_S, remaining))
                    self._check_stop()
                    status = self._idle_status(mode)
                else:
                    recovered = len(attempts) > 1
                    if recovered:
                        self.log(f"{stage}蜂窝网络已恢复，等待 {elapsed:.1f} 秒")
                        self.notify("CELLULAR_RECOVERED", {"stage": stage, "elapsed_s": round(elapsed, 1)})
                    return status, recovered
        finally:
            evidence.append({"stage": stage, "elapsed_s": round(monotonic() - started, 3),
                             "recovered": recovered, "checks": attempts})

    def _auto_cold(self, mode, attempt_id, before):
        # This is the requested assisted-cold workflow, not a standalone RF-only cold start.
        started = monotonic()
        evidence = {"procedure": "AUTO_" + mode, "attempt_id": attempt_id,
                    "started_utc": datetime.now(timezone.utc).isoformat(),
                    "cellular_before": False, "network_before": self._network_evidence(before),
                    "network_recovery": [],
                    "location_off_s": self.location_off_s,
                    "assistance_wait_s": self.assistance_wait_s, "cold_reset_verification": "NOT_VERIFIED",
                    "aid_deletion": "NOT_REQUESTED", "aid_download": "NOT_VERIFIED"}
        outcome = "ERROR"
        try:
            self.progress("NETWORK", detail="检查 LTE 默认网络")
            before, _ = self._wait_cellular(before, "辅助准备前", mode, evidence["network_recovery"])
            evidence["cellular_before"] = True
            evidence["network_before"] = self._network_evidence(before)
            self.progress("LOCATION_OFF", detail="正在关闭系统定位")
            self.restore_location = True
            evidence["location_off_readback"] = self._location(0)
            self.progress("LOCATION_OFF", detail="定位已关闭，等待引擎停止", wait_s=self.location_off_s)
            self._wait_preparation(self.location_off_s)
            self.progress("LOCATION_ON", detail="重新开启系统定位")
            evidence["location_on_readback"] = self._location(3)
            self.restore_location = False
            # Android may clean up the HAL when location is off. Send the deletion
            # request after enabling it, before the assistance waiting window.
            self.progress("LOCATION_ON", detail="检查定位服务恢复状态")
            ready_started = monotonic()
            restored = self._idle_status(mode, stage="恢复定位后", ready_wait_s=LOCATION_READY_TIMEOUT_S)
            evidence["location_ready_wait_s"] = round(monotonic() - ready_started, 3)
            evidence["network_after_location_on"] = self._network_evidence(restored)
            self.log("恢复定位后网络状态: " + json.dumps(evidence["network_after_location_on"], ensure_ascii=False))
            self.progress("DELETE_AID", detail="发送辅助数据清除请求")
            self._shell("cmd", "location", "providers", "send-extra-command", "gps", "delete_aiding_data")
            evidence["aid_deletion"] = "REQUEST_SENT_HAL_UNVERIFIED"
            self.log(f"等待 SIM 网络辅助数据准备 {self.assistance_wait_s:g} 秒；此阶段不计入 TTFF")
            self.progress("ASSISTANCE", detail="等待网络辅助数据（下载未验证）", wait_s=self.assistance_wait_s)
            self._wait_preparation(self.assistance_wait_s)
            self.progress("NETWORK", detail="辅助等待结束，复核 LTE 网络")
            after = self._idle_status(mode, stage="辅助数据等待结束后")
            evidence["network_after"] = self._network_evidence(after)
            try:
                after, recovered = self._wait_cellular(after, "辅助准备后", mode, evidence["network_recovery"])
            finally:
                checks = evidence["network_recovery"][-1]["checks"]
                if checks:
                    evidence["network_after"] = self._network_evidence(checks[-1])
            if recovered:
                # A late recovery must not silently shorten the assistance preparation window.
                self.notify("CELLULAR_ASSISTANCE_WAIT", {"seconds": self.assistance_wait_s})
                self.log(f"蜂窝网络恢复后重新等待辅助数据 {self.assistance_wait_s:g} 秒")
                self.progress("ASSISTANCE", detail="LTE 已恢复，重新等待辅助数据", wait_s=self.assistance_wait_s)
                self._wait_preparation(self.assistance_wait_s)
                self.progress("NETWORK", detail="重新检查 LTE 网络")
                after = self._idle_status(mode, stage="蜂窝网络恢复并等待辅助数据后")
            evidence["network_after"] = self._network_evidence(after)
            self._require_cellular(after, "辅助准备后")
            evidence["cellular_after"] = True
            evidence["status"] = "PREPARATION_SEQUENCE_COMPLETED"
            outcome = "OK"
            return json.dumps(evidence, ensure_ascii=False, sort_keys=True)
        except Exception as exc:
            evidence["error"] = str(exc)
            if self.restore_location:
                try:
                    self._location(3, cleanup=True)
                    self.restore_location = False
                except Exception as restore_exc:
                    evidence["restore_error"] = str(restore_exc)
            raise
        finally:
            if self.store is not None:
                self.store.device_log(self.run_id, "phone", "AUTO_COLD_PREPARE",
                                      {"mode": mode, "attempt_id": attempt_id}, evidence,
                                      monotonic() - started, outcome, evidence["started_utc"])
            self.log("启动准备审计: " + json.dumps(evidence, ensure_ascii=False))

    def prepare(self, mode):
        if self.phone is None:
            raise LinkError("手机未连接")
        if mode != self.startup_mode:
            raise DeviceError("本轮启动模式与运行配置不一致")
        self.prepared = None
        self._check_stop()
        self.progress("CHECK", detail="检查手机就绪、会话与上一轮状态")
        status = self._idle_status(mode, stage="本轮开始前")
        attempt_id = str(uuid4())
        self.sample_attempt = attempt_id
        self.power_anchor = status.get("power_sample_elapsed_ns")
        self._record_status(status)
        if mode in ("COLD", "AGPS"):
            evidence = self._auto_cold(mode, attempt_id, status)
        elif mode == "WARM":
            if self.preparation is None:
                raise DeviceError("WARM 需要真实现场准备证据")
            evidence = self.preparation(mode)
            self._idle_status(mode)
        else:
            evidence = ("AUTO_HOT: prior attempt stopped; PING ready and no active_attempt; "
                        "Android GPS_PROVIDER registers a fresh attempt and monotonic t0; "
                        "GNSS aiding state is intentionally not reset")
        if not isinstance(evidence, str) or not evidence.strip():
            raise DeviceError("缺少本轮 " + mode + " 启动准备证据")
        self._check_stop()
        self.prepared = (attempt_id, evidence)

    def attempt(self, reference, observation_s):
        if self.prepared is None:
            raise DeviceError("本轮未执行准备")
        if observation_s != self.observation_s:
            raise DeviceError("本轮观察时间与运行配置不一致")
        attempt_id, evidence = self.prepared
        self.prepared = None
        self._check_stop()
        self.progress("ACQUIRE", detail="准备启动正式 GNSS 采集")
        self.phone.command("PREPARE_ATTEMPT", attempt_id, {
            "startup_mode": self.startup_mode, "preparation_evidence": evidence})
        self._check_stop()
        started = self.phone.command("START_ATTEMPT", attempt_id, {
            "reference": reference,
            "observation_s": observation_s, "satellite_tolerance_ms": 2000})
        if self.monitor_power:
            self._record_status(started)
            self._check_status(started)
        deadline = monotonic() + observation_s + 8
        satellite_frames = []
        while monotonic() < deadline:
            if self.stop is not None and self.stop.is_set():
                raise UserStop("USER_STOP")
            self.transport.check_connection()
            events = list(self.phone.drain(check=self.transport.check_connection))
            self.last_contact = monotonic()
            for event in events:
                if event["attempt_id"] != attempt_id or event["type"] != "SATELLITE_STATUS":
                    continue
                entries = event["payload"].get("satellites", [])
                satellite_frames.append((event.get("monotonic_ns"), ranked_satellites(entries)))
            results = [event for event in events
                       if event["attempt_id"] == attempt_id and event["type"] == "ATTEMPT_RESULT"]
            if len(results) > 1:
                raise LinkError("收到重复试验最终结果")
            if results:
                payload = results[0]["payload"].copy()
                status = self._idle_status(self.startup_mode, stage="收到本轮最终结果后")
                if self.startup_mode in ("COLD", "AGPS"):
                    self._require_cellular(status, "定位后")
                self.progress("RESULT", detail="已收到手机结果，等待上位机判定")
                attach_satellite_frame(payload, satellite_frames)
                self.sample_complete = True
                return payload
            sleep(0.2)
        raise LinkError("未收到本轮 GNSS ATTEMPT_RESULT")

    def capture_failure_screenshot(self):
        return capture_screenshot(self.adb, self.usb)

    def stop_run(self):
        ok = True
        if self.restore_location:
            try:
                self._location(3, cleanup=True)
                self.restore_location = False
            except Exception as exc:
                self.log("位置服务恢复失败: " + str(exc))
                ok = False
        try:
            if self.phone is not None:
                self.phone.command("STOP_RUN")
                status = self.phone.command("GET_STATUS")
                ok = ok and status.get("active_attempt") is None
                if self.monitor_power:
                    self._record_status(status)
                    ok = ok and status.get("active_run") is None and status.get("wake_lock_held") is False
                list(self.phone.drain())
        except Exception as exc:
            self.log("STOP_RUN 失败: " + str(exc))
            self.notify("PHONE_LINK_ERROR", str(exc))
            ok = False
            if self.transport is not None and self.store is not None:
                try:
                    self.transport.reconnect()
                    list(self.phone.drain())  # Read-only recovery. Never reconfigure or restart the trial.
                except Exception as recovery:
                    self.log("无法补传中断前的审计: " + str(recovery))
        finally:
            if self.transport is not None:
                try:
                    self.transport.disconnect()
                except Exception as exc:
                    self.log("USB 断开失败: " + str(exc))
                    ok = False
            if self.store is not None:
                self.store.__exit__(None, None, None)
            self.store = None
            self.phone = None
            self.transport = None
            self.configured = False
            self.progress_supported = False
        return ok
