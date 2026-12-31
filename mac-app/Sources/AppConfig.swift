import Foundation
import CryptoKit
import os

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

/// Set at build time (Info.plist): where the repo lives and which port Studio runs on.
struct AppConfig: Sendable {
    static let enterprise = Bundle.main.object(forInfoDictionaryKey: "StudioEnterprise") as? Bool == true
        || ProcessInfo.processInfo.environment["STUDIO_ENTERPRISE"] == "1"
    static let unified = Bundle.main.object(forInfoDictionaryKey: "StudioModes") as? Bool == true
    static let offline = ProcessInfo.processInfo.environment["STUDIO_MODE"] == "offline"
    static let restricted = enterprise || offline
    static let mode = enterprise ? "enterprise" : offline ? "offline" : "standard"
    /// The organization requires the Enterprise mode (`force_enterprise`).
    static let pinned = ProcessInfo.processInfo.environment["STUDIO_PINNED"] == "1"
    /// Same file as `POLICY` in `scripts/enterprise_launcher.py`.
    static let policyURL = URL(filePath: "/Library/Application Support/Cloudfree Studio/policy.json")
    @MainActor static let policy = (try? JSONSerialization.jsonObject(with: Data((ProcessInfo.processInfo.environment["STUDIO_POLICY"] ?? "{}").utf8)) as? [String:Any]) ?? [:]
    /// The session key of the server this app runs, "" without one. A server that has ended takes its key with it, so
    /// a program that takes the port afterwards learns nothing that opens the next server.
    static var secret: String { key.withLock { $0 } }
    private static let key = OSAllocatedUnfairLock(initialState: "")
    static func renewSecret() { setSecret(hex(randomBytes())) }
    static func dropSecret() { setSecret("") }
    private static func setSecret(_ value: String) { key.withLock { $0 = value } }

    private static func randomBytes() -> Data { SymmetricKey(size: .bits256).withUnsafeBytes { Data($0) } }
    private static func hex(_ data: Data) -> String { data.map { String(format: "%02x", $0) }.joined() }

    /// A start only to see that the app works: it leaves nothing in the browser store, the block lists or the settings of
    /// the account.
    /// It opens nothing, so Offline has it too. `CloudfreeTrial` in the Info.plist says that this app knows it.
    static let trial = ProcessInfo.processInfo.environment["CLOUDFREE_TRIAL"] == "1"

    /// Switches for tests (`mac-app/README.md`). They write what the window shows to a file, so the protected modes have none.
    static func testSwitch(_ name: String) -> String? {
        restricted ? nil : ProcessInfo.processInfo.environment[name].flatMap { $0.isEmpty ? nil : $0 }
    }
    private static let privateSession = URLSession(configuration: .ephemeral, delegate: NoRedirect(), delegateQueue: nil)
    /// `URLSession.shared` keeps a folder for cookies in the Library, which nothing here needs.
    private static let plainSession = URLSession(configuration: .ephemeral)

    static func send(_ input: URLRequest) async throws -> (Data, URLResponse) {
        guard restricted else { return try await plainSession.data(for: input) }
        guard let url = input.url, url.host == "127.0.0.1", url.scheme == "http" else { throw URLError(.badURL) }
        guard let endpoint = URL(string: "/api/enterprise/proof", relativeTo: url) else { throw URLError(.badURL) }
        let key = secret
        let nonce = hex(randomBytes())
        var question = URLRequest(url: endpoint, timeoutInterval: input.timeoutInterval)
        question.setValue(nonce, forHTTPHeaderField: "X-Studio-Nonce")
        let (body, response) = try await privateSession.data(for: question)
        guard (response as? HTTPURLResponse)?.statusCode == 200, proven(body, nonce: nonce, key: key) else {
            throw URLError(.userAuthenticationRequired)
        }
        var request = input
        request.setValue(key, forHTTPHeaderField: "X-Studio-Session")
        return try await privateSession.data(for: request)
    }

    /// Whoever answers holds the key only if it can sign a fresh random value with it (`enterprise.proof`). An answer
    /// that was seen earlier does not fit the next question. Without a key nobody can prove anything.
    static func proven(_ answer: Data, nonce: String, key: String) -> Bool {
        let digits = Array(answer)
        guard !key.isEmpty, digits.count == 64 else { return false }
        let code = stride(from: 0, to: 64, by: 2).compactMap { UInt8(String(decoding: digits[$0..<$0 + 2], as: UTF8.self), radix: 16) }
        // compares in constant time
        return HMAC<SHA256>.isValidAuthenticationCode(code, authenticating: Data(nonce.utf8), using: SymmetricKey(data: Data(key.utf8)))
    }

    var serverHost: String { Self.restricted ? "127.0.0.1" : "localhost" }
    let repo: URL
    let port: Int

    var studioURL: URL { URL(string: "http://\(serverHost):\(port)/")! }
    var statusURL: URL { URL(string: "http://\(serverHost):\(port)/api/status")! }
    var unloadURL: URL { URL(string: "http://\(serverHost):\(port)/api/llm/unload")! }
    var startScript: URL { repo.appending(path: "start.sh") }

    var hasRuntime: Bool {
        FileManager.default.isExecutableFile(atPath: repo.appending(path: "runtime/bin/python3.13").path)
    }

    /// STUDIO_HOME, or the server's own default (`platform_support.default_home()`), wherever the repo lies.
    var studioHome: URL {
        ProcessInfo.processInfo.environment["STUDIO_HOME"].map { URL(filePath: ($0 as NSString).expandingTildeInPath) }
            ?? FileManager.default.homeDirectoryForCurrentUser.appending(path: "Projekte/studio")
    }

    /// The log folder of the server: `daten/logs` in existing installs (German layout), `data/logs` in new ones.
    /// Same rule as `config.detect_layout` on the server: legacy if `daten/` or `modelle/` exists,
    /// `STUDIO_LAYOUT=legacy|en` forces it.
    var logDirectory: URL {
        let home = studioHome
        let forced = ProcessInfo.processInfo.environment["STUDIO_LAYOUT"]?.lowercased()
        let legacy: Bool
        switch forced {
        case "legacy": legacy = true
        case "en": legacy = false
        default:
            let fm = FileManager.default
            legacy = ["daten", "modelle"].contains { name in
                var isDir: ObjCBool = false
                return fm.fileExists(atPath: home.appending(path: name).path, isDirectory: &isDir) && isDir.boolValue
            }
        }
        return home.appending(path: legacy ? "daten/logs" : "data/logs", directoryHint: .isDirectory)
    }
    var appLog: URL { logDirectory.appending(path: "app.log") }
    /// The server's own log (`studio.log`), next to `app.log`.
    var studioLog: URL { logDirectory.appending(path: "studio.log") }

    /// The built interface the server serves: STUDIO_STATIC_DIR if set, else `server/static`.
    var staticDirectory: URL {
        if let dir = ProcessInfo.processInfo.environment["STUDIO_STATIC_DIR"], !dir.isEmpty {
            return URL(filePath: (dir as NSString).expandingTildeInPath, directoryHint: .isDirectory)
        }
        return repo.appending(path: "server/static", directoryHint: .isDirectory)
    }

    /// PATH for the server process. Started from the Finder, the terminal PATH is missing:
    /// Homebrew (uv, npm), ~/.local/bin and ~/.cargo/bin come first.
    static func launchPath(inherited: String?) -> String {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let extra = ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "\(home)/.local/bin", "\(home)/.cargo/bin"]
        return (extra + [inherited ?? "/usr/bin:/bin:/usr/sbin:/sbin"]).joined(separator: ":")
    }

    func isStudio(_ url: URL) -> Bool {
        guard let host = url.host(), url.scheme == "http" || url.scheme == "https" else { return false }
        return ["localhost", "127.0.0.1", "::1", "[::1]"].contains(host) && (url.port ?? 80) == port
    }

    /// A page of Studio, not one of its files: a picture in the window would take the place of Studio, and nothing leads back.
    func isPage(_ url: URL) -> Bool {
        isStudio(url) && !["/media/", "/api/"].contains { url.path().hasPrefix($0) }
    }

    static func load() -> AppConfig {
        let info = Bundle.main.infoDictionary ?? [:]
        let fallback = FileManager.default.homeDirectoryForCurrentUser.appending(path: "Projekte/studio/website").path
        let embedded = Bundle.main.resourceURL?.appending(path: "Studio")
        let bundledPath = embedded.flatMap {
            FileManager.default.isExecutableFile(atPath: $0.appending(path: "start.sh").path) ? $0.path : nil
        }
        let repoPath = (info["CloudfreeRepoPath"] as? String) ?? bundledPath ?? fallback
        let port = enterprise ? 8884 : offline ? 8886 : Int(info["CloudfreePort"] as? String ?? "") ?? 8790
        return AppConfig(repo: URL(filePath: repoPath, directoryHint: .isDirectory), port: port)
    }
}

/// The essentials of /api/status: is something running, is a chat model loaded, which UI language is set?
struct StudioStatus: Sendable {
    let llmState: String
    /// Display name of the chat model (`llm.model`), if the server reports one.
    let model: String?
    let jobRunning: Bool
    /// A video or a tool of the workspace is working (film, voice, song, picture tool). It is not in the image queue.
    let mediaRunning: Bool
    /// A model or engine is being downloaded or checked.
    let downloading: Bool
    /// Images wait for their turn.
    let waiting: Bool
    /// What would stop with the server, one sentence each in the language of the interface. nil: the server is older than this app.
    let closing: [String]?
    /// The Studio language setting (`language`), if the server reports one.
    let language: AppLanguage?

    /// What the app says before the server ends; empty: nothing is lost.
    @MainActor var losses: [String] {
        let busy = jobRunning || waiting || mediaRunning || downloading || llmState == "generating"
        return closing ?? (busy ? [Text.stillWorking] : [])
    }

    @MainActor var summary: String {
        if !jobRunning && !["generating", "loading"].contains(llmState) {
            if mediaRunning { return Text.mediaRunning }
            if downloading { return Text.downloadRunning }
        }
        return Text.statusSummary(llmState: llmState, model: model, imageRunning: jobRunning)
    }

    static func fetch(config: AppConfig, timeout: TimeInterval = 1.5) async -> StudioStatus? {
        var request = URLRequest(url: config.statusURL, timeoutInterval: timeout)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        guard let (data, response) = try? await AppConfig.send(request),
              (response as? HTTPURLResponse)?.statusCode == 200,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              json["engine"] != nil // really Cloudfree Studio, not some other service on the port
        else { return nil }
        let llm = json["llm"] as? [String: Any] ?? [:]
        let state = llm["state"] as? String ?? "unloaded"
        let model = (llm["model"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        let queue = json["queue"] as? [String: Any] ?? [:]
        let models = json["models"] as? [String: Any]
        let transfers = models?["downloads"] as? [[String: Any]] ?? []
        let running = !(queue["running"] is NSNull) && queue["running"] != nil
        let media = !(json["media_job"] is NSNull) && json["media_job"] != nil
        let downloading = transfers.contains { ["queued","running"].contains($0["state"] as? String ?? "") }
        let waiting = (queue["waiting"] as? Int ?? 0) > 0
        let language = AppLanguage.parse(json["language"] as? String)
        return StudioStatus(llmState: state, model: model, jobRunning: running, mediaRunning: media,
                            downloading: downloading, waiting: waiting, closing: json["closing"] as? [String], language: language)
    }
}
