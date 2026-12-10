package org.gnss.sensitivity

import org.json.JSONObject

internal val progressLabels = linkedMapOf(
    "POWER" to "仪表场景与功率", "CHECK" to "手机状态检查",
    "NETWORK" to "蜂窝网络检查", "LOCATION_OFF" to "关闭系统定位",
    "LOCATION_ON" to "恢复系统定位", "DELETE_AID" to "清除辅助数据",
    "ASSISTANCE" to "网络辅助准备", "ACQUIRE" to "正式采集",
    "RESULT" to "结果判定", "SAVE" to "保存结果",
    "ROUND_DONE" to "本轮结束", "FINISHED" to "任务结束",
    "ERROR" to "测试异常", "STOPPED" to "任务停止"
)
internal val preparationStages = setOf("POWER", "CHECK", "NETWORK", "LOCATION_OFF",
    "LOCATION_ON", "DELETE_AID", "ASSISTANCE", "ACQUIRE")
internal val terminalStages = setOf("FINISHED", "STOPPED", "ERROR")

internal data class ProgressEntry(val stage: String, val detail: String, val receivedMs: Long)
internal data class TestProgress(
    val run: String, val sequence: Long, val stage: String, val detail: String,
    val power: Double?, val number: Int?, val total: Int?, val valid: Int?, val batch: Int?,
    val waitS: Double?, val verdict: String?, val failedStage: String?,
    val receivedMs: Long, val entries: List<ProgressEntry>
) {
    val label: String get() = progressLabels[stage] ?: stage
    fun remaining(now: Long): Int? = waitS?.let {
        kotlin.math.ceil(it - (now - receivedMs).coerceAtLeast(0) / 1000.0).toInt().coerceAtLeast(0)
    }
    val group: Int get() = when (stage) {
        "POWER", "CHECK" -> 1
        "LOCATION_OFF" -> 2
        "LOCATION_ON" -> 3
        "DELETE_AID" -> 4
        "NETWORK", "ASSISTANCE" -> 5
        "ACQUIRE" -> 6
        "RESULT", "SAVE" -> 7
        "ROUND_DONE", "FINISHED" -> 8
        else -> 0
    }
}

internal fun parseTestProgress(run: String, body: JSONObject, now: Long, previous: TestProgress?): TestProgress? {
    val stage = body.optString("stage")
    val seq = body.optLong("sequence", -1)
    if (stage !in progressLabels || seq <= 0 || (previous?.run == run && seq <= previous.sequence)) return null
    fun number(key: String) = body.optInt(key, -1).takeIf { it >= 0 }
    val batch = number("batch")
    val trial = number("number")
    val detail = body.optString("detail").take(500)
    val sameRound = previous?.run == run && previous.batch == batch && previous.number == trial
    val prior = if (sameRound) previous?.entries.orEmpty() else emptyList()
    return TestProgress(run, seq, stage, detail,
        body.optDouble("power_dbm").takeIf { it.isFinite() },
        trial, number("total"), number("valid"), batch,
        body.optDouble("wait_s").takeIf { it.isFinite() && it in 0.0..300.0 },
        body.optString("verdict").takeIf { it in setOf("PASS", "FAIL", "INVALID") },
        body.optString("failed_stage").takeIf { it in progressLabels },
        now, (prior + ProgressEntry(stage, detail, now)).takeLast(32))
}
