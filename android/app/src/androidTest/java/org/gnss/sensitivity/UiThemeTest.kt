package org.gnss.sensitivity

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.drawable.GradientDrawable
import android.view.ContextThemeWrapper
import android.view.View
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class UiThemeTest {
    @Test fun fourPalettesPersistAndKeepEightRowsReadable() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val original = UiTheme.current(context)
        try {
            instrumentation.runOnMainSync {
                val artworkColors = mutableSetOf<Int>()
                for (theme in UiTheme.entries) {
                    UiTheme.save(context, theme)
                    assertEquals(theme, UiTheme.current(context))
                    val themed = ContextThemeWrapper(context, theme.style)
                    val view = SatelliteSignalView(themed)
                    val frame = (1..8).map { DisplaySatellite(1, it, 19.0 + it, it <= 4, true, false) }
                    view.render(frame, sessionId = "test", frameNs = 1_000_000_000L)
                    val dp = context.resources.displayMetrics.density
                    val w = (320 * dp).toInt()
                    val h = (300 * dp).toInt()
                    view.measure(View.MeasureSpec.makeMeasureSpec(w, View.MeasureSpec.EXACTLY),
                        View.MeasureSpec.makeMeasureSpec(h, View.MeasureSpec.EXACTLY))
                    view.layout(0, 0, w, h)
                    val table = view.findViewWithTag<LinearLayout>("satellite_rows")
                    val viewport = view.findViewWithTag<ScrollView>("satellite_scroll")
                    assertEquals(8, table.childCount)
                    if (context.resources.configuration.fontScale <= 1.05f) {
                        assertTrue(table.height <= viewport.height)
                    }
                    assertEquals(theme.palette.quality0,
                        view.findViewWithTag<TextView>("quality_value_0").currentTextColor)
                    assertEquals("23.5", view.findViewWithTag<TextView>("quality_value_0").text.toString())
                    assertNotEquals(theme.palette.good, theme.palette.signal)
                    val restored = SatelliteSignalView(themed)
                    restored.restoreTrend(view.retainTrend())
                    restored.render(frame, sessionId = "test", frameNs = 2_000_000_000L)
                    assertEquals(2, restored.retainTrend().history.points().size)
                    val art = GnssIdleIllustration(themed)
                    art.measure(View.MeasureSpec.makeMeasureSpec(320, View.MeasureSpec.EXACTLY),
                        View.MeasureSpec.makeMeasureSpec(180, View.MeasureSpec.EXACTLY))
                    art.layout(0, 0, 320, 180)
                    val bitmap = Bitmap.createBitmap(320, 180, Bitmap.Config.ARGB_8888)
                    art.draw(Canvas(bitmap))
                    artworkColors.add(bitmap.getPixel(160, 90))
                    bitmap.recycle()
                }
                assertEquals(4, artworkColors.size)
            }
        } finally {
            UiTheme.save(context, original)
        }
    }
}
