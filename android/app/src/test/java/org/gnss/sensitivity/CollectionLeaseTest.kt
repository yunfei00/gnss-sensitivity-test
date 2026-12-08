package org.gnss.sensitivity

import org.junit.Assert.*
import org.junit.Test

class CollectionLeaseTest {
    private class Clock : CpuLock {
        var time = 10L
        var expiry = 0L
        var allowed = true
        var acquires = 0
        var releases = 0
        override val held get() = time < expiry
        override fun acquire(timeoutMs: Long) {
            assertEquals(60_000L, timeoutMs)
            acquires++
            if (allowed) expiry = time + timeoutMs
        }
        override fun release() { releases++; expiry = 0 }
    }

    @Test fun continuousActivityRenewsWithoutReacquiringBetweenTrials() {
        val clock = Clock()
        val lease = CollectionLease(clock) { clock.time }
        lease.start(15_000)
        lease.start(15_000)
        repeat(9) {
            clock.time += 3_000
            lease.contact()
            assertNull(lease.tick())
            assertTrue(lease.held)
        }
        assertEquals(2, clock.acquires)
        lease.stop()
        lease.stop()
        assertEquals(1, clock.releases)
        assertFalse(lease.held)
    }

    @Test fun expiredRunCannotBeExtendedByLateHeartbeat() {
        val clock = Clock()
        val lease = CollectionLease(clock) { clock.time }
        lease.start(15_000)
        clock.time += 15_000
        lease.contact()
        assertEquals("TASK_LEASE_EXPIRED", lease.tick())
        lease.stop()
        assertFalse(lease.held)
    }

    @Test fun failureToHoldLockIsExplicitAndManualCollectionHasAnUpperLimit() {
        val clock = Clock()
        val lease = CollectionLease(clock) { clock.time }
        clock.allowed = false
        val denied = runCatching { lease.start(null) }.exceptionOrNull()
        assertEquals("WAKE_LOCK_UNAVAILABLE", denied?.message)
        clock.allowed = true
        lease.start(null)
        clock.time += 60_000
        assertEquals("WAKE_LOCK_LOST", lease.tick())
        lease.stop()
        lease.start(null)
        clock.time += 8 * 60 * 60_000L
        assertEquals("MANUAL_SESSION_LIMIT", lease.tick())
        lease.stop()
        assertFalse(lease.held)
    }
}
