package org.gnss.sensitivity

import org.junit.Assert.*
import org.junit.Test

class LogAccessGateTest {
    @Test fun maintenanceAndServiceLifetimesAreMutuallyExclusive() {
        val gate = LogAccessGate()
        assertTrue(gate.beginService())
        assertTrue(gate.beginService()) // overlapping shutdown / new service
        assertFalse(gate.canMaintain())
        assertFalse(gate.beginMaintenance())
        gate.endService()
        assertFalse(gate.beginMaintenance())
        gate.endService()
        assertTrue(gate.beginMaintenance())
        assertTrue(gate.isMaintaining())
        assertFalse(gate.beginService())
        assertFalse(gate.beginMaintenance())
        gate.endMaintenance()
        assertTrue(gate.canMaintain())
        assertTrue(gate.beginService())
        gate.endService()
    }
}
