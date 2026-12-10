# v0.3.0 状态

- 桌面和 Android 版本均为 0.3.0，自主版本规则保持。桌面界面、模拟协议、Android 模拟器和 Windows 打包由 CI 验证。真实手机、真实 GSS7000、实际 RF、首次现场快速启动故障根因均待核对。
- 可用 `python -m scripts.capture_desktop_ui --output results/ui-v030` 运行真实 Qt 截图验收。Windows 使用原生 Qt 绘制，截图中的设备响应和测量记录为合成测试数据。见 [更新记录](release-v0.3.0.md)。

- 基线：最新远端 main。相对 v0.1.0，基线增加 tag 发布流水线、Windows 打包脚本和窗口版本标识。
- 实现范围：真实 SIM LTE、人工加载星历及 GPS 8 星静态场景、快速试验、固定功率和双向搜索共用冷启动及判定流程。已移除废弃的蜂窝仪表控制及其验收流程。
- Windows 候选通过 CI 工件交付，正式 Tag 等现场确认。Android 独立升级至 0.2.0，沿用 USB v1 并增加灭屏任务租约、电源状态和审计。见 [灭屏验收](android-screen-off-test.md)。
- 现场验收 **NOT RUN**：公司手机的 HAL 清理与辅助定位证据、GSS7000 目标版本与功率读回、8 星配置与有效星历、真实 LTE、关箱后的首次定位及正式完整扫档。见 [现场验收](stage-45-field-checklist.md)。
- Windows 自动化、Mock 和 Android 的运行记录以候选提交的 GitHub Actions 为准。无硬件执行结果仅覆盖软件与模拟链路。
