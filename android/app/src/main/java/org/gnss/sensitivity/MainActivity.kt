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
import android.view.WindowInsets
import android.widget.Button
import android.widget.CheckBox
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import java.util.Locale

class MainActivity : Activity() {
    private val ui = Handler(Looper.getMainLooper())
    private val backgroundColor = 0xffeef2f7.toInt()
    private val ink = 0xff17283e.toInt()
    private val muted = 0xff50647b.toInt()
    private val accent = 0xff1956a5.toInt()
    private val navy = 0xff142941.toInt()
    private val danger = 0xff9d3328.toInt()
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
    private lateinit var records: TextView
    private lateinit var logError: TextView
    private lateinit var exportLogsButton: Button
    private lateinit var clearLogsButton: Button
    private lateinit var stopIdleButton: Button
    private lateinit var refreshLogsButton: Button
    private var logOperation = false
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

    private val update = object : Runnable {
        override fun run() {
            render()
            ui.postDelayed(this, 500)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        manualMode = savedInstanceState?.getBoolean("manualMode") ?: true
        val content = column()
        content.setBackgroundColor(backgroundColor)
        if (Build.VERSION.SDK_INT >= 35) {
            content.setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                val appearance = android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or
                    android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
                view.windowInsetsController?.setSystemBarsAppearance(appearance, appearance)
                insets
            }
        } else {
            window.statusBarColor = navy
            window.navigationBarColor = navy
        }
        val header = LinearLayout(this).apply {
            gravity = android.view.Gravity.CENTER_VERTICAL
            setBackgroundColor(navy)
            setPadding(dp(12), dp(8), dp(12), dp(8))
        }
        header.addView(text(getString(R.string.app_name), 17, Color.WHITE, true),
            LinearLayout.LayoutParams(0, -2, 1f))
        header.addView(text("v${BuildConfig.VERSION_NAME}", 12, 0xffc7d7eb.toInt()))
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
            isFillViewport = true
            addView(diagnosticsView)
        }
        content.addView(monitorView, LinearLayout.LayoutParams(-1, 0, 1f))
        content.addView(diagnosticsScroll, LinearLayout.LayoutParams(-1, 0, 1f))
        monitorControls = buildControls().apply { tag = "monitor_controls" }
        content.addView(monitorControls)
        setContentView(content)
        openPage(savedInstanceState?.getBoolean("diagnostics") ?: false)
        render()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putBoolean("diagnostics", showDiagnostics)
        outState.putBoolean("manualMode", manualMode)
        super.onSaveInstanceState(outState)
    }

    private fun buildMonitor() = page().apply {
        // Satellite telemetry is always the first card, before configuration/details.
        addView(card("卫星信号 · C/N₀", compact = true).apply {
            phase = text("", 13, accent, true)
            connection = text("", 12, muted)
            addView(phase)
            addView(connection)
            satellites = SatelliteSignalView(this@MainActivity).apply { tag = "satellite_signals" }
            addView(satellites, LinearLayout.LayoutParams(-1, 0, 1f))
        }, LinearLayout.LayoutParams(-1, 0, 1f))
        addView(card("试验与定位", compact = true).apply {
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
        addView(card("定位详情 · 点击查看完整信息", compact = true).apply {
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
        setBackgroundColor(Color.WHITE)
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
        styleButton(start, accent, Color.WHITE)
        styleButton(stop, 0xfffbeeea.toInt(), danger)
        controls.addView(start, weighted())
        controls.addView(stop, weighted())
        addView(controls)
    }

    private fun buildDiagnostics() = page().apply {
        addView(card("后台运行").apply {
            backgroundStatus = text("", 13, muted)
            addView(backgroundStatus)
            addView(text("如灭屏后采集卡住，请在应用管理中检查「允许后台活动」。电池优化豁免不等同于厂商后台活动授权。", 13, muted))
            addView(action("打开应用启动管理") {
                val destination = openStartupManagement(this@MainActivity)
                if (destination != StartupDestination.DIRECT) {
                    Toast.makeText(this@MainActivity,
                        if (destination == StartupDestination.APP_DETAILS)
                            "系统不允许直接跳转，请在应用管理中关闭自动管理，开启允许后台活动"
                        else "请在系统设置中搜索应用启动管理，关闭自动管理，开启允许后台活动",
                        Toast.LENGTH_LONG).show()
                }
            })
            addView(action("打开本应用管理") {
                runCatching {
                    startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        android.net.Uri.fromParts("package", packageName, null)))
                }.onFailure { Toast.makeText(this@MainActivity, "请手动打开系统应用管理", Toast.LENGTH_LONG).show() }
            })
            batterySettings = action("查看系统电池优化设置") {
                runCatching { startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
                    .onFailure { Toast.makeText(this@MainActivity, "请在系统设置中检查此 APP 的电池策略", Toast.LENGTH_LONG).show() }
            }
            addView(batterySettings)
        })
        addView(card("设备与权限").apply {
            systemChecks = text("", 14, ink)
            addView(systemChecks)
            addView(action("打开系统定位设置") {
                startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS))
            })
        })
        addView(card("本地日志管理").apply {
            records = text("点击刷新统计", 14, ink)
            addView(records)
            logError = text("", 13, muted)
            addView(logError)
            refreshLogsButton = action("刷新统计") { refreshLogStats() }
            addView(refreshLogsButton)
            stopIdleButton = action("停止空闲采集服务") {
                if (CollectorService.running) startService(Intent(this@MainActivity, CollectorService::class.java)
                    .setAction("STOP_IDLE_FOR_LOGS"))
            }
            addView(stopIdleButton)
            val actions = LinearLayout(this@MainActivity)
            exportLogsButton = action("导出日志") { chooseLogDestination() }
            clearLogsButton = action("清理历史日志") { confirmClearLogs() }
            styleButton(clearLogsButton, 0xfffbeeea.toInt(), danger)
            actions.addView(exportLogsButton, weighted())
            actions.addView(clearLogsButton, weighted())
            addView(actions)
            addView(text("刷新统计、导出和清理需先结束任务、断开上位机并停止空闲服务。未全部确认传输的自动化任务完整保留；独立采集日志可选清理。", 12, muted))
        })

    }

    private fun openPage(diagnostics: Boolean) {
        showDiagnostics = diagnostics
        monitorView.visibility = if (diagnostics) View.GONE else View.VISIBLE
        diagnosticsScroll.visibility = if (diagnostics) View.VISIBLE else View.GONE
        monitorControls.visibility = if (diagnostics) View.GONE else View.VISIBLE
        for ((tab, selected) in listOf(monitorTab to !diagnostics, diagnosticsTab to diagnostics)) {
            tab.isSelected = selected
            styleButton(tab, if (selected) 0xffdbeafe.toInt() else 0xffe3ebf5.toInt(), if (selected) accent else muted)
        }
        if (diagnostics) diagnosticsScroll.scrollTo(0, 0)
        if (diagnostics) refreshLogStats()
    }

    private fun render() {
        val snapshot = CollectorService.uiSnapshot
        val running = CollectorService.running
        val exempt = getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(packageName) == true
        val wake = if (snapshot.wakeLockHeld) "WakeLock 已持有" else "WakeLock 未持有"
        val state = when {
            !running -> "请在此启动采集服务"
            snapshot.wakeLockHeld -> "任务正在持有 CPU 唤醒锁，可以灭屏"
            snapshot.activeRun != null || snapshot.manualActive -> "任务的灭屏保障不可用"
            else -> "等待采集任务，允许灭屏"
        }
        backgroundStatus.show("$state\n$wake · ${if (exempt) "已豁免电池优化" else "按系统电池优化策略运行"}")
        batterySettings.visibility = if (exempt) View.GONE else View.VISIBLE
        if (snapshot.manualActive || snapshot.activeRun != null || (!manualMode && snapshot.listening)) requestingService = false
        if (snapshot.manualActive) manualMode = true
        if (snapshot.activeRun != null) manualMode = false
        val display = if (manualMode && !snapshot.manualActive) CollectorDisplay(lastError = snapshot.lastError) else snapshot
        val locked = display.manualActive || display.activeRun != null || requestingService
        manualModeButton.isEnabled = !locked
        autoModeButton.isEnabled = !locked
        styleButton(manualModeButton, if (manualMode) accent else 0xffe3ebf5.toInt(), if (manualMode) Color.WHITE else ink)
        styleButton(autoModeButton, if (!manualMode) accent else 0xffe3ebf5.toInt(), if (!manualMode) Color.WHITE else ink)
        val fine = hasFineLocation()
        val gps = getSystemService(LocationManager::class.java)?.isProviderEnabled(LocationManager.GPS_PROVIDER) == true
        phase.show(when {
            requestingService -> "正在启动采集服务"
            manualMode -> if (display.manualActive) "独立采集中" else "独立采集未启动"
            !display.listening -> if (snapshot.lastError?.startsWith("TCP:") == true) "USB 通信启动失败，可重试" else "USB 通信未启动"
            else -> display.phase()
        })
        val connectionText = when {
            !fine -> "请授予精确定位权限"
            !gps -> "请打开系统定位"
            manualMode -> ""
            display.connected -> "USB ADB 已连接 · TCP 18765"
            display.listening -> "等待 Windows 上位机连接 · TCP 18765"
            else -> "打开系统定位后启动 USB 采集"
        }
        connection.show(connectionText)
        connection.visibility = if (connectionText.isEmpty()) View.GONE else View.VISIBLE
        start.show(when {
            manualMode -> "开始采集"
            display.listening -> "USB 通信已启动"
            requestingService -> "正在启动 USB"
            else -> "启动 USB 通信"
        })
        val taskActive = snapshot.activeRun != null || snapshot.activeAttempt != null || snapshot.preparedAttempt != null
        stop.show(when {
            manualMode -> "停止采集"
            taskActive -> "结束自动化测试"
            else -> "停止 USB 通信"
        })
        start.isEnabled = !requestingService && !logAccess.isMaintaining() &&
            (if (manualMode) !display.manualActive && display.activeRun == null else !display.listening)
        stop.isEnabled = running && !requestingService &&
            (if (manualMode) snapshot.manualActive else taskActive || snapshot.listening)
        ttff.show(format(display.ttff, 3, " s"))
        accuracyLabel.show(if (manualMode) "定位精度" else "水平误差")
        error.show(format(if (manualMode) display.manualAccuracyM else display.errorM, 2, " m"))
        used.show(display.usedInFix?.toString() ?: "—")
        coordinates.visibility = if (manualMode) View.GONE else View.VISIBLE
        coordinates.show("首次  纬 ${format(display.latitude, 6, "°")}  经 ${format(display.longitude, 6, "°")}")
        livePosition.show(if (manualMode && !display.manualActive) "等待开始独立采集" else if (display.liveLatitude == null || display.liveLongitude == null)
            "本轮尚无新定位" else
            "最新  纬 ${format(display.liveLatitude, 6, "°")}  经 ${format(display.liveLongitude, 6, "°")}")
        result.show(when {
            manualMode -> if (display.manualActive) "持续采集 · TTFF 仅供调试参考" else "等待独立采集"
            display.activeAttempt != null -> "正在等待本轮结果"
            display.result == "OBSERVED" -> "首次定位已采集 · 待上位机判定"
            display.reason == "TIMEOUT" -> "观察窗口内未定位"
            display.result == "INVALID" -> "本轮无效 · ${readableReason(display.reason)}"
            else -> "等待试验"
        })
        satellites.render(display.satellites)
        systemChecks.show("${Build.MANUFACTURER} ${Build.MODEL} · Android ${Build.VERSION.RELEASE}\n" +
            "精确定位  ${if (fine) "已授权" else "未授权"}\n系统定位  ${if (gps) "已开启" else "已关闭"}")
        val stats = logStats
        records.show(if (stats == null) "自动化测试日志：—\n独立采集日志：—\n存储空间：—\n停止采集服务后可刷新统计"
            else "自动化测试日志：${stats.automatic} 条\n独立采集日志：${stats.manual} 条\n" +
                "尚未确认传输：${stats.unacknowledged} 条\n存储空间：${format(stats.bytes / 1048576.0, 2, " MB")}\n（最近一次刷新）")
        logError.show("最近异常：${readableReason(snapshot.lastError)}" + if (logMessage.isEmpty()) "" else "\n$logMessage")
        val idle = snapshot.activeRun == null && snapshot.activeAttempt == null && snapshot.preparedAttempt == null && !snapshot.manualActive
        val available = !logOperation && !requestingService && logAccess.canMaintain()
        exportLogsButton.isEnabled = available
        clearLogsButton.isEnabled = available
        refreshLogsButton.isEnabled = available
        stopIdleButton.isEnabled = !logOperation && running && idle && !snapshot.connected

    }

    private fun sendStop(command: String) {
        if (CollectorService.running) startService(Intent(this, CollectorService::class.java).setAction(command))
    }

    private fun showPositionDetails() {
        val snapshot = CollectorService.uiSnapshot
        val display = if (manualMode && !snapshot.manualActive) CollectorDisplay(lastError = snapshot.lastError) else snapshot
        val trial = display.activeAttempt ?: display.preparedAttempt ?: display.latestAttempt
        val body = buildString {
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

    override fun onStart() { super.onStart(); ui.post(update) }
    override fun onStop() { ui.removeCallbacks(update); super.onStop() }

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
        if (logAccess.isMaintaining()) {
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
        if (logOperation || requestingService || !logAccess.beginMaintenance()) return
        logOperation = true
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
                logOperation = false
                if (!isFinishing && !isDestroyed) {
                    result.onSuccess { logStats = it }.onFailure { logMessage = "统计失败：${it.message}" }
                    render()
                }
            }
        }, "gnss-log-stats").start()
    }

    private fun chooseLogDestination() {
        if (!logAccess.canMaintain() || logOperation || requestingService) return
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
        if (!logAccess.canMaintain() || logOperation || requestingService) return
        val clearManual = CheckBox(this).apply {
            text = "同时删除所有独立采集历史日志（请先导出）"
            isChecked = false
        }
        val choices = column().apply {
            setPadding(dp(20), dp(6), dp(20), dp(6))
            addView(clearManual)
        }
        AlertDialog.Builder(this)
            .setTitle("清理历史日志")
            .setMessage("仅删除全部事件已被上位机确认的自动化任务。未确认的任务完整保留；建议先导出。操作不可撤销。")
            .setView(choices)
            .setNegativeButton("取消", null)
            .setPositiveButton("确认清理") { _, _ ->
                val removeManual = clearManual.isChecked
                maintainLogs("正在清理日志…") { _, journal ->
                    val result = journal.clearHistory(removeManual)
                    "已删除自动化 ${result.automatic} 条、独立采集 ${result.manual} 条。" +
                        (result.compactWarning?.let { "数据已删除，但空间整理失败：$it" } ?: "已整理数据库空间。")
                }
            }
            .show()
    }

    private fun maintainLogs(message: String, operation: (android.content.Context, SQLiteJournal) -> String) {
        if (logOperation || requestingService || !logAccess.beginMaintenance()) {
            Toast.makeText(this, "请先结束任务、断开上位机并停止采集服务", Toast.LENGTH_LONG).show()
            return
        }
        logOperation = true
        logMessage = message
        render()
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
                        (info + (stats.exceptionOrNull()?.let { "\n统计刷新失败：${it.message}" } ?: "")) to refreshed
                    }
                }
            } finally {
                logAccess.endMaintenance()
            }
            ui.post {
                logOperation = false
                if (!isFinishing && !isDestroyed) {
                    result.onSuccess { (info, stats) -> logMessage = info; logStats = stats }
                        .onFailure { logMessage = "日志操作失败：${it.message}（若导出失败，目标文件可能不完整）" }
                    render()
                }
            }
        }, "gnss-log-maintenance").start()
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

    private fun card(title: String, compact: Boolean = false) = column(if (compact) 3 else 8).apply {
        background = GradientDrawable().apply {
            setColor(Color.WHITE)
            setStroke(dp(1), 0xffd6e0eb.toInt())
            cornerRadius = dp(12).toFloat()
        }
        val padding = dp(if (compact) 8 else 12)
        setPadding(padding, padding, padding, padding)
        addView(text(title, if (compact) 14 else 15, ink, true))
    }

    private fun action(value: String, run: () -> Unit) = Button(this).apply {
        text = value
        isAllCaps = false
        minHeight = dp(48)
        setOnClickListener { run() }
        styleButton(this, 0xffe3ebf5.toInt(), accent)
    }

    private fun styleButton(button: Button, fill: Int, foreground: Int) {
        val states = arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf())
        button.backgroundTintList = ColorStateList(states, intArrayOf(0xffe7edf4.toInt(), fill))
        button.setTextColor(ColorStateList(states, intArrayOf(muted, foreground)))
    }

    private fun weighted() = LinearLayout.LayoutParams(0, -2, 1f)

    private fun metric(parent: LinearLayout, title: String): TextView {
        val block = column(1)
        block.addView(text(title, 12, muted))
        val value = text("—", 18, ink, true)
        block.addView(value)
        parent.addView(block, weighted())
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
