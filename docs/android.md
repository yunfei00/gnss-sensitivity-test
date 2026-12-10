# Android APP 技术规范

## 技术栈
Kotlin + Android SDK；前台 GNSS 测试 Service；LocationManager.GPS_PROVIDER、GnssStatus.Callback、SystemClock.elapsedRealtimeNanos；SQLite/Room 或原子文件日志；单线程事件序列化。手机 APP 不检测、不申请 Root，基础采集不依赖 Root。

## 功能
- 采集经纬度、定位时间、Location 来源、水平误差（使用上位机下发真值）、首次 TTFF、usedInFix 卫星数、C/N0 与卫星列表。
- 区分 STARTUP_MODE：HOT/WARM/COLD/AGPS；当前冷启动由 Windows 通过标准 ADB Shell 请求清除辅助数据并记录证据，不依赖 Root；HAL 实际删除效果仍须实机核验。若未来引入厂商底层复位，须独立验证权限、接口及复位效果。
- 先写本地事件日志，后推送上位机；断线重传、消息序列号、ACK 去重。
- 只监听 loopback TCP 端口 18765，经 ADB forward 使用；一期不开放手机网络监听端口。二期新增可认证的 LTE 通道，不能复用无认证公网监听。
- 服务异常或权限不足时发送 INVALID/ERROR；不能生成伪造的 PASS。

## 权限与平台
检查定位权限、前台服务类型、后台限制、定位开关、开发者选项、USB 调试授权。Android API 版本差异要有兼容层和实机验收。

**灭屏通信故障优先排查：** APP「设备诊断 → 后台运行 → 打开应用启动管理」优先尝试荣耀/华为的厂商设置入口；不支持或被系统拒绝时回退到本应用详情或系统设置。 手机应用管理中关闭自动管理，切换手动管理并开启「允许后台活动／允许后台运行」。此方法已在现场问题手机上验证有效，详细步骤见 [灭屏故障排查](android-screen-off-test.md#常见故障灭屏后上位机提示-tcp-断开或响应超时现场已解决)。

## Root 权限说明

手机 APP 不检查或申请 Root，不执行 su，不显示 Root 诊断。普通精确定位权限及后台活动授权仍需正常配置。USB JSONL v1 的历史 root 字段保留为「不检查（基础采集无需 Root）」以兼容旧上位机，不作为环境检查或试验判定条件。

Windows「设备调试 → Root 检测」仍可选用，仅用于高级调试。执行 `adb shell id` 可确认 ADB Shell UID；APP 无 su 并不代表 ADB Shell 无 Root。正常 GNSS 采集和现行 ADB 辅助数据清理流程不要求 Root，但量产机是否支持相关 ADB 命令以及 HAL 是否实际删除数据仍须现场验证。

## TTFF/卫星数
单调时钟 t0 到首次真实新鲜 fix；保存原始事件与关联置信度。GnssStatus 的状态不一定与 fix 同步，无法证明 usedInFix 对应本次首次 fix 时标记 INVALID。

## APP 界面
v0.3.0 首屏卫星优先：紧凑表格按 C/N₀ 降序显示全部信号、星历、历书、参与解算和信号条（绿色表示参与解算，蓝色表示未参与，条长仅表示 C/N₀ 而非合格阈值）；去重颗数与原逻辑一致。TTFF、误差、定位详情紧随其后，开始/停止及模式按钮固定在底部。后台运行、应用管理、电池优化、设备权限和本地记录移至设备诊断页。采集、TTFF、协议和后台服务逻辑不变。屏蔽箱关门后由 Windows 控制，不依赖人工点击。


## 独立采集与自动化模式回归验收

新增双模式功能的安装、手机操作、数据库检查、CI 与 GSS7000 与真实 SIM LTE 回归步骤见 [Android 独立采集与自动化测试验收方案](android-standalone-acceptance.md)。
