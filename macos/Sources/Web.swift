// 網頁畫面：下載走系統的儲存視窗、選檔走系統的開啟視窗，外面的連結交給瀏覽器。
import AppKit
import SwiftUI
import UniformTypeIdentifiers
import WebKit

@MainActor
final class Web: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    let view: WKWebView
    @Published var failed: String?
    @Published var loading = false
    private var base: URL?
    private var destinations: [ObjectIdentifier: URL] = [:]
    var savedFile: ((URL) -> Void)?

    override init() {
        let c = WKWebViewConfiguration()
        c.websiteDataStore = .default()
        view = WKWebView(frame: .zero, configuration: c)
        super.init()
        view.navigationDelegate = self
        view.uiDelegate = self
        view.allowsBackForwardNavigationGestures = true
        view.setAccessibilityIdentifier("web")
    }

    func open(_ url: URL, path: String = "/") {
        base = url
        failed = nil
        view.load(URLRequest(url: URL(string: path, relativeTo: url)!.absoluteURL))
    }

    func go(_ path: String) { if let base { open(base, path: path) } }
    func retry() { failed = nil; if view.url != nil { view.reload() } else { go("/") } }

    // ------------------------------------------------ 導覽

    func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = a.request.url else { return .cancel }
        if a.shouldPerformDownload { return .download }
        if ["about", "blob", "data"].contains(url.scheme ?? "") { return .allow }
        if url.host == base?.host && url.port == base?.port { return .allow }
        if a.targetFrame?.isMainFrame != false { NSWorkspace.shared.open(url) }
        return .cancel
    }

    func webView(_ w: WKWebView, decidePolicyFor r: WKNavigationResponse) async -> WKNavigationResponsePolicy {
        let h = (r.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
        return h.hasPrefix("attachment") || !r.canShowMIMEType ? .download : .allow
    }

    func webView(_ w: WKWebView, didStartProvisionalNavigation n: WKNavigation!) { loading = true }
    func webView(_ w: WKWebView, didFinish n: WKNavigation!) { loading = false; failed = nil }
    func webView(_ w: WKWebView, didFail n: WKNavigation!, withError e: Error) { problem(e) }
    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) { problem(e) }
    func webViewWebContentProcessDidTerminate(_ w: WKWebView) { w.reload() }

    private func problem(_ e: Error) {
        loading = false
        let n = e as NSError
        // 換頁取消、變成下載：不是錯誤
        if n.code == NSURLErrorCancelled || (n.domain == "WebKitErrorDomain" && n.code == 102) { return }
        failed = t("mac.unreachable", ["address": base?.absoluteString ?? ""])
    }

    // ------------------------------------------------ 下載 → 儲存視窗

    func webView(_ w: WKWebView, navigationAction a: WKNavigationAction, didBecome d: WKDownload) { d.delegate = self }
    func webView(_ w: WKWebView, navigationResponse r: WKNavigationResponse, didBecome d: WKDownload) { d.delegate = self }

    func download(_ d: WKDownload, decideDestinationUsing r: URLResponse, suggestedFilename name: String) async -> URL? {
        guard let url = await chooseDestination(name) else { return nil }
        try? FileManager.default.removeItem(at: url)            // 儲存視窗已經問過要不要取代
        destinations[ObjectIdentifier(d)] = url
        return url
    }

    private func chooseDestination(_ name: String) async -> URL? {
        #if TESTHOOK
        if let dir = ProcessInfo.processInfo.environment["RHL_APP_SAVE_DIR"] { return URL(fileURLWithPath: dir).appendingPathComponent(name) }
        #endif
        let p = NSSavePanel()
        p.nameFieldStringValue = name
        p.canCreateDirectories = true
        if let type = UTType(filenameExtension: (name as NSString).pathExtension) { p.allowedContentTypes = [type] }
        let answer = view.window != nil ? await p.beginSheetModal(for: view.window!) : p.runModal()
        return answer == .OK ? p.url : nil
    }

    func downloadDidFinish(_ d: WKDownload) {
        if let url = destinations.removeValue(forKey: ObjectIdentifier(d)) { savedFile?(url) }
    }

    func download(_ d: WKDownload, didFailWithError e: Error, resumeData: Data?) {
        guard destinations.removeValue(forKey: ObjectIdentifier(d)) != nil else { return }
        alert(t("mac.save_failed", ["detail": e.localizedDescription]))
    }

    // ------------------------------------------------ 網頁要開的對話框

    func webView(_ w: WKWebView, runOpenPanelWith p: WKOpenPanelParameters, initiatedByFrame f: WKFrameInfo) async -> [URL]? {
        let o = NSOpenPanel()
        o.allowsMultipleSelection = p.allowsMultipleSelection
        o.canChooseDirectories = false
        let ok = view.window != nil ? await o.beginSheetModal(for: view.window!) : o.runModal()
        return ok == .OK ? o.urls : nil
    }

    func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo) async { alert(m) }

    func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo) async -> Bool {
        let a = NSAlert()
        a.messageText = m
        a.addButton(withTitle: t("mac.ok"))
        a.addButton(withTitle: t("app.cancel"))
        return a.runModal() == .alertFirstButtonReturn
    }

    func alert(_ m: String) {
        let a = NSAlert()
        a.messageText = m
        a.runModal()
    }
}

struct WebPane: NSViewRepresentable {
    let web: Web
    func makeNSView(context: Context) -> WKWebView { web.view }
    func updateNSView(_ v: WKWebView, context: Context) {}
}
