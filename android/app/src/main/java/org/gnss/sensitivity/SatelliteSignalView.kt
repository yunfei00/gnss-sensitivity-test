package org.gnss.sensitivity

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.drawable.GradientDrawable
import android.text.TextUtils
import android.util.TypedValue
import android.graphics.Typeface
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.util.Locale

/** Presentation-only: no GNSS registration, service calls, or verdict decisions. */
internal data class TrendRetention(val history: SignalTrendHistory, val endNs: Long)

internal class SatelliteSignalView(context: Context) : LinearLayout(context) {
    private val palette = UiTheme.current(context).palette
    private val ink = palette.ink
    private val muted = palette.muted
    private val good = palette.good
    // Keep constellation names readable; reserve enough room for GLONASS + SVID.
    private val satelliteColumnWidth = 92
    private val summaryValues = ArrayList<TextView>()
    private val summary = LinearLayout(context).apply {
        tag = "satellite_summary"
        orientation = HORIZONTAL
        background = rounded(palette.summary, 8)
        for (label in listOf("有信号", "解算", "星历", "历书")) {
            val block = LinearLayout(context).apply {
                orientation = VERTICAL
                gravity = Gravity.CENTER
                setPadding(0, dp(2), 0, dp(2))
            }
            val value = cell(18, ink).apply { gravity = Gravity.CENTER; setTypeface(typeface, Typeface.BOLD) }
            summaryValues.add(value)
            block.addView(value, LayoutParams(-1, -2))
            block.addView(cell(11, muted).apply { text = label; gravity = Gravity.CENTER }, LayoutParams(-1, -2))
            addView(block, LayoutParams(0, -2, 1f))
        }
    }
    private val quality = SignalQualityView(context)
    private val trend = SignalTrendView(context)
    private var history = SignalTrendHistory()
    private var trendEndNs = 0L
    fun retainTrend() = TrendRetention(history, trendEndNs)
    fun restoreTrend(saved: TrendRetention) {
        history = saved.history
        trendEndNs = saved.endNs
    }
    private val emptyTitle = cell(16, ink).apply {
        gravity = Gravity.CENTER
        setTypeface(typeface, Typeface.BOLD)
        tag = "satellite_empty_title"
    }
    private val emptySubtitle = cell(12, muted).apply { gravity = Gravity.CENTER }
    private val readiness = cell(12, good).apply { gravity = Gravity.CENTER }
    private val illustration = GnssIdleIllustration(context)
    private val phaseSegments = (1..8).map { View(context) }
    private val phaseStrip = LinearLayout(context).apply {
        tag = "test_progress_strip"
        gravity = Gravity.CENTER_VERTICAL
        for ((index, segment) in phaseSegments.withIndex()) {
            addView(segment, LayoutParams(0, dp(5), 1f).apply { if (index > 0) leftMargin = dp(3) })
        }
        visibility = View.GONE
    }
    private var previousGroup = -1
    private val empty = LinearLayout(context).apply {
        tag = "satellite_empty"
        orientation = VERTICAL
        gravity = Gravity.CENTER
        setPadding(dp(8), dp(4), dp(8), dp(8))
        addView(illustration, LayoutParams(-1, 0, 1f))
        addView(phaseStrip, LayoutParams(-1, dp(5)).apply { bottomMargin = dp(6) })
        addView(emptyTitle, LayoutParams(-1, -2))
        addView(emptySubtitle, LayoutParams(-1, -2).apply { topMargin = dp(4) })
        addView(readiness, LayoutParams(-1, -2).apply { topMargin = dp(7) })
    }
    private val table = LinearLayout(context).apply { orientation = VERTICAL; tag = "satellite_rows" }
    private val tableScroll = ScrollView(context).apply {
        tag = "satellite_scroll"
        isFillViewport = false
        isVerticalScrollBarEnabled = true
        addView(table, android.widget.FrameLayout.LayoutParams(-1, -2))
    }
    private val headings = line().apply {
        addView(fixedCell("卫星", satelliteColumnWidth, muted))
        addView(cell(11, muted).apply { text = "C/N₀ (dB-Hz)" }, LayoutParams(0, -2, 1f))
        for (label in listOf("星历", "历书", "解算")) addView(fixedCell(label, 37, muted).apply {
            tag = "satellite_header_$label"
            setSingleLine(true)
            ellipsize = TextUtils.TruncateAt.END
            setAutoSizeTextTypeUniformWithConfiguration(9, 11, 1, TypedValue.COMPLEX_UNIT_SP)
        })
    }
    private val rows = mutableListOf<SignalRow>()
    private var previous: List<DisplaySatellite>? = null
    private var previousFrozen = false
    private var stage = MonitorStage.IDLE
    private var animationAllowed = false

    init {
        orientation = VERTICAL
        addView(summary, LayoutParams(-1, -2))
        addView(headings, LayoutParams(-1, -2))
        addView(empty, LayoutParams(-1, 0, 1f))
        addView(tableScroll, LayoutParams(-1, 0, 1f))
        addView(quality, LayoutParams(-1, -2).apply { topMargin = dp(2) })
        addView(trend, LayoutParams(-1, 0).apply { topMargin = dp(3) })
        render(emptyList())
    }

    private fun rounded(color: Int, radius: Int) = GradientDrawable().apply {
        setColor(color)
        cornerRadius = dp(radius).toFloat()
    }

    // Reserve statistics first, give rows their natural height, then give the trend only spare space.
    // Re-measure with explicit heights to prevent a long list from pushing the fixed lower cards away.
    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val tableParams = tableScroll.layoutParams as LayoutParams
        val trendParams = trend.layoutParams as LayoutParams
        tableParams.height = 0
        tableParams.weight = 1f
        trendParams.height = 0
        trendParams.topMargin = 0
        super.onMeasure(widthMeasureSpec, heightMeasureSpec)
        if (tableScroll.visibility != View.VISIBLE || MeasureSpec.getMode(heightMeasureSpec) == MeasureSpec.UNSPECIFIED) return
        val available = tableScroll.measuredHeight
        val natural = table.measuredHeight
        val spare = (available - natural - dp(4)).coerceAtLeast(0)
        if (spare >= dp(55)) {
            tableParams.height = natural
            tableParams.weight = 0f
            trendParams.height = spare
            trendParams.topMargin = dp(4)
            super.onMeasure(widthMeasureSpec, heightMeasureSpec)
        }
    }

    private fun dp(n: Int) = (n * resources.displayMetrics.density + .5f).toInt()
    private fun cell(size: Int, color: Int) = TextView(context).apply {
        textSize = size.toFloat()
        setTextColor(color)
        gravity = Gravity.CENTER_VERTICAL
        // Keep native font scaling and allow wrapping on accessibility sizes.
        includeFontPadding = false
    }

    private fun fixedCell(label: String, width: Int, color: Int) = cell(11, color).apply {
        text = label
        gravity = Gravity.CENTER
        layoutParams = LayoutParams(dp(width), -2)
    }

    private fun line() = LinearLayout(context).apply {
        orientation = HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        // Read-only telemetry rows: compact spacing, unchanged text and signal-bar sizes.
        // Wrap-content still expands for larger accessibility fonts.
        minimumHeight = dp(21)
    }

    fun setAnimationAllowed(allowed: Boolean) {
        animationAllowed = allowed
        illustration.setScanning(allowed && stage == MonitorStage.SEARCHING && empty.visibility == View.VISIBLE)
    }

    fun render(
        satellites: List<DisplaySatellite>,
        state: MonitorStage = if (satellites.isEmpty()) MonitorStage.IDLE else MonitorStage.LIVE,
        title: String = if (satellites.isEmpty()) "等待卫星遥测" else "等待有效卫星信号",
        subtitle: String = "",
        readyText: String = "",
        frozen: Boolean = false,
        sessionId: String? = null,
        frameNs: Long? = null,
        observeTrend: Boolean = true,
        progressGroup: Int = 0
    ) {
        stage = state
        if (previousGroup != progressGroup) {
            previousGroup = progressGroup
            phaseStrip.visibility = if (progressGroup in 1..8) View.VISIBLE else View.GONE
            phaseSegments.forEachIndexed { index, segment ->
                // The active group is highlighted, not a percentage or assertion of completed downloads.
                segment.background = rounded(if (index + 1 == progressGroup) palette.accent else palette.track, 3)
            }
            phaseStrip.contentDescription = "当前阶段组 $progressGroup / 8"
        }
        // Filter presentation only; keep the original receiver frames and used-in-fix evidence intact.
        val signals = satellites.filter { it.cn0.isFinite() && it.cn0 > 0.0 }.sortedByDescending { it.cn0 }
        val showRows = signals.isNotEmpty()
        summary.visibility = if (showRows || frozen || state == MonitorStage.SEARCHING) View.VISIBLE else View.GONE
        headings.visibility = if (showRows) View.VISIBLE else View.GONE
        if (emptyTitle.text.toString() != title) emptyTitle.text = title
        if (emptySubtitle.text.toString() != subtitle) emptySubtitle.text = subtitle
        emptySubtitle.visibility = if (subtitle.isEmpty()) View.GONE else View.VISIBLE
        if (readiness.text.toString() != readyText) readiness.text = readyText
        readiness.visibility = if (readyText.isEmpty()) View.GONE else View.VISIBLE
        empty.visibility = if (showRows) View.GONE else View.VISIBLE
        tableScroll.visibility = if (showRows) View.VISIBLE else View.GONE
        table.visibility = tableScroll.visibility
        illustration.setStage(state)
        setAnimationAllowed(animationAllowed)
        val metrics = signalQuality(satellites)
        quality.visibility = if (showRows) View.VISIBLE else View.GONE
        trend.visibility = if (showRows) View.VISIBLE else View.GONE
        quality.render(metrics, frozen)
        if (sessionId == null) {
            history.reset()
            trendEndNs = 0L
        } else {
            history.selectSession(sessionId)
            if (frameNs != null && observeTrend) {
                history.add(frameNs, metrics.average)
                trendEndNs = frameNs
            }
        }
        trend.render(history.points(), trendEndNs, frozen)
        if (previous == satellites && previousFrozen == frozen) return
        previous = satellites.toList()
        previousFrozen = frozen
        val unique = signals.groupBy { it.constellation to it.svid }.values
        val usedCount = satellites.filter { it.used }.distinctBy { it.constellation to it.svid }.size
        val counts = listOf(unique.size, usedCount,
            unique.count { group -> group.any { it.ephemeris == true } },
            unique.count { group -> group.any { it.almanac == true } })
        summaryValues.forEachIndexed { index, value -> value.text = counts[index].toString() }
        summary.contentDescription = "有信号 ${counts[0]} 颗 · 解算 ${counts[1]} 颗 · 星历 ${counts[2]} 颗 · 历书 ${counts[3]} 颗"
        // Reuse rows across 500 ms refreshes; no scroll jumps or rebuilding unchanged frames.
        while (rows.size < signals.size) {
            val row = SignalRow()
            rows.add(row)
            table.addView(row.view, LayoutParams(-1, -2))
        }
        while (rows.size > signals.size) {
            table.removeView(rows.removeAt(rows.lastIndex).view)
        }
        signals.forEachIndexed { index, satellite -> rows[index].bind(satellite, index, frozen) }
    }

    private inner class SignalRow {
        val view = line()
        private val prn = fixedCell("", satelliteColumnWidth, ink).apply {
            gravity = Gravity.START or Gravity.CENTER_VERTICAL
            setPadding(dp(3), 0, dp(2), 0)
            setTypeface(typeface, Typeface.BOLD)
        }
        private val bar = SignalBar(context)
        private val value = cell(12, ink).apply {
            gravity = Gravity.END or Gravity.CENTER_VERTICAL
            setTypeface(typeface, Typeface.BOLD)
            minWidth = dp(36)
        }
        private val ephemeris = fixedCell("", 37, muted)
        private val almanac = fixedCell("", 37, muted)
        private val used = fixedCell("", 37, muted)

        init {
            view.addView(prn)
            view.addView(LinearLayout(context).apply {
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(2), 0, dp(3), 0)
                addView(bar, LayoutParams(0, dp(10), 1f))
                addView(value, LayoutParams(-2, -2))
            }, LayoutParams(0, -2, 1f))
            view.addView(ephemeris)
            view.addView(almanac)
            view.addView(used)
        }

        fun bind(s: DisplaySatellite, index: Int, frozen: Boolean) {
            val id = satelliteId(s.constellation, s.svid)
            prn.text = id
            value.text = if (s.cn0.isFinite()) String.format(Locale.ROOT, "%.1f", s.cn0) else "—"
            bar.level = if (s.cn0.isFinite()) s.cn0.coerceIn(0.0, 50.0) else 0.0
            prn.setTextColor(if (frozen) muted else ink)
            value.setTextColor(if (frozen) muted else ink)
            bar.tint = if (frozen) palette.frozen else if (s.used) good else palette.signal
            bar.invalidate()
            flag(ephemeris, s.ephemeris)
            flag(almanac, s.almanac)
            used.text = if (s.used) "是" else "否"
            used.setTextColor(if (s.used && !frozen) good else muted)
            if (frozen) {
                ephemeris.setTextColor(muted)
                almanac.setTextColor(muted)
            }
            view.setBackgroundColor(if (index % 2 == 0) palette.row else palette.surface)
            view.contentDescription = "$id，C/N₀ ${value.text} dB-Hz，星历 ${ephemeris.text}，历书 ${almanac.text}，参与解算 ${used.text}"
        }

        private fun flag(view: TextView, state: Boolean?) {
            view.text = when (state) { true -> "有"; false -> "无"; null -> "未知" }
            view.setTextColor(if (state == true) good else muted)
        }
    }

    private class SignalBar(context: Context) : View(context) {
        private val palette = UiTheme.current(context).palette
        var level = 0.0
        var tint = palette.signal
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val r = height / 2f
            paint.color = palette.track
            canvas.drawRoundRect(0f, 0f, width.toFloat(), height.toFloat(), r, r, paint)
            paint.color = tint
            val end = (width * level / 50.0).toFloat()
            if (end > 0f) canvas.drawRoundRect(0f, 0f, end, height.toFloat(), r, r, paint)
        }
    }
}

internal fun satelliteId(constellation: Int, svid: Int): String {
    val name = when (constellation) {
        1 -> "GPS"
        2 -> "SBAS"
        3 -> "GLONASS"
        4 -> "QZSS"
        5 -> "北斗"
        6 -> "Galileo"
        7 -> "NavIC"
        else -> "其他"
    }
    return "$name $svid"
}
