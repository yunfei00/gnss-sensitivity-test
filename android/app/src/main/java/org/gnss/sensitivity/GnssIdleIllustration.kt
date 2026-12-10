package org.gnss.sensitivity

import android.content.Context
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.os.PowerManager
import android.os.SystemClock
import android.view.View
import kotlin.math.min

/** Decorative GNSS artwork, not a sky plot, measured orbit, or actual receiver data. */
internal class GnssIdleIllustration(context: Context) : View(context) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val power = context.getSystemService(PowerManager::class.java)
    private var stage = MonitorStage.IDLE
    private var scanning = false
    private val halo = RadialGradient(0f, 0f, 101f,
        intArrayOf(0xffe3effe.toInt(), 0xfff2f7fd.toInt(), 0x00ffffff),
        floatArrayOf(0f, .65f, 1f), Shader.TileMode.CLAMP)
    private val globe = RadialGradient(-13f, -16f, 66f,
        intArrayOf(0xffe0efff.toInt(), 0xff8ab8ef.toInt(), 0xff376cae.toInt()),
        floatArrayOf(0f, .55f, 1f), Shader.TileMode.CLAMP)
    private val body = LinearGradient(-9f, -13f, 10f, 13f,
        intArrayOf(0xffedf6ff.toInt(), 0xffa8c3e3.toInt(), 0xff608ab8.toInt()),
        null, Shader.TileMode.CLAMP)
    private val panel = LinearGradient(0f, -10f, 0f, 10f,
        intArrayOf(0xff447fc7.toInt(), 0xff1c4987.toInt()),
        null, Shader.TileMode.CLAMP)
    private val globeClip = Path().apply { addCircle(0f, 0f, 35f, Path.Direction.CW) }
    private val orbit = RectF(-108f, -43f, 108f, 43f)
    private val scanRect = RectF(-75f, -75f, 75f, 75f)
    private val earthBands = floatArrayOf(13f, 25f)
    private val radarRings = floatArrayOf(24f, 49f, 75f)
    private val panelCells = floatArrayOf(-27f, -19f, 19f, 27f)
    private val ticks = floatArrayOf(-75f, -49f, -24f, 24f, 49f, 75f)

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        tag = "gnss_idle_artwork"
    }

    fun setStage(value: MonitorStage) {
        if (stage != value) { stage = value; invalidate() }
    }

    fun setScanning(value: Boolean) {
        if (scanning != value) { scanning = value; invalidate() }
    }

    private fun stroke(color: Int, width: Float = 1f) {
        paint.shader = null
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = width
        paint.color = color
    }

    private fun fill(color: Int) {
        paint.shader = null
        paint.style = Paint.Style.FILL
        paint.color = color
    }

    private fun shaded(shader: Shader) {
        fill(0xffffffff.toInt())
        paint.shader = shader
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (width <= 0 || height <= 0) return
        // Scale the entire artwork into the existing weighted empty-state region. No extra height.
        val scale = min(width / 272f, height / 182f).coerceAtMost(1.7f * resources.displayMetrics.density)
        if (scale <= 0f) return
        canvas.save()
        canvas.translate(width / 2f, height / 2f)
        canvas.scale(scale, scale)
        shaded(halo)
        canvas.drawCircle(0f, 0f, 101f, paint)
        val liveSearch = scanning && stage == MonitorStage.SEARCHING &&
            isShown && windowVisibility == VISIBLE && power?.isInteractive == true
        if (stage == MonitorStage.SEARCHING) drawSearch(canvas, liveSearch)
        else drawOrbit(canvas)
        canvas.restore()
        // Static artwork in standby/preparation. At most 4 redraws per second in visible search.
        if (liveSearch) postInvalidateDelayed(250)
    }

    private fun drawOrbit(canvas: Canvas) {
        // Behind the globe: quiet orbital framework; no SVIDs, azimuths or measurement marks.
        stroke(0xffdae7f6.toInt(), .8f)
        canvas.drawCircle(0f, 0f, 60f, paint)
        canvas.drawCircle(0f, 0f, 79f, paint)
        canvas.save()
        canvas.rotate(28f)
        stroke(0xffc9dcf2.toInt(), 1.1f)
        canvas.drawOval(-91f, -37f, 91f, 37f, paint)
        canvas.restore()
        canvas.save()
        canvas.rotate(-28f)
        stroke(0xffa9c8eb.toInt(), 1.6f)
        canvas.drawOval(orbit, paint)
        canvas.restore()

        // Layered blue globe with restrained geographic-grid treatment, rather than a flat icon.
        fill(0xffdceafa.toInt())
        canvas.drawCircle(0f, 0f, 39f, paint)
        shaded(globe)
        canvas.drawCircle(0f, 0f, 35f, paint)
        canvas.save()
        canvas.clipPath(globeClip)
        stroke(0x99ffffff.toInt(), .85f)
        for (r in earthBands) canvas.drawOval(-r, -35f, r, 35f, paint)
        canvas.drawOval(-35f, -14f, 35f, 14f, paint)
        canvas.drawOval(-35f, -28f, 35f, 28f, paint)
        canvas.drawLine(-35f, 0f, 35f, 0f, paint)
        canvas.drawLine(0f, -35f, 0f, 35f, paint)
        canvas.restore()
        stroke(0xff739ed0.toInt(), .9f)
        canvas.drawCircle(0f, 0f, 35f, paint)

        // Foreground portion of the inclined orbit gives the illustration a clear depth order.
        canvas.save()
        canvas.rotate(-28f)
        stroke(0xff699bdb.toInt(), 1.7f)
        canvas.drawArc(orbit, 15f, 150f, false, paint)
        canvas.restore()
        satellite(canvas, 88f, -48f, -28f, 1f)
        satellite(canvas, -88f, 48f, -28f, .78f)
    }

    private fun drawSearch(canvas: Canvas, animate: Boolean) {
        stroke(0xffc9dbf0.toInt(), 1f)
        for (r in radarRings) canvas.drawCircle(0f, 0f, r, paint)
        stroke(0xffd1e0f1.toInt(), .8f)
        canvas.drawLine(-82f, 0f, 82f, 0f, paint)
        canvas.drawLine(0f, -82f, 0f, 82f, paint)
        for (t in ticks) {
            canvas.drawLine(t, -2f, t, 2f, paint)
            canvas.drawLine(-2f, t, 2f, t, paint)
        }
        val angle = if (animate) ((SystemClock.elapsedRealtime() % 8000L) * 360f / 8000f) else -35f
        // Soft stepped sector, deliberately without fabricated satellite returns.
        for (i in 0..5) {
            fill(((14 + i * 5) shl 24) or 0x002468c9)
            canvas.drawArc(scanRect, angle - 60f + i * 10f, 10f, true, paint)
        }
        canvas.save()
        canvas.rotate(angle)
        stroke(0xff397dcc.toInt(), 1.6f)
        canvas.drawLine(0f, 0f, 75f, 0f, paint)
        canvas.restore()
        fill(0xffe5f0fe.toInt())
        canvas.drawCircle(0f, 0f, 10f, paint)
        stroke(0xff75a3dc.toInt(), 1f)
        canvas.drawCircle(0f, 0f, 10f, paint)
        fill(0xff2468c9.toInt())
        canvas.drawCircle(0f, 0f, 3.5f, paint)
        // A small decorative satellite remains outside the radar rings.
        satellite(canvas, 98f, -51f, -28f, .70f)
    }

    private fun satellite(canvas: Canvas, x: Float, y: Float, angle: Float, scale: Float) {
        canvas.save()
        canvas.translate(x, y)
        canvas.rotate(angle)
        canvas.scale(scale, scale)
        // Narrow metallic truss and distinct solar-cell grid.
        stroke(0xff7295be.toInt(), 2f)
        canvas.drawLine(-14f, 0f, 14f, 0f, paint)
        shaded(panel)
        canvas.drawRoundRect(-35f, -9f, -11f, 9f, 1.8f, 1.8f, paint)
        canvas.drawRoundRect(11f, -9f, 35f, 9f, 1.8f, 1.8f, paint)
        stroke(0xff648fca.toInt(), .7f)
        for (t in panelCells) canvas.drawLine(t, -8f, t, 8f, paint)
        canvas.drawLine(-34f, 0f, -12f, 0f, paint)
        canvas.drawLine(12f, 0f, 34f, 0f, paint)
        stroke(0xffb5d0ed.toInt(), .8f)
        canvas.drawRoundRect(-35f, -9f, -11f, 9f, 1.8f, 1.8f, paint)
        canvas.drawRoundRect(11f, -9f, 35f, 9f, 1.8f, 1.8f, paint)
        shaded(body)
        canvas.drawRoundRect(-9f, -12f, 9f, 12f, 3f, 3f, paint)
        stroke(0xff6c91be.toInt(), .85f)
        canvas.drawRoundRect(-9f, -12f, 9f, 12f, 3f, 3f, paint)
        fill(0xff315e97.toInt())
        canvas.drawRoundRect(-5f, -7f, 5f, -2f, 1f, 1f, paint)
        fill(0xffcfdeee.toInt())
        canvas.drawRoundRect(-5f, 2f, 5f, 8f, 1f, 1f, paint)
        // Antenna dish with feed, no animated broadcast or signal-strength indicator.
        stroke(0xff7295be.toInt(), 1.2f)
        canvas.drawLine(0f, -12f, 0f, -17f, paint)
        fill(0xfff5f9ff.toInt())
        canvas.drawOval(-8f, -20f, 8f, -15f, paint)
        stroke(0xff8eaccd.toInt(), .8f)
        canvas.drawOval(-8f, -20f, 8f, -15f, paint)
        canvas.restore()
    }
}
