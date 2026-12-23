package net.relayvpn.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.net.VpnService
import android.os.Build
import android.os.Handler
import android.os.ParcelFileDescriptor
import go.Seq
import libv2ray.CoreCallbackHandler
import libv2ray.CoreController
import libv2ray.Libv2ray
import java.io.IOException
import java.util.concurrent.Executors

class RelayService : VpnService() {
    internal enum class State { OFF, STARTING, RUNNING, STOPPING, FAILED }

    companion object {
        internal const val CHANGED = "net.relayvpn.app.STATE_CHANGED"
        internal const val CHECK = "net.relayvpn.app.CHECK"
        private const val TEST_URL = "https://connectivitycheck.gstatic.com/generate_204"
        private const val CHANNEL = "vpn"
        private const val NOTICE = 1

        @Volatile internal var state = State.OFF
            private set
        @Volatile internal var checkResult = ""
            private set
        @Volatile internal var checking = false
            private set

        // Serialize shutdown and restart across successive service instances.
        private val coreThread = Executors.newSingleThreadExecutor()
    }

    @Volatile private var core: CoreController? = null
    private var tun: ParcelFileDescriptor? = null
    @Volatile private var destroyed = false

    private fun publish(next: State) {
        state = next
        sendBroadcast(Intent(CHANGED).setPackage(packageName))
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == CHECK) {
            val current = core
            if (state == State.RUNNING && !checking && current != null) checkExit(current)
            else if (current == null && state != State.STARTING) stopSelfResult(startId)
            return START_STICKY
        }
        val notice = if (Build.VERSION.SDK_INT >= 26) {
            checkNotNull(getSystemService(NotificationManager::class.java)).createNotificationChannel(
                NotificationChannel(CHANNEL, "Состояние VPN", NotificationManager.IMPORTANCE_LOW)
            )
            Notification.Builder(this, CHANNEL)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        startForeground(NOTICE, notice.setSmallIcon(android.R.drawable.ic_lock_lock)
            .setContentTitle("Relay VPN").setContentText("Управление туннелем")
            .setContentIntent(open).setOngoing(true).build())
        coreThread.execute { startCore(startId) }
        return START_STICKY
    }

    // The native probe dials through this core, not through the excluded app UID.
    private fun checkExit(current: CoreController) {
        checking = true
        checkResult = "Проверяем выход…"
        publish(State.RUNNING)
        Thread({
            val result = try {
                "Выход отвечал: ${current.measureDelay(TEST_URL)} мс."
            } catch (_: Exception) {
                "Проверочный адрес не ответил."
            }
            Handler(mainLooper).post {
                if (!destroyed && core === current && state == State.RUNNING) {
                    checking = false
                    checkResult = result
                    publish(State.RUNNING)
                }
            }
        }, "exit-check").start()
    }

    private fun startCore(startId: Int) {
        if (destroyed || core != null) return
        checking = false
        checkResult = ""
        publish(State.STARTING)
        try {
            check(prepare(this) == null) { "Нет разрешения VPN" }
            val profile = ProfileStore(this).read()
            // Only the core's UID bypasses TUN so it can reach ingress. All other apps use both default routes, including DNS.
            val descriptor = Builder().setSession("Relay VPN").setMtu(Profile.MTU)
                .addAddress("10.73.0.2", 30).addAddress("fd73:56::2", 126)
                .addRoute("0.0.0.0", 0).addRoute("::", 0).addDnsServer("1.1.1.1")
                .addDisallowedApplication(packageName).establish() ?: error("VPN отозван")
            tun = descriptor
            Seq.setContext(applicationContext)
            Libv2ray.initCoreEnv(filesDir.absolutePath, "")
            val controller = Libv2ray.newCoreController(object : CoreCallbackHandler {
                override fun startup() = 0L
                override fun shutdown() = 0L
                override fun onEmitStatus(code: Long, detail: String?) = 0L
            })
            core = controller
            controller.startLoop(profile.coreConfig(), descriptor.fd)
            if (!destroyed) publish(State.RUNNING)
        } catch (_: Exception) {
            failed(startId)
        } catch (_: LinkageError) {
            failed(startId)
        }
    }

    private fun failed(startId: Int) {
        // Binding errors can include configuration material. Do not expose/log them.
        closeTunnel()
        if (!destroyed) {
            publish(State.FAILED)
            stopSelfResult(startId)
        }
    }

    private fun closeTunnel() {
        try { core?.stopLoop() } catch (_: Exception) { /* Always release the TUN fd. */ }
        core = null
        try { tun?.close() } catch (_: IOException) { /* Already closed on revoke. */ }
        tun = null
    }

    override fun onRevoke() = stopSelf()

    override fun onDestroy() {
        destroyed = true
        if (state != State.FAILED) publish(State.STOPPING)
        coreThread.execute {
            closeTunnel()
            if (state != State.FAILED) publish(State.OFF)
        }
        stopForeground(STOP_FOREGROUND_REMOVE)
        super.onDestroy()
    }
}
