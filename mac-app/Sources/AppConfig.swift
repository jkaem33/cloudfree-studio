import Foundation

/// Fest beim Bauen eingetragen (Info.plist): wo das Repo liegt und auf welchem Port Studio läuft.
struct AppConfig: Sendable {
    let repo: URL
    let port: Int

    var studioURL: URL { URL(string: "http://localhost:\(port)/")! }
    var statusURL: URL { URL(string: "http://localhost:\(port)/api/status")! }
    var unloadURL: URL { URL(string: "http://localhost:\(port)/api/llm/unload")! }
    var startScript: URL { repo.appending(path: "start.sh") }
    /// `~/Projekte/studio/daten/logs` – neben dem Repo, wie die Logdatei des Servers (oder unter STUDIO_HOME).
    var logDirectory: URL {
        let home = ProcessInfo.processInfo.environment["STUDIO_HOME"].map { URL(filePath: ($0 as NSString).expandingTildeInPath) }
            ?? repo.deletingLastPathComponent()
        return home.appending(path: "daten/logs", directoryHint: .isDirectory)
    }
    var appLog: URL { logDirectory.appending(path: "app.log") }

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

/// Das Nötigste aus /api/status: läuft gerade etwas, ist Qwen geladen?
struct StudioStatus: Sendable {
    let llmState: String
    let jobRunning: Bool
    let jobsWaiting: Int

    /// Klartext, wenn Beenden etwas abbrechen würde; sonst nil.
    var busyDescription: String? {
        if jobRunning && jobsWaiting > 0 { return "Ein Bild wird gerade gerechnet, \(jobsWaiting) weitere warten." }
        if jobRunning { return "Ein Bild wird gerade gerechnet." }
        if jobsWaiting > 0 { return "\(jobsWaiting) Bildaufträge warten noch." }
        if llmState == "generating" { return "Qwen schreibt gerade eine Antwort." }
        return nil
    }

    var summary: String {
        if jobRunning { return "Bild wird gerechnet" }
        switch llmState {
        case "generating": return "Qwen schreibt"
        case "loading": return "Qwen lädt …"
        case "ready": return "Bereit · Qwen geladen"
        default: return "Bereit"
        }
    }

    static func fetch(config: AppConfig, timeout: TimeInterval = 1.5) async -> StudioStatus? {
        var request = URLRequest(url: config.statusURL, timeoutInterval: timeout)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        guard let (data, response) = try? await URLSession.shared.data(for: request),
              (response as? HTTPURLResponse)?.statusCode == 200,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              json["engine"] != nil // wirklich Cloudfree Studio, nicht irgendein Dienst auf dem Port
        else { return nil }
        let llm = (json["llm"] as? [String: Any])?["state"] as? String ?? "unloaded"
        let queue = json["queue"] as? [String: Any] ?? [:]
        let running = !(queue["running"] is NSNull) && queue["running"] != nil
        let waiting = (queue["waiting"] as? Int ?? 0) + (queue["later"] as? Int ?? 0)
        return StudioStatus(llmState: llm, jobRunning: running, jobsWaiting: waiting)
    }
}
