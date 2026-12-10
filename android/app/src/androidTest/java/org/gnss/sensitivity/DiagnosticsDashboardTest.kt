package org.gnss.sensitivity

import android.content.Intent
import android.graphics.Rect
import android.view.View
import android.widget.Button
import android.widget.ScrollView
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class DiagnosticsDashboardTest {
    @Test fun diagnosticsActionsAreVisibleInNormalPortraitViewport() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val activity = instrumentation.startActivitySync(Intent(instrumentation.targetContext, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        try {
            instrumentation.waitForIdleSync()
            instrumentation.runOnMainSync {
                fun find(view: View): Button? {
                    if (view is Button && view.text.toString() == "设备诊断") return view
                    if (view is android.view.ViewGroup) for (i in 0 until view.childCount) {
                        find(view.getChildAt(i))?.let { return it }
                    }
                    return null
                }
                assertTrue(checkNotNull(find(activity.window.decorView)).performClick())
            }
            instrumentation.waitForIdleSync()
            instrumentation.runOnMainSync {
                val root = activity.window.decorView
                val scroll = root.findViewWithTag<ScrollView>("diagnostics_scroll")
                val dashboard = root.findViewWithTag<View>("diagnostics_dashboard")
                val density = activity.resources.displayMetrics.density
                assertNotNull(dashboard)
                assertEquals(0, scroll.scrollY)
                assertNull(root.findViewWithTag<View>("diag_refresh"))
                assertNull(root.findViewWithTag<View>("diag_stop_idle"))
                for (tag in listOf("diag_startup", "diag_app", "diag_battery", "diag_background_help",
                    "diag_permission", "diag_location", "diag_export", "diag_clear")) {
                    val button = root.findViewWithTag<Button>(tag)
                    assertNotNull(tag, button)
                    assertEquals(tag, View.VISIBLE, button.visibility)
                    assertTrue("$tag touch target", button.height >= (48 * density).toInt())
                    // Allow accessibility overflow on small viewports, but not ordinary portrait screens.
                    if (scroll.height / density >= 600 && activity.resources.configuration.fontScale <= 1.05f) {
                        val bounds = Rect()
                        assertTrue("$tag visible without scrolling", button.getGlobalVisibleRect(bounds))
                        assertEquals("$tag not clipped", button.height, bounds.height())
                    }
                }
                if (scroll.height / density >= 600 && activity.resources.configuration.fontScale <= 1.05f) {
                    assertFalse("Normal diagnostics viewport should not require scrolling", scroll.canScrollVertically(1))
                }
            }
        } finally {
            instrumentation.runOnMainSync { activity.finish() }
            instrumentation.waitForIdleSync()
        }
    }
}
