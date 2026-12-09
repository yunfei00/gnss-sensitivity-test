# Android v0.2.0 灭屏测试与验收

## 日常操作

在 APP 可见时授予精确定位并启动「自动化测试」的 USB 采集，或启动「独立采集」。确认前台服务通知后按电源键。亮屏回到 APP 时，界面从服务快照继续显示状态。按通知中的停止按钮可结束当前试验。仪表测试从桌面安全停止可同时收尾手机和 RF。

APP 使用 `FOREGROUND_SERVICE`、`FOREGROUND_SERVICE_LOCATION`、精确定位和 `WAKE_LOCK`。通知权限由系统版本和授权决定。采集无需 Root 或后台定位权限。测试 CPU 锁为 `PARTIAL_WAKE_LOCK`，允许显示面板关闭。在 APP「设备诊断 → 后台运行」查看系统电池优化及本应用管理。现场已确认某机型必须在应用管理中允许后台活动才能解除灭屏冻结；普通电池优化豁免并不能替代此权限。此为现场经验，不代表所有厂商行为一致。遇到厂商后台限制，由实验员记录并按现场规程调整专用测试机。非充电 Doze 和厂商限制可能影响调度与定位，需按目标机型验收。APP 不代替用户修改系统策略。

## 任务、心跳和故障处理

- USB 服务空闲时不持有 CPU 锁。CONFIGURE_RUN 成功后首次获取，覆盖关闭定位、辅助准备、活动试验、轮间等待和切换档位。单次锁申请上限 60 秒，任务有效时每 20 秒更新。独立采集从开始到停止持有，单次会话上限 8 小时。
- 新桌面在长等待中每约 3 秒发送 PING，其余时段复用现有请求。USB 新任务租约为 15 秒，成功的同任务请求续约。定位主动关闭时 PING 校验任务、实例和锁。恢复后再校验定位和网络。
- STOP_RUN、主动停止、EOF、租约到期、采集故障或服务销毁会释放锁并终止任务。若系统 Binder 卡住，唤醒锁仍受 60 秒获取上限约束。重新连接后手动开始新任务。必要时先核对手机定位是否已恢复、仪表 RF 是否停止，并查看 Android SQLite、桌面 `phone-audit.sqlite` 和 `task.json`。
- 报告中 OFF 表示已完整记录的观察区间均为显示关闭，MIXED 表示检测到状态变化，AMBIENT 表示息屏显示，UNKNOWN 表示缺少完整边界或字段。`screen_interactive` 是独立证据。样本判定按原定位和通信规范执行。

## 版本兼容与交付

APP 0.2.0 与桌面候选版继续使用 JSONL v1、USB 转发和手机 TCP 18765。新版桌面的环境检查和既有诊断可以识别 v0.1.0。灭屏自动化需 v0.2.0 能力字段。新版 APP 与旧桌面继续使用 v1，同任务请求续约采用旧客户端 10 分钟兼容窗口。

本地运行 `./android/build-debug.ps1`，或从 Actions 的 `android-debug` 下载 `gnss-android-v0.3.0-debug.apk`。通过 `adb -s SERIAL install -r gnss-android-v0.3.0-debug.apk` 安装。覆盖安装须使用相同签名。

## 真机验收记录模板

记录 APK 版本、提交、手机型号及系统、USB 和充电状态、电池优化策略、场景时间/星历/功率、开始结束 UTC 和证据路径。下表默认 NOT RUN，按实际执行更新。模拟器证据单独保存。

| 编号 | 操作及应取证的信息 | 默认状态 |
|---|---|---|
| T01 | 启动 USB 服务，记录实例并关闭初始连接。灭屏空闲 60 分钟后 HELLO/PING 核对实例。 | NOT RUN |
| T02 | 灭屏保持单一 USB TCP 会话 60 分钟，记录心跳、实例、WakeLock 和显示状态。 | NOT RUN |
| T03 | 有效卫星环境下独立灭屏采集 30 分钟，检查定位与卫星回调时间跨度。 | NOT RUN |
| T04 | 亮屏启动 APP，灭屏后在桌面执行快速搜索并确认 0.5 dB 区间。 | NOT RUN |
| T05 | 灭屏完成正式 20 次冷启动，核对 TTFF、误差、用星和样本结论。 | NOT RUN |
| T06 | 灭屏停止桌面试验，核对手机定位请求、锁释放、数据和 GSS7000 RF。 | NOT RUN |
| T07 | 试验中多次亮灭屏，核对 UUID、回调注册及报告中变化对应的轮次。 | NOT RUN |
| T08 | 分别断开 USB、退出服务、撤销定位权限。核对 INVALID、数据及人工恢复。 | NOT RUN |
| T09 | 相同仪表配置及功率，对比纯亮屏和纯灭屏样本。 | NOT RUN |
| T10 | 重复运行后核查 WakeLock、TCP、线程和 SQLite。 | NOT RUN |
| T11 | 专用设备验证非充电、Doze 和厂商策略，记录限制并恢复临时设置。 | NOT RUN |

只在开始和结束取系统快照，避免频繁 ADB 唤醒掩盖实际问题。使用唯一 USB 序列号执行 `adb -s SERIAL shell dumpsys power`、`dumpsys display`、`dumpsys deviceidle`、`dumpsys battery`、`dumpsys location` 或 `dumpsys activity services org.gnss.sensitivity`。需要定位服务异常时再保存 `adb -s SERIAL logcat -d -v time`。保存在本地验收目录。
