package org.gnss.sensitivity

import org.junit.Assert.*
import org.junit.Test

class MonitorPresentationTest {
    private val frame = listOf(DisplaySatellite(1, 7, 21.0, true))
    private val manualHistory = CollectorDisplay(satellites = frame, ttff = 12.0, reason = "USER_STOP")
    private val autoHistory = CollectorDisplay(satellites = frame, ttff = 15.0, result = "OBSERVED", latestAttempt = "old")
    private fun show(current: CollectorDisplay = CollectorDisplay(), manual: Boolean = true,
                     starting: Boolean = false, fine: Boolean = true, gps: Boolean = true,
                     oldManual: CollectorDisplay? = null, oldAuto: CollectorDisplay? = null) =
        monitorPresentation(current, manual, starting, fine, gps, oldManual, oldAuto)

    @Test fun standbyAndSearchDoNotInventSignals() {
        assertEquals(MonitorStage.IDLE, show().stage)
        assertTrue(show().display.satellites.isEmpty())
        assertEquals(MonitorStage.ERROR, show(fine = false).stage)
        assertEquals(MonitorStage.ERROR, show(gps = false).stage)
        assertEquals(MonitorStage.WAITING_HOST, show(CollectorDisplay(listening = true), manual = false).stage)
        assertEquals(MonitorStage.WAITING_TRIAL, show(CollectorDisplay(connected = true), manual = false).stage)
        assertEquals(MonitorStage.SEARCHING, show(CollectorDisplay(manualActive = true)).stage)
        assertEquals(MonitorStage.LIVE, show(CollectorDisplay(manualActive = true, satellites = frame)).stage)
    }

    @Test fun historyIsFrozenModeSpecificAndNeverLeaksIntoNewTask() {
        val stopped = show(oldManual = manualHistory)
        assertTrue(stopped.frozen)
        assertEquals(MonitorStage.STOPPED, stopped.stage)
        assertEquals(12.0, stopped.display.ttff!!, 0.0)
        assertEquals(MonitorStage.IDLE, show(manual = false, oldManual = manualHistory).stage)
        assertEquals(MonitorStage.CONNECTING, show(starting = true, oldManual = manualHistory).stage)
        val newManual = show(CollectorDisplay(manualActive = true), oldManual = manualHistory)
        assertFalse(newManual.frozen)
        assertNull(newManual.display.ttff)
        val prep = show(CollectorDisplay(preparedAttempt = "new"), manual = false, oldAuto = autoHistory)
        assertFalse(prep.frozen)
        assertTrue(prep.display.satellites.isEmpty())
        val newAuto = show(CollectorDisplay(activeAttempt = "new"), manual = false, oldAuto = autoHistory)
        assertEquals(MonitorStage.SEARCHING, newAuto.stage)
        assertNull(newAuto.display.ttff)
        assertTrue(show(manual = false, oldAuto = autoHistory).frozen)
    }
}
