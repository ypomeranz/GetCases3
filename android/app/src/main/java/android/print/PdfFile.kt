package android.print

import android.os.CancellationSignal
import android.os.ParcelFileDescriptor
import java.io.File

/**
 * Has a print adapter write its pages to a file, with no printer and no
 * dialog.  It is in Android's own package because the two callbacks it needs
 * can be made nowhere else.
 */
object PdfFile {
    fun write(adapter: PrintDocumentAdapter, attributes: PrintAttributes, to: File, done: (Boolean) -> Unit) {
        adapter.onStart()
        adapter.onLayout(null, attributes, CancellationSignal(), object : PrintDocumentAdapter.LayoutResultCallback() {
            override fun onLayoutFinished(info: PrintDocumentInfo?, changed: Boolean) {
                val file = ParcelFileDescriptor.open(to, ParcelFileDescriptor.MODE_CREATE or
                    ParcelFileDescriptor.MODE_TRUNCATE or ParcelFileDescriptor.MODE_READ_WRITE)
                adapter.onWrite(arrayOf(PageRange.ALL_PAGES), file, CancellationSignal(),
                    object : PrintDocumentAdapter.WriteResultCallback() {
                        override fun onWriteFinished(pages: Array<out PageRange>?) = end(!pages.isNullOrEmpty())
                        override fun onWriteFailed(error: CharSequence?) = end(false)
                        override fun onWriteCancelled() = end(false)
                        private fun end(well: Boolean) {
                            file.close()
                            adapter.onFinish()
                            done(well)
                        }
                    })
            }
            override fun onLayoutFailed(error: CharSequence?) = done(false)
            override fun onLayoutCancelled() = done(false)
        }, null)
    }
}
