package org.gnss.sensitivity

import android.graphics.Bitmap
import android.graphics.Canvas
import android.view.View
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class GnssIdleIllustrationTest {
    @Test fun rendersDistinctIdleAndSearchArtworkInCompactAndWideRegions() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        instrumentation.runOnMainSync {
            val view = GnssIdleIllustration(instrumentation.targetContext)
            view.setScanning(false)
            assertEquals(View.IMPORTANT_FOR_ACCESSIBILITY_NO, view.importantForAccessibility)
            for ((w, h) in listOf(320 to 180, 220 to 72, 360 to 280)) {
                view.measure(View.MeasureSpec.makeMeasureSpec(w, View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(h, View.MeasureSpec.EXACTLY))
                view.layout(0, 0, w, h)
                fun draw(stage: MonitorStage): IntArray {
                    view.setStage(stage)
                    val bitmap = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
                    view.draw(Canvas(bitmap))
                    val pixels = IntArray(w * h)
                    bitmap.getPixels(pixels, 0, w, 0, 0, w, h)
                    bitmap.recycle()
                    return pixels
                }
                val idle = draw(MonitorStage.IDLE)
                val search = draw(MonitorStage.SEARCHING)
                assertTrue(idle.any { it ushr 24 != 0 })
                assertTrue(search.any { it ushr 24 != 0 })
                assertFalse(idle.contentEquals(search))
                assertArrayEquals(idle, draw(MonitorStage.WAITING_TRIAL))
                assertArrayEquals(idle, draw(MonitorStage.IDLE))
            }
        }
    }
}
