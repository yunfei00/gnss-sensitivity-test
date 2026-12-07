package org.gnss.sensitivity

import android.Manifest
import android.content.Intent
import android.location.LocationManager
import android.os.SystemClock
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class CollectorLifecycleTest {
    private fun awaitState(action: String, predicate: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + 15000
        while (!predicate() && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(100)
        if (predicate()) return
        val threads = Thread.getAllStackTraces().entries.filter { it.key.name in setOf("main", "gnss-events") }
            .joinToString("\n") { (thread, stack) -> "${thread.name}: ${stack.joinToString("\n")}" }
        fail("$action did not complete. running=${CollectorService.running}, " +
            "manual=${CollectorService.uiSnapshot.manualActive}, error=${CollectorService.uiSnapshot.lastError}\n$threads")
    }

    @Test fun manualStartStopWithoutHost() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        instrumentation.uiAutomation.grantRuntimePermission(context.packageName, Manifest.permission.ACCESS_COARSE_LOCATION)
        instrumentation.uiAutomation.grantRuntimePermission(context.packageName, Manifest.permission.ACCESS_FINE_LOCATION)
        val gps = context.getSystemService(LocationManager::class.java)
        assertTrue("Emulator GPS must be enabled", gps.isProviderEnabled(LocationManager.GPS_PROVIDER))
        val activity = instrumentation.startActivitySync(Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        try {
            instrumentation.runOnMainSync {
                activity.startForegroundService(Intent(context, CollectorService::class.java).setAction("START_MANUAL"))
            }
            awaitState("Starting manual collection") { CollectorService.uiSnapshot.manualActive }
            assertFalse(CollectorService.uiSnapshot.connected)
            assertNull(CollectorService.uiSnapshot.activeAttempt)
            instrumentation.runOnMainSync {
                activity.startService(Intent(context, CollectorService::class.java).setAction("STOP_MANUAL"))
            }
            awaitState("Stopping manual collection") { !CollectorService.uiSnapshot.manualActive }
        } finally {
            instrumentation.runOnMainSync {
                activity.stopService(Intent(context, CollectorService::class.java))
                activity.finish()
            }
            awaitState("Destroying the service") { !CollectorService.running }
        }
    }
}
