package net.relayvpn.app

import android.content.Context
import android.util.AtomicFile
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.InputStream

internal class ProfileStore(context: Context) {
    private val file = AtomicFile(File(context.noBackupFilesDir, "profile"))

    fun save(value: String) {
        Profile.parse(value)
        val out = file.startWrite()
        try {
            out.write(value.trim { it <= ' ' }.toByteArray(Charsets.UTF_8))
            file.finishWrite(out)
        } catch (error: IOException) {
            file.failWrite(out)
            throw error
        }
    }

    fun read(): Profile = file.openRead().use { Profile.parse(readText(it)) }

    companion object {
        fun readText(input: InputStream?): String {
            if (input == null) throw IOException("Пустой файл")
            val output = ByteArrayOutputStream()
            val buffer = ByteArray(512)
            while (true) {
                val count = input.read(buffer)
                if (count == -1) break
                if (output.size() + count > Profile.MAX_LENGTH) throw IOException("Слишком большой файл")
                output.write(buffer, 0, count)
            }
            return String(output.toByteArray(), Charsets.UTF_8).trim { it <= ' ' }
        }
    }
}
