package net.relayvpn.app

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.net.VpnService
import android.os.Build
import android.os.Bundle
import android.text.InputFilter
import android.text.InputType
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.io.FileNotFoundException
import java.io.IOException
import kotlin.math.roundToInt

class MainActivity : Activity() {
    private companion object {
        const val VPN_CONSENT = 7
        const val PICK_PROFILE = 8
    }

    private lateinit var link: EditText
    private lateinit var profileLabel: TextView
    private lateinit var status: TextView
    private lateinit var file: Button
    private lateinit var save: Button
    private lateinit var connect: Button
    private lateinit var check: Button
    private lateinit var store: ProfileStore
    private var host: String? = null

    private val changes = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) = refresh()
    }

    @Suppress("DEPRECATION") // The platform window-inset API also supports Android 7.
    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        store = ProfileStore(this)

        val scroll = ScrollView(this)
        val gap = dp(20)
        scroll.setOnApplyWindowInsetsListener { view, insets ->
            view.setPadding(0, insets.systemWindowInsetTop, 0, insets.systemWindowInsetBottom)
            insets
        }
        val form = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(gap, gap, gap, gap)
            isFocusableInTouchMode = true
        }
        scroll.addView(form)
        setContentView(scroll)
        label(form, "Relay VPN", 26)
        profileLabel = label(form, "", 16)
        link = EditText(this).apply {
            setSingleLine()
            hint = "Ссылка vless://"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD or
                InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            filters = arrayOf(InputFilter.LengthFilter(Profile.MAX_LENGTH + 1))
            isSaveEnabled = false // Credentials must never enter the Activity saved-state Bundle.
            if (Build.VERSION.SDK_INT >= 26) importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            minHeight = dp(48)
        }
        form.addView(link)
        save = button(form, "Сохранить ссылку") { save(link.text.toString()) }
        file = button(form, "Выбрать файл профиля") {
            val pick = Intent(Intent.ACTION_OPEN_DOCUMENT).setType("*/*").addCategory(Intent.CATEGORY_OPENABLE)
            startActivityForResult(pick, PICK_PROFILE)
        }
        status = label(form, "", 18)
        status.accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        connect = button(form, "Подключить", ::toggle)
        check = button(form, "Проверить выход") {
            startService(Intent(this, RelayService::class.java).setAction(RelayService.CHECK))
        }
        label(form, "Проверка обращается к connectivitycheck.gstatic.com через туннель только по нажатию.", 14)
        label(form, "Чтобы приложения не выходили в сеть без туннеля, включите «Постоянная VPN» " +
            "и «Блокировать подключения без VPN» в настройках Android.", 15)
        readSaved()
        refresh()
    }

    private fun readSaved() {
        host = try {
            store.read().host
        } catch (_: FileNotFoundException) {
            null
        } catch (error: Exception) {
            if (error !is IOException && error !is IllegalArgumentException) throw error
            link.error = "Профиль не читается. Импортируйте его заново."
            null
        }
        profileLabel.text = host?.let { "Профиль: $it" } ?: "Профиль не добавлен"
    }

    private fun save(text: String) {
        try {
            store.save(text)
        } catch (error: Exception) {
            if (error !is IOException && error !is IllegalArgumentException) throw error
            link.error = "Нужен действующий профиль VLESS с TLS. Старый профиль не изменён."
            return
        }
        link.setText("")
        link.error = null
        readSaved()
        refresh()
    }

    private fun toggle() {
        if (RelayService.state == RelayService.State.RUNNING) {
            stopService(Intent(this, RelayService::class.java))
            return
        }
        val request = VpnService.prepare(this)
        if (request != null) startActivityForResult(request, VPN_CONSENT) else startVpn()
    }

    private fun startVpn() {
        val action = Intent(this, RelayService::class.java)
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(action) else startService(action)
    }

    override fun onActivityResult(code: Int, result: Int, data: Intent?) {
        super.onActivityResult(code, result, data)
        if (code == VPN_CONSENT) {
            if (result == RESULT_OK) startVpn() else status.text = "Android не разрешил подключение."
        } else if (code == PICK_PROFILE && result == RESULT_OK) {
            val uri = data?.data ?: return
            if (uri.scheme == "content") importDocument(uri)
        }
    }

    private fun importDocument(uri: Uri) {
        // The document provider may be slow. Read only the selected, size-limited file.
        Thread({
            try {
                val text = contentResolver.openInputStream(uri).use { ProfileStore.readText(it) }
                runOnUiThread { if (!isDestroyed && !active()) save(text) }
            } catch (error: Exception) {
                if (error !is IOException && error !is SecurityException) throw error
                runOnUiThread { if (!isDestroyed) link.error = "Не удалось прочитать файл профиля." }
            }
        }, "profile-import").start()
    }

    override fun onStart() {
        super.onStart()
        val filter = IntentFilter(RelayService.CHANGED)
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(changes, filter, RECEIVER_NOT_EXPORTED)
        else registerReceiver(changes, filter)
        refresh()
    }

    override fun onStop() {
        unregisterReceiver(changes)
        super.onStop()
    }

    private fun active() = when (RelayService.state) {
        RelayService.State.RUNNING, RelayService.State.STARTING, RelayService.State.STOPPING -> true
        else -> false
    }

    private fun refresh() {
        val state = RelayService.state
        status.text = when (state) {
            RelayService.State.RUNNING -> "Туннель запущен. " +
                RelayService.checkResult.ifEmpty { "Доступность выхода не проверялась." }
            RelayService.State.STARTING -> "Запускаем туннель…"
            RelayService.State.STOPPING -> "Отключаем…"
            RelayService.State.FAILED -> "Не удалось запустить туннель. Проверьте профиль и разрешение VPN."
            RelayService.State.OFF -> "VPN выключен."
        }
        connect.isEnabled = host != null && state != RelayService.State.STARTING && state != RelayService.State.STOPPING
        connect.text = if (state == RelayService.State.RUNNING) "Отключить" else "Подключить"
        check.isEnabled = state == RelayService.State.RUNNING && !RelayService.checking
        val editable = !active()
        link.isEnabled = editable
        save.isEnabled = editable
        file.isEnabled = editable
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()

    private fun label(form: LinearLayout, text: String, size: Int): TextView = TextView(this).apply {
        textSize = size.toFloat()
        this.text = text
        setPadding(0, dp(12), 0, dp(6))
        form.addView(this)
    }

    private fun button(form: LinearLayout, text: String, action: () -> Unit): Button = Button(this).apply {
        this.text = text
        isAllCaps = false
        minHeight = dp(48)
        setOnClickListener { action() }
        form.addView(this)
    }
}
