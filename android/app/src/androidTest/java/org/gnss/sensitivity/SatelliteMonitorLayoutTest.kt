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
                val metrics = activity.window.decorView.findViewWithTag<View>("fixed_metrics")
                val position = activity.window.decorView.findViewWithTag<View>("fixed_position")
                assertTrue(metrics.getGlobalVisibleRect(Rect()))
                assertTrue(position.getGlobalVisibleRect(Rect()))
                val signalTable = signals as SatelliteSignalView
                signalTable.render((1..60).map { DisplaySatellite(1 + it % 6, it, 20.0 + it / 10.0, it % 3 == 0) })
                assertEquals(60, signalTable.findViewWithTag<LinearLayout>("satellite_rows").childCount)
                val viewport = signalTable.findViewWithTag<ScrollView>("satellite_scroll")
                assertNotNull(viewport)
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

    @Test fun largeSatelliteListUsesBoundedIndependentViewport() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val context = instrumentation.targetContext
            val view = SatelliteSignalView(context)
            val dp = context.resources.displayMetrics.density
            view.render((1..60).map { DisplaySatellite(1 + it % 6, it, 22.0 + it / 10.0, false) })
            val width = (320 * dp).toInt()
            val height = (220 * dp).toInt()
            view.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY))
            view.layout(0, 0, width, height)
            val viewport = view.findViewWithTag<ScrollView>("satellite_scroll")
            val rows = view.findViewWithTag<LinearLayout>("satellite_rows")
            assertEquals(60, rows.childCount)
            assertTrue(viewport.height > 0)
            assertTrue(viewport.height < rows.height)
            assertTrue(viewport.canScrollVertically(1))
            viewport.scrollTo(0, rows.height)
            assertTrue(viewport.scrollY > 0)
        }
    }

    @Test fun illustrationChangesWithStateAndNeverCreatesFakeRows() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val view = SatelliteSignalView(instrumentation.targetContext)
            val empty = view.findViewWithTag<View>("satellite_empty")
            val title = view.findViewWithTag<TextView>("satellite_empty_title")
            val table = view.findViewWithTag<LinearLayout>("satellite_rows")
            view.render(emptyList(), MonitorStage.IDLE, "等待开始采集", "GNSS 采集尚未启动")
            assertEquals(View.VISIBLE, empty.visibility)
            assertEquals("等待开始采集", title.text.toString())
            assertEquals(0, table.childCount)
            view.render(emptyList(), MonitorStage.WAITING_TRIAL, "网络辅助准备", progressGroup = 5)
            assertEquals(View.VISIBLE, view.findViewWithTag<View>("test_progress_strip").visibility)
            assertEquals(0, table.childCount)
            view.render(emptyList(), MonitorStage.SEARCHING, "正在搜索卫星信号", "尚未收到有效卫星信号")
            assertEquals(View.GONE, view.findViewWithTag<View>("test_progress_strip").visibility)
            assertEquals("正在搜索卫星信号", title.text.toString())
            assertEquals(0, table.childCount)
            val frame = listOf(DisplaySatellite(1, 7, 21.0, true, true, false))
            view.render(frame, MonitorStage.LIVE)
            assertEquals(View.GONE, empty.visibility)
            assertEquals(1, table.childCount)
            view.render(frame, MonitorStage.STOPPED, frozen = true)
            assertEquals(1, table.childCount)
            assertTrue(table.getChildAt(0).contentDescription.contains("21.0 dB-Hz"))
            view.render(emptyList(), MonitorStage.SEARCHING, "正在搜索卫星信号")
            assertEquals(0, table.childCount)
            assertEquals(View.VISIBLE, empty.visibility)
            view.setAnimationAllowed(false)
        }
    }

    @Test fun qualityAndTrendAdaptToAvailableSpaceAndHeadersStayOnOneLine() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val context = instrumentation.targetContext
            val view = SatelliteSignalView(context)
            val dp = context.resources.displayMetrics.density
            val width = (320 * dp).toInt()
            val height = (360 * dp).toInt()
            fun layout() {
                view.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY))
                view.layout(0, 0, width, height)
            }
            view.render((1..5).map { DisplaySatellite(1, it, 20.0 + it, it <= 4) })
            layout()
            val trend = view.findViewWithTag<View>("signal_trend")
            assertTrue("Five rows leave trend space", trend.height >= (55 * dp).toInt())
            for (label in listOf("星历", "历书", "解算")) {
                val header = view.findViewWithTag<TextView>("satellite_header_$label")
                assertEquals(label, header.text.toString())
                assertEquals(1, header.lineCount)
            }
            assertEquals("23.0", view.findViewWithTag<TextView>("quality_value_0").text.toString())
            view.render((1..60).map { DisplaySatellite(1, it, 22.0, false) })
            layout()
            assertEquals(0, trend.height)
            assertTrue(view.findViewWithTag<ScrollView>("satellite_scroll").canScrollVertically(1))
        }
    }

    @Test fun eightGpsRowsAndQualityFitCompact300dpViewport() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val context = instrumentation.targetContext
            val view = SatelliteSignalView(context)
            val density = context.resources.displayMetrics.density
            val width = (320 * density).toInt()
            val height = (300 * density).toInt()
            view.render((1..8).map { DisplaySatellite(1, it, 19.0 + it, it <= 4, true, false) })
            view.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY))
            view.layout(0, 0, width, height)
            val table = view.findViewWithTag<LinearLayout>("satellite_rows")
            val viewport = view.findViewWithTag<ScrollView>("satellite_scroll")
            assertEquals(8, table.childCount)
            if (context.resources.configuration.fontScale <= 1.05f) {
                assertTrue("All eight rows fit: table=${table.height}, viewport=${viewport.height}",
                    table.height <= viewport.height)
                assertFalse("No scrolling needed for eight GPS rows", viewport.canScrollVertically(1))
                assertTrue("Last row fully inside list", table.getChildAt(7).bottom <= viewport.height)
            }
            assertEquals(View.VISIBLE, view.findViewWithTag<View>("signal_quality").visibility)
            assertEquals("23.5", view.findViewWithTag<TextView>("quality_value_0").text.toString())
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

    @Test fun hidesZeroAndInvalidSignalsWithoutChangingActualUsedCount() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val view = SatelliteSignalView(instrumentation.targetContext)
            val weak = DisplaySatellite(1, 3, 0.1, false, true, false)
            val strong = DisplaySatellite(1, 7, 22.0, true, true, true)
            val zero = DisplaySatellite(5, 12, 0.0, true, true, true)
            val invalid = listOf(
                DisplaySatellite(3, 6, -1.0, false, true, true),
                DisplaySatellite(6, 4, Double.NaN, false),
                DisplaySatellite(4, 193, Double.POSITIVE_INFINITY, false)
            )
            val original = listOf(weak, strong, zero) + invalid
            view.render(original)
            val table = view.findViewWithTag<LinearLayout>("satellite_rows")
            val summary = view.findViewWithTag<View>("satellite_summary")
            val empty = view.findViewWithTag<View>("satellite_empty")
            val emptyTitle = view.findViewWithTag<TextView>("satellite_empty_title")
            assertEquals(2, table.childCount)
            assertTrue(table.getChildAt(0).contentDescription.startsWith("GPS 7，"))
            assertTrue(table.getChildAt(1).contentDescription.startsWith("GPS 3，"))
            assertTrue(summary.contentDescription.contains("有信号 2 颗"))
            assertTrue(summary.contentDescription.contains("解算 2 颗"))
            assertTrue(summary.contentDescription.contains("星历 2 颗"))
            assertTrue(summary.contentDescription.contains("历书 1 颗"))
            assertEquals(6, original.size)
            view.render(listOf(zero) + invalid)
            assertEquals(0, table.childCount)
            assertEquals(View.GONE, table.visibility)
            assertEquals(View.VISIBLE, empty.visibility)
            assertEquals("等待有效卫星信号", emptyTitle.text.toString())
            assertTrue(summary.contentDescription.contains("有信号 0 颗"))
            assertTrue(summary.contentDescription.contains("解算 1 颗"))
            view.render(listOf(zero.copy(cn0 = 0.2)))
            assertEquals(1, table.childCount)
            assertEquals(View.VISIBLE, table.visibility)
            view.render(emptyList())
            assertEquals("等待卫星遥测", emptyTitle.text.toString())
        }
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
            val summary = view.findViewWithTag<View>("satellite_summary")
            val table = view.findViewWithTag<LinearLayout>("satellite_rows")
            assertEquals(8, table.childCount)
            assertTrue(summary.contentDescription.contains("有信号 8 颗"))
            assertTrue(summary.contentDescription.contains("解算 4 颗"))
            assertTrue(table.getChildAt(0).contentDescription.startsWith("GPS 8，"))
            assertTrue(table.getChildAt(0).contentDescription.contains("26.0 dB-Hz"))
            assertTrue(table.getChildAt(0).contentDescription.contains("历书 未知"))
            val firstRow = table.getChildAt(0)
            // Multiple signals from the same satellite remain visible; summary counts unique satellites.
            view.render(signals + DisplaySatellite(1, 8, 31.0, true, true, false))
            assertEquals(9, table.childCount)
            assertTrue(summary.contentDescription.contains("有信号 8 颗"))
            assertSame(firstRow, table.getChildAt(0))
            view.render(emptyList())
            assertEquals(0, table.childCount)
            assertEquals(View.GONE, table.visibility)
            assertEquals(View.VISIBLE, view.getChildAt(2).visibility)
        }
    }
}
