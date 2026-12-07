"""Real USB/ADB phone adapter for P4/P5 using protocol v1 and SQLite event audit."""
from pathlib import Path
import json
from datetime import datetime, timezone
from .adb import run_adb
from time import monotonic, sleep
from uuid import uuid4

from .core import DeviceError, LinkError, RunConfig, UserStop
from .phone import PhoneSession
from .storage import Store
from .transports import AdbTransport


LOCATION_OFF_S = 2.0
ASSISTANCE_WAIT_S = 30.0


class UsbGnssAdapter:
    def __init__(self, usb, adb, db_path, preparation, log=None, stop=None,
                 *, startup_mode="HOT", observation_s=30.0,
                 location_off_s=LOCATION_OFF_S, assistance_wait_s=ASSISTANCE_WAIT_S):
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
            self.phone = PhoneSession(self.transport, self.store, self.run_id,
                                      lambda kind, event: self.log(kind + " " + str(event.get("seq"))))
            hello = self.phone.command("HELLO")
            if hello.get("ready") is not True or not hello.get("instance_id"):
                raise DeviceError("手机定位服务未准备好")
            if hello.get("active_attempt") is not None:
                raise DeviceError("手机已有其他活动试验")
            self.instance_id = hello["instance_id"]
            self.phone.command("CONFIGURE_RUN", payload={"startup_mode": self.startup_mode})
            self.log("手机 HELLO: " + str(hello.get("model")))
            return hello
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
            delay = min(0.2, max(0, deadline - monotonic()))
            if self.stop is not None:
                self.stop.wait(delay)
            else:
                sleep(delay)
        self._check_stop()

    def _shell(self, *args, cleanup=False):
        if not cleanup:
            self._check_stop()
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

    def _idle_status(self, mode):
        status = self.phone.command("PING")
        if (status.get("ready") is not True or status.get("active_attempt") is not None
                or status.get("local_stop") is True
                or (self.instance_id is not None and status.get("instance_id") != self.instance_id)
                or (self.run_id is not None and status.get("active_run") != self.run_id)):
            raise DeviceError("手机未就绪、上一轮未结束或会话变化: " + mode)
        return status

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

    def _auto_cold(self, mode, attempt_id, before):
        # This is the requested assisted-cold workflow, not a standalone RF-only cold start.
        self._require_cellular(before, "辅助准备前")
        started = monotonic()
        evidence = {"procedure": "AUTO_" + mode, "attempt_id": attempt_id,
                    "started_utc": datetime.now(timezone.utc).isoformat(),
                    "cellular_before": True, "network_before": self._network_evidence(before),
                    "location_off_s": self.location_off_s,
                    "assistance_wait_s": self.assistance_wait_s, "cold_reset_verification": "NOT_VERIFIED",
                    "aid_deletion": "NOT_REQUESTED", "aid_download": "NOT_VERIFIED"}
        outcome = "ERROR"
        try:
            self.restore_location = True
            evidence["location_off_readback"] = self._location(0)
            self._wait_preparation(self.location_off_s)
            evidence["location_on_readback"] = self._location(3)
            self.restore_location = False
            # Android may clean up the HAL when location is off. Send the deletion
            # request after enabling it, before the assistance waiting window.
            evidence["network_after_location_on"] = self._network_evidence(self._idle_status(mode))
            self.log("恢复定位后网络状态: " + json.dumps(evidence["network_after_location_on"], ensure_ascii=False))
            self._shell("cmd", "location", "providers", "send-extra-command", "gps", "delete_aiding_data")
            evidence["aid_deletion"] = "REQUEST_SENT_HAL_UNVERIFIED"
            self.log(f"等待 SIM 网络辅助数据准备 {self.assistance_wait_s:g} 秒；此阶段不计入 TTFF")
            self._wait_preparation(self.assistance_wait_s)
            after = self._idle_status(mode)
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
        status = self._idle_status(mode)
        attempt_id = str(uuid4())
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
        self.phone.command("PREPARE_ATTEMPT", attempt_id, {
            "startup_mode": self.startup_mode, "preparation_evidence": evidence})
        self._check_stop()
        self.phone.command("START_ATTEMPT", attempt_id, {
            "reference": reference,
            "observation_s": observation_s, "satellite_tolerance_ms": 2000})
        deadline = monotonic() + observation_s + 8
        satellite_frames = []
        while monotonic() < deadline:
            if self.stop is not None and self.stop.is_set():
                raise UserStop("USER_STOP")
            self.transport.check_connection()
            events = list(self.phone.drain(check=self.transport.check_connection))
            for event in events:
                if event["attempt_id"] != attempt_id or event["type"] != "SATELLITE_STATUS":
                    continue
                entries = event["payload"].get("satellites", [])
                visible = {(item.get("constellation"), item.get("svid")) for item in entries
                           if isinstance(item, dict) and item.get("cn0_db_hz", 0) > 0}
                satellite_frames.append((event.get("monotonic_ns"), len(visible)))
            results = [event for event in events
                       if event["attempt_id"] == attempt_id and event["type"] == "ATTEMPT_RESULT"]
            if len(results) > 1:
                raise LinkError("收到重复试验最终结果")
            if results:
                payload = results[0]["payload"].copy()
                status = self._idle_status(self.startup_mode)
                if self.startup_mode in ("COLD", "AGPS"):
                    self._require_cellular(status, "定位后")
                if satellite_frames:
                    associated = payload.get("satellite_elapsed_ns")
                    payload["visible_satellites"] = next(
                        (count for time, count in reversed(satellite_frames) if time == associated),
                        satellite_frames[-1][1]
                    )
                    payload["visible_satellites_basis"] = (
                        "ASSOCIATED_FRAME" if any(time == associated for time, _ in satellite_frames)
                        else "LAST_STATUS_FRAME"
                    )
                return payload
            sleep(0.2)
        raise LinkError("未收到本轮 GNSS ATTEMPT_RESULT")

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
                list(self.phone.drain())
        except Exception as exc:
            self.log("STOP_RUN 失败: " + str(exc))
            ok = False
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
        return ok
