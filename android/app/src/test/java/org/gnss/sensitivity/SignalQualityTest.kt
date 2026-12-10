package org.gnss.sensitivity

import org.junit.Assert.*
import org.junit.Test

class SignalQualityTest {
    @Test fun positiveFiniteUniqueSignalsAndUsedSignals() {
        val q = signalQuality(listOf(
            DisplaySatellite(1, 1, 25.8, false), DisplaySatellite(1, 1, 24.0, true),
            DisplaySatellite(1, 2, 23.6, true), DisplaySatellite(1, 3, 22.1, true),
            DisplaySatellite(1, 4, 20.8, true), DisplaySatellite(1, 5, 19.5, false),
            DisplaySatellite(1, 6, 0.0, true), DisplaySatellite(1, 7, Double.NaN, true)))
        assertEquals(22.36, q.average!!, .0001)
        assertEquals(22.625, q.usedAverage!!, .0001)
        assertEquals(25.8, q.strongest!!, .0001)
        assertEquals(19.5, q.weakest!!, .0001)
        assertNull(signalQuality(emptyList()).average)
        assertNull(signalQuality(listOf(DisplaySatellite(1, 1, 22.0, false))).usedAverage)
    }

    @Test fun trendDeduplicatesFramesPreservesGapsAndResetsForNewSession() {
        val history = SignalTrendHistory()
        history.selectSession("a")
        history.add(1_000_000_000L, 22.0)
        history.add(1_000_000_000L, 24.0)
        history.add(2_000_000_000L, null)
        assertEquals(listOf(22.0, null), history.points().map { it.average })
        history.add(62_000_000_001L, 29.0)
        assertEquals(1, history.points().size)
        history.selectSession("b")
        assertTrue(history.points().isEmpty())
    }
}
