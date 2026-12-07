# GNSS 灵敏度自动化测试工具

v0.2.0 候选版。Windows 控制 GSS7000（SimREPLAYplus），通过 USB ADB 接收 Android GNSS 遥测。手机使用真实 SIM/LTE 获取辅助信息。场景为静态，GSS7000 手动加载最新真实星历，并由操作员核对仅启用 8 颗 GPS 卫星。

1. **准备**：在仪表原厂界面加载星历和静态场景。核对场景时间、有效期、WGS84 真值、GPS 8 星、屏蔽环境和真实 SIM/LTE。首次输入仪表地址并选择固定星历文件路径，软件保存设置。点击「开始环境检查」，独立检查仪表及场景、手机采集服务与蜂窝网络、本地星历有效覆盖，显示三项结果；同名文件覆盖后点击「刷新星历」重新读取。按 GPS 周、Toe、健康状态及拟合时长（保守最多四小时）计算电脑当前时间至少八颗健康 GPS 的覆盖期，以北京时间显示；不是实际场景八星有效性的证明。无法远程读取的场景时间、星历加载及卫星配置由现场核对；参考坐标在「高级参数」保存；冷启动自动准备并记录，底层 HAL 清理及实际辅助数据注入仍须现场验证，不再要求填写人工依据。
2. **快速定位临界区域**：调节功率，使用 1、3 或 5 次冷启动试验。将最近核验功率带入正式测试。
3. **正式测试**：默认固定功率，也可从指定功率以 1 dB 双向搜索。每档保留完整的 20 个有效样本，至少 19 次 PASS。

## 启动与验证

```powershell
uv sync --locked
uv run --locked pytest -q
uv run --locked python -m desktop
uv run --locked python -m desktop --workflow-mock search --output results/mock-v020
```

在工作台切到 MOCK 可无仪表试跑。正式结果和快速结果独立保存在各自任务目录，包含 `task.json`、`report.html`、`report.csv` 与可用的设备审计。

## 构建与安装

- Windows 候选 EXE 由 GitHub Actions 生成，文件名含桌面版本。正式发布从指定 Git Tag 构建 Windows x64 单文件 EXE，窗口和文件属性与 Tag 一致。使用 USB 仍需本机 ADB（PATH 或 `GNSS_ADB`）。
- Android APK 版本独立，当前保留 0.1.0，使用原有 USB JSONL v1。本地运行 `.\android\build-debug.ps1`，或从 CI 下载 `android-debug`，再用 `adb -s SERIAL install -r app-debug.apk` 安装。覆盖安装要求签名一致。
- 正式发布前须完成真实设备验收并确认打包与签名策略。

## 文档

- [测试工作台与现场操作](docs/phase-one.md)
- [流程图与判定规则](docs/test-procedure.md)
- [当前状态及验收边界](docs/STATUS.md)
- [GSS7000 接口与校准](docs/instruments.md)
- [真机验收清单](docs/stage-45-field-checklist.md)
- [Android 与通信协议](docs/android.md)、[USB JSONL](docs/protocol.md)

星历拟合时长为空或为零时按常见四小时估算并标注。电脑当前时间筛查不是仪表实际场景时间的验证：文件可正常解析但本地覆盖不足时显示警告而非通过，须使用已有现场确认核对实际场景及星历有效性后方可启动；文件缺失或不可解析仍阻止启动。

### V6 场景时间对齐

环境检查与时间对齐独立。环境配置通过后可反复快速/正式测试，复用检查结果；星历文件覆盖、场景或设备变化、时效状态变化仍要求重新核验。V6.00.02 采用现场已验证顺序 `-,EN,1 → -,RW → TR,0 → RU → START_TIME,<日期时间>,9 00:00:00 → STTIME`。默认按电脑 UTC 时间向下对齐到六秒边界、运行时长九天，显示北京时间；实际命令时间系统尚待用仪表现场读数核实。STTIME 仅验证场景起始时间，不代表当前仿真时间。开始快速或正式任务时默认自动执行一次，单轮冷启动和功率扫档不重复执行。也可点击「立即对齐时间」独立操作，不需要录入功率校准参数。回读不一致或不支持时停止任务并尝试安全停止 RF；其他版本暂不自动执行该命令。正式现场仍需核对星历有效性及实际仿真时间。
