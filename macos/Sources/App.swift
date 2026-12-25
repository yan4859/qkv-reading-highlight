// Reading Highlight 的 Mac App：外殼只做 App 才做得到的事，畫面和網頁共用。
import AppKit
import SwiftUI

@MainActor
final class Core: ObservableObject {
    static let shared = Core()
    let server = Server(), web = Web(), watcher = Watcher()
    @Published var message: String?
    @Published var showConnection = false
    private var waiting: [URL] = []

    init() {
        watcher.openDoc = { [weak self] in self?.web.go("/#/doc/\($0)") }
        web.savedFile = { NSWorkspace.shared.activateFileViewerSelecting([$0]) }
    }

    func ready(_ url: URL) {
        web.open(url)
        watcher.follow(url)
        let files = waiting
        waiting = []
        if !files.isEmpty { add(files) }
    }

    /// 從 Finder 打開、拖到 Dock 圖示、選單「打開」：上傳到服務，再打開選章節的畫面。
    func add(_ files: [URL]) {
        guard case .ready(let base) = server.status else {
            waiting += files
            return
        }
        Task {
            var last: String?, problems: [String] = []
            for f in files {
                do { last = try await upload(f, base) } catch let e as Server.Problem { problems.append("\(f.lastPathComponent)\n\(e.text)") } catch {
                    problems.append("\(f.lastPathComponent)\n\(error.localizedDescription)")
                }
            }
            if let last { web.go(files.count == 1 ? "/#/doc/\(last)" : "/") }
            if !problems.isEmpty { message = problems.joined(separator: "\n\n") }
        }
    }

    private func upload(_ f: URL, _ base: URL) async throws -> String {
        var c = URLComponents(url: base.appendingPathComponent("api/docs"), resolvingAgainstBaseURL: false)!
        c.queryItems = [.init(name: "name", value: f.lastPathComponent)]
        c.percentEncodedQuery = c.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        var r = URLRequest(url: c.url!, timeoutInterval: 300)
        r.httpMethod = "POST"
        r.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        r.setValue(Strings.lang, forHTTPHeaderField: "X-RHL-Lang")
        let (data, _) = try await URLSession.shared.upload(for: r, fromFile: f)
        let d = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        if let id = (d?["doc"] as? [String: Any])?["id"] as? String { return id }
        throw Server.Problem(text: (d?["error"] as? [String: Any])?["message"] as? String ?? t("mac.upload_failed"))
    }

    func chooseFiles() {
        let o = NSOpenPanel()
        o.allowsMultipleSelection = true
        if o.runModal() == .OK { add(o.urls) }
    }
}

final class Delegate: NSObject, NSApplicationDelegate {
    func applicationWillFinishLaunching(_ n: Notification) {
        NSWindow.allowsAutomaticWindowTabbing = false
        // 已經開著一個：把它叫到前面，自己結束（不會開兩個服務）
        let me = ProcessInfo.processInfo.processIdentifier
        if let id = Bundle.main.bundleIdentifier,
           let other = NSRunningApplication.runningApplications(withBundleIdentifier: id).first(where: { $0.processIdentifier != me && !$0.isTerminated }) {
            other.activate()
            exit(0)
        }
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        Core.shared.server.connect()
        #if TESTHOOK
        TestHook.start()
        #endif
    }

    func application(_ a: NSApplication, open urls: [URL]) { Core.shared.add(urls.filter(\.isFileURL)) }
    func applicationShouldTerminateAfterLastWindowClosed(_ a: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ n: Notification) { Core.shared.server.stop() }
}

@main
struct ReadingHighlightApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) var delegate
    @StateObject private var core = Core.shared

    var body: some Scene {
        Window(t("app.name"), id: "main") {
            Root(core: core, server: core.server, web: core.web)
                .frame(minWidth: 480, minHeight: 420)
        }
        .defaultSize(width: 1180, height: 820)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button(t("mac.open")) { core.chooseFiles() }.keyboardShortcut("o")
            }
            CommandGroup(after: .toolbar) {
                Button(t("mac.library")) { core.web.go("/") }.keyboardShortcut("l")
                Button(t("mac.reload")) { core.web.retry() }.keyboardShortcut("r")
                Divider()
            }
            CommandGroup(replacing: .appSettings) {
                Button(t("mac.connection")) { core.showConnection = true }.keyboardShortcut(",")
            }
            CommandGroup(replacing: .help) {}
        }
    }
}

struct Root: View {
    @ObservedObject var core: Core
    @ObservedObject var server: Server
    @ObservedObject var web: Web

    var body: some View {
        ZStack {
            switch server.status {
            case .unset: Connection(server: server, first: true) {}
            case .starting:
                VStack(spacing: 12) {
                    ProgressView()
                    Text(t(server.mode == .local ? "mac.starting" : "mac.connecting")).foregroundStyle(.secondary)
                }
            case .failed(let why): Trouble(text: why, retry: { server.connect() }, change: { core.showConnection = true })
            case .ready:
                WebPane(web: web).opacity(web.failed == nil ? 1 : 0)
                if let why = web.failed { Trouble(text: why, retry: { server.connect() }, change: { core.showConnection = true }) }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(red: 0.984, green: 0.980, blue: 0.965))
        .environment(\.colorScheme, .light)
        .onChange(of: server.status) { _, s in if case .ready(let url) = s { core.ready(url) } else { core.watcher.follow(nil) } }
        .sheet(isPresented: $core.showConnection) { Connection(server: server, first: false) { core.showConnection = false } }
        .alert(t("mac.add_failed"), isPresented: Binding(get: { core.message != nil }, set: { if !$0 { core.message = nil } })) {
            Button(t("mac.ok")) {}
        } message: { Text(core.message ?? "") }
    }
}

struct Trouble: View {
    let text: String
    let retry: () -> Void, change: () -> Void

    var body: some View {
        VStack(spacing: 18) {
            Text(text).font(.title3).multilineTextAlignment(.center).textSelection(.enabled).frame(maxWidth: 520)
            HStack {
                Button(t("mac.change"), action: change)
                Button(t("app.retry"), action: retry).keyboardShortcut(.defaultAction)
            }
        }.padding(40)
    }
}

/// 第一次開啟，以及之後的「連線設定」。
struct Connection: View {
    @ObservedObject var server: Server
    let first: Bool
    let close: () -> Void
    @State private var mode: Mode = .local
    @State private var address = ""
    @State private var command = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text(t(first ? "mac.welcome" : "mac.connection_title")).font(.title2).bold()
            Text(t("mac.welcome_what")).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Picker("", selection: $mode) {
                Text(t("mac.mode_local")).tag(Mode.local)
                Text(t("mac.mode_remote")).tag(Mode.remote)
            }.pickerStyle(.radioGroup).labelsHidden()
            if mode == .remote {
                VStack(alignment: .leading, spacing: 6) {
                    Text(t("mac.address"))
                    TextField("", text: $address, prompt: Text(verbatim: "my-computer:8862")).textFieldStyle(.roundedBorder).onSubmit(go)
                    if !address.isEmpty && Server.url(from: address) == nil { Text(t("mac.bad_address")).foregroundStyle(.red) }
                }
            } else if let found = command.isEmpty ? server.findCommand() : command {
                HStack {
                    Text(t("mac.found", ["path": (found as NSString).abbreviatingWithTildeInPath])).foregroundStyle(.secondary).lineLimit(2).truncationMode(.middle)
                    Button(t("mac.choose"), action: choose)
                }
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    Text(t("mac.no_command")).fixedSize(horizontal: false, vertical: true)
                    Button(t("mac.choose"), action: choose)
                }
            }
            HStack {
                Spacer()
                if !first { Button(t("app.cancel"), action: close).keyboardShortcut(.cancelAction) }
                Button(t("mac.connect"), action: go).keyboardShortcut(.defaultAction).disabled(!valid)
            }
        }
        .padding(28)
        .frame(width: 520)
        .onAppear {
            mode = server.mode ?? (server.findCommand() == nil ? .remote : .local)
            address = server.address
            command = server.command
        }
    }

    private var valid: Bool { mode == .remote ? Server.url(from: address) != nil : !command.isEmpty || server.findCommand() != nil }

    private func go() {
        guard valid else { return }
        close()
        if mode == .remote { server.use(remote: address) } else { server.useLocal(command: command.isEmpty ? nil : command) }
    }

    private func choose() {
        let o = NSOpenPanel()
        o.message = t("mac.choose_what")
        o.showsHiddenFiles = true
        if o.runModal() == .OK, let u = o.url { command = u.path }
    }
}
