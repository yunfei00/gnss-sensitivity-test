# 仪器适配器与待验证接口

## GSS7000 / SimREPLAYplus
已知官方资料说明 SimREPLAYplus 支持选定的以太网远程控制功能，但**具体指令、端口、功率单位及读回能力必须以现场安装版本的用户手册 DGP01449AAA 和实机验证为准**。绝不能把 SimTEST、SimGEN 或 SCU 的命令直接移植为 SimREPLAYplus 的已验证接口。

在现场安装目录的 gui/Docs 下查看手册，记录软件版本、远控启用步骤、命令样例、功率绝对值/相对偏移、响应、错误码、最大最小范围。若某操作无法远控，提供显式“人工操作 + 人工确认”模式，不假装全自动。

适配器契约：connect / identify / verify_scenario / read_reference_position / start_or_verify_running / set_power / read_power / get_state / safe_stop。若无可验证读回，需使用替代证据并明确降低自动验收级别，禁止盲降功率。

## 功率核验和现场限制

以现场校准的 DUT 参考平面为准。POW_LEV 设置是参考 dB。V6 的 SIG_LEVEL 远程读回未支持，使用独立实测 dBm 与人工证据。V10 的单值读回须在现场确认语义和标定后配置。软件核对已加载场景和运行状态，星历、场景时间及 GPS 8 星数量保留人工证据。仪表联调状态见 [现场操作卡](stage-45-field-checklist.md)。
