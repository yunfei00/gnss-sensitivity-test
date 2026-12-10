package org.gnss.sensitivity

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.os.PowerManager
import android.os.SystemClock
import android.view.View
import kotlin.math.min

/** Decorative vector, never a measurement or actual satellite geometry. */
internal class GnssIdleIllustration(context: Context) : View(context) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val power = context.getSystemService(PowerManager::class.java)
    private var stage = MonitorStage.IDLE
    private var scanning = false

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    fun setStage(value: MonitorStage) {
        if (stage != value) { stage = value; invalidate() }
    }

    fun setScanning(value: Boolean) {
        if (scanning != value) { scanning = value; invalidate() }
    }

    private fun stroke(color: Int, width: Float = 1f) {
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = width
        paint.color = color
    }

    private fun fill(color: Int) {
        paint.style = Paint.Style.FILL
        paint.color = color
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (width <= 0 || height <= 0) return
        val scale = min(width / 280f, height / 170f).coerceAtMost(1.6f * resources.displayMetrics.density)
        if (scale <= 0f) return
        canvas.save()
        canvas.translate(width / 2f, height / 2f)
        canvas.scale(scale, scale)
        val liveSearch = scanning && stage == MonitorStage.SEARCHING &&
            isShown && windowVisibility == VISIBLE && power?.isInteractive == true
        val ring = 0xffd5e1ed.toInt()
        val orbit = 0xffb9cddd.toInt()
        val dark = 0xff90a9c1.toInt()
        val blue = 0xff397cb7.toInt()
        stroke(ring)
        for (r in listOf(28f, 48f, 70f)) canvas.drawCircle(0f, 0f, r, paint)
        canvas.drawLine(-88f, 0f, 88f, 0f, paint)
        canvas.drawLine(0f, -80f, 0f, 80f, paint)
        if (stage == MonitorStage.SEARCHING) {
            val angle = if (liveSearch) ((SystemClock.elapsedRealtime() % 6000L) * 360f / 6000f) else 0f
            fill(0x16397cb7)
            canvas.drawArc(RectF(-70f, -70f, 70f, 70f), angle - 48f, 48f, true, paint)
            stroke(blue, 1.4f)
            canvas.drawArc(RectF(-70f, -70f, 70f, 70f), angle - 48f, 48f, false, paint)
            canvas.save()
            canvas.rotate(angle)
            canvas.drawLine(0f, 0f, 70f, 0f, paint)
            canvas.restore()
            fill(blue)
            canvas.drawCircle(0f, 0f, 3.5f, paint)
        } else {
            // Abstract orbit/earth and two satellite glyphs, deliberately not labelled as measured satellites.
            canvas.save()
            canvas.rotate(-31f)
            stroke(orbit, 1.4f)
            canvas.drawOval(RectF(-105f, -38f, 105f, 38f), paint)
            canvas.restore()
            fill(0xffeef4fa.toInt())
            canvas.drawCircle(0f, 0f, 25f, paint)
            stroke(dark, 1.2f)
            canvas.drawCircle(0f, 0f, 25f, paint)
            canvas.drawOval(RectF(-11f, -25f, 11f, 25f), paint)
            canvas.drawOval(RectF(-25f, -11f, 25f, 11f), paint)
            canvas.drawLine(-25f, 0f, 25f, 0f, paint)
            satellite(canvas, -80f, 39f, -31f, dark)
            satellite(canvas, 80f, -39f, -31f, dark)
        }
        canvas.restore()
        // A low-rate redraw only when searching on an interactive, visible screen.
        if (liveSearch) postInvalidateDelayed(250)
    }

    private fun satellite(canvas: Canvas, x: Float, y: Float, angle: Float, color: Int) {
        canvas.save()
        canvas.translate(x, y)
        canvas.rotate(angle)
        fill(0xffa6bbce.toInt())
        canvas.drawRoundRect(RectF(-6f, -8f, 6f, 8f), 2f, 2f, paint)
        fill(0xffd9e5f0.toInt())
        canvas.drawRect(-23f, -5f, -9f, 5f, paint)
        canvas.drawRect(9f, -5f, 23f, 5f, paint)
        stroke(color, 1f)
        canvas.drawRect(-23f, -5f, -9f, 5f, paint)
        canvas.drawRect(9f, -5f, 23f, 5f, paint)
        canvas.drawLine(-9f, 0f, -6f, 0f, paint)
        canvas.drawLine(6f, 0f, 9f, 0f, paint)
        canvas.restore()
    }
}
