package org.gnss.sensitivity

data class DisplaySatellite(val constellation: Int, val svid: Int, val cn0: Double, val used: Boolean,
    val ephemeris: Boolean? = null, val almanac: Boolean? = null)

data class CollectorDisplay(
    val listening: Boolean = false,
    val connected: Boolean = false,
    val activeRun: String? = null,
    val activeAttempt: String? = null,
    val preparedAttempt: String? = null,
    val latestAttempt: String? = null,
    val latitude: Double? = null,
    val longitude: Double? = null,
    val ttff: Double? = null,
    val errorM: Double? = null,
    val usedInFix: Int? = null,
    val satellites: List<DisplaySatellite> = emptyList(),
    val liveLatitude: Double? = null,
    val liveLongitude: Double? = null,
    val liveErrorM: Double? = null,
    val liveAgeMs: Long? = null,
    val liveFixCount: Long = 0,
    val result: String? = null,
    val reason: String? = null,
    val lastError: String? = null,
    val recordCount: Long = 0,
    val manualActive: Boolean = false,
    val manualAccuracyM: Double? = null,
    val wakeLockHeld: Boolean = false,
    val monitorId: String? = null,
    val satelliteFrameNs: Long? = null,
) {
    fun phase(): String = when {
        manualActive -> "独立采集中"
        activeAttempt != null -> "正在采集"
        preparedAttempt != null -> "等待上位机开始"
        connected -> "上位机已连接"
        listening -> "等待 USB ADB 连接"
        else -> "采集服务未启动"
    }
}

/** UI-only mode/state selection. No historical data can participate in a new trial. */
internal enum class MonitorStage { IDLE, CONNECTING, WAITING_HOST, WAITING_TRIAL, SEARCHING, LIVE, STOPPED, ERROR }
internal data class MonitorPresentation(
    val display: CollectorDisplay,
    val stage: MonitorStage,
    val title: String,
    val subtitle: String,
    val frozen: Boolean = false
)

internal fun monitorPresentation(
    current: CollectorDisplay, manualMode: Boolean, starting: Boolean,
    fine: Boolean, gps: Boolean, manualHistory: CollectorDisplay?, automaticHistory: CollectorDisplay?
): MonitorPresentation {
    val blank = CollectorDisplay(lastError = current.lastError)
    fun present(stage: MonitorStage, title: String, subtitle: String, display: CollectorDisplay = blank,
                frozen: Boolean = false) = MonitorPresentation(display, stage, title, subtitle, frozen)
    fun active(): MonitorPresentation {
        val signals = current.satellites.any { it.cn0.isFinite() && it.cn0 > 0.0 }
        return if (signals) present(MonitorStage.LIVE, "实时卫星信号", "", current)
        else present(MonitorStage.SEARCHING, "正在搜索卫星信号", "尚未收到有效卫星信号", current)
    }
    if (starting) return present(MonitorStage.CONNECTING, "正在启动采集服务", "请稍候")
    if ((manualMode && current.manualActive) || (!manualMode && current.activeAttempt != null)) return active()
    if (!manualMode && current.preparedAttempt != null) {
        return present(MonitorStage.WAITING_TRIAL, "正在准备试验", "等待上位机开始采集")
    }
    val history = if (manualMode) manualHistory else automaticHistory
    // Never substitute a previous attempt into an active/prepared one.
    if (history != null) {
        val failed = if (manualMode) history.reason !in listOf(null, "USER_STOP", "SERVICE_STOP") else history.result == "INVALID"
        return present(if (failed) MonitorStage.ERROR else MonitorStage.STOPPED,
            if (failed) "采集异常 · 最后快照" else "采集已结束 · 最后快照",
            "历史快照 · 数据已停止更新", history, true)
    }
    if (!fine) return present(MonitorStage.ERROR, "需要定位权限", "请在设备诊断中授予精确定位权限")
    if (!gps) return present(MonitorStage.ERROR, "系统定位未开启", "请在设备诊断中开启系统定位")
    if (!manualMode && current.lastError?.startsWith("TCP:") == true && !current.listening) {
        return present(MonitorStage.ERROR, "USB 通信启动失败", "可重新启动 USB 通信")
    }
    if (!manualMode && current.connected) return present(MonitorStage.WAITING_TRIAL, "等待上位机任务", "USB 通信已连接")
    if (!manualMode && current.listening) return present(MonitorStage.WAITING_HOST, "等待上位机连接", "USB 通信已启动")
    return if (manualMode) present(MonitorStage.IDLE, "等待开始采集", "GNSS 采集尚未启动")
    else present(MonitorStage.IDLE, "等待启动 USB 通信", "上位机控制自动化测试")
}
