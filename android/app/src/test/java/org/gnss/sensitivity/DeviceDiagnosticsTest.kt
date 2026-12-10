package org.gnss.sensitivity

import org.junit.Assert.*
import org.junit.Test

class DeviceDiagnosticsTest {
    @Test fun vendorStartupComponentsUseBrandSpecificPriority() {
        assertTrue(startupComponents("HONOR", "HONOR").first().startsWith("com.hihonor.systemmanager/"))
        assertTrue(startupComponents("HUAWEI", "HUAWEI").first().startsWith("com.huawei.systemmanager/"))
        assertTrue(startupComponents("Google", "google").isEmpty())
    }
}
