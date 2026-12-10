package org.gnss.sensitivity

/** Current frame only. A physical satellite is counted once, using its strongest valid signal. */
internal data class SignalQuality(val average: Double?, val usedAverage: Double?,
                                  val strongest: Double?, val weakest: Double?)

internal fun signalQuality(satellites: List<DisplaySatellite>): SignalQuality {
    val groups = satellites.filter { it.cn0.isFinite() && it.cn0 > 0.0 }
        .groupBy { it.constellation to it.svid }.values
    val all = groups.map { group -> group.maxOf { it.cn0 } }
    // Used average includes only positive signals explicitly marked used; take strongest used signal.
    val used = groups.mapNotNull { group -> group.filter { it.used }.maxOfOrNull { it.cn0 } }
    return SignalQuality(all.takeIf { it.isNotEmpty() }?.average(),
        used.takeIf { it.isNotEmpty() }?.average(), all.maxOrNull(), all.minOrNull())
}

internal data class SignalTrendPoint(val ns: Long, val average: Double?)

/** Bounded in-memory observed-frame history; gaps remain gaps, never interpolate missing frames. */
internal class SignalTrendHistory {
    private var session: String? = null
    private val samples = ArrayDeque<SignalTrendPoint>()

    fun reset() { samples.clear(); session = null }
    fun selectSession(id: String) {
        if (session != id) { reset(); session = id }
    }
    fun add(ns: Long, value: Double?) {
        if (ns <= 0 || (samples.lastOrNull()?.ns ?: 0) >= ns) return
        samples.addLast(SignalTrendPoint(ns, value?.takeIf { it.isFinite() && it > 0 }))
        while (samples.isNotEmpty() && ns - samples.first().ns > 60_000_000_000L) samples.removeFirst()
        while (samples.size > 256) samples.removeFirst()
    }
    fun points(): List<SignalTrendPoint> = samples.toList()
}
