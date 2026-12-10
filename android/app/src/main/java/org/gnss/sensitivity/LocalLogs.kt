package org.gnss.sensitivity

import android.content.Context
import java.io.File

internal const val LOG_DATABASE = "gnss-events.db"

data class LogStatistics(val automatic: Long, val manual: Long, val unacknowledged: Long, val bytes: Long)
data class LogCleanup(val automatic: Int, val manual: Int, val compactWarning: String?)

/** A maintenance lease excludes the entire collection-service lifetime, including async shutdown. */
internal class LogAccessGate {
    private var services = 0
    private var maintenance = false
    @Synchronized fun beginService(): Boolean {
        if (maintenance) return false
        services++
        return true
    }
    @Synchronized fun endService() { check(services > 0); services-- }
    @Synchronized fun beginMaintenance(): Boolean {
        if (maintenance || services != 0) return false
        maintenance = true
        return true
    }
    @Synchronized fun endMaintenance() { check(maintenance); maintenance = false }
    @Synchronized fun canMaintain() = !maintenance && services == 0
    @Synchronized fun isMaintaining() = maintenance
}

internal val logAccess = LogAccessGate()

internal fun logFileBytes(context: Context): Long {
    val file = context.getDatabasePath(LOG_DATABASE)
    return listOf("", "-wal", "-shm", "-journal").sumOf { File(file.path + it).length() }
}
