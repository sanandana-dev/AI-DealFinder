package `in`.dealfinder.mobile

import android.os.Handler
import android.os.Looper
import android.view.View
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import com.getcapacitor.JSObject
import com.getcapacitor.Plugin
import com.getcapacitor.PluginCall
import com.getcapacitor.PluginMethod
import com.getcapacitor.annotation.CapacitorPlugin
import org.json.JSONTokener
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.atomic.AtomicBoolean

@CapacitorPlugin(name = "WebFetch")
class WebFetchPlugin : Plugin() {

    private data class QueuedJob(
        val call: PluginCall,
        val url: String,
        val settleDelayMs: Long,
        val readySelector: String?,
        val timeoutMs: Long
    )

    private val mainHandler = Handler(Looper.getMainLooper())
    private val queue = ConcurrentLinkedQueue<QueuedJob>()
    private val isBusy = AtomicBoolean(false)

    @PluginMethod
    fun fetchPage(call: PluginCall) {
        val url = call.getString("url")
        if (url.isNullOrBlank()) {
            call.reject("Missing required url")
            return
        }
        val settleDelayMs = (call.getInt("settleDelayMs") ?: 1500).toLong().coerceIn(0L, 8000L)
        val readySelector = call.getString("readySelector")
        val timeoutMs = (call.getInt("timeoutMs") ?: 15000).toLong().coerceIn(2000L, 15000L)

        queue.add(QueuedJob(call, url, settleDelayMs, readySelector, timeoutMs))
        drainQueue()
    }

    private fun drainQueue() {
        if (!isBusy.compareAndSet(false, true)) return
        val job = queue.poll()
        if (job == null) {
            isBusy.set(false)
            return
        }

        mainHandler.post {
            executeJob(job)
        }
    }

    private fun executeJob(job: QueuedJob) {
        val ctx = context
        if (ctx == null) {
            job.call.reject("Android context unavailable")
            isBusy.set(false)
            drainQueue()
            return
        }

        val webView = WebView(ctx)
        webView.visibility = View.GONE
        val settings = webView.settings
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        // Platform default User-Agent only — never spoof or override UA

        val finished = AtomicBoolean(false)
        var capturedHttpStatus = 200
        var lastUrl = job.url

        fun cleanupAndNext() {
            mainHandler.post {
                try {
                    webView.stopLoading()
                    webView.loadUrl("about:blank")
                    webView.destroy()
                } catch (_: Throwable) {
                }
                isBusy.set(false)
                drainQueue()
            }
        }

        val timeoutRunnable = Runnable {
            if (finished.compareAndSet(false, true)) {
                job.call.reject("WebView fetch timed out after ${job.timeoutMs}ms")
                cleanupAndNext()
            }
        }
        mainHandler.postDelayed(timeoutRunnable, job.timeoutMs)

        fun readOuterHtml() {
            if (finished.get()) return
            // Never inject scripts other than reading document.documentElement.outerHTML
            webView.evaluateJavascript("document.documentElement.outerHTML") { rawResult ->
                if (!finished.compareAndSet(false, true)) return@evaluateJavascript
                mainHandler.removeCallbacks(timeoutRunnable)
                val html = try {
                    if (rawResult == null || rawResult == "null") ""
                    else JSONTokener(rawResult).nextValue() as? String ?: ""
                } catch (_: Throwable) {
                    ""
                }
                val ret = JSObject()
                ret.put("html", html)
                ret.put("finalUrl", webView.url ?: lastUrl)
                ret.put("httpStatus", capturedHttpStatus)
                job.call.resolve(ret)
                cleanupAndNext()
            }
        }

        webView.webViewClient = object : WebViewClient() {
            override fun onReceivedHttpError(
                view: WebView?,
                request: WebResourceRequest?,
                errorResponse: WebResourceResponse?
            ) {
                if (request?.isForMainFrame == true && errorResponse != null) {
                    capturedHttpStatus = errorResponse.statusCode
                }
            }

            override fun onReceivedError(
                view: WebView?,
                request: WebResourceRequest?,
                error: WebResourceError?
            ) {
                if (request?.isForMainFrame == true && finished.compareAndSet(false, true)) {
                    mainHandler.removeCallbacks(timeoutRunnable)
                    job.call.reject("WebView error: ${error?.description ?: "unknown"}")
                    cleanupAndNext()
                }
            }

            override fun onPageFinished(view: WebView?, url: String?) {
                if (url != null) lastUrl = url
                if (finished.get()) return
                mainHandler.postDelayed({ readOuterHtml() }, job.settleDelayMs)
            }
        }

        webView.loadUrl(job.url)
    }
}
