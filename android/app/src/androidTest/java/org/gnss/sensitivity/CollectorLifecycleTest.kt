package org.gnss.sensitivity

import android.Manifest
import android.content.Intent
import android.location.LocationManager
import android.os.SystemClock
import android.os.ParcelFileDescriptor
import android.os.Build
import android.widget.Button
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.json.JSONObject
import java.net.Socket
import java.util.UUID

@RunWith(AndroidJUnit4::class)
class CollectorLifecycleTest {
    private fun awaitState(action: String, predicate: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + 45000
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
            assertTrue(CollectorService.uiSnapshot.wakeLockHeld)
            assertFalse(CollectorService.uiSnapshot.connected)
            assertFalse("Standalone collection must not start a USB listener", CollectorService.uiSnapshot.listening)
            assertNull(CollectorService.uiSnapshot.activeAttempt)
            instrumentation.runOnMainSync {
                activity.startService(Intent(context, CollectorService::class.java).setAction("STOP_MANUAL"))
            }
            awaitState("Stopping manual collection") {
                !CollectorService.uiSnapshot.manualActive && !CollectorService.uiSnapshot.wakeLockHeld
            }
            assertFalse(CollectorService.uiSnapshot.listening)
            assertNotNull("Manual stop retains a presentation snapshot", CollectorService.lastManualMonitor)
            assertFalse(checkNotNull(CollectorService.lastManualMonitor).manualActive)
            assertEquals("USER_STOP", CollectorService.lastManualMonitor?.reason)
            if (Build.VERSION.SDK_INT >= 33) {
                instrumentation.uiAutomation.grantRuntimePermission(context.packageName, Manifest.permission.POST_NOTIFICATIONS)
            }
            fun button(tag: String) = activity.window.decorView.findViewWithTag<Button>(tag)
            awaitState("Automatic mode available after manual stop") {
                var enabled = false
                instrumentation.runOnMainSync { enabled = button("auto_mode").isEnabled }
                enabled
            }
            instrumentation.runOnMainSync {
                assertTrue(button("auto_mode").performClick())
                assertTrue("USB start should be available after manual stop", button("collector_start").isEnabled)
                assertEquals("启动 USB 通信", button("collector_start").text.toString())
                assertTrue(button("collector_start").performClick())
            }
            awaitState("Starting USB from automatic mode") { CollectorService.uiSnapshot.listening }
            awaitState("Showing USB started state") {
                var ready = false
                instrumentation.runOnMainSync {
                    ready = !button("collector_start").isEnabled &&
                        button("collector_start").text.toString() == "USB 通信已启动"
                }
                ready
            }
            instrumentation.runOnMainSync {
                assertTrue(button("collector_stop").isEnabled)
                assertEquals("停止 USB 通信", button("collector_stop").text.toString())
            }
            Socket("127.0.0.1", 18765).use { socket ->
                socket.soTimeout = 5000
                val request = envelope("HELLO", UUID.randomUUID().toString(), null, JSONObject())
                socket.getOutputStream().bufferedWriter().apply {
                    write(request.toString() + "\n"); flush()
                }
                val response = JSONObject(socket.getInputStream().bufferedReader().readLine())
                assertEquals("DEVICE_STATUS", response.getString("type"))
                assertTrue(response.getJSONObject("payload").getBoolean("ready"))
            }
            awaitState("Host disconnected") { !CollectorService.uiSnapshot.connected }
            instrumentation.runOnMainSync { assertTrue(button("collector_stop").performClick()) }
            awaitState("Stopping idle USB service") { !CollectorService.running && logAccess.canMaintain() }
            awaitState("USB can be started again") {
                var enabled = false
                instrumentation.runOnMainSync { enabled = button("collector_start").isEnabled }
                enabled
            }
            instrumentation.runOnMainSync { assertTrue(button("collector_start").performClick()) }
            awaitState("Restarting USB after stop") { CollectorService.uiSnapshot.listening }
        } finally {
            instrumentation.runOnMainSync {
                activity.stopService(Intent(context, CollectorService::class.java))
                activity.finish()
            }
            awaitState("Destroying the service") { !CollectorService.running }
        }
    }

    @Test fun configuredRunSurvivesActivityBackgroundAndCleansUpOnStopDisconnectAndLeaseExpiry() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val automation = instrumentation.uiAutomation
        automation.grantRuntimePermission(context.packageName, Manifest.permission.ACCESS_COARSE_LOCATION)
        automation.grantRuntimePermission(context.packageName, Manifest.permission.ACCESS_FINE_LOCATION)
        val activity = instrumentation.startActivitySync(Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        val service = Intent(context, CollectorService::class.java).setAction("START_USB")
        fun shell(command: String) = ParcelFileDescriptor.AutoCloseInputStream(automation.executeShellCommand(command))
            .use { it.readBytes().toString(Charsets.UTF_8).trim() }
        fun location(enabled: Boolean) {
            val output = shell("cmd location set-location-enabled $enabled")
            assertTrue(output, output.isEmpty())
            awaitState("Changing master location switch to $enabled") {
                shell("cmd location is-location-enabled") == enabled.toString()
            }
        }
        try {
            instrumentation.runOnMainSync { activity.startForegroundService(service) }
            awaitState("Listening on TCP 18765") { CollectorService.uiSnapshot.listening }
            Socket("127.0.0.1", 18765).use { socket ->
                socket.soTimeout = 5000
                val read = socket.getInputStream().bufferedReader()
                val write = socket.getOutputStream().bufferedWriter()
                val run = UUID.randomUUID().toString()
                fun command(type: String, args: JSONObject = JSONObject(), attempt: String? = null): JSONObject {
                    val request = envelope(type, run, attempt, args)
                    write.write(request.toString() + "\n"); write.flush()
                    val line = read.readLine()
                    assertNotNull("TCP closed while waiting for $type; running=${CollectorService.running}, " +
                        "error=${CollectorService.uiSnapshot.lastError}", line)
                    val response = JSONObject(checkNotNull(line))
                    val payload = response.getJSONObject("payload")
                    assertEquals(response.toString(), "DEVICE_STATUS", response.getString("type"))
                    assertEquals(request.getString("message_id"), payload.getString("response_to"))
                    return payload
                }
                val idle = command("HELLO")
                assertEquals(BuildConfig.VERSION_NAME, idle.getString("app_version"))
                assertFalse(idle.getBoolean("wake_lock_held"))
                assertTrue(idle.getBoolean("test_progress_v1"))
                val config = JSONObject().put("screen_off_monitor", true)
                assertTrue(command("CONFIGURE_RUN", config).getBoolean("wake_lock_held"))
                val stage = JSONObject().put("sequence", 1).put("stage", "ASSISTANCE")
                    .put("detail", "等待辅助数据").put("wait_s", 30).put("power_dbm", -145)
                    .put("number", 3).put("total", 20).put("batch", 1)
                assertTrue(command("PING", JSONObject().put("test_progress", stage)).getBoolean("ready"))
                awaitState("Displaying real host phase") { CollectorService.testProgress?.stage == "ASSISTANCE" }
                assertEquals(3, CollectorService.testProgress?.number)
                command("PING", JSONObject().put("test_progress", JSONObject(stage.toString()).put("stage", "POWER")))
                assertEquals("ASSISTANCE", CollectorService.testProgress?.stage)
                instrumentation.runOnMainSync { assertTrue(activity.moveTaskToBack(true)) }
                location(false)
                awaitState("Reporting master location disabled") { !command("PING").getBoolean("ready") }
                val preparation = command("PING")
                assertTrue(preparation.getBoolean("wake_lock_held"))
                assertEquals(idle.getString("instance_id"), preparation.getString("instance_id"))
                location(true)
                awaitState("Reporting restored GPS provider") { command("PING").getBoolean("ready") }
                repeat(2) {
                    val id = UUID.randomUUID().toString()
                    assertTrue(command("PREPARE_ATTEMPT", JSONObject().put("startup_mode", "HOT")
                        .put("preparation_evidence", "emulator lifecycle"), id).getBoolean("wake_lock_held"))
                    assertTrue(command("START_ATTEMPT", JSONObject().put("reference", JSONObject.NULL)
                        .put("observation_s", 20.3).put("satellite_tolerance_ms", 2000), id).getBoolean("wake_lock_held"))
                    assertTrue(command("STOP_ATTEMPT", attempt = id).getBoolean("wake_lock_held"))
                    assertTrue(command("PING").isNull("active_attempt"))
                }
                assertFalse(command("STOP_RUN").getBoolean("wake_lock_held"))
                assertFalse(command("STOP_RUN").getBoolean("wake_lock_held"))
                assertTrue(command("CONFIGURE_RUN", config).getBoolean("wake_lock_held"))
                // Keep the socket open without heartbeats; PING after expiry must not resurrect the task.
                val until = SystemClock.elapsedRealtime() + 18_000
                while (CollectorService.uiSnapshot.activeRun != null && SystemClock.elapsedRealtime() < until) {
                    SystemClock.sleep(100)
                }
                assertNull(CollectorService.uiSnapshot.activeRun)
                val expired = command("PING")
                assertFalse(expired.getBoolean("wake_lock_held"))
                assertEquals("TASK_LEASE_EXPIRED", expired.getString("last_error"))
                assertTrue(command("CONFIGURE_RUN", config).getBoolean("wake_lock_held"))
            }
            awaitState("Releasing the run after TCP disconnect") {
                CollectorService.uiSnapshot.activeRun == null && !CollectorService.uiSnapshot.wakeLockHeld
            }
            assertTrue(CollectorService.running)
        } finally {
            try {
                location(true)
            } finally {
                instrumentation.runOnMainSync {
                    activity.stopService(service)
                    activity.finish()
                }
                awaitState("Destroying the service") { !CollectorService.running && !CollectorService.uiSnapshot.wakeLockHeld }
            }
        }
    }
}
