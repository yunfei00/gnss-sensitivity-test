package org.gnss.sensitivity

import android.content.Intent
import android.graphics.Rect
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class SatelliteMonitorLayoutTest {
    @Test fun satelliteCardIsVisibleOnLaunchAndControlsStayOutsideScroll() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val activity = instrumentation.startActivitySync(Intent(instrumentation.targetContext, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        try {
            instrumentation.waitForIdleSync()
            instrumentation.runOnMainSync {
                val signals = activity.window.decorView.findViewWithTag<View>("satellite_signals")
                val controls = activity.window.decorView.findViewWithTag<View>("monitor_controls")
                assertNotNull(signals)
                assertNotNull(controls)
                assertTrue(signals.getGlobalVisibleRect(Rect()))
                assertTrue(controls.getGlobalVisibleRect(Rect()))
                val card = signals.parent as ViewGroup
                val monitor = card.parent as ViewGroup
                assertSame(card, monitor.getChildAt(0))
                var ancestor = controls.parent
                while (ancestor != null) {
                    assertFalse(ancestor is ScrollView)
                    ancestor = ancestor.parent
                }
            }
        } finally {
            instrumentation.runOnMainSync { activity.finish() }
            instrumentation.waitForIdleSync()
        }
    }

    @Test fun constellationNamesAreReadableAndKeepOriginalSvid() {
        assertEquals("GPS 3", satelliteId(1, 3))
        assertEquals("SBAS 120", satelliteId(2, 120))
        assertEquals("GLONASS 24", satelliteId(3, 24))
        assertEquals("QZSS 193", satelliteId(4, 193))
        assertEquals("北斗 16", satelliteId(5, 16))
        assertEquals("Galileo 12", satelliteId(6, 12))
        assertEquals("NavIC 4", satelliteId(7, 4))
        assertEquals("其他 10", satelliteId(0, 10))
    }

    @Test fun eightGpsSignalsFitCompactTableAndRefreshWithoutDroppingRows() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val context = instrumentation.targetContext
            val view = SatelliteSignalView(context)
            val signals = (1..8).map {
                DisplaySatellite(1, it, 18.0 + it, it > 4, true, null)
            }
            view.render(signals)
            val dp = context.resources.displayMetrics.density
            view.measure(View.MeasureSpec.makeMeasureSpec((320 * dp).toInt(), View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
            assertTrue("Compact eight-satellite table height: ${view.measuredHeight}", view.measuredHeight <= 320 * dp)
            val summary = view.getChildAt(0) as TextView
            val table = view.getChildAt(3) as LinearLayout
            assertEquals(8, table.childCount)
            assertTrue(summary.text.contains("可见 8 颗"))
            assertTrue(summary.text.contains("解算 4 颗"))
            assertTrue(table.getChildAt(0).contentDescription.startsWith("GPS 8，"))
            assertTrue(table.getChildAt(0).contentDescription.contains("26.0 dB-Hz"))
            assertTrue(table.getChildAt(0).contentDescription.contains("历书 未知"))
            val firstRow = table.getChildAt(0)
            // Multiple signals from the same satellite remain visible; summary counts unique satellites.
            view.render(signals + DisplaySatellite(1, 8, 31.0, true, true, false))
            assertEquals(9, table.childCount)
            assertTrue(summary.text.contains("可见 8 颗"))
            assertSame(firstRow, table.getChildAt(0))
            view.render(emptyList())
            assertEquals(0, table.childCount)
            assertEquals(View.GONE, table.visibility)
            assertEquals(View.VISIBLE, view.getChildAt(2).visibility)
        }
    }
}
