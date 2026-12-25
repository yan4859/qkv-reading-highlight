// 只在測試版編進去（build.sh --test）：從 RHL_APP_SCRIPT 讀指令、把結果寫進 RHL_APP_LOG，讓測試不用動滑鼠也能確認畫面。
#if TESTHOOK
import AppKit

@MainActor
enum TestHook {
    static func log(_ kind: String, _ value: Any) {
        guard let path = ProcessInfo.processInfo.environment["RHL_APP_LOG"], let d = try? JSONSerialization.data(withJSONObject: ["kind": kind, "value": value]) else { return }
        if !FileManager.default.fileExists(atPath: path) { FileManager.default.createFile(atPath: path, contents: nil) }
        guard let h = FileHandle(forWritingAtPath: path) else { return }
        h.seekToEndOfFile()
        h.write(d + Data("\n".utf8))
        try? h.close()
    }

    static func start() {
        let core = Core.shared
        core.watcher.notified = { log("notify", [$0, $1]) }
        core.web.savedFile = { log("saved", $0.path) }
        guard let script = ProcessInfo.processInfo.environment["RHL_APP_SCRIPT"] else { return }
        Task {
            var done = 0
            while true {                                  // 一行一個指令，寫進去就做
                let lines = ((try? String(contentsOfFile: script, encoding: .utf8)) ?? "").split(separator: "\n").map(String.init)
                while done < lines.count {
                    await run(lines[done], core)
                    done += 1
                }
                try? await Task.sleep(for: .milliseconds(100))
            }
        }
    }

    static func run(_ line: String, _ core: Core) async {
        let (cmd, arg) = { p in (String(p[0]), p.count > 1 ? String(p[1]) : "") }(line.split(separator: " ", maxSplits: 1))
        switch cmd {
        case "js":
            do { log("js", try await core.web.view.evaluateJavaScript(arg) as Any? ?? NSNull()) } catch { log("js-error", "\(error)") }
        case "status":
            switch core.server.status {
            case .unset: log("status", "unset")
            case .starting: log("status", "starting")
            case .ready(let u): log("status", "ready \(u.absoluteString)")
            case .failed(let w): log("status", "failed \(w)")
            }
        case "webfailed": log("webfailed", core.web.failed ?? NSNull())
        case "message": log("message", core.message ?? NSNull()); core.message = nil
        case "remote": core.server.use(remote: arg)
        case "local": core.server.useLocal(command: arg.isEmpty ? nil : arg)
        case "retry": core.server.connect()
        case "shot":
            guard let w = NSApp.windows.first(where: { $0.isVisible && $0.contentView != nil }), let v = w.contentView, let rep = v.bitmapImageRepForCachingDisplay(in: v.bounds) else { return log("shot", "no window") }
            v.cacheDisplay(in: v.bounds, to: rep)
            try? rep.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: arg))
            log("shot", [w.frame.width, w.frame.height])
        case "size":
            let p = arg.split(separator: "x").compactMap { Double($0) }
            if let w = NSApp.windows.first(where: \.isVisible) { w.setContentSize(NSSize(width: p[0], height: p[1])) }
        case "quit": NSApp.terminate(nil)
        case "crash": kill(getpid(), SIGKILL)
        default: log("unknown", line)
        }
    }
}
#endif
