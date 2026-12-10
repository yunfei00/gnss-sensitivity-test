package org.gnss.sensitivity

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import java.io.StringWriter
import java.util.UUID

@RunWith(AndroidJUnit4::class)
class JournalLogManagementTest {
    @Test fun exportAndClearAllHistoryIncludingUnacknowledgedEvents() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "logs-test-" + UUID.randomUUID() + ".db"
        try {
            SQLiteJournal(context, name).use { journal ->
                fun append(run: String) = journal.append(JSONObject().put("run_id", run).put("type", "SATELLITE_STATUS"))
                append("full")
                append("partial")
                append("full")
                append("partial")
                append("unacked")
                val full = journal.fetch("full", 0)
                val partial = journal.fetch("partial", 0)
                val fullSeq = full.getJSONObject(1).getLong("seq")
                val partialSeq = partial.getJSONObject(0).getLong("seq")
                val highest = journal.fetch("unacked", 0).getJSONObject(0).getLong("seq")
                journal.ack("full", fullSeq)
                journal.ack("partial", partialSeq)
                journal.appendManual("m", "SESSION_START", JSONObject())
                journal.appendManual("m", "SESSION_STOP", JSONObject())
                assertNull(journal.claim("command", "request"))
                journal.complete("command", "reply")
                assertEquals(LogStatistics(5, 2, 2, 0), journal.statistics())
                val output = StringWriter()
                assertEquals(7L, journal.exportLogs(output))
                val lines = output.toString().trim().lines().map { JSONObject(it) }
                assertEquals("gnss-local-log-v1", lines.first().getString("format"))
                assertEquals(5, lines.count { it.optString("stream") == "automatic" })
                assertEquals(2, lines.count { it.optString("stream") == "manual" })
                assertEquals(2, lines.count { it.optString("stream") == "ack" })
                assertEquals(1, lines.count { it.optString("stream") == "command" })
                assertEquals(5L, journal.count())
                // Cached statistics track additional inserts and incremental / duplicate ACKs.
                append("partial")
                assertEquals(LogStatistics(6, 2, 3, 0), journal.statistics())
                journal.ack("partial", partial.getJSONObject(1).getLong("seq"))
                assertEquals(LogStatistics(6, 2, 2, 0), journal.statistics())
                journal.ack("partial", partialSeq)
                assertEquals(LogStatistics(6, 2, 2, 0), journal.statistics())
                journal.appendManual("m2", "SESSION_START", JSONObject())
                assertEquals(LogStatistics(6, 3, 2, 0), journal.statistics())
                val result = journal.clearHistory()
                assertEquals(6, result.automatic)
                assertEquals(3, result.manual)
                assertEquals(0, journal.fetch("full", 0).length())
                assertEquals(0, journal.fetch("partial", 0).length())
                assertEquals(0, journal.fetch("unacked", 0).length())
                assertEquals(LogStatistics(0, 0, 0, 0), journal.statistics())
                val empty = StringWriter()
                assertEquals(0L, journal.exportLogs(empty))
                assertEquals(1, empty.toString().trim().lines().size)
                assertNull(journal.claim("command", "request"))
                append("new")
                assertTrue(journal.fetch("new", 0).getJSONObject(0).getLong("seq") > highest)
                assertEquals(LogStatistics(1, 0, 1, 0), journal.statistics())
            }
            SQLiteJournal(context, name).use { journal ->
                assertEquals(LogStatistics(1, 0, 1, 0), journal.statistics())
                journal.clearHistory()
                assertEquals(LogStatistics(0, 0, 0, 0), journal.statistics())
            }
        } finally {
            context.deleteDatabase(name)
        }
    }
}
