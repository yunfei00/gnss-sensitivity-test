package org.gnss.sensitivity

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings

internal enum class StartupDestination { DIRECT, APP_DETAILS, SETTINGS, UNAVAILABLE }

/** OEM activities are not public Android APIs; try only known UI entry points. */
internal fun startupComponents(manufacturer: String, brand: String): List<String> {
    val device = "$manufacturer $brand".lowercase(java.util.Locale.ROOT)
    val honor = listOf(
        "com.hihonor.systemmanager/.startupmgr.ui.StartupNormalAppListActivity",
        "com.hihonor.systemmanager/.appcontrol.activity.StartupAppControlActivity"
    )
    val huawei = listOf(
        "com.huawei.systemmanager/.startupmgr.ui.StartupNormalAppListActivity",
        "com.huawei.systemmanager/.appcontrol.activity.StartupAppControlActivity"
    )
    return when {
        "honor" in device -> honor + huawei
        "huawei" in device -> huawei + honor
        else -> emptyList()
    }
}

internal fun openStartupManagement(activity: Activity): StartupDestination {
    fun launch(intent: Intent): Boolean = try {
        // Start directly rather than relying on package visibility queries.
        activity.startActivity(intent)
        true
    } catch (_: ActivityNotFoundException) {
        false
    } catch (_: SecurityException) {
        false
    }
    for (name in startupComponents(Build.MANUFACTURER, Build.BRAND)) {
        val component = ComponentName.unflattenFromString(name) ?: continue
        if (launch(Intent().setComponent(component))) return StartupDestination.DIRECT
    }
    if (launch(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.fromParts("package", activity.packageName, null)))) return StartupDestination.APP_DETAILS
    if (launch(Intent(Settings.ACTION_APPLICATION_SETTINGS))) return StartupDestination.SETTINGS
    return if (launch(Intent(Settings.ACTION_SETTINGS))) StartupDestination.SETTINGS else StartupDestination.UNAVAILABLE
}
