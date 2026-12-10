# Android APP 技术规范

## 技术栈
Kotlin + Android SDK；前台 GNSS 测试 Service；LocationManager.GPS_PROVIDER、GnssStatus.Callback、SystemClock.elapsedRealtimeNanos；SQLite/Room 或原子文件日志；单线程事件序列化。支持 Root，但基础采集不依赖 Root。

## 功能
- 采集经纬度、定位时间、Location 来源、水平误差（使用上位机下发真值）、首次 TTFF、usedInFix 卫星数、C/N0 与卫星列表。
- 区分 STARTUP_MODE：HOT/WARM/COLD/AGPS；Root 执行前检测机型及支持情况，保留每个复位步骤的命令、退出码、前后状态证据。禁止仅凭 Root 成功就宣称完成真正冷启动。
- 先写本地事件日志，后推送上位机；断线重传、消息序列号、ACK 去重。
- 只监听 loopback TCP 端口 18765，经 ADB forward 使用；一期不开放手机网络监听端口。二期新增可认证的 LTE 通道，不能复用无认证公网监听。
- 服务异常或权限不足时发送 INVALID/ERROR；不能生成伪造的 PASS。

## 权限与平台
检查定位权限、前台服务类型、后台限制、定位开关、开发者选项、USB 调试授权。Android API 版本差异要有兼容层和实机验收。

**灭屏通信故障优先排查：** APP「设备诊断 → 后台运行 → 打开应用启动管理」优先尝试荣耀/华为的厂商设置入口；不支持或被系统拒绝时回退到本应用详情或系统设置。 手机应用管理中关闭自动管理，切换手动管理并开启「允许后台活动／允许后台运行」。此方法已在现场问题手机上验证有效，详细步骤见 [灭屏故障排查](android-screen-off-test.md#常见故障灭屏后上位机提示-tcp-断开或响应超时现场已解决)。

## Root 诊断

APP 内「检测 APP Root」仅检测本应用的进程 UID 或实际执行 `su -c id`（允许20秒授权等待；非拒绝类失败再尝试 `su 0 id`，5秒）。成功命令必须返回有效 UID 0，不能以 su 文件存在或提示符作为结论。APP Root 未确认不代表设备未 Root。

Windows「设备调试 → Root 检测」独立检测 USB ADB Shell（先执行 `adb shell id`，若为 UID 0 即通过；否则尝试 shell 的 su）。手动确认可执行 `adb -s SERIAL shell id`；已 Root 的 adbd 可能给 Shell UID 0，但 APP 仍在普通应用 UID 下运行且未获 su 授权。两种结果应分开记录。 若 APP 报 `Cannot run program "su": error=2, No such file or directory`，表示 APP 无法启动 su（可访问路径中缺失或执行所需文件缺失），不能据此判断手机未 Root。优先通过 `adb shell id` 核验 ADB Shell UID；无需安装 su、修改系统或为 APP 强制提权。不得为检测自动执行 adb root、重启、复位或更改权限。基础 GNSS 测试不需要 Root。

## TTFF/卫星数
单调时钟 t0 到首次真实新鲜 fix；保存原始事件与关联置信度。GnssStatus 的状态不一定与 fix 同步，无法证明 usedInFix 对应本次首次 fix 时标记 INVALID。

## APP 界面
v0.3.0 首屏卫星优先：紧凑表格按 C/N₀ 降序显示全部信号、星历、历书、参与解算和信号条（绿色表示参与解算，蓝色表示未参与，条长仅表示 C/N₀ 而非合格阈值）；去重颗数与原逻辑一致。TTFF、误差、定位详情紧随其后，开始/停止及模式按钮固定在底部。后台运行、应用管理、电池优化、设备权限和本地记录移至设备诊断页。采集、TTFF、协议和后台服务逻辑不变。屏蔽箱关门后由 Windows 控制，不依赖人工点击。


## 独立采集与自动化模式回归验收

新增双模式功能的安装、手机操作、数据库检查、CI 与 GSS7000 与真实 SIM LTE 回归步骤见 [Android 独立采集与自动化测试验收方案](android-standalone-acceptance.md)。
