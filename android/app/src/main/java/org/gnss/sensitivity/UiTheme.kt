package org.gnss.sensitivity

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.view.View

/** UI-only semantic palette. Used/unused signal colors deliberately retain their meanings. */
internal data class UiPalette(
    val background: Int,
    val surface: Int,
    val ink: Int,
    val muted: Int,
    val accent: Int,
    val header: Int,
    val headerEnd: Int,
    val headerInk: Int,
    val headerMuted: Int,
    val onAccent: Int,
    val danger: Int,
    val dangerFill: Int,
    val good: Int,
    val signal: Int,
    val selected: Int,
    val control: Int,
    val disabled: Int,
    val border: Int,
    val metric: Int,
    val summary: Int,
    val row: Int,
    val track: Int,
    val frozen: Int,
    val chart: Int,
    val grid: Int,
    val quality0: Int,
    val quality1: Int,
    val quality2: Int,
    val quality3: Int,
    val qualityFill0: Int,
    val qualityFill1: Int,
    val qualityFill2: Int,
    val qualityFill3: Int
) {
    val qualityColors get() = listOf(quality0, quality1, quality2, quality3)
    val qualityFills get() = listOf(qualityFill0, qualityFill1, qualityFill2, qualityFill3)
}

internal enum class UiTheme(val label: String, val description: String, val style: Int, val palette: UiPalette) {
    BLUE("专业蓝", "日常实验室 · 清晰专业", R.style.GnssBLUE, UiPalette(
        0xffedf3fb.toInt(), 0xffffffff.toInt(), 0xff17283e.toInt(), 0xff50647b.toInt(), 0xff2468c9.toInt(), 0xff153c79.toInt(), 0xff245da5.toInt(), 0xffffffff.toInt(), 0xffc7d7eb.toInt(), 0xffffffff.toInt(), 0xff9d3328.toInt(), 0xfffbeeea.toInt(), 0xff008a69.toInt(), 0xff3278d1.toInt(), 0xffdbeafe.toInt(), 0xffe3ebf5.toInt(), 0xffe7edf4.toInt(), 0xffd6e0eb.toInt(), 0xffeef4fc.toInt(), 0xffe6effc.toInt(), 0xffedf4fd.toInt(), 0xffe0e8f2.toInt(), 0xff8292a5.toInt(), 0xfff3f7fc.toInt(), 0xffdbe5f1.toInt(), 0xff155fae.toInt(), 0xff514299.toInt(), 0xff08734d.toInt(), 0xffad590b.toInt(), 0xffe5f1fd.toInt(), 0xffeeeafa.toInt(), 0xffe4f4ed.toInt(), 0xfffdf0df.toInt())),
    SPACE("深空黑", "低光环境 · 深色仪表", R.style.GnssSPACE, UiPalette(
        0xff080f1c.toInt(), 0xff121e2e.toInt(), 0xffe4edf7.toInt(), 0xffa2b5cb.toInt(), 0xff38bdf8.toInt(), 0xff0b1525.toInt(), 0xff172e47.toInt(), 0xffe4edf7.toInt(), 0xffb0c5dc.toInt(), 0xff080f1c.toInt(), 0xfffda4af.toInt(), 0xff392128.toInt(), 0xff38d9a9.toInt(), 0xff62b6ff.toInt(), 0xff14384e.toInt(), 0xff24364b.toInt(), 0xff253447.toInt(), 0xff293c52.toInt(), 0xff182739.toInt(), 0xff183249.toInt(), 0xff182739.toInt(), 0xff24364b.toInt(), 0xff94a5b9.toInt(), 0xff101c2c.toInt(), 0xff294259.toInt(), 0xff62c5ff.toInt(), 0xffc4b4ff.toInt(), 0xff50dfb6.toInt(), 0xfff7b967.toInt(), 0xff142e46.toInt(), 0xff29253e.toInt(), 0xff153b34.toInt(), 0xff3b2c20.toInt())),
    WHITE("极简白", "中性灰白 · 专注数据", R.style.GnssWHITE, UiPalette(
        0xfff3f4f6.toInt(), 0xffffffff.toInt(), 0xff171b22.toInt(), 0xff606977.toInt(), 0xff374151.toInt(), 0xffffffff.toInt(), 0xfff6f7f9.toInt(), 0xff171b22.toInt(), 0xff606977.toInt(), 0xffffffff.toInt(), 0xff9d3328.toInt(), 0xfffbeeea.toInt(), 0xff16785f.toInt(), 0xff3278b7.toInt(), 0xffe5e8ed.toInt(), 0xffe9ebef.toInt(), 0xffeff1f3.toInt(), 0xffe0e3e8.toInt(), 0xfff3f5f7.toInt(), 0xfff0f3f6.toInt(), 0xfff7f8fa.toInt(), 0xffe5e7eb.toInt(), 0xff8793a2.toInt(), 0xfff7f8fa.toInt(), 0xffe1e4e8.toInt(), 0xff27374a.toInt(), 0xff27374a.toInt(), 0xff27374a.toInt(), 0xff27374a.toInt(), 0xfff0f3f6.toInt(), 0xfff0f3f6.toInt(), 0xfff0f3f6.toInt(), 0xfff0f3f6.toInt())),
    PINK("樱雾粉", "柔粉渐变 · 玫瑰金细节", R.style.GnssPINK, UiPalette(
        0xfffff3f7.toInt(), 0xffffffff.toInt(), 0xff41273a.toInt(), 0xff77546b.toInt(), 0xffa92e68.toInt(), 0xffa42f65.toInt(), 0xffc35b83.toInt(), 0xffffffff.toInt(), 0xffffe6ee.toInt(), 0xffffffff.toInt(), 0xffa1224c.toInt(), 0xfffce0e7.toInt(), 0xff13785e.toInt(), 0xff387dc5.toInt(), 0xfff8dce9.toInt(), 0xfff9e5ee.toInt(), 0xfff3e7ee.toInt(), 0xffeed5e1.toInt(), 0xfffff1f6.toInt(), 0xfffce5ef.toInt(), 0xfffff5f8.toInt(), 0xfff2e0e8.toInt(), 0xff9c8494.toInt(), 0xfffff4f8.toInt(), 0xffebd4e0.toInt(), 0xffa12a62.toInt(), 0xff8053a0.toInt(), 0xff176b55.toInt(), 0xff996025.toInt(), 0xfffbe1ed.toInt(), 0xfff1e6f8.toInt(), 0xffe1f3ec.toInt(), 0xfffceee1.toInt()));

    companion object {
        private const val PREFS = "ui_appearance"
        private const val KEY = "theme"
        fun current(context: Context): UiTheme {
            val id = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, null)
            return entries.firstOrNull { it.name == id } ?: BLUE
        }
        fun save(context: Context, theme: UiTheme) {
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, theme.name).apply()
        }
    }
}

/** A compact palette glyph, independent of OEM fonts and emoji. */
internal class ThemePickerIcon(context: Context, private val color: Int) : View(context) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        strokeWidth = 1.6f
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val outline = Path().apply {
        moveTo(12f, 2f)
        cubicTo(5f, 2f, 2f, 7f, 2f, 12f)
        cubicTo(2f, 18f, 7f, 22f, 12f, 22f)
        cubicTo(15f, 22f, 16f, 20f, 14f, 18f)
        cubicTo(12f, 16f, 14f, 14f, 17f, 14f)
        lineTo(19f, 14f)
        cubicTo(25f, 14f, 23f, 2f, 12f, 2f)
        close()
    }
    init {
        tag = "theme_picker"
        contentDescription = "切换外观主题"
        isFocusable = true
        isClickable = true
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_YES
        val value = android.util.TypedValue()
        if (context.theme.resolveAttribute(android.R.attr.selectableItemBackgroundBorderless, value, true)) {
            setBackgroundResource(value.resourceId)
        }
    }
    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val scale = (22f * resources.displayMetrics.density / 24f)
            .coerceAtMost(minOf(width, height) / 24f)
        canvas.save()
        canvas.translate(width / 2f - 12f * scale, height / 2f - 12f * scale)
        canvas.scale(scale, scale)
        paint.color = color
        paint.style = Paint.Style.STROKE
        canvas.drawPath(outline, paint)
        paint.style = Paint.Style.FILL
        for ((x, y) in listOf(7f to 9f, 12f to 6f, 17f to 8f, 6f to 14f)) canvas.drawCircle(x, y, 1.45f, paint)
        canvas.restore()
    }
}
