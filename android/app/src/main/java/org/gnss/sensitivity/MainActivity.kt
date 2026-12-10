package org.gnss.sensitivity

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.res.ColorStateList
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.view.View
import android.text.TextUtils
import android.view.WindowInsets
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.util.Locale

class MainActivity : Activity() {
    private val ui = Handler(Looper.getMainLooper())
    private val appearance by lazy { UiTheme.current(this) }
    private val palette get() = appearance.palette
    private val backgroundColor get() = palette.background
    private val ink get() = palette.ink
    private val muted get() = palette.muted
    private val accent get() = palette.accent
    private val navy get() = palette.header
    private val danger get() = palette.danger
    private lateinit var monitorView: LinearLayout
    private lateinit var diagnosticsView: LinearLayout
    private lateinit var monitorTab: Button
    private lateinit var diagnosticsTab: Button
    private lateinit var phase: TextView
    private lateinit var connection: TextView
    private lateinit var backgroundStatus: TextView
    private lateinit var batterySettings: Button
    private lateinit var ttff: TextView
    private lateinit var error: TextView
    private lateinit var used: TextView
    private lateinit var autoLogCount: TextView
    private lateinit var manualLogCount: TextView
    private lateinit var pendingLogCount: TextView
    private lateinit var logBytes: TextView
    private lateinit var logStatus: TextView
    private lateinit var logError: TextView
    private lateinit var diagnosticPermission: TextView
    private lateinit var diagnosticGps: TextView
    private lateinit var exportLogsButton: Button
    private lateinit var clearLogsButton: Button
    private var logOperation = false
    private var offlineStatsLoading = false
    private var offlineStatsLoaded = false
    private var offlineRetryAt = 0L
    private var logStats: LogStatistics? = null
    private var logMessage = ""
    private lateinit var coordinates: TextView
    private lateinit var result: TextView
    private lateinit var livePosition: TextView
    private lateinit var satellites: SatelliteSignalView
    private lateinit var monitorControls: LinearLayout
    private lateinit var systemChecks: TextView
    private lateinit var start: Button
    private lateinit var stop: Button
    private lateinit var diagnosticsScroll: ScrollView
    private lateinit var manualModeButton: Button
    private lateinit var autoModeButton: Button
    private lateinit var accuracyLabel: TextView
    private var manualMode = true
    private var requestingService = false
    private var showDiagnostics = false
    private var monitorVisible = false
    private var presentation: MonitorPresentation? = null

    private val update = object : Runnable {
        override fun run() {
            render()
            ui.postDelayed(this, 500)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        setTheme(appearance.style)
        super.onCreate(savedInstanceState)
        manualMode = savedInstanceState?.getBoolean("manualMode") ?: true
        val content = column()
        content.setBackgroundColor(backgroundColor)
        if (Build.VERSION.SDK_INT >= 35) {
            content.setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                val mask = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or
                    android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
                val barsAppearance = if (appearance == UiTheme.SPACE) 0 else mask
                view.windowInsetsController?.setSystemBarsAppearance(barsAppearance, mask)
                insets
            }
        } else {
            window.statusBarColor = navy
            window.navigationBarColor = palette.background
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility =
                (if (appearance == UiTheme.WHITE) View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR else 0) or
                    (if (appearance != UiTheme.SPACE) View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR else 0)
        }
        val header = LinearLayout(this).apply {
            gravity = android.view.Gravity.CENTER_VERTICAL
            background = GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT,
                intArrayOf(navy, palette.headerEnd))
            setPadding(dp(12), 0, dp(4), 0)
        }
        header.addView(text(getString(R.string.app_name), 17, palette.headerInk, true),
            LinearLayout.LayoutParams(0, -2, 1f))
        header.addView(text("v${BuildConfig.VERSION_NAME}", 12, palette.headerMuted))
        header.addView(ThemePickerIcon(this, palette.headerInk).apply {
            setOnClickListener { showThemePicker() }
        }, LinearLayout.LayoutParams(dp(48), dp(40)))
        content.addView(header)

        val tabs = LinearLayout(this).apply { setPadding(dp(8), dp(2), dp(8), 0) }
        monitorTab = action("采集监控") { openPage(false) }
        diagnosticsTab = action("设备诊断") { openPage(true) }
        tabs.addView(monitorTab, weighted())
        tabs.addView(diagnosticsTab, weighted())
        content.addView(tabs)

        monitorView = buildMonitor()
        diagnosticsView = buildDiagnostics()
        diagnosticsScroll = ScrollView(this).apply {
            tag = "diagnostics_scroll"
            // Only a fallback for unusually short windows or large accessibility fonts.
            isFillViewport = false
            addView(diagnosticsView)
        }
        content.addView(monitorView, LinearLayout.LayoutParams(-1, 0, 1f))
        content.addView(diagnosticsScroll, LinearLayout.LayoutParams(-1, 0, 1f))
        monitorControls = buildControls().apply { tag = "monitor_controls" }
        content.addView(monitorControls)
        setContentView(content)
        (lastNonConfigurationInstance as? TrendRetention)?.let { satellites.restoreTrend(it) }
        openPage(savedInstanceState?.getBoolean("diagnostics") ?: false)
        render()
    }

    @Suppress("DEPRECATION")
    override fun onRetainNonConfigurationInstance(): Any? =
        if (::satellites.isInitialized) satellites.retainTrend() else null

    private fun showThemePicker() {
        // Avoid recreating the UI while a foreground service start or a destructive/export
        // log operation is pending. Ordinary running collection is safe to recolor.
        if (requestingService || logOperation || offlineStatsLoading || logAccess.isMaintaining()) {
            Toast.makeText(this, "请在当前操作完成后切换主题", Toast.LENGTH_SHORT).show()
            return
        }
        val themes = UiTheme.entries
        val choices = themes.map { "${it.label} · ${it.description}" }.toTypedArray()
        AlertDialog.Builder(this).setTitle("外观主题")
            .setSingleChoiceItems(choices, appearance.ordinal) { dialog, index ->
                dialog.dismiss()
                val chosen = themes[index]
                if (chosen != appearance) {
                    UiTheme.save(this, chosen)
                    recreate() // Only Activity views; the foreground collector/USB session is untouched.
                }
            }.setNegativeButton("取消", null).show()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putBoolean("diagnostics", showDiagnostics)
        outState.putBoolean("manualMode", manualMode)
        super.onSaveInstanceState(outState)
    }

    private fun buildMonitor() = column(4).apply {
        setPadding(dp(8), dp(2), dp(8), dp(5))
        // Share a title row with collection state; do not spend a separate line on it.
        addView(card("卫星信号 · C/N₀", compact = true, verticalPadding = 5).apply {
            val title = getChildAt(0)
            removeViewAt(0)
            phase = text("", 13, accent, true).apply {
                gravity = android.view.Gravity.END or android.view.Gravity.CENTER_VERTICAL
                maxWidth = dp(156)
            }
            addView(LinearLayout(this@MainActivity).apply {
                gravity = android.view.Gravity.CENTER_VERTICAL
                addView(title, LinearLayout.LayoutParams(0, -2, 1f))
                addView(phase, LinearLayout.LayoutParams(-2, -2).apply { leftMargin = dp(4) })
            })
            connection = text("", 12, muted).apply {
                tag = "test_progress_summary"
                setOnClickListener { showTestProgress() }
                isFocusable = true
            }
            addView(connection)
            satellites = SatelliteSignalView(this@MainActivity).apply { tag = "satellite_signals" }
            addView(satellites, LinearLayout.LayoutParams(-1, 0, 1f))
        }, LinearLayout.LayoutParams(-1, 0, 1f))
        addView(card("试验与定位", compact = true, verticalPadding = 5).apply {
            tag = "fixed_metrics"
            val line = LinearLayout(this@MainActivity)
            ttff = metric(line, "TTFF")
            error = metric(line, "水平误差")
            accuracyLabel = (error.parent as LinearLayout).getChildAt(0) as TextView
            used = metric(line, "解算卫星")
            addView(line)
            result = text("", 13, ink, true)
            addView(result)
        })
        addView(card("定位详情 · 点击查看完整信息", compact = true, verticalPadding = 5).apply {
            tag = "fixed_position"
            setOnClickListener { showPositionDetails() }
            isFocusable = true
            livePosition = text("等待新的 GPS 定位", 12, ink)
            addView(livePosition)
            coordinates = text("", 12, muted)
            addView(coordinates)
        })
    }

    private fun buildControls() = column(0).apply {
        setBackgroundColor(palette.surface)
        setPadding(dp(8), dp(2), dp(8), dp(2))
        val modes = LinearLayout(this@MainActivity)
        manualModeButton = action("独立采集") { manualMode = true; render() }.apply { tag = "manual_mode" }
        autoModeButton = action("自动化测试") { manualMode = false; render() }.apply { tag = "auto_mode" }
        modes.addView(manualModeButton, weighted())
        modes.addView(autoModeButton, weighted())
        addView(modes)
        val controls = LinearLayout(this@MainActivity)
        start = action("开始采集") { requestCollector() }.apply { tag = "collector_start" }
        stop = action("停止当前试验") {
            if (CollectorService.running) {
                val snapshot = CollectorService.uiSnapshot
                val command = if (manualMode) "STOP_MANUAL"
                    else if (snapshot.activeRun != null || snapshot.activeAttempt != null || snapshot.preparedAttempt != null)
                        "STOP_RUN_LOCAL" else "STOP_USB_IDLE"
                if (command == "STOP_USB_IDLE" && snapshot.connected) {
                    AlertDialog.Builder(this@MainActivity).setTitle("停止 USB 通信")
                        .setMessage("上位机仍连接，停止通信将断开连接。请确认已完成结果保存。")
                        .setNegativeButton("取消", null)
                        .setPositiveButton("停止") { _, _ -> sendStop(command) }.show()
                } else sendStop(command)
            }
        }.apply { tag = "collector_stop" }
        styleButton(start, accent, palette.onAccent)
        styleButton(stop, palette.dangerFill, danger)
        controls.addView(start, weighted())
        controls.addView(stop, weighted())
        addView(controls)
    }

    private fun buildDiagnostics() = page().apply {
        tag = "diagnostics_dashboard"
        addView(card("后台运行", compact = true).apply {
            backgroundStatus = text("", 12, ink)
            addView(backgroundStatus)
            addView(diagnosticRow(
                diagnosticAction("应用启动管理", "diag_startup") {
                    val destination = openStartupManagement(this@MainActivity)
                    if (destination != StartupDestination.DIRECT) {
                        Toast.makeText(this@MainActivity,
                            if (destination == StartupDestination.APP_DETAILS)
                                "请在应用管理中关闭自动管理，开启允许后台活动"
                            else "请在系统设置中搜索应用启动管理，关闭自动管理，开启允许后台活动",
                            Toast.LENGTH_LONG).show()
                    }
                },
                diagnosticAction("本应用管理", "diag_app") {
                    runCatching {
                        startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            android.net.Uri.fromParts("package", packageName, null)))
                    }.onFailure { Toast.makeText(this@MainActivity, "请手动打开系统应用管理", Toast.LENGTH_LONG).show() }
                }
            ))
            batterySettings = diagnosticAction("电池优化", "diag_battery") {
                runCatching { startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
                    .onFailure { Toast.makeText(this@MainActivity, "请在系统设置中检查此 APP 的电池策略", Toast.LENGTH_LONG).show() }
            }
            addView(diagnosticRow(batterySettings, diagnosticAction("灭屏设置说明", "diag_background_help") {
                showDiagnosticText("灭屏故障排查",
                    "若灭屏后 TCP 超时或断开：\n1. 打开应用启动管理。\n2. 关闭自动管理，切换手动管理。\n3. 开启允许后台活动（或允许后台运行）。\n\n电池优化豁免不能替代厂商后台活动授权。该方案已在现场问题手机上验证，其他机型需实际确认。")
            }))
        })
        addView(card("设备与权限", compact = true).apply {
            systemChecks = text("", 12, muted)
            addView(systemChecks)
            val statuses = LinearLayout(this@MainActivity)
            diagnosticPermission = text("", 13, ink, true)
            diagnosticGps = text("", 13, ink, true)
            statuses.addView(diagnosticPermission, weighted())
            statuses.addView(diagnosticGps, weighted())
            addView(statuses)
            addView(diagnosticRow(
                diagnosticAction("定位权限", "diag_permission") {
                    runCatching {
                        startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            android.net.Uri.fromParts("package", packageName, null)))
                    }.onFailure { Toast.makeText(this@MainActivity, "请在应用管理中检查定位权限", Toast.LENGTH_LONG).show() }
                },
                diagnosticAction("系统定位", "diag_location") {
                    runCatching { startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS)) }
                        .onFailure { Toast.makeText(this@MainActivity, "请在系统设置中开启定位", Toast.LENGTH_LONG).show() }
                }
            ))
        })
        addView(card("本地日志管理", compact = true).apply {
            val first = LinearLayout(this@MainActivity)
            autoLogCount = diagnosticMetric(first, "自动化日志")
            manualLogCount = diagnosticMetric(first, "独立采集日志")
            addView(first)
            val second = LinearLayout(this@MainActivity)
            pendingLogCount = diagnosticMetric(second, "待传输确认")
            logBytes = diagnosticMetric(second, "存储占用")
            addView(second)
            logStatus = text("", 12, muted)
            addView(logStatus)
            logError = text("", 12, muted).apply {
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
                setOnClickListener { showLogDetails() }
            }
            addView(logError)
            exportLogsButton = diagnosticAction("导出日志", "diag_export") { chooseLogDestination() }
            clearLogsButton = diagnosticAction("清理日志", "diag_clear") { confirmClearLogs() }
            styleButton(clearLogsButton, palette.dangerFill, danger)
            addView(diagnosticRow(exportLogsButton, clearLogsButton))
            logError.contentDescription = "最近异常与日志说明，点击查看完整信息"
            logError.isFocusable = true
        })
    }

    private fun diagnosticRow(vararg buttons: Button) = LinearLayout(this).apply {
        for (button in buttons) addView(button, weighted())
    }

    private fun diagnosticAction(label: String, key: String, run: () -> Unit) = action(label, run).apply {
        tag = key
        textSize = 13f
        // Preserve 48dp touch targets, remove excess platform button padding.
        minimumHeight = dp(48)
        setPadding(dp(4), 0, dp(4), 0)
    }

    private fun diagnosticMetric(parent: LinearLayout, label: String): TextView {
        val block = column()
        block.addView(text(label, 12, muted))
        val value = text("—", 15, ink, true)
        block.addView(value)
        parent.addView(block, weighted())
        return value
    }

    private fun showDiagnosticText(title: String, body: String) {
        val detail = text(body, 14, ink).apply {
            setPadding(dp(20), dp(8), dp(20), dp(8))
            setTextIsSelectable(true)
        }
        AlertDialog.Builder(this).setTitle(title)
            .setView(ScrollView(this).apply { addView(detail) })
            .setPositiveButton("关闭", null).show()
    }

    private fun showLogDetails() {
        val reason = readableReason(CollectorService.uiSnapshot.lastError)
        showDiagnosticText("日志说明与最近异常",
            "最近异常：$reason\n" +
                (if (logMessage.isEmpty()) "" else "操作结果：$logMessage\n") +
                "\n统计自动更新，无需停止采集。" +
                "\n导出或清理前请结束任务、断开上位机，空闲服务由 APP 自动关闭。" +
                "\n清理将删除全部手机本地日志，包括未确认传输的事件及通信审计，不可恢复；请先导出并开启新的测试任务。" +
                "\n导出日志包含真实坐标和通信审计，请妥善保管。")
    }

    private fun openPage(diagnostics: Boolean) {
        showDiagnostics = diagnostics
        monitorView.visibility = if (diagnostics) View.GONE else View.VISIBLE
        diagnosticsScroll.visibility = if (diagnostics) View.VISIBLE else View.GONE
        monitorControls.visibility = if (diagnostics) View.GONE else View.VISIBLE
        for ((tab, selected) in listOf(monitorTab to !diagnostics, diagnosticsTab to diagnostics)) {
            tab.isSelected = selected
            styleButton(tab, if (selected) palette.selected else palette.control, if (selected) accent else muted)
        }
        if (diagnostics) diagnosticsScroll.scrollTo(0, 0)
        if (diagnostics) {
            satellites.setAnimationAllowed(false)
            offlineStatsLoaded = false
            offlineRetryAt = 0L
        }
        render()
    }

    private fun render() {
        val snapshot = CollectorService.uiSnapshot
        val running = CollectorService.running
        val exempt = getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(packageName) == true
        val wake = if (snapshot.wakeLockHeld) "WakeLock 已持有" else "WakeLock 未持有"
        val serviceLabel = when {
            !running -> "服务未启动"
            snapshot.manualActive || snapshot.activeRun != null -> "任务运行中"
            else -> "服务空闲"
        }
        backgroundStatus.show("$serviceLabel · $wake\n电池优化：${if (exempt) "已豁免" else "系统管理"}")
        batterySettings.visibility = View.VISIBLE
        if (snapshot.manualActive || snapshot.activeRun != null || (!manualMode && snapshot.listening)) requestingService = false
        if (snapshot.manualActive) manualMode = true
        if (snapshot.activeRun != null) manualMode = false
        val locked = snapshot.manualActive || snapshot.activeRun != null || requestingService
        manualModeButton.isEnabled = !locked
        autoModeButton.isEnabled = !locked
        styleButton(manualModeButton, if (manualMode) accent else palette.control, if (manualMode) palette.onAccent else ink)
        styleButton(autoModeButton, if (!manualMode) accent else palette.control, if (!manualMode) palette.onAccent else ink)
        val fine = hasFineLocation()
        val gps = getSystemService(LocationManager::class.java)?.isProviderEnabled(LocationManager.GPS_PROVIDER) == true
        val progress = CollectorService.testProgress.takeUnless { manualMode }
        val progressFresh = progress != null && snapshot.connected &&
            snapshot.activeRun == progress.run &&
            android.os.SystemClock.elapsedRealtime() - CollectorService.progressContactMs <= 15_000
        val preparing = progressFresh && progress?.stage in preparationStages && snapshot.activeAttempt == null
        val baseState = monitorPresentation(snapshot, manualMode, requestingService, fine, gps,
            CollectorService.lastManualMonitor, CollectorService.lastAutomaticMonitor)
        val viewState = if (preparing && progress != null) MonitorPresentation(
            CollectorDisplay(), MonitorStage.WAITING_TRIAL, progress.label,
            progress.detail + (progress.remaining(android.os.SystemClock.elapsedRealtime())?.let {
                if (it > 0) " · 预计剩余 ${it}s" else " · 等待上位机确认"
            } ?: "")) else baseState
        presentation = viewState
        val display = viewState.display
        phase.show(when {
            preparing -> "自动化准备中"
            viewState.frozen -> if (viewState.stage == MonitorStage.ERROR) "采集异常 · 历史快照" else "采集已停止 · 历史快照"
            snapshot.manualActive -> "独立采集中"
            snapshot.activeAttempt != null -> "正在采集"
            viewState.stage == MonitorStage.IDLE -> "待机"
            viewState.stage == MonitorStage.CONNECTING -> "启动中"
            viewState.stage == MonitorStage.WAITING_HOST -> "USB 就绪"
            viewState.stage == MonitorStage.WAITING_TRIAL -> "自动化测试就绪"
            else -> "需要检查设备"
        })
        phase.setTextColor(if (viewState.stage == MonitorStage.ERROR) danger
            else if (viewState.stage == MonitorStage.LIVE) palette.good else accent)
        val connectionText = when {
            progress != null -> progressSummary(progress, progressFresh, snapshot.activeAttempt != null)
            !fine -> "请授予精确定位权限"
            !gps -> "请打开系统定位"
            manualMode -> ""
            snapshot.connected -> "USB ADB 已连接 · TCP 18765"
            snapshot.listening -> "USB 通信已启动 · TCP 18765"
            else -> ""
        }
        connection.show(connectionText)
        connection.setSingleLine(progress != null)
        connection.ellipsize = if (progress != null) TextUtils.TruncateAt.END else null
        connection.isClickable = progress != null
        connection.isFocusable = progress != null
        connection.setTextColor(if (progress?.stage == "ERROR" || progress != null && !progressFresh &&
            progress.stage !in terminalStages) danger else muted)
        connection.contentDescription = if (progress != null) "$connectionText，点击查看详细测试流程" else connectionText
        connection.visibility = if (connectionText.isEmpty()) View.GONE else View.VISIBLE
        start.show(when {
            manualMode -> "开始采集"
            snapshot.listening -> "USB 通信已启动"
            requestingService -> "正在启动 USB"
            else -> "启动 USB 通信"
        })
        val taskActive = snapshot.activeRun != null || snapshot.activeAttempt != null || snapshot.preparedAttempt != null
        stop.show(when {
            manualMode -> "停止采集"
            taskActive -> "结束自动化测试"
            else -> "停止 USB 通信"
        })
        start.isEnabled = !requestingService && !logOperation && !logAccess.isMaintaining() &&
            (if (manualMode) !snapshot.manualActive && snapshot.activeRun == null else !snapshot.listening)
        stop.isEnabled = running && !requestingService &&
            (if (manualMode) snapshot.manualActive else taskActive || snapshot.listening)
        ttff.show(format(display.ttff, 3, " s"))
        accuracyLabel.show(if (manualMode) "定位精度" else "水平误差")
        error.show(format(if (manualMode) display.manualAccuracyM else display.errorM, 2, " m"))
        used.show(display.usedInFix?.toString() ?: "—")
        coordinates.visibility = if (manualMode) View.GONE else View.VISIBLE
        coordinates.show("首次  纬 ${format(display.latitude, 6, "°")}  经 ${format(display.longitude, 6, "°")}")
        livePosition.show(if (manualMode && !snapshot.manualActive && !viewState.frozen) "等待开始独立采集" else if (display.liveLatitude == null || display.liveLongitude == null)
            "本轮尚无新定位" else
            "最新  纬 ${format(display.liveLatitude, 6, "°")}  经 ${format(display.liveLongitude, 6, "°")}")
        result.show(when {
            manualMode && viewState.frozen -> if (viewState.stage == MonitorStage.ERROR)
                "采集异常 · ${readableReason(display.reason)}" else "最后一次独立采集 · 数据已停止更新"
            manualMode -> if (snapshot.manualActive) "持续采集 · TTFF 仅供调试参考" else "等待独立采集"
            snapshot.activeAttempt != null -> "正在等待本轮结果"
            display.result == "OBSERVED" -> "首次定位已采集 · 待上位机判定"
            display.reason == "TIMEOUT" -> "观察窗口内未定位"
            display.result == "INVALID" -> "本轮无效 · ${readableReason(display.reason)}"
            else -> "等待试验"
        })
        val readyText = if (fine && gps) "定位已开启 · 权限就绪" else ""
        satellites.render(display.satellites, viewState.stage, viewState.title, viewState.subtitle,
            if (viewState.stage == MonitorStage.IDLE) readyText else "", viewState.frozen,
            display.monitorId, display.satelliteFrameNs,
            monitorVisible && !showDiagnostics && isResumedForMonitor(),
            if (preparing) progress?.group ?: 0 else 0)
        satellites.setAnimationAllowed(monitorVisible && !showDiagnostics && isResumedForMonitor() &&
            getSystemService(PowerManager::class.java)?.isInteractive == true)
        val valueColor = if (viewState.frozen) muted else ink
        ttff.setTextColor(valueColor)
        error.setTextColor(valueColor)
        used.setTextColor(valueColor)
        systemChecks.show("${Build.MANUFACTURER} ${Build.MODEL} · Android ${Build.VERSION.RELEASE}")
        diagnosticPermission.show("精确定位  ${if (fine) "已授权" else "未授权"}")
        diagnosticPermission.setTextColor(if (fine) palette.good else danger)
        diagnosticGps.show("系统定位  ${if (gps) "已开启" else "已关闭"}")
        diagnosticGps.setTextColor(if (gps) palette.good else danger)
        if (running) {
            offlineStatsLoaded = false
            CollectorService.logStatistics?.let { logStats = it }
        } else if (showDiagnostics && !offlineStatsLoaded && !logOperation) {
            refreshLogStats()
        }
        val stats = logStats
        autoLogCount.show(stats?.let { "${it.automatic} 条" } ?: "—")
        manualLogCount.show(stats?.let { "${it.manual} 条" } ?: "—")
        pendingLogCount.show(stats?.let { "${it.unacknowledged} 条" } ?: "—")
        logBytes.show(stats?.let { format(it.bytes / 1048576.0, 2, " MB") } ?: "—")
        val idle = snapshot.activeRun == null && snapshot.activeAttempt == null && snapshot.preparedAttempt == null && !snapshot.manualActive
        logStatus.show(when {
            logOperation -> "日志操作中"
            !idle -> "自动更新 · 停止任务后可导出或清理"
            snapshot.connected -> "自动更新 · 断开上位机后可维护"
            offlineStatsLoading -> "正在读取日志统计"
            stats != null -> "统计自动更新"
            else -> "等待日志统计"
        })
        logError.show("最近异常：${readableReason(snapshot.lastError)}" +
            if (logMessage.isEmpty()) "" else " · $logMessage")
        val available = !logOperation && !offlineStatsLoading && !requestingService &&
            idle && !snapshot.connected && !logAccess.isMaintaining()
        exportLogsButton.isEnabled = available
        clearLogsButton.isEnabled = available

    }

    private fun sendStop(command: String) {
        if (CollectorService.running) startService(Intent(this, CollectorService::class.java).setAction(command))
    }

    private fun progressSummary(progress: TestProgress, fresh: Boolean, collecting: Boolean): String {
        val prefix = listOfNotNull(progress.power?.let {
            "${java.math.BigDecimal.valueOf(it).stripTrailingZeros().toPlainString()} dBm"
        }, progress.number?.let { "第${it}次" }).joinToString(" · ")
        val stage = when {
            progress.stage in terminalStages -> progress.label
            !fresh -> "状态未更新"
            collecting -> "6/8 正式采集"
            else -> if (progress.group > 0) "${progress.group}/8 ${progress.label}" else progress.label
        }
        val wait = if (fresh && !collecting) progress.remaining(android.os.SystemClock.elapsedRealtime())?.let {
            if (it > 0) " · 约${it}s" else " · 等待确认"
        } ?: "" else ""
        return listOf(prefix, stage).filter { it.isNotEmpty() }.joinToString(" · ") + wait + "  ›"
    }

    private fun showTestProgress() {
        if (manualMode) return
        val progress = CollectorService.testProgress ?: return
        val snapshot = CollectorService.uiSnapshot
        val now = android.os.SystemClock.elapsedRealtime()
        val fresh = snapshot.connected && snapshot.activeRun == progress.run &&
            now - CollectorService.progressContactMs <= 15_000
        val body = buildString {
            append(progressSummary(progress, fresh, snapshot.activeAttempt != null).removeSuffix("  ›"))
            append("\n功率批次：${progress.batch ?: "—"}")
            append("\n实际试验次数：${progress.number ?: "—"}")
            append("\n有效样本：${progress.valid ?: "—"} / ${progress.total ?: "—"}")
            append("\n当前阶段：${progress.label}")
            if (progress.stage !in terminalStages && !fresh) append("（上位机状态未更新）")
            if (progress.failedStage != null) append("\n异常阶段：${progressLabels[progress.failedStage]}")
            if (progress.verdict != null) append("\n上位机结果：${progress.verdict}")
            append("\n${progress.detail}\n\n本轮已收到的阶段（按实际顺序）\n")
            progress.entries.forEachIndexed { i, entry ->
                val next = progress.entries.getOrNull(i + 1)
                val elapsed = next?.let { String.format(Locale.ROOT, " 约%.1fs", (it.receivedMs - entry.receivedMs) / 1000.0) } ?: ""
                append("${i + 1}. ${progressLabels[entry.stage] ?: entry.stage}$elapsed\n   ${entry.detail}\n")
            }
            append("\n阶段耗时为手机收到状态之间的近似时间；辅助等待不计入TTFF，不代表下载完成。")
        }
        showDiagnosticText("自动化测试流程", body)
    }

    private fun showPositionDetails() {
        val display = presentation?.display ?: CollectorDisplay()
        val trial = display.activeAttempt ?: display.preparedAttempt ?: display.latestAttempt
        val body = buildString {
            if (presentation?.frozen == true) append("历史快照 · 数据已停止更新\n\n")
            if (!manualMode) append("首次纬度：${format(display.latitude, 6, "°")}\n首次经度：${format(display.longitude, 6, "°")}\n")
            append("最新纬度：${format(display.liveLatitude, 6, "°")}\n最新经度：${format(display.liveLongitude, 6, "°")}\n")
            append("TTFF：${format(display.ttff, 3, " s")}\n")
            if (manualMode) append("定位精度：${format(display.manualAccuracyM, 2, " m")}\n")
            else {
                append("水平误差：${format(display.errorM, 2, " m")}\n")
                append("实时误差：${format(display.liveErrorM, 2, " m")}\n")
                append("回调延迟：${display.liveAgeMs?.let { "$it ms" } ?: "—"}\n")
                append("运行：${display.activeRun ?: "—"}\n试验：${trial ?: "—"}\n")
            }
            append("解算卫星：${display.usedInFix ?: "—"}\n新定位：${display.liveFixCount} 条\n")
            append("结果：${readableReason(display.reason)}")
        }
        val detail = text(body, 14, ink).apply { setPadding(dp(20), dp(8), dp(20), dp(8)); setTextIsSelectable(true) }
        AlertDialog.Builder(this).setTitle("完整定位详情")
            .setView(ScrollView(this).apply { addView(detail) })
            .setPositiveButton("关闭", null).show()
    }

    private var monitorResumed = false
    private fun isResumedForMonitor() = monitorResumed
    override fun onStart() { super.onStart(); monitorVisible = true; ui.post(update) }
    override fun onResume() { super.onResume(); monitorResumed = true; render() }
    override fun onPause() { monitorResumed = false; satellites.setAnimationAllowed(false); super.onPause() }
    override fun onStop() {
        monitorVisible = false
        satellites.setAnimationAllowed(false)
        ui.removeCallbacks(update)
        super.onStop()
    }

    private fun hasFineLocation() =
        checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED

    private fun requestCollector() {
        if (getSystemService(LocationManager::class.java)?.isProviderEnabled(LocationManager.GPS_PROVIDER) != true) {
            Toast.makeText(this, "请先开启系统定位", Toast.LENGTH_LONG).show()
            return
        }
        if (hasFineLocation()) startCollector()
        else requestPermissions(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION,
            Manifest.permission.ACCESS_COARSE_LOCATION), 1)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode != 1) return
        if (hasFineLocation()) startCollector()
        else Toast.makeText(this, "需要精确定位权限", Toast.LENGTH_LONG).show()
    }

    private fun startCollector() {
        if (logOperation || logAccess.isMaintaining()) {
            Toast.makeText(this, "日志维护中，请完成后再开始采集", Toast.LENGTH_LONG).show()
            return
        }
        try {
            startForegroundService(Intent(this, CollectorService::class.java).setAction(if (manualMode) "START_MANUAL" else "START_USB"))
            requestingService = true
            ui.postDelayed({ requestingService = false }, 4000)
            render()
        } catch (error: IllegalStateException) {
            Toast.makeText(this, "请在 Android APP 界面启动采集服务", Toast.LENGTH_LONG).show()
            return
        } catch (error: SecurityException) {
            Toast.makeText(this, "无法启动定位服务，请检查精确定位权限", Toast.LENGTH_LONG).show()
            return
        }
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 2)
        }
    }

    private fun refreshLogStats() {
        if (offlineStatsLoading || logOperation || requestingService || CollectorService.running ||
            android.os.SystemClock.elapsedRealtime() < offlineRetryAt || !logAccess.beginMaintenance()) return
        offlineStatsLoading = true
        val context = applicationContext
        Thread({
            val result = try {
                runCatching {
                    if (!context.getDatabasePath(LOG_DATABASE).exists()) LogStatistics(0, 0, 0, 0)
                    else SQLiteJournal(context).use { it.statistics() }.copy(bytes = logFileBytes(context))
                }
            } finally {
                logAccess.endMaintenance()
            }
            ui.post {
                offlineStatsLoading = false
                if (!isFinishing && !isDestroyed) {
                    result.onSuccess { logStats = it; offlineStatsLoaded = true }.onFailure {
                        logMessage = "统计失败：${it.message}"
                        offlineRetryAt = android.os.SystemClock.elapsedRealtime() + 5000
                    }
                    render()
                }
            }
        }, "gnss-log-stats").start()
    }

    private fun canRequestLogMaintenance(): Boolean {
        val snapshot = CollectorService.uiSnapshot
        return !requestingService && !logOperation && !offlineStatsLoading && !logAccess.isMaintaining() &&
            !snapshot.manualActive && snapshot.activeRun == null && snapshot.activeAttempt == null &&
            snapshot.preparedAttempt == null && !snapshot.connected
    }

    private fun chooseLogDestination() {
        if (!canRequestLogMaintenance()) return
        val stamp = java.text.SimpleDateFormat("yyyyMMdd-HHmmss", Locale.ROOT).format(java.util.Date())
        runCatching {
            startActivityForResult(Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
                addCategory(Intent.CATEGORY_OPENABLE)
                type = "application/x-ndjson"
                putExtra(Intent.EXTRA_TITLE, "gnss-logs-$stamp.jsonl")
            }, 43)
        }.onFailure { Toast.makeText(this, "无法打开文件保存页面：${it.message}", Toast.LENGTH_LONG).show() }
    }

    @Deprecated("Legacy Activity result API is used to support API 26 without additional dependencies.")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != 43 || resultCode != RESULT_OK) return
        val uri = data?.data ?: return
        maintainLogs("正在导出日志…") { context, journal ->
            val stream = context.contentResolver.openOutputStream(uri, "wt")
                ?: error("无法打开导出文件")
            val count = stream.bufferedWriter(Charsets.UTF_8).use { journal.exportLogs(it) }
            "已导出 $count 条事件（含通信审计）；文件保存在你选择的位置"
        }
    }

    private fun confirmClearLogs() {
        if (!canRequestLogMaintenance()) return
        AlertDialog.Builder(this)
            .setTitle("清理全部日志")
            .setMessage("将永久删除手机上的全部自动化和独立采集日志，包括尚未确认传输的数据及通信审计。建议先导出。电脑已保存的报告不受影响；清理后请使用新的测试任务。此操作不可撤销。")
            .setNegativeButton("取消", null)
            .setPositiveButton("全部清理") { _, _ ->
                maintainLogs("正在清理日志…") { _, journal ->
                    val result = journal.clearHistory()
                    "已清理全部日志，共 ${result.automatic.toLong() + result.manual} 条事件。" +
                        (result.compactWarning?.let { "数据已删除，但空间整理失败：$it" } ?: "已整理数据库空间。")
                }
            }
            .show()
    }

    private fun maintainLogs(message: String, operation: (android.content.Context, SQLiteJournal) -> String) {
        if (!canRequestLogMaintenance()) {
            Toast.makeText(this, "请先停止任务并断开上位机连接", Toast.LENGTH_LONG).show()
            return
        }
        logOperation = true
        logMessage = message
        render()
        val deadline = android.os.SystemClock.elapsedRealtime() + 10000
        if (CollectorService.running) {
            runCatching { startService(Intent(this, CollectorService::class.java).setAction("STOP_IDLE_FOR_LOGS")) }
                .onFailure {
                    logOperation = false
                    logMessage = "无法停止空闲服务：${it.message}"
                    render()
                    return
                }
        }
        // No task is stopped automatically. The service checks ownership on its event thread.
        fun waitForOffline() {
            if (isFinishing || isDestroyed) return
            val snapshot = CollectorService.uiSnapshot
            if (snapshot.manualActive || snapshot.activeRun != null || snapshot.activeAttempt != null ||
                snapshot.preparedAttempt != null || snapshot.connected) {
                logOperation = false
                logMessage = "任务或上位机连接已启动，日志操作取消"
                render()
                return
            }
            if (!logAccess.beginMaintenance()) {
                if (android.os.SystemClock.elapsedRealtime() >= deadline) {
                    logOperation = false
                    logMessage = "服务未停止，日志操作取消，请重试"
                    render()
                } else ui.postDelayed({ waitForOffline() }, 100)
                return
            }
            val context = applicationContext
            Thread({
                val result = try {
                    runCatching {
                        SQLiteJournal(context).use { journal ->
                            val info = operation(context, journal)
                            val stats = runCatching { journal.statistics() }
                            info to stats
                        }.let { (info, stats) ->
                            val refreshed = stats.getOrNull()?.copy(bytes = logFileBytes(context))
                            (info + (stats.exceptionOrNull()?.let { "\n统计更新失败：${it.message}" } ?: "")) to refreshed
                        }
                    }
                } finally {
                    logAccess.endMaintenance()
                }
                ui.post {
                    logOperation = false
                    if (!isFinishing && !isDestroyed) {
                        result.onSuccess { (info, stats) ->
                            logMessage = info
                            logStats = stats
                            offlineStatsLoaded = stats != null
                            Toast.makeText(this, info, Toast.LENGTH_LONG).show()
                        }.onFailure {
                            logMessage = "日志操作失败：${it.message}（若导出失败，目标文件可能不完整）"
                            offlineStatsLoaded = false
                            Toast.makeText(this, logMessage, Toast.LENGTH_LONG).show()
                        }
                        render()
                    }
                }
            }, "gnss-log-maintenance").start()
        }
        waitForOffline()
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + 0.5f).toInt()

    private fun TextView.show(value: String) {
        if (text.toString() != value) text = value
    }

    private fun text(value: String, size: Int, color: Int, bold: Boolean = false) = TextView(this).apply {
        text = value
        textSize = size.toFloat()
        setTextColor(color)
        if (bold) setTypeface(typeface, Typeface.BOLD)
    }

    private fun column(spacing: Int = 0) = object : LinearLayout(this) {
        init { orientation = VERTICAL }
        override fun addView(child: View) {
            val params = LayoutParams(-1, -2)
            if (childCount > 0) params.topMargin = dp(spacing)
            super.addView(child, params)
        }
    }

    private fun page() = column(6).apply { setPadding(dp(8), dp(2), dp(8), dp(8)) }

    private fun card(title: String, compact: Boolean = false,
                     verticalPadding: Int = if (compact) 8 else 12) = column(if (compact) 3 else 8).apply {
        background = GradientDrawable().apply {
            setColor(palette.surface)
            setStroke(dp(1), palette.border)
            cornerRadius = dp(12).toFloat()
        }
        val padding = dp(if (compact) 8 else 12)
        setPadding(padding, dp(verticalPadding), padding, dp(verticalPadding))
        addView(text(title, if (compact) 14 else 15, ink, true))
    }

    private fun action(value: String, run: () -> Unit) = Button(this).apply {
        text = value
        isAllCaps = false
        minHeight = dp(48)
        minimumHeight = dp(48)
        setPadding(dp(5), 0, dp(5), 0)
        setOnClickListener { run() }
        styleButton(this, palette.control, accent)
    }

    private fun styleButton(button: Button, fill: Int, foreground: Int) {
        val states = arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf())
        button.backgroundTintList = ColorStateList(states, intArrayOf(palette.disabled, fill))
        button.setTextColor(ColorStateList(states, intArrayOf(muted, foreground)))
    }

    private fun weighted() = LinearLayout.LayoutParams(0, -2, 1f)

    private fun metric(parent: LinearLayout, title: String): TextView {
        val block = column(1).apply {
            background = GradientDrawable().apply {
                setColor(palette.metric)
                cornerRadius = dp(8).toFloat()
            }
            setPadding(dp(5), dp(3), dp(5), dp(3))
        }
        block.addView(text(title, 12, muted))
        val value = text("—", 18, ink, true)
        block.addView(value)
        parent.addView(block, weighted().apply { if (parent.childCount > 0) leftMargin = dp(4) })
        return value
    }

    private fun format(value: Double?, digits: Int, unit: String) =
        value?.let { String.format(Locale.ROOT, "%.${digits}f", it) + unit } ?: "—"

    private fun readableReason(reason: String?) = when (reason) {
        "USER_STOP" -> "操作员停止"
        "TRANSPORT_ERROR" -> "USB 通信中断"
        "INVALID_TELEMETRY" -> "卫星关联证据不足"
        "GNSS_NOT_READY", "GPS_DISABLED" -> "定位服务不可用"
        "GNSS_STOPPED" -> "接收机已停止"
        "SERVICE_STOP" -> "采集服务已停止"
        null -> "—"
        else -> reason
    }

}
