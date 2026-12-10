package org.gnss.sensitivity

import org.junit.Assert.*
import org.junit.Test

class DeviceDiagnosticsTest {
    @Test fun vendorStartupComponentsUseBrandSpecificPriority() {
        assertTrue(startupComponents("HONOR", "HONOR").first().startsWith("com.hihonor.systemmanager/"))
        assertTrue(startupComponents("HUAWEI", "HUAWEI").first().startsWith("com.huawei.systemmanager/"))
        assertTrue(startupComponents("Google", "google").isEmpty())
    }

    @Test fun rootRequiresSuccessfulIdentityNotPromptOrBinary() {
        assertTrue(identityIsRoot(RootIdentity(0, "uid=0(root) gid=0(root)")))
        assertTrue(identityIsRoot(RootIdentity(0, "uid=2000(shell) euid=0(root)")))
        assertFalse(identityIsRoot(RootIdentity(0, "uid=0(root) euid=2000(shell)")))
        assertFalse(identityIsRoot(RootIdentity(0, "uid=2000(shell) gid=2000(shell)")))
        assertFalse(identityIsRoot(RootIdentity(0, "#")))
        assertFalse(identityIsRoot(RootIdentity(1, "uid=0(root)")))
        assertFalse(identityIsRoot(RootIdentity(0, "uid=0(root)", timedOut = true)))
    }

    @Test fun directRootDoesNotRequireSu() {
        assertTrue(probeAppRoot(0) { _, _ -> error("must not call su") }.contains("UID 0"))
    }

    @Test fun alternateSuSyntaxIsUsedOnlyWhenNecessary() {
        val calls = mutableListOf<List<String>>()
        val result = probeAppRoot(10123) { command, _ ->
            calls.add(command)
            if (command == listOf("su", "-c", "id")) RootIdentity(1, "usage: su UID COMMAND")
            else RootIdentity(0, "uid=0(root) gid=0(root)")
        }
        assertEquals(listOf(listOf("su", "-c", "id"), listOf("su", "0", "id")), calls)
        assertTrue(result.contains("APP 已获得 Root 命令权限"))
    }

    @Test fun missingSuDoesNotMisclassifyRootedAdbDevices() {
        var calls = 0
        val result = probeAppRoot(10123) { _, _ ->
            calls++
            RootIdentity(error = "Cannot run program \"su\": error=2, No such file or directory")
        }
        assertEquals(1, calls)
        assertTrue(result.contains("APP Root 未确认"))
        assertTrue(result.contains("ADB Shell Root"))
        assertTrue(result.contains("adb shell id"))
        assertTrue(result.contains("error=2"))
    }

    @Test fun timeoutAndDeniedAreNotDeviceRootVerdicts() {
        for (response in listOf(RootIdentity(timedOut = true), RootIdentity(1, "Permission denied"),
                RootIdentity(error = "su not found"))) {
            var calls = 0
            val result = probeAppRoot(10123) { _, timeout ->
                calls++
                assertEquals(20L, timeout)
                response
            }
            assertEquals(1, calls)
            assertTrue(result.contains("APP Root 未确认（不代表手机未 Root）"))
        }
    }
}
