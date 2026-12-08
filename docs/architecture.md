# v0.2 模块边界

- Windows 的工作台在 QThread 执行设备操作。一个任务持有 USB 与仪表操作权限，GUI 接收事件并更新进度。
- `stage4_fixed.py` 的单次过程复用 `core.evaluate`。快速、固定与搜索共用单次过程，搜索档位策略位于 `stage5_sweep.py`。
- `stage45_instruments.py` 复用版本适配、XML/TCP 与现场校准换算。星历和场景准备由操作员完成。
- `stage45_phone.py` 复用 USB ADB、PhoneSession、JSONL v1 和 SQLite 事件审计。
- `stage45_reports.py` 基于任务的持久化原始记录生成 HTML/CSV。Android 采集与辅助数据获取相互独立，遥测走 USB。
