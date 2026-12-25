// 連到哪一個服務：別台電腦上已經在跑的，或在這台 Mac 開一個（App 關掉時一起停）。
import AppKit
import SwiftUI

enum Mode: String { case remote, local }

@MainActor
final class Server: ObservableObject {
    enum Status: Equatable { case unset, starting, ready(URL), failed(String) }

    @Published var status: Status = .unset
    private(set) var process: Process?
    private var watch: Task<Void, Never>?
    private var generation = 0
    private let defaults = UserDefaults.standard
    static let port = 8862

    var mode: Mode? { Mode(rawValue: defaults.string(forKey: "mode") ?? "") }
    var address: String { defaults.string(forKey: "address") ?? "" }
    var command: String { defaults.string(forKey: "command") ?? "" }

    func use(remote address: String) {
        defaults.set(Mode.remote.rawValue, forKey: "mode")
        defaults.set(address, forKey: "address")
        connect()
    }

    func useLocal(command: String? = nil) {
        defaults.set(Mode.local.rawValue, forKey: "mode")
        if let command { defaults.set(command, forKey: "command") }
        connect()
    }

    /// 使用者打的網址補成完整的：「my-box」→ http://my-box:8862
    static func url(from text: String) -> URL? {
        var s = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.isEmpty { return nil }
        if !s.contains("://") { s = "http://" + s }
        guard var c = URLComponents(string: s), let host = c.host, !host.isEmpty, ["http", "https"].contains(c.scheme) else { return nil }
        if c.port == nil && c.scheme == "http" { c.port = port }
        c.path = ""; c.query = nil; c.fragment = nil
        return c.url
    }

    func connect() {
        stop()
        generation += 1
        let mine = generation
        guard let mode else { status = .unset; return }
        status = .starting
        Task {
            do {
                let url = mode == .remote ? try await remote() : try await local()
                if mine == generation { status = .ready(url) }
            } catch let e as Problem {
                if mine == generation { status = .failed(e.text) }
            } catch {
                if mine == generation { status = .failed(error.localizedDescription) }
            }
        }
    }

    struct Problem: Error { let text: String }

    static func alive(_ url: URL, timeout: TimeInterval = 5) async -> Bool {
        var r = URLRequest(url: url.appendingPathComponent("api/health"), timeoutInterval: timeout)
        r.cachePolicy = .reloadIgnoringLocalCacheData
        guard let (data, _) = try? await URLSession.shared.data(for: r), let d = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return false }
        return d["app"] as? String == "reading-highlight"
    }

    private func remote() async throws -> URL {
        guard let url = Server.url(from: address) else { throw Problem(text: t("mac.bad_address")) }
        for i in 0..<3 {
            if await Server.alive(url, timeout: 4) { return url }
            if i < 2 { try await Task.sleep(for: .seconds(1)) }
        }
        throw Problem(text: t("mac.unreachable", ["address": url.absoluteString]))
    }

    /// 找 rhl：使用者選過的 → App 旁邊的專案資料夾（dist/ 的上一層）→ 常見的安裝位置
    func findCommand() -> String? {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let project = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent(".venv/bin/rhl").path
        return [command, project, home + "/.local/bin/rhl", home + "/reading-highlight/.venv/bin/rhl", "/opt/homebrew/bin/rhl", "/usr/local/bin/rhl"]
            .first { !$0.isEmpty && FileManager.default.isExecutableFile(atPath: $0) }
    }

    private func local() async throws -> URL {
        guard let command = findCommand() else { throw Problem(text: t("mac.no_command")) }
        let p = Process(), out = Pipe(), err = Pipe()
        p.executableURL = URL(fileURLWithPath: command)
        // --parent：App 當掉來不及關時，服務會自己發現並結束
        p.arguments = ["serve", "--port", "0", "--listen", "local", "--parent", String(ProcessInfo.processInfo.processIdentifier)]
        var env = ProcessInfo.processInfo.environment
        env["RHL_LANG"] = Strings.lang
        env["PATH"] = (env["PATH"] ?? "/usr/bin:/bin") + ":/opt/homebrew/bin:/usr/local/bin"
        p.environment = env
        p.standardOutput = out
        p.standardError = err
        p.standardInput = FileHandle.nullDevice
        let log = Tail()
        err.fileHandleForReading.readabilityHandler = { h in let d = h.availableData; if d.isEmpty { h.readabilityHandler = nil } else { log.add(d) } }
        do { try p.run() } catch { throw Problem(text: t("mac.start_failed", ["detail": error.localizedDescription])) }
        process = p
        let found: URL? = await withTaskGroup(of: URL?.self) { group in
            group.addTask {
                do {
                    for try await line in out.fileHandleForReading.bytes.lines where line.hasPrefix("READY ") {
                        return URL(string: String(line.dropFirst(6)))
                    }
                } catch {}
                return nil
            }
            group.addTask { try? await Task.sleep(for: .seconds(60)); return nil }
            let first = await group.next() ?? nil
            group.cancelAll()
            return first
        }
        if let url = found {
            p.terminationHandler = { [weak self] _ in Task { @MainActor in self?.died(p, log.text) } }
            return url
        }
        // 同一份資料已經有服務在跑（例如自己在終端機開的）：直接用那一個，關 App 時不會動到它
        let text = log.text
        if p.isRunning { p.terminate() }
        process = nil
        if let r = text.range(of: #"http://127\.0\.0\.1:\d+"#, options: .regularExpression), let url = URL(string: String(text[r])), await Server.alive(url) { return url }
        throw Problem(text: t("mac.start_failed", ["detail": String(text.suffix(400))]))
    }

    private func died(_ p: Process, _ log: String) {
        guard process === p else { return }
        process = nil
        status = .failed(t("mac.stopped", ["detail": String(log.suffix(300))]))
    }

    /// 停掉自己開的服務，等它收尾（正在跑的章節會存好，下次接著做）。
    func stop() {
        guard let p = process else { return }
        process = nil
        p.terminationHandler = nil
        guard p.isRunning else { return }
        p.terminate()
        let end = Date().addingTimeInterval(15)
        while p.isRunning && Date() < end { usleep(50_000) }
        if p.isRunning { kill(p.processIdentifier, SIGKILL) }
    }
}

/// 子行程錯誤輸出的最後一段，出錯時給人看。
final class Tail: @unchecked Sendable {
    private let lock = NSLock()
    private var data = Data()
    func add(_ d: Data) { lock.withLock { data.append(d); if data.count > 8000 { data.removeFirst(data.count - 8000) } } }
    var text: String { lock.withLock { String(decoding: data, as: UTF8.self) } }
}
