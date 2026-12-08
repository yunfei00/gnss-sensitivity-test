package org.gnss.sensitivity

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.display.DisplayManager
import android.os.BatteryManager
import android.os.PowerManager
import android.view.Display
import org.json.JSONObject

internal interface CpuLock {
    val held: Boolean
    fun acquire(timeoutMs: Long)
    fun release()
}

internal class CollectionLease(private val lock: CpuLock, private val now: () -> Long) {
    private var expiresAt = 0L
    private var leaseMs: Long? = null
    private var renewAt = 0L
    val held get() = lock.held

    @Synchronized fun start(durationMs: Long?) {
        if (held) return
        lock.acquire(60_000)
        check(held) { "WAKE_LOCK_UNAVAILABLE" }
        val time = now()
        leaseMs = durationMs
        expiresAt = time + (durationMs ?: 8 * 60 * 60_000L)
        renewAt = time + 20_000
    }

    @Synchronized fun check(): String? = when {
        now() >= expiresAt -> if (leaseMs == null) "MANUAL_SESSION_LIMIT" else "TASK_LEASE_EXPIRED"
        !held -> "WAKE_LOCK_LOST"
        else -> null
    }

    @Synchronized fun contact() {
        val duration = leaseMs ?: return
        if (check() == null) expiresAt = now() + duration
    }

    @Synchronized fun tick(): String? {
        check()?.let { return it }
        if (now() >= renewAt) {
            if (runCatching { lock.acquire(60_000) }.isFailure || !held) return "WAKE_LOCK_LOST"
            renewAt = now() + 20_000
        }
        return null
    }

    @Synchronized fun stop() {
        expiresAt = 0
        if (held) lock.release()
    }
}

internal data class PowerSnapshot(
    val interactive: Boolean, val display: String?, val held: Boolean, val saving: Boolean,
    val idle: Boolean, val exempt: Boolean, val charging: Boolean?, val battery: Int?,
) {
    fun json() = JSONObject().put("screen_interactive", interactive).put("display_state", display ?: JSONObject.NULL)
        .put("wake_lock_held", held).put("power_save_mode", saving).put("device_idle_mode", idle)
        .put("battery_optimization_exempt", exempt).put("charging", charging ?: JSONObject.NULL)
        .put("battery_level", battery ?: JSONObject.NULL)
}

internal class CollectionPower(private val context: Context) {
    private val manager = checkNotNull(context.getSystemService(PowerManager::class.java))
    private val display = checkNotNull(context.getSystemService(DisplayManager::class.java))
    private val lock = manager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "org.gnss.sensitivity:collection")
        .also { it.setReferenceCounted(false) }
    val cpuLock = object : CpuLock {
        override val held get() = lock.isHeld
        override fun acquire(timeoutMs: Long) = lock.acquire(timeoutMs)
        override fun release() = lock.release()
    }

    @Suppress("DEPRECATION")
    fun snapshot(): PowerSnapshot {
        val battery = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = battery?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = battery?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
        val charging = when (battery?.getIntExtra(BatteryManager.EXTRA_STATUS, -1)) {
            BatteryManager.BATTERY_STATUS_CHARGING, BatteryManager.BATTERY_STATUS_FULL -> true
            BatteryManager.BATTERY_STATUS_DISCHARGING, BatteryManager.BATTERY_STATUS_NOT_CHARGING -> false
            else -> null
        }
        val state = when (display.getDisplay(Display.DEFAULT_DISPLAY)?.state) {
            Display.STATE_ON -> "ON"
            Display.STATE_OFF -> "OFF"
            Display.STATE_DOZE, Display.STATE_DOZE_SUSPEND -> "AMBIENT"
            Display.STATE_ON_SUSPEND -> "ON_SUSPEND"
            else -> null
        }
        return PowerSnapshot(manager.isInteractive, state, lock.isHeld, manager.isPowerSaveMode,
            manager.isDeviceIdleMode, manager.isIgnoringBatteryOptimizations(context.packageName),
            charging, if (level in 0..scale && scale > 0) level * 100 / scale else null)
    }
}
