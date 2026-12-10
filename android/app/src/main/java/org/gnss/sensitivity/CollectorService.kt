package org.gnss.sensitivity

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.display.DisplayManager
import android.location.GnssStatus
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import net.sf.geographiclib.Geodesic
import org.json.JSONArray
import org.json.JSONObject
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.UUID
import java.util.concurrent.FutureTask
import java.util.concurrent.TimeUnit

class CollectorService : Service() {
    companion object {
        @Volatile var uiSnapshot = CollectorDisplay()
            private set
        @Volatile var running = false
            private set
        @Volatile var logStatistics: LogStatistics? = null
            private set
        @Volatile internal var lastManualMonitor: CollectorDisplay? = null
            private set
        @Volatile internal var lastAutomaticMonitor: CollectorDisplay? = null
            private set
        @Volatile internal var testProgress: TestProgress? = null
            private set
        @Volatile internal var progressContactMs: Long = 0L
            private set
    }

    private var logServiceLease = false
    private var lastLogSizeSample = -1L
    private var sampledLogBytes = 0L
    private lateinit var worker: HandlerThread
    private lateinit var handler: Handler
    private lateinit var journal: SQLiteJournal
    private lateinit var location: LocationManager
    private lateinit var power: CollectionPower
    private lateinit var lease: CollectionLease
    private var lastPower: PowerSnapshot? = null
    private var lastGnssCallback: Long? = null
    private var automaticFrameNs: Long? = null
    private var lastRunContact: Long? = null
    private val displayListener = object : DisplayManager.DisplayListener {
        override fun onDisplayAdded(id: Int) = Unit
        override fun onDisplayRemoved(id: Int) = Unit
        override fun onDisplayChanged(id: Int) { if (!closed) auditPower("STATE_CHANGED") }
    }
    private val powerReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (!closed) auditPower(when (intent.action) {
                Intent.ACTION_SCREEN_ON -> "INTERACTIVE_ON"
                Intent.ACTION_SCREEN_OFF -> "INTERACTIVE_OFF"
                else -> "STATE_CHANGED"
            })
        }
    }
    private val supervise = object : Runnable {
        override fun run() {
            if (closed) return
            try {
                if (run != null || manual != null) {
                    val fault = lease.tick() ?: if (manual != null || active != null) locationFault() else null
                    if (fault != null) {
                        if (run != null) endRun(fault) else stopManual(fault)
                        refresh()
                    }
                }
            } finally {
                if (run != null || manual != null) handler.postDelayed(this, 1000)
            }
        }
    }
    // Only the event worker may start the USB listener; independent collection does not need it.
    private var usbWorkerRunning = false
    @Volatile private var server: ServerSocket? = null
    @Volatile private var client: Socket? = null
    @Volatile private var closed = false
    private var run: String? = null
    private var prepared: String? = null
    private val started = mutableSetOf<String>()
    @Volatile private var active: Attempt? = null
    private var latest = JSONObject()
    private var live = JSONObject()
    private var manual: ManualSession? = null
    private var manualId: String? = null
    private var localStop = false
    private var lastError: String? = null
    private val instanceId = UUID.randomUUID().toString()
    private lateinit var deviceId: String

    override fun onCreate() {
        super.onCreate()
        val notifications = checkNotNull(getSystemService(NotificationManager::class.java))
        notifications.createNotificationChannel(NotificationChannel("gnss", "GNSS 测试", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 1, Intent(this, CollectorService::class.java).setAction("STOP"),
            PendingIntent.FLAG_IMMUTABLE)
        startForeground(1, Notification.Builder(this, "gnss").setContentTitle(getString(R.string.app_name))
            .setContentText("USB GNSS 采集服务").setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "停止当前试验", stop).build())
            .setSmallIcon(android.R.drawable.ic_menu_mylocation).build())
        // Foreground notification has already been posted; refuse collection during offline log maintenance.
        if (!logAccess.beginService()) {
            stopSelf()
            return
        }
        logServiceLease = true
        location = checkNotNull(getSystemService(LocationManager::class.java))
        val preferences = getSharedPreferences("installation", MODE_PRIVATE)
        deviceId = preferences.getString("id", null) ?: UUID.randomUUID().toString().also {
            check(preferences.edit().putString("id", it).commit())
        }
        journal = SQLiteJournal(this)
        worker = HandlerThread("gnss-events").also { it.start() }
        handler = Handler(worker.looper)
        power = CollectionPower(this)
        lease = CollectionLease(power.cpuLock, SystemClock::elapsedRealtime)
        getSystemService(DisplayManager::class.java)?.registerDisplayListener(displayListener, handler)
        val filter = IntentFilter().apply {
            addAction(Intent.ACTION_SCREEN_ON)
            addAction(Intent.ACTION_SCREEN_OFF)
            addAction(Intent.ACTION_BATTERY_CHANGED)
            addAction(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED)
            addAction(PowerManager.ACTION_DEVICE_IDLE_MODE_CHANGED)
        }
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(powerReceiver, filter, null, handler, Context.RECEIVER_NOT_EXPORTED)
        else @Suppress("DEPRECATION") registerReceiver(powerReceiver, filter, null, handler)
        logStatistics = null
        testProgress = null
        progressContactMs = 0L
        running = true
        handler.post { refresh() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (!logServiceLease || closed) return START_NOT_STICKY
        if (intent?.action in setOf("STOP_IDLE_FOR_LOGS", "STOP_USB_IDLE")) handler.post {
            // Recheck on the event thread; a new CONFIGURE_RUN must never be interrupted.
            // Explicit USB stop can disconnect an idle host, but log maintenance requires disconnection first.
            val usbStop = intent?.action == "STOP_USB_IDLE"
            if (!closed && run == null && manual == null && active == null && prepared == null && (usbStop || client == null)) {
                closed = true
                runCatching { server?.close() }
                runCatching { client?.close() }
                stopSelf()
            } else {
                Handler(android.os.Looper.getMainLooper()).post {
                    android.widget.Toast.makeText(this, if (usbStop) "请先结束当前自动化任务，再停止 USB 通信" else
                        "请先结束采集并断开上位机连接，再停止服务", android.widget.Toast.LENGTH_LONG).show()
                }
            }
        }
        if (intent?.action == "START_USB") handler.post { startUsb() }
        if (intent?.action == "START_MANUAL") handler.post { startManual() }
        if (intent?.action == "STOP_MANUAL") handler.post { stopManual(); refresh() }
        if (intent?.action == "STOP_RUN_LOCAL") handler.post {
            localStop = true
            endRun("USER_STOP")
            refresh()
        }
        if (intent?.action == "STOP") handler.post {
            stopManual()
            localStop = true
            endRun("USER_STOP")
            refresh()
        }
        return START_NOT_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        if (!logServiceLease) {
            super.onDestroy()
            return
        }
        running = false
        closed = true
        lease.stop()
        uiSnapshot = CollectorDisplay()
        unregisterReceiver(powerReceiver)
        getSystemService(DisplayManager::class.java)?.unregisterDisplayListener(displayListener)
        runCatching { server?.close() }
        runCatching { client?.close() }
        handler.post {
            try {
                stopManual("SERVICE_STOP")
                endRun("SERVICE_STOP")
            } finally {
                try { journal.close() } finally { logAccess.endService() }
            }
        }
        worker.quitSafely()
        super.onDestroy()
    }

    private fun startUsb() {
        if (closed || usbWorkerRunning) return
        if (manual != null || run != null || active != null || prepared != null) return
        lastError = null
        usbWorkerRunning = true
        Thread(::serve, "gnss-loopback").start()
        refresh()
    }

    private fun serve() {
        val router = CommandRouter(journal, ::observeCommand, ::control)
        try {
            ServerSocket(18765, 1, InetAddress.getByName("127.0.0.1")).use { listening ->
                server = listening
                if (closed) return
                handler.post { refresh() }
                while (!closed) {
                    listening.accept().use { socket ->
                        client = socket
                        if (closed) return
                        handler.post { refresh() }
                        socket.soTimeout = 5_000
                        runCatching {
                            val input = socket.getInputStream().buffered()
                            val output = socket.getOutputStream().buffered()
                            while (!closed) {
                                val line = input.readFrame { !closed } ?: break
                                val task = FutureTask {
                                    if (closed || socket.isClosed) "" else router.dispatch(line).also { refresh() }.toString()
                                }
                                if (!handler.post(task)) break
                                val response = try { task.get(4, TimeUnit.SECONDS) }
                                catch (error: Exception) { task.cancel(false); throw error }
                                if (response.isEmpty()) break
                                output.write((response + "\n").toByteArray(Charsets.UTF_8))
                                output.flush()
                            }
                        }
                    }
                    client = null
                    handler.post {
                        endRun("TRANSPORT_ERROR")
                        refresh()
                    }
                }
            }
        } catch (error: Exception) {
            if (!closed) handler.post {
                lastError = "TCP: ${error.message}"
                endRun("TRANSPORT_ERROR")
                refresh()
            }
        } finally {
            server = null
            client = null
            handler.post {
                usbWorkerRunning = false
                refresh()
            }
        }
    }

    private fun startManual() {
        if (closed || manual != null) return
        if (!ManualPolicy.canStart(ready(), active != null, prepared != null, run != null)) {
            lastError = "MANUAL_NOT_READY_OR_RUN_CONFIGURED"
            refresh()
            return
        }
        lastManualMonitor = null
        lastError = null
        val id = UUID.randomUUID().toString()
        val session = ManualSession(location, handler, { refresh() }, { reason ->
            lastError = reason
            stopManual(reason)
            refresh()
        }, { kind, body -> journal.appendManual(id, kind, body) }, { lastGnssCallback = it })
        manual = session
        manualId = id
        try {
            lease.start(null)
            scheduleSupervision()
            lastGnssCallback = null
            journal.appendManual(id, "SESSION_START", JSONObject().put("device_id", deviceId))
            auditPower("MANUAL_START")
            session.start()
        } catch (error: Exception) {
            stopManual("MANUAL_START_FAILED")
            lastError = error.message ?: "MANUAL_START_FAILED"
        }
        refresh()
    }

    private fun stopManual(reason: String = "USER_STOP") {
        val session = manual ?: return
        // Preserve the final real frame for presentation, independently of transport state.
        lastManualMonitor = manualDisplay(session).copy(manualActive = false, wakeLockHeld = false,
            reason = reason)
        auditPower("MANUAL_END", reason = reason)
        manual = null
        val id = manualId
        manualId = null
        lease.stop()
        if (!closed) uiSnapshot = uiSnapshot.copy(wakeLockHeld = false)
        session.stop()
        if (id != null) runCatching {
            journal.appendManual(id, "SESSION_STOP", JSONObject().put("reason", reason))
        }.onFailure { lastError = "MANUAL_JOURNAL_ERROR: ${it.message}" }
    }

    private fun locationFault(): String? = when {
        checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED -> "LOCATION_PERMISSION_LOST"
        Build.VERSION.SDK_INT >= 28 && !location.isLocationEnabled -> "GPS_DISABLED"
        !location.isProviderEnabled(LocationManager.GPS_PROVIDER) -> "GPS_DISABLED"
        else -> null
    }

    private fun ready() = locationFault() == null

    private fun scheduleSupervision() {
        handler.removeCallbacks(supervise)
        handler.postDelayed(supervise, 1000)
    }

    private fun observeCommand(command: JSONObject) {
        if (run == null) return
        val fault = lease.check()
        if (fault != null) { endRun(fault); return }
        if (command.getString("run_id") == run) {
            lease.contact()
            lastRunContact = SystemClock.elapsedRealtimeNanos()
            progressContactMs = SystemClock.elapsedRealtime()
        }
    }

    private fun auditPower(stage: String, attempt: String? = active?.id, reason: String? = null): PowerSnapshot {
        val state = power.snapshot()
        if (stage == "STATE_CHANGED" && state == lastPower) return state
        lastPower = state
        val payload = state.json().put("power_event", stage).put("reason", reason ?: JSONObject.NULL)
        val time = SystemClock.elapsedRealtimeNanos()
        val task = run
        runCatching {
            if (task != null) journal.append(envelope("DEVICE_STATUS", task, attempt, payload, monotonicNs = time))
            manualId?.let { journal.appendManual(it, "POWER_STATE", payload.put("elapsed_ns", time)) }
        }.onFailure { lastError = "JOURNAL_ERROR: ${it.message}" }
        return state
    }

    private fun endRun(reason: String) {
        if (run == null) return
        val stopping = active
        lease.stop()
        if (!closed) uiSnapshot = uiSnapshot.copy(wakeLockHeld = false)
        if (reason != "RUN_STOPPED") {
            lastError = reason
            testProgress?.takeIf { it.run == run && it.stage !in terminalStages }?.let {
                val now = SystemClock.elapsedRealtime()
                testProgress = it.copy(stage = if (reason == "USER_STOP") "STOPPED" else "ERROR",
                    detail = reason, failedStage = it.stage, waitS = null, receivedMs = now,
                    entries = (it.entries + ProgressEntry(if (reason == "USER_STOP") "STOPPED" else "ERROR",
                        reason, now)).takeLast(32))
            }
        }
        auditPower("RUN_END", reason = reason)
        stopping?.complete("INVALID", reason)
        run = null
        prepared = null
    }

    private fun status(): JSONObject {
        val fault = locationFault()
        return JSONObject()
        .put("ready", fault == null && manual == null).put("active_run", run ?: JSONObject.NULL)
        .put("active_attempt", active?.id ?: JSONObject.NULL).put("local_stop", localStop)
        .put("prepared_attempt", prepared ?: JSONObject.NULL)
        .put("manual_active", manual != null)
        .put("location_fault", fault ?: JSONObject.NULL)
        .put("test_progress_v1", true)
        .put("model", "${Build.MANUFACTURER} ${Build.MODEL}").put("android_api", Build.VERSION.SDK_INT)
        .put("android_version", Build.VERSION.RELEASE).put("app_version", BuildConfig.VERSION_NAME).put("root", "不检查（基础采集无需 Root）")
        .put("device_id", deviceId).put("instance_id", instanceId)
        .put("wifi_connected", wifiConnected())
        .put("cellular_default_network", cellularDefaultNetwork())
        .put("last_error", lastError ?: JSONObject.NULL)
        .put("screen_off_monitor", true)
        .put("last_gnss_callback_elapsed_ns", lastGnssCallback ?: JSONObject.NULL)
        .put("last_run_contact_elapsed_ns", lastRunContact ?: JSONObject.NULL)
        .put("power_sample_elapsed_ns", SystemClock.elapsedRealtimeNanos())
        .also { result ->
            val state = auditPower("STATE_CHANGED").json()
            state.keys().forEach { result.put(it, state.get(it)) }
        }
    }

    private fun manualDisplay(session: ManualSession): CollectorDisplay {
        val fix = session.fix
        return CollectorDisplay(
            listening = server?.isClosed == false && !closed,
            connected = client?.isClosed == false && !closed,
            manualActive = true, manualAccuracyM = fix?.takeIf { it.hasAccuracy() }?.accuracy?.toDouble(),
            latitude = fix?.latitude, longitude = fix?.longitude, ttff = session.ttff,
            usedInFix = session.satellites.filter { it.used }.distinctBy { it.constellation to it.svid }.size,
            satellites = session.satellites, liveLatitude = fix?.latitude, liveLongitude = fix?.longitude,
            liveFixCount = session.fixCount, lastError = lastError, recordCount = journal.manualCount(),
            wakeLockHeld = lease.held, monitorId = manualId?.let { "manual:$it" },
            satelliteFrameNs = lastGnssCallback
        )
    }

    private fun refresh() {
        if (closed) return
        // Counts are cached by the journal; sample filesystem size at most once every two seconds.
        val now = SystemClock.elapsedRealtime()
        if (lastLogSizeSample < 0 || now - lastLogSizeSample >= 2000) {
            sampledLogBytes = logFileBytes(this)
            lastLogSizeSample = now
        }
        logStatistics = journal.statistics().copy(bytes = sampledLogBytes)
        manual?.let { session ->
            uiSnapshot = manualDisplay(session)
            return
        }
        fun number(key: String) = latest.optDouble(key).takeIf { it.isFinite() }
        fun text(key: String) = latest.optString(key).takeIf { it.isNotBlank() && !latest.isNull(key) }
        val raw = live.optJSONArray("satellites") ?: latest.optJSONArray("satellites")
        val satellites = List(raw?.length() ?: 0) { index ->
            val item = checkNotNull(raw).getJSONObject(index)
            DisplaySatellite(item.getInt("constellation"), item.getInt("svid"),
                item.getDouble("cn0_db_hz"), item.getBoolean("used_in_fix"),
                if (item.has("has_ephemeris")) item.getBoolean("has_ephemeris") else null,
                if (item.has("has_almanac")) item.getBoolean("has_almanac") else null)
        }
        uiSnapshot = CollectorDisplay(
            listening = server?.isClosed == false && !closed, connected = client?.isClosed == false && !closed,
            activeRun = run, activeAttempt = active?.id, preparedAttempt = prepared, latestAttempt = text("attempt_id"),
            latitude = number("latitude"), longitude = number("longitude"), ttff = number("ttff_s"),
            errorM = number("horizontal_error_m"), usedInFix = number("used_in_fix")?.toInt(),
            satellites = satellites, liveLatitude = live.optDouble("latitude").takeIf { it.isFinite() },
            liveLongitude = live.optDouble("longitude").takeIf { it.isFinite() },
            liveErrorM = live.optDouble("horizontal_error_m").takeIf { it.isFinite() },
            liveAgeMs = live.optLong("age_ms", -1).takeIf { it >= 0 },
            liveFixCount = live.optLong("fix_count", 0), result = text("status"), reason = text("reason"),
            lastError = lastError, recordCount = journal.count(), wakeLockHeld = lease.held,
            monitorId = (active?.id ?: text("attempt_id"))?.let { "automatic:$it" },
            satelliteFrameNs = automaticFrameNs
        )
        if (active == null && prepared == null && uiSnapshot.latestAttempt != null && uiSnapshot.result != null) {
            lastAutomaticMonitor = uiSnapshot
        }
    }

    private fun control(command: JSONObject): JSONObject {
        val kind = command.getString("type")
        val target = command.getString("run_id")
        val id = command.takeUnless { it.isNull("attempt_id") }?.getString("attempt_id")
        val args = command.getJSONObject("payload")
        when (kind) {
            "HELLO", "GET_STATUS" -> return status()
            "PING" -> {
                // Optional UI-only extension. Reject stale/foreign progress without mutating collection.
                if (run == target && manual == null && !localStop) {
                    args.optJSONObject("test_progress")?.let { body ->
                        parseTestProgress(target, body, SystemClock.elapsedRealtime(), testProgress)?.let {
                            testProgress = it
                        }
                    }
                }
                return status()
            }
            "CONFIGURE_RUN" -> {
                check(ready() && active == null && manual == null) { "GPS disabled, precise location denied, or attempt active" }
                if (run != target) {
                    check(run == null) { "Another run is already configured" }
                    val duration = if (args.optBoolean("screen_off_monitor")) 15_000L else 600_000L
                    lease.start(duration)
                    scheduleSupervision()
                    started.clear()
                    testProgress = null
                    progressContactMs = SystemClock.elapsedRealtime()
                    lastAutomaticMonitor = null
                    latest = JSONObject()
                    live = JSONObject()
                    automaticFrameNs = null
                }
                run = target
                prepared = null
                localStop = false
                lastError = null
                lastGnssCallback = null
                lastRunContact = SystemClock.elapsedRealtimeNanos()
                auditPower("RUN_START")
            }
            "STOP_RUN" -> if (run == target) {
                endRun(if (active == null) "RUN_STOPPED" else "USER_STOP")
            }
            else -> {
                check(run == target) { "Run must be configured on this service instance" }
                when (kind) {
                    "PREPARE_ATTEMPT" -> {
                        check(ready() && !localStop && active == null && id !in started)
                        val mode = args.getString("startup_mode")
                        require(mode in listOf("HOT", "WARM", "COLD", "AGPS"))
                        require(args.getString("preparation_evidence").isNotBlank()) {
                            "No verified preparation for $mode"
                        }
                        prepared = id
                        lastAutomaticMonitor = null
                        latest = JSONObject()
                        live = JSONObject()
                    automaticFrameNs = null
                    }
                    "START_ATTEMPT" -> {
                        check(ready() && !localStop && active == null && id == prepared && id !in started)
                        val reference = if (args.isNull("reference")) null else args.getJSONObject("reference")
                        val lat = reference?.getDouble("latitude")
                        val lon = reference?.getDouble("longitude")
                        require(reference == null || (lat != null && lon != null && lat in -90.0..90.0 && lon in -180.0..180.0))
                        val window = args.getDouble("observation_s")
                        require(window in 20.3..300.0)
                        val tolerance = args.getLong("satellite_tolerance_ms")
                        require(tolerance in 1..2000)
                        val attempt = Attempt(target, checkNotNull(id), lat, lon, window, tolerance)
                        started.add(id)
                        prepared = null
                        latest = JSONObject()
                        live = JSONObject()
                    automaticFrameNs = null
                        active = attempt
                        try {
                            lastGnssCallback = null
                            auditPower("ATTEMPT_START", id)
                            attempt.start()
                        } catch (error: Exception) {
                            endRun("COLLECTOR_START_ERROR")
                            throw error
                        }
                    }
                    "STOP_ATTEMPT" -> {
                        if (active?.id == id) stopActive("USER_STOP")
                        if (prepared == id) prepared = null
                    }
                }
            }
        }
        return status()
    }

    private fun cellularDefaultNetwork(): Boolean {
        val manager = getSystemService(android.net.ConnectivityManager::class.java)
        val capabilities = manager?.getNetworkCapabilities(manager.activeNetwork) ?: return false
        return capabilities.hasTransport(android.net.NetworkCapabilities.TRANSPORT_CELLULAR) &&
            capabilities.hasCapability(android.net.NetworkCapabilities.NET_CAPABILITY_INTERNET)
    }

    private fun wifiConnected(): Boolean {
        val manager = getSystemService(android.net.ConnectivityManager::class.java)
        return manager?.getNetworkCapabilities(manager.activeNetwork)
            ?.hasTransport(android.net.NetworkCapabilities.TRANSPORT_WIFI) == true
    }

    private fun stopActive(reason: String) {
        active?.complete("INVALID", reason)
    }

    private inner class Attempt(
        val runId: String, val id: String, val lat: Double?, val lon: Double?,
        val window: Double, val toleranceMs: Long
    ) : LocationListener {
        private var t0 = 0L
        private lateinit var selection: SatelliteConfirmedFix
        private var receiverStarted = false
        private var fixCount = 0L
        private var lastFixAtNs = 0L
        private val timeout = Runnable {
            guard {
                if (selection.fix == null) {
                    val fault = locationFault()
                    if (fault == null) complete("FAIL", "TIMEOUT") else endRun(fault)
                }
            }
        }
        private val gnss = object : GnssStatus.Callback() {
            override fun onStarted() = guard { receiverStarted = true }
            override fun onStopped() = guard { endRun("GNSS_STOPPED") }
            override fun onFirstFix(ttffMillis: Int) = guard {
                publish("DEVICE_STATUS", JSONObject().put("android_ttff_ms", ttffMillis))
            }
            override fun onSatelliteStatusChanged(status: GnssStatus) = guard {
                receiverStarted = true
                val now = SystemClock.elapsedRealtimeNanos()
                lastGnssCallback = now
                automaticFrameNs = now
                val used = mutableSetOf<Pair<Int, Int>>()
                val satellites = JSONArray()
                for (i in 0 until status.satelliteCount) {
                    val constellation = status.getConstellationType(i)
                    val svid = status.getSvid(i)
                    val inFix = status.usedInFix(i)
                    if (inFix) used.add(constellation to svid)
                    satellites.put(JSONObject().put("constellation", constellation).put("svid", svid)
                        .put("used_in_fix", inFix).put("cn0_db_hz", status.getCn0DbHz(i).toDouble())
                        .put("has_ephemeris", status.hasEphemerisData(i)).put("has_almanac", status.hasAlmanacData(i)))
                }
                publish("SATELLITE_STATUS", JSONObject().put("used_in_fix", used.size)
                    .put("timestamp_basis", "callback_received").put("satellites", satellites), now)
                val snapshot = SatelliteSnapshot(now, used)
                val previous = selection.firstSatelliteFix
                val confirmed = selection.confirm(snapshot)
                if (previous == null) selection.firstSatelliteFix?.let {
                    publish("DEVICE_STATUS", JSONObject().put("first_satellite_ttff_s", (it.atNs - t0) / 1e9))
                }
                if (confirmed != null) {
                    publish("FIRST_FIX", metrics(confirmed), confirmed.atNs)
                    complete("OBSERVED", "FIRST_FIX", snapshot)
                }
            }
        }

        private val collector = GnssCollector(location, handler, gnss, this) { body ->
            guard { publish("DEVICE_STATUS", JSONObject().put("gnss_diagnostic", body)) }
        }

        fun start() {
            check(ready())
            val duration = (window * 1_000_000_000).toLong()
            collector.start { startedAt ->
                t0 = startedAt
                selection = SatelliteConfirmedFix(t0, duration, toleranceMs * 1_000_000)
            }
            publish("DEVICE_STATUS", JSONObject().put("t0_monotonic_ns", t0)
                .put("wifi_connected", wifiConnected()), t0)
            handler.postDelayed(timeout, (window * 1000).toLong() + toleranceMs)
        }

        override fun onLocationChanged(value: Location) = guard {
            val now = SystemClock.elapsedRealtimeNanos()
            val fix = Fix(value.elapsedRealtimeNanos, value.latitude, value.longitude)
            val mock = if (Build.VERSION.SDK_INT >= 31) value.isMock else @Suppress("DEPRECATION") value.isFromMockProvider
            val fresh = !mock && value.provider == LocationManager.GPS_PROVIDER &&
                fix.atNs > t0 && fix.atNs <= now && fix.atNs > lastFixAtNs &&
                fix.latitude in -90.0..90.0 && fix.longitude in -180.0..180.0
            if (fresh) {
                lastFixAtNs = fix.atNs
                fixCount++
                live = JSONObject().put("latitude", fix.latitude).put("longitude", fix.longitude)
                    .also { if (lat != null && lon != null) it.put("horizontal_error_m", Geodesic.WGS84.Inverse(lat, lon, fix.latitude, fix.longitude).s12) }
                    .put("age_ms", (now - fix.atNs) / 1_000_000)
                    .put("fix_count", fixCount)
            }
            selection.offer(fix, value.provider, mock, now)
            val payload = JSONObject().put("provider", value.provider).put("mock_location", mock)
                .put("location_elapsed_ns", fix.atNs).put("location_utc_ms", value.time).put("locked_first_fix", false)
            if (fix.latitude.isFinite() && fix.longitude.isFinite()) {
                payload.put("latitude", fix.latitude).put("longitude", fix.longitude)
                .put("fresh", fresh).put("fix_count", fixCount)
                if (fresh && lat != null && lon != null) payload.put("horizontal_error_m",
                    Geodesic.WGS84.Inverse(lat, lon, fix.latitude, fix.longitude).s12)
            }
            publish("LOCATION_UPDATE", payload, now)
        }

        override fun onProviderDisabled(provider: String) = guard {
            if (provider == LocationManager.GPS_PROVIDER) endRun("GPS_DISABLED")
        }

        override fun onProviderEnabled(provider: String) = Unit

        @Suppress("DEPRECATION")
        override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) = Unit

        private fun metrics(fix: Fix) = JSONObject().put("source", "GPS_PROVIDER")
            .put("latitude", fix.latitude).put("longitude", fix.longitude)
            .put("first_fix_elapsed_realtime_ns", fix.atNs)
            .put("ttff_s", (fix.atNs - t0) / 1e9)
            .also { if (lat != null && lon != null) it.put("horizontal_error_m", Geodesic.WGS84.Inverse(lat, lon, fix.latitude, fix.longitude).s12) }

        fun release() {
            handler.removeCallbacks(timeout)
            collector.stop()
        }

        fun complete(status: String, reason: String, satellite: SatelliteSnapshot? = null) {
            val state = auditPower("ATTEMPT_END", id, reason)
            active = null
            val fix = if (::selection.isInitialized) selection.fix else null
            val payload = (fix?.let(::metrics) ?: JSONObject())
                .put("t0_monotonic_ns", t0).put("status", status).put("reason", reason)
                .put("power_at_end", state.json())
                .put("gnss_started_callback", receiverStarted)
                .put("last_gnss_callback_elapsed_ns", lastGnssCallback ?: JSONObject.NULL)
                .put("integrity", if (status == "INVALID") "INVALID" else "COMPLETE")
            if (satellite != null) payload.put("used_in_fix", satellite.count)
                .put("satellite_elapsed_ns", satellite.receivedNs)
                .put("satellite_association", "POST_FIX_CALLBACK")
            if (status == "INVALID") lastError = reason
            runCatching { publish("ATTEMPT_RESULT", payload) }
                .onFailure { lastError = "JOURNAL_ERROR: ${it.message}" }
            release()
            refresh()
        }

        private fun guard(block: () -> Unit) {
            if (active !== this) return
            try {
                block()
            } catch (error: Exception) {
                endRun("COLLECTOR_ERROR: ${error.message}")
            }
        }

        private fun publish(type: String, payload: JSONObject, time: Long = SystemClock.elapsedRealtimeNanos()) {
            journal.append(envelope(type, runId, id, payload, monotonicNs = time))
            if (type != "LOCATION_UPDATE" || !payload.optBoolean("mock_location")) {
                val firstLocked = latest.has("first_fix_elapsed_realtime_ns")
                latest.put("attempt_id", id)
                if (type == "ATTEMPT_RESULT" && !payload.has("used_in_fix")) latest.remove("used_in_fix")
                payload.keys().forEach { key ->
                    if (!firstLocked || type != "LOCATION_UPDATE" || key !in setOf("latitude", "longitude")) {
                        latest.put(key, payload.get(key))
                    }
                }
            }
            refresh()
        }
    }
}
