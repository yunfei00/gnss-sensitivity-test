package org.gnss.sensitivity

import java.util.concurrent.TimeUnit

internal data class RootIdentity(val exit: Int? = null, val output: String = "",
                                 val timedOut: Boolean = false, val error: String? = null)

/** Only actual, successful id output establishes privileges, never a prompt or su path. */
internal fun identityIsRoot(identity: RootIdentity): Boolean {
    if (identity.exit != 0 || identity.timedOut || identity.error != null) return false
    val line = identity.output.lineSequence().firstOrNull { it.trimStart().startsWith("uid=") } ?: return false
    val effective = Regex("\\beuid=(\\d+)\\b").find(line)?.groupValues?.get(1)
    val real = Regex("^\\s*uid=(\\d+)\\b").find(line)?.groupValues?.get(1)
    return (effective ?: real) == "0"
}

internal fun probeAppRoot(uid: Int, run: (List<String>, Long) -> RootIdentity): String {
    if (uid == 0) return "APP 进程已具有 Root（UID 0）"
    val evidence = mutableListOf<String>()
    val candidates = listOf(listOf("su", "-c", "id") to 20L, listOf("su", "0", "id") to 5L)
    for ((command, seconds) in candidates) {
        val result = run(command, seconds)
        val label = command.joinToString(" ")
        val missingSu = result.error?.let {
            it.contains("error=2,") || it.contains("No such file or directory", ignoreCase = true)
        } == true
        if (missingSu) {
            return "APP Root 未确认（不代表手机未 Root）\n" +
                "当前 APP 无法启动 su：程序不存在于可访问路径，或执行所需文件缺失。\n" +
                "工程机可能仅提供 ADB Shell Root。请在 Windows 设备调试中检测 ADB Root，或执行 adb shell id。\n" +
                "原始错误：${result.error}"
        }
        if (identityIsRoot(result)) return "APP 已获得 Root 命令权限（UID 0）\n$label：${result.output.trim()}"
        evidence += "$label：${when {
            result.timedOut -> "授权或执行超时（$seconds 秒）"
            result.error != null -> result.error
            else -> "退出码 ${result.exit}，${result.output.trim().ifEmpty { "无输出" }}"
        }}"
        // Do not issue another authorization prompt after a timeout or an explicit denial.
        if (result.timedOut || result.error != null ||
            listOf("denied", "not allowed", "rejected", "拒绝").any { result.output.contains(it, ignoreCase = true) }) break
    }
    return "APP Root 未确认（不代表手机未 Root）\n" + evidence.joinToString("\n")
}

internal fun runRootIdentity(command: List<String>, timeoutSeconds: Long): RootIdentity {
    return try {
        val process = ProcessBuilder(command).redirectErrorStream(true).start()
        try {
            process.outputStream.close()
            if (!process.waitFor(timeoutSeconds, TimeUnit.SECONDS)) RootIdentity(timedOut = true)
            else {
                // id output is small. Read only available bytes, so inherited pipes cannot block
                // diagnostics indefinitely; truncate untrusted output.
                val input = process.inputStream
                val buffer = ByteArray(minOf(input.available(), 8192))
                val count = if (buffer.isEmpty()) 0 else input.read(buffer).coerceAtLeast(0)
                RootIdentity(process.exitValue(), String(buffer, 0, count, Charsets.UTF_8))
            }
        } finally {
            process.destroyForcibly()
            process.inputStream.close()
        }
    } catch (error: Exception) {
        RootIdentity(error = error.message ?: error.javaClass.simpleName)
    }
}
