import Foundation

/// Set at build time (Info.plist): where the repo lives and which port Studio runs on.
struct AppConfig: Sendable {
    let repo: URL
    let port: Int

    var studioURL: URL { URL(string: "http://localhost:\(port)/")! }
    var statusURL: URL { URL(string: "http://localhost:\(port)/api/status")! }
    var unloadURL: URL { URL(string: "http://localhost:\(port)/api/llm/unload")! }
    var startScript: URL { repo.appending(path: "start.sh") }

    /// STUDIO_HOME, or the folder next to the repo (`~/Projekte/studio`).
    var studioHome: URL {
        ProcessInfo.processInfo.environment["STUDIO_HOME"].map { URL(filePath: ($0 as NSString).expandingTildeInPath) }
            ?? repo.deletingLastPathComponent()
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

    static func load() -> AppConfig {
        let info = Bundle.main.infoDictionary ?? [:]
        let fallback = FileManager.default.homeDirectoryForCurrentUser.appending(path: "Projekte/studio/website").path
        let repoPath = (info["CloudfreeRepoPath"] as? String) ?? fallback
        let port = Int(info["CloudfreePort"] as? String ?? "") ?? 8790
        return AppConfig(repo: URL(filePath: repoPath, directoryHint: .isDirectory), port: port)
    }
}

/// The essentials of /api/status: is something running, is a chat model loaded, which UI language is set?
struct StudioStatus: Sendable {
    let llmState: String
    /// Display name of the chat model (`llm.model`), if the server reports one.
    let model: String?
    let jobRunning: Bool
    let jobsWaiting: Int
    /// The Studio language setting (`language`), if the server reports one.
    let language: AppLanguage?

    /// Plain words if quitting would interrupt something; otherwise nil.
    @MainActor var busyDescription: String? {
        Text.busyDescription(llmState: llmState, model: model, imageRunning: jobRunning, jobsWaiting: jobsWaiting)
    }

    @MainActor var summary: String {
        Text.statusSummary(llmState: llmState, model: model, imageRunning: jobRunning)
    }

    static func fetch(config: AppConfig, timeout: TimeInterval = 1.5) async -> StudioStatus? {
        var request = URLRequest(url: config.statusURL, timeoutInterval: timeout)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        guard let (data, response) = try? await URLSession.shared.data(for: request),
              (response as? HTTPURLResponse)?.statusCode == 200,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              json["engine"] != nil // really Cloudfree Studio, not some other service on the port
        else { return nil }
        let llm = json["llm"] as? [String: Any] ?? [:]
        let state = llm["state"] as? String ?? "unloaded"
        let model = (llm["model"] as? String).flatMap { $0.isEmpty ? nil : $0 }
        let queue = json["queue"] as? [String: Any] ?? [:]
        let running = !(queue["running"] is NSNull) && queue["running"] != nil
        let waiting = (queue["waiting"] as? Int ?? 0) + (queue["later"] as? Int ?? 0)
        let language = AppLanguage.parse(json["language"] as? String)
        return StudioStatus(llmState: state, model: model, jobRunning: running, jobsWaiting: waiting, language: language)
    }
}
