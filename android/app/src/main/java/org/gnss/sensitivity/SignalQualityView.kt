package org.gnss.sensitivity

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import android.widget.TextView
import java.util.Locale
import kotlin.math.ceil
import kotlin.math.floor

internal class SignalQualityView(context: Context) : LinearLayout(context) {
    private val values = ArrayList<TextView>()
    private val colors = listOf(0xff155fae.toInt(), 0xff514299.toInt(), 0xff08734d.toInt(), 0xffad590b.toInt())
    private val fills = listOf(0xffe5f1fd.toInt(), 0xffeeeafa.toInt(), 0xffe4f4ed.toInt(), 0xfffdf0df.toInt())
    private var last: Pair<SignalQuality, Boolean>? = null
    private fun dp(n: Int) = (n * resources.displayMetrics.density + .5f).toInt()
    init {
        tag = "signal_quality"
        orientation = VERTICAL
        val title = TextView(context).apply {
            text = "信号质量分析 · 当前帧 (dB-Hz)"
            textSize = 12f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(0xff17283e.toInt())
            includeFontPadding = false
        }
        addView(title, LayoutParams(-1, -2))
        val row = LinearLayout(context)
        listOf("有效卫星平均", "解算卫星平均", "最强信号", "最弱信号").forEachIndexed { i, label ->
            val block = LinearLayout(context).apply {
                orientation = VERTICAL
                gravity = Gravity.CENTER
                setPadding(dp(2), dp(2), dp(2), dp(2))
                background = GradientDrawable().apply { setColor(fills[i]); cornerRadius = dp(7).toFloat() }
            }
            block.addView(TextView(context).apply {
                text = label
                textSize = 10f
                gravity = Gravity.CENTER
                includeFontPadding = false
                setTextColor(0xff50647b.toInt())
            }, LayoutParams(-1, -2))
            val value = TextView(context).apply {
                text = "—"
                textSize = 19f
                gravity = Gravity.CENTER
                includeFontPadding = false
                setTypeface(typeface, Typeface.BOLD)
                setTextColor(colors[i])
                tag = "quality_value_$i"
            }
            values.add(value)
            block.addView(value, LayoutParams(-1, -2))
            row.addView(block, LayoutParams(0, -2, 1f).apply { if (i > 0) leftMargin = dp(3) })
        }
        addView(row, LayoutParams(-1, -2).apply { topMargin = dp(2) })
    }
    fun render(metrics: SignalQuality, frozen: Boolean) {
        if (last == (metrics to frozen)) return
        last = metrics to frozen
        val numbers = listOf(metrics.average, metrics.usedAverage, metrics.strongest, metrics.weakest)
        values.forEachIndexed { i, view ->
            view.text = numbers[i]?.let { String.format(Locale.ROOT, "%.1f", it) } ?: "—"
            view.setTextColor(if (frozen) 0xff748396.toInt() else colors[i])
        }
    }
}

internal class SignalTrendView(context: Context) : View(context) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private var points: List<SignalTrendPoint> = emptyList()
    private var endNs = 0L
    private var frozen = false
    private fun dp(n: Float) = n * resources.displayMetrics.density
    init { tag = "signal_trend"; contentDescription = "最近60秒有效卫星平均C/N₀趋势" }
    fun render(data: List<SignalTrendPoint>, end: Long, isFrozen: Boolean) {
        if (data == points && end == endNs && isFrozen == frozen) return
        points = data
        endNs = end
        frozen = isFrozen
        invalidate()
    }
    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (height < dp(55f)) return
        val left = dp(26f)
        val right = width - dp(8f)
        val top = dp(19f)
        val bottom = height - dp(13f)
        if (right <= left || bottom <= top) return
        paint.style = Paint.Style.FILL
        paint.color = 0xfff3f7fc.toInt()
        canvas.drawRoundRect(0f, 0f, width.toFloat(), height.toFloat(), dp(7f), dp(7f), paint)
        paint.color = 0xff50647b.toInt()
        paint.textSize = dp(10f)
        canvas.drawText(if (frozen) "平均 C/N₀ · 最后60秒" else "平均 C/N₀ · 最近60秒", dp(5f), dp(12f), paint)
        val valid = points.mapNotNull { it.average }
        if (valid.isEmpty() || endNs <= 0) {
            canvas.drawText("等待真实卫星帧", left, (top + bottom) / 2, paint)
            return
        }
        val lo = floor(valid.minOrNull()!! / 5.0) * 5.0
        val hi = maxOf(lo + 5.0, ceil(valid.maxOrNull()!! / 5.0) * 5.0)
        val min = minOf(lo, hi - 10.0).coerceAtLeast(0.0)
        val max = maxOf(hi, min + 10.0)
        fun y(v: Double) = bottom - ((v - min) / (max - min) * (bottom - top)).toFloat()
        fun x(ns: Long) = right - ((endNs - ns) / 60_000_000_000.0 * (right - left)).toFloat()
        for (v in listOf(min, (min + max) / 2, max)) {
            paint.color = 0xffdbe5f1.toInt()
            paint.strokeWidth = dp(.6f)
            canvas.drawLine(left, y(v), right, y(v), paint)
            paint.color = 0xff64748b.toInt()
            paint.textSize = dp(9f)
            canvas.drawText(String.format(Locale.ROOT, "%.0f", v), dp(3f), y(v) + dp(3f), paint)
        }
        paint.color = 0xff64748b.toInt()
        canvas.drawText("-60s", left, height - dp(2f), paint)
        canvas.drawText("-30s", (left + right) / 2 - dp(10f), height - dp(2f), paint)
        canvas.drawText("0s", right - dp(12f), height - dp(2f), paint)
        paint.color = if (frozen) 0xff8a9aaf.toInt() else 0xff2468c9.toInt()
        paint.strokeWidth = dp(1.5f)
        var previous: SignalTrendPoint? = null
        for (point in points) {
            val value = point.average
            if (value == null || point.ns < endNs - 60_000_000_000L || point.ns > endNs) { previous = null; continue }
            val prior = previous
            val priorValue = prior?.average
            if (prior != null && priorValue != null && point.ns - prior.ns <= 3_000_000_000L) {
                canvas.drawLine(x(prior.ns), y(priorValue), x(point.ns), y(value), paint)
            }
            canvas.drawCircle(x(point.ns), y(value), dp(1.2f), paint)
            previous = point
        }
    }
}
