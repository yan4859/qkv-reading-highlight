// 盯著服務的工作：做完或失敗時發通知（App 在前景、看得到進度時不吵）。
import AppKit
import UserNotifications

@MainActor
final class Watcher: NSObject, UNUserNotificationCenterDelegate {
    private var task: Task<Void, Never>?
    private var known: [String: String] = [:]
    var openDoc: ((String) -> Void)?
    var notified: ((String, String) -> Void)?

    override init() {
        super.init()
        UNUserNotificationCenter.current().delegate = self
    }

    func follow(_ base: URL?) {
        task?.cancel()
        known = [:]
        guard let base else { return }
        task = Task { [weak self] in
            var rev = 0, boot = "", first = true
            while !Task.isCancelled {
                var c = URLComponents(url: base.appendingPathComponent("api/state"), resolvingAgainstBaseURL: false)!
                c.queryItems = [.init(name: "rev", value: "\(rev)"), .init(name: "boot", value: boot), .init(name: "wait", value: "25")]
                guard let (data, _) = try? await URLSession.shared.data(for: URLRequest(url: c.url!, timeoutInterval: 40)),
                      let d = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
                    try? await Task.sleep(for: .seconds(3))
                    continue
                }
                rev = d["rev"] as? Int ?? 0
                boot = d["boot"] as? String ?? ""
                self?.see(d["jobs"] as? [[String: Any]] ?? [], first: first)
                first = false
                try? await Task.sleep(for: .milliseconds(200))
            }
        }
    }

    private func see(_ jobs: [[String: Any]], first: Bool) {
        for j in jobs {
            guard let id = j["id"] as? String, let state = j["state"] as? String else { continue }
            let before = known[id]
            known[id] = state
            if ["queued", "running"].contains(state) { askOnce() }
            // 只通知這次開著 App 時看著它跑的，打開 App 之前就做完的不通知
            guard !first, before != state, before != nil || state != "canceled", state == "done" || state == "failed" else { continue }
            notify(title: j["title"] as? String ?? "", doc: j["doc"] as? String ?? "", ok: state == "done", id: id)
        }
        let running = jobs.contains { ["queued", "running"].contains($0["state"] as? String ?? "") }
        NSApp.dockTile.badgeLabel = running ? "…" : nil
    }

    private var asked = false
    private func askOnce() {
        if asked { return }
        asked = true
        #if TESTHOOK
        if ProcessInfo.processInfo.environment["RHL_APP_NO_PROMPT"] != nil { return }
        #endif
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { _, _ in }
    }

    private func notify(title: String, doc: String, ok: Bool, id: String) {
        let body = t(ok ? "mac.done" : "mac.failed")
        notified?(title, body)
        if NSApp.isActive { return }
        NSApp.requestUserAttention(.informationalRequest)         // 沒允許通知時，至少 Dock 圖示會跳一下
        let c = UNMutableNotificationContent()
        c.title = title
        c.body = body
        c.userInfo = ["doc": doc]
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: id, content: c, trigger: nil))
    }

    nonisolated func userNotificationCenter(_ c: UNUserNotificationCenter, didReceive r: UNNotificationResponse) async {
        guard let doc = r.notification.request.content.userInfo["doc"] as? String else { return }
        await MainActor.run { NSApp.activate(); openDoc?(doc) }
    }
}
