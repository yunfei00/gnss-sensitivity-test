# 手机—上位机通信协议 v1

## 传输
一期 Android loopback TCP server :18765，Windows 经 adb forward tcp:18765 tcp:18765 连接；UTF-8 JSON Lines（每行一个 JSON）。手机 LTE 用于辅助信息。所有请求/事件含 protocol_version、run_id、attempt_id、message_id、seq、utc_timestamp、monotonic_ns（若适用）。

## 指令
HELLO、GET_STATUS、CONFIGURE_RUN、PREPARE_ATTEMPT、START_ATTEMPT、STOP_ATTEMPT、STOP_RUN、FETCH_EVENTS、ACK、PING。控制命令按 message_id 幂等；重复命令不得重复启动定位。

## 事件
DEVICE_STATUS、SATELLITE_STATUS、LOCATION_UPDATE、FIRST_FIX、ATTEMPT_RESULT、ERROR、HEARTBEAT。ATTEMPT_RESULT 必须提供原始字段、结果、失败原因、数据完整性状态。心跳/断线不直接算 GNSS FAIL。

## 示例
```json
{"protocol_version":1,"type":"START_ATTEMPT","run_id":"run-001","attempt_id":"p-120-r01","message_id":"cmd-001","seq":1,"utc_timestamp":"2026-11-23T00:00:00Z","payload":{"startup_mode":"HOT","reference":{"latitude":39.916527,"longitude":116.397128}}}
{"protocol_version":1,"type":"ATTEMPT_RESULT","run_id":"run-001","attempt_id":"p-120-r01","message_id":"evt-001","seq":2,"utc_timestamp":"2026-11-23T00:00:09Z","payload":{"power_dbm":-120,"latitude":39.916527,"longitude":116.397128,"horizontal_error_m":11.32,"ttff_s":8.6,"used_in_fix":7,"status":"PASS","source":"GPS_PROVIDER","first_fix_elapsed_realtime_ns":1000000000}}
```
示例坐标、功率、时间和结果均为虚构数据，不能用于硬件验收。真实 first_fix_elapsed_realtime_ns 应大于该轮 t0；示例仅展示字段格式。

## 错误与可靠性
错误分类：GNSS_FAIL / TIMEOUT / INVALID_TELEMETRY / DEVICE_ERROR / TRANSPORT_ERROR / USER_STOP / CONFIG_ERROR。每个结果写入本地持久化后 ACK；Windows 按 run_id+attempt_id+message_id 去重。断线重连通过 FETCH_EVENTS(last_ack_seq) 补传。版本不兼容明确拒绝，不做静默降级。

P0–P5 实现中，每条请求收到一条同步 JSONL 业务响应。响应使用 `DEVICE_STATUS` 或 `ERROR`，`seq=0`，`payload.response_to` 为原请求消息 ID。手机持久事件按递增 `seq` 编号，FETCH 的响应在 `payload.events` 中最多返回 24 条，ACK 通过 `payload.seq` 确认已提交游标。服务保留原始事件供审计；各 run 的序列号可有空档。重发状态改变指令需保持原消息及其 ID，消息 ID 冲突会拒绝。活动采集在 TCP 连接退出或读取超时后停止，已落盘记录可以补传。等待操作员确认时若没有活动采集，正常空闲不会断开连接。

ATTEMPT_RESULT 的 `integrity` 为 `COMPLETE` 或 `INVALID`。获得首次定位时使用 `status=OBSERVED`，包含手机 t0、首次定位时间戳、坐标、来源、卫星时间戳及关联依据，Windows 根据原始字段独立计算 PASS/FAIL。采集健康且观察窗口无定位时使用 `FAIL/TIMEOUT`。停止时保留 INVALID 及原因。

## Android v0.2.0 灭屏扩展

帧结构和协议版本仍为 1。支持方在 HELLO、PING、GET_STATUS 的业务响应中返回 `screen_off_monitor=true`，并附带 `screen_interactive`、`display_state`（ON/OFF/AMBIENT/ON_SUSPEND，未知为 null）、`wake_lock_held`、`power_save_mode`、`device_idle_mode`、`battery_optimization_exempt`、`charging`、`battery_level`、`last_gnss_callback_elapsed_ns`、`last_run_contact_elapsed_ns` 和 `power_sample_elapsed_ns`。`active_run`、`active_attempt`、`instance_id` 延续既有语义。`app_version` 来自实际 Android 构建配置。

新版桌面在 CONFIGURE_RUN 的 payload 中加入 `screen_off_monitor=true`，协商 15 秒通信租约。有效同任务请求续约。空闲准备或功率稳定期按约 3 秒发送 PING，采集期的 FETCH_EVENTS 和 ACK 也提供存活证据。位置服务主动关闭时仅核对当前任务、实例及 WakeLock。旧客户端不带该字段时采用 10 分钟兼容租约，原帧与操作保持兼容。无任务的空闲 TCP 不走任务租约。Android 命令分发等待上限 4 秒，桌面响应等待上限 5 秒，连接建立上限 2 秒。

手机在 SQLite 中写入 `DEVICE_STATUS.payload.power_event`。启动、终止、试验边界与变更事件携带手机 UTC 和单调时间。试验结束还记录最近卫星回调及 Android 接收机启动回调标记。TCP 断开、租约到期或锁丢失结束旧任务及定位请求。桌面可补传既有事件，补传过程不重新配置或重启试验。

## 时钟
手机内部用单调时钟计算 TTFF；上位机与手机 UTC 仅用于事件排序审计；需要同步时记录 RTT 和偏差估计，不能直接跨设备时间相减测 TTFF。

## 自动化阶段显示扩展（v0.3.0）
HELLO/状态响应可声明 test_progress_v1=true。支持方才由 Windows 通过既有 PING.payload.test_progress 对象发送本轮展示状态（sequence、stage、detail、power_dbm、number、total、valid、batch、wait_s、verdict、failed_stage）。状态只对当前 run_id 生效，拒绝旧序号及其他任务，不改变控制命令、GNSS 请求或正式判定，不写手机采集事件；Windows 仍按原设备命令审计记录。倒计时从手机接收真实阶段开始，为估算，不自动推进阶段。上位机断开或任务心跳超过15秒提示状态未更新。旧版没有能力字段时不发送扩展。
