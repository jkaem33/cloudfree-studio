import Foundation

/// One line of the diagnostics on the recovery screen.
struct DiagnosticCheck: Sendable {
    let id: String
    let ok: Bool
    let label: String
    let detail: String
}

/// What "Run Diagnostics" found: the server's own diagnostics if a Studio answers on the port,
/// otherwise checks the app can make on this Mac without the server.
struct DiagnosticsReport: Sendable {
    enum Source: String, Sendable { case server, local }
    let source: Source
    let checks: [DiagnosticCheck]

    var problems: Int { checks.filter { !$0.ok }.count }

    /// Plain text, one check per line. "OK" / "Problem" are words, so the result does not depend on color.
    @MainActor func text(port: Int) -> String {
        var lines = [source == .server ? Text.diagnosticsFromServer(port) : Text.diagnosticsLocal]
        for check in checks {
            let mark = check.ok ? "✓ \(Text.checkOK)" : "✗ \(Text.checkProblem)"
            lines.append(check.detail.isEmpty ? "\(mark) · \(check.label)" : "\(mark) · \(check.label): \(check.detail)")
        }
        return lines.joined(separator: "\n")
    }
}

/// Runs the diagnostics for the recovery screen. Only 127.0.0.1 on the Studio port is contacted.
@MainActor
enum Diagnostics {
    /// `foreign`: the Studio on the port is not the one of this app, so its report says nothing about this one.
    static func run(config: AppConfig, foreign: Bool = false) async -> DiagnosticsReport {
        if !foreign, let report = await fromServer(config: config) { return report }
        return await local(config: config)
    }

    // MARK: Server

    /// `GET /api/diagnose` (3 s). Host is 127.0.0.1:<port> (URLSession sets it from the URL) and
    /// there is no Origin header, which the server accepts.
    private static func fromServer(config: AppConfig) async -> DiagnosticsReport? {
        guard let url = URL(string: "http://127.0.0.1:\(config.port)/api/diagnose") else { return nil }
        var request = URLRequest(url: url, timeoutInterval: 3)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        guard let (data, response) = try? await AppConfig.send(request),
              (response as? HTTPURLResponse)?.statusCode == 200,
              let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let versions = json["versions"] as? [[String: Any]]
        else { return nil }
        var checks = [DiagnosticCheck(id: "server", ok: true, label: Text.serverAnswers(config.port), detail: "")]
        for item in versions {
            guard let name = item["name"] as? String else { continue }
            checks.append(DiagnosticCheck(id: "version", ok: true, label: name, detail: item["version"] as? String ?? ""))
        }
        let errors = (json["errors"] as? [Any])?.count ?? 0
        checks.append(DiagnosticCheck(id: "errors", ok: errors == 0, label: Text.recentErrors, detail: String(errors)))
        return DiagnosticsReport(source: .server, checks: checks)
    }

    // MARK: Local checks

    private static func local(config: AppConfig) async -> DiagnosticsReport {
        let fm = FileManager.default
        var checks: [DiagnosticCheck] = []

        checks.append(await portCheck(config: config))

        let repo = config.repo.path
        var isDir: ObjCBool = false
        let repoThere = fm.fileExists(atPath: repo, isDirectory: &isDir) && isDir.boolValue
        checks.append(DiagnosticCheck(id: "repo", ok: repoThere, label: Text.repoLabel,
                                      detail: repoThere ? tildePath(repo) : Text.missing(tildePath(repo))))

        let script = config.startScript.path
        let scriptCheck: DiagnosticCheck
        if !fm.fileExists(atPath: script) {
            scriptCheck = DiagnosticCheck(id: "start_script", ok: false, label: Text.startScriptLabel, detail: Text.missing(tildePath(script)))
        } else if !fm.isExecutableFile(atPath: script) {
            scriptCheck = DiagnosticCheck(id: "start_script", ok: false, label: Text.startScriptLabel, detail: Text.notExecutable)
        } else {
            scriptCheck = DiagnosticCheck(id: "start_script", ok: true, label: Text.startScriptLabel, detail: Text.presentExecutable)
        }
        checks.append(scriptCheck)

        if !config.hasRuntime {
            let path = AppConfig.launchPath(inherited: ProcessInfo.processInfo.environment["PATH"])
            let uv = findExecutable("uv", path: path)
            checks.append(DiagnosticCheck(id: "uv", ok: uv != nil, label: Text.uvLabel,
                                          detail: uv.map { Text.foundAt(tildePath($0)) } ?? Text.uvMissing))

            let venv = config.repo.appending(path: "server/.venv", directoryHint: .isDirectory).path
            let venvThere = fm.fileExists(atPath: venv, isDirectory: &isDir) && isDir.boolValue
            checks.append(DiagnosticCheck(id: "venv", ok: venvThere, label: Text.venvLabel,
                                          detail: venvThere ? Text.present : Text.venvMissing))
        }

        let index = config.staticDirectory.appending(path: "index.html").path
        let built = fm.fileExists(atPath: index)
        checks.append(DiagnosticCheck(id: "web_build", ok: built, label: Text.webBuildLabel,
                                      detail: built ? tildePath(config.staticDirectory.path) : Text.webBuildMissing))

        let home = config.studioHome.path
        let homeCheck: DiagnosticCheck
        if fm.fileExists(atPath: home, isDirectory: &isDir) && isDir.boolValue {
            let ok = fm.isWritableFile(atPath: home)
            homeCheck = DiagnosticCheck(id: "home", ok: ok, label: Text.homeLabel,
                                        detail: "\(tildePath(home)) · \(ok ? Text.writable : Text.notWritable)")
        } else {
            let parent = existingAncestor(of: config.studioHome).path
            let ok = fm.isWritableFile(atPath: parent)
            homeCheck = DiagnosticCheck(id: "home", ok: ok, label: Text.homeLabel,
                                        detail: "\(tildePath(home)) · \(ok ? Text.createdAtStart : Text.notWritable)")
        }
        checks.append(homeCheck)

        checks.append(diskCheck(home: config.studioHome))
        return DiagnosticsReport(source: .local, checks: checks)
    }

    /// Is the port free, used by Studio, or by something else?
    private static func portCheck(config: AppConfig) async -> DiagnosticCheck {
        let label = Text.portLabel(config.port)
        guard let url = URL(string: "http://127.0.0.1:\(config.port)/api/status") else {
            return DiagnosticCheck(id: "port", ok: false, label: label, detail: Text.unknown)
        }
        var request = URLRequest(url: url, timeoutInterval: 2)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        do {
            let (data, response) = try await AppConfig.send(request)
            let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
            if (response as? HTTPURLResponse)?.statusCode == 200, json?["engine"] != nil {
                return DiagnosticCheck(id: "port", ok: !AppConfig.unified, label: label, detail: AppConfig.unified ? Text.portOtherStudio : Text.portStudio)
            }
            return DiagnosticCheck(id: "port", ok: false, label: label, detail: AppConfig.unified ? Text.portQuit : Text.portOther)
        } catch {
            let code = (error as NSError).code
            if code == NSURLErrorCannotConnectToHost {
                return DiagnosticCheck(id: "port", ok: true, label: label, detail: Text.portFree)
            }
            return DiagnosticCheck(id: "port", ok: false, label: label, detail: Text.portNoAnswer)
        }
    }

    private static func diskCheck(home: URL) -> DiagnosticCheck {
        let target = existingAncestor(of: home)
        let values = try? target.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
        guard let free = values?.volumeAvailableCapacityForImportantUsage else {
            return DiagnosticCheck(id: "disk", ok: true, label: Text.diskLabel, detail: Text.unknown)
        }
        let text = ByteCountFormatter.string(fromByteCount: free, countStyle: .file)
        let ok = free >= 1_000_000_000
        return DiagnosticCheck(id: "disk", ok: ok, label: Text.diskLabel, detail: ok ? Text.diskFree(text) : Text.diskLow(text))
    }

    // MARK: Helpers

    static func findExecutable(_ name: String, path: String) -> String? {
        for dir in path.split(separator: ":") where !dir.isEmpty {
            let candidate = (String(dir) as NSString).appendingPathComponent(name)
            if FileManager.default.isExecutableFile(atPath: candidate) { return candidate }
        }
        return nil
    }

    /// The nearest folder that exists (for a STUDIO_HOME that is not created yet).
    static func existingAncestor(of url: URL) -> URL {
        var current = url
        while !FileManager.default.fileExists(atPath: current.path), current.pathComponents.count > 1 {
            current = current.deletingLastPathComponent()
        }
        return current
    }

    /// The home folder as "~", so copied details do not carry the user name.
    nonisolated static func tildePath(_ path: String) -> String {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        guard !home.isEmpty, home != "/" else { return path }
        return path.replacingOccurrences(of: home, with: "~")
    }
}
