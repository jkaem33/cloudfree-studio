import Foundation

/// Why the server did not start. The text is built when it is shown, so it follows a language change.
enum StartFailure: Sendable {
    case startScriptMissing(path: String)
    case launchFailed(reason: String)
    /// `portOwner`: the program that holds the port, "" if it has no name we may see, nil if the port is not the cause.
    case exited(code: Int32, portOwner: String?, port: Int, logTail: String)
    /// Another Studio answers on the port. The unified app does not show it.
    case otherStudio(port: Int)
    case timeout
    /// It ran and then ended without being asked to.
    case ended(code: Int32)

    @MainActor var title: String {
        if case .ended = self { return Text.endedTitle }
        return Text.recoveryTitle
    }

    /// What failed, without the log lines (the recovery screen shows those separately).
    @MainActor var summary: String {
        switch self {
        case .startScriptMissing(let path):
            return Text.couldNotStart(Text.startScriptMissing(path))
        case .launchFailed(let reason):
            return Text.couldNotStart(reason)
        case .exited(let code, let owner, let port, _):
            if code == 76 || code == 77 { return Text.serverEnded(code: code) }
            return owner.map { Text.portBusy(port, owner: $0) } ?? Text.exitedAtStart(code: code)
        case .otherStudio(let port):
            return Text.otherStudio(port)
        case .timeout:
            return Text.startTimeout
        case .ended(let code):
            return Text.serverEnded(code: code)
        }
    }

    /// What failed, with the log lines of a server that quit while starting.
    @MainActor var message: String {
        if case .exited(_, _, _, let tail) = self, !tail.isEmpty { return summary + "\n\n" + tail }
        return summary
    }
}

/// Starts and stops the Studio server.
///
/// - If a Studio already runs on the port (from `./start.sh` in the terminal, say), the app only attaches to it
///   and does not stop it when quitting (`ownsServer == false`).
/// - Otherwise it runs `start.sh` like the terminal does and waits until /api/status answers. On the first start
///   `start.sh` may still build the interface, so the wait is generous.
/// - Stopping: SIGINT (like Ctrl+C), the server shuts down cleanly and unloads the chat model. SIGTERM only after 15 s,
///   SIGKILL after another 5 s.
@MainActor
final class ServerController {
    enum StartResult { case success, failure(StartFailure) }

    /// Exit code of a server that wants to be started again (after an update from Settings).
    static let restartExitCode: Int32 = 75

    private let config: AppConfig
    private var process: Process?
    private var logHandle: FileHandle?
    private(set) var ownsServer = false
    /// The server this app started has answered /api/status (so an exit now is not a start failure).
    private var serverUp = false
    /// It has answered at least once, even if it has ended since.
    private var answered = false
    /// Set while quitting: an exit is expected then.
    private var stopping = false
    /// A server the app started exited with code 75: start it again.
    var onRestartRequested: (() -> Void)?
    /// A server the app started ended by itself although it had answered.
    var onEnded: ((Int32) -> Void)?

    init(config: AppConfig) { self.config = config }

    func ensureRunning(_ done: @escaping @MainActor (StartResult) -> Void) {
        Task { @MainActor in
            // Protected modes: without a server of its own the app has nobody to ask.
            if !AppConfig.restricted || process?.isRunning == true, await StudioStatus.fetch(config: config) != nil {
                // The unified app shows only a server of its own: another one may use other data or another mode.
                guard !AppConfig.unified || ownsServer else {
                    log("Another Studio answers on port \(config.port).")
                    done(.failure(.otherStudio(port: config.port)))
                    return
                }
                if !AppConfig.unified && !AppConfig.restricted { ownsServer = false }
                log("Studio was already running – the app attaches to it.")
                done(.success)
                return
            }
            do {
                // A server that is slow to answer goes on starting. A second one would only fail on the data folder.
                if process?.isRunning != true { try launch() }
            } catch let failure as StartFailureError {
                done(.failure(failure.failure))
                return
            } catch {
                done(.failure(.launchFailed(reason: error.localizedDescription)))
                return
            }
            let deadline = Date().addingTimeInterval(240)
            while Date() < deadline {
                try? await Task.sleep(for: .milliseconds(500))
                // First the own process: if it has ended, an answer comes from somebody else.
                if let p = process, !p.isRunning {
                    done(.failure(exitFailure(exitCode: p.terminationStatus)))
                    return
                }
                if await StudioStatus.fetch(config: config) != nil {
                    serverUp = true
                    answered = true
                    done(.success)
                    return
                }
            }
            done(.failure(.timeout))
        }
    }

    private func launch() throws {
        let fm = FileManager.default
        guard fm.isExecutableFile(atPath: config.startScript.path) else {
            throw StartFailureError(failure: .startScriptMissing(path: config.startScript.path))
        }
        try fm.createDirectory(at: config.logDirectory, withIntermediateDirectories: true)
        if !fm.fileExists(atPath: config.appLog.path) { fm.createFile(atPath: config.appLog.path, contents: nil) }
        let handle = try FileHandle(forWritingTo: config.appLog)
        try handle.seekToEnd()
        try? logHandle?.close() // a server started earlier (restart after an update)
        logHandle = handle

        let p = Process()
        p.executableURL = URL(filePath: "/bin/bash")
        p.arguments = [config.startScript.path]
        p.currentDirectoryURL = config.repo
        var env = ProcessInfo.processInfo.environment
        // Started from the Finder, the terminal PATH is missing: add Homebrew (uv, npm) and ~/.local/bin.
        env["PATH"] = AppConfig.launchPath(inherited: env["PATH"])
        env["CLOUDFREE_APP"] = "1"
        env["CLOUDFREE_APP_PID"] = String(ProcessInfo.processInfo.processIdentifier) // the server ends when the app is gone
        // A server from the repo finds its data folder itself, as in 2.2.
        if config.hasRuntime { env["STUDIO_HOME"] = config.studioHome.path }
        env["STUDIO_PORT"] = String(config.port)
        var input: Pipe?
        if AppConfig.restricted {
            AppConfig.renewSecret()
            // Through a pipe: the list of processes shows the environment a program was started with.
            env["STUDIO_ENTERPRISE_KEY"] = "stdin"
            let pipe = Pipe()
            try pipe.fileHandleForWriting.write(contentsOf: Data((AppConfig.secret + "\n").utf8))
            try pipe.fileHandleForWriting.close()
            input = pipe
            env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        }
        p.environment = env
        p.standardOutput = handle
        p.standardError = handle
        if let input { p.standardInput = input } else { p.standardInput = FileHandle.nullDevice }
        p.terminationHandler = { [weak self] proc in
            let code = proc.terminationStatus
            let pid = proc.processIdentifier
            Task { @MainActor in self?.processExited(pid: pid, code: code) }
        }
        log("Starting Cloudfree Studio (\(config.startScript.path)) …")
        try p.run()
        process = p
        answered = false
        ownsServer = true
    }

    private func processExited(pid: Int32, code: Int32) {
        log("Server exited (code \(code)).")
        // Only the server started last counts, and only once it had answered: exit code 75 during
        // the start is an ordinary start failure (ensureRunning reports it).
        guard let current = process, current.processIdentifier == pid else { return }
        AppConfig.dropSecret()
        let wasUp = serverUp
        serverUp = false
        guard wasUp, !stopping else { return }
        process = nil
        ownsServer = false
        guard code == Self.restartExitCode else {
            onEnded?(code)
            return
        }
        log("Server asked for a restart (exit code 75, after an update) – starting it again.")
        onRestartRequested?()
    }

    /// Stops the server if the app started it. Returns once it is gone.
    func stop() async {
        stopping = true
        guard ownsServer, let p = process else { return }
        let running = p.isRunning
        if running {
            log("Stopping server (SIGINT) …")
            p.interrupt()
            if await waitForExit(of: p, seconds: 15) == false {
                log("Server does not respond – SIGTERM.")
                p.terminate()
                if await waitForExit(of: p, seconds: 5) == false {
                    log("Server still does not respond – SIGKILL.")
                    kill(p.processIdentifier, SIGKILL)
                    _ = await waitForExit(of: p, seconds: 2)
                }
            }
        }
        // Safety net: if uv did not pass the signal on, the Python server is still running. A process that ended
        // by itself without an answer never had the port, so a server there belongs to somebody else.
        if running || answered { stopOrphanedServer() }
        ownsServer = false
        process = nil
        try? logHandle?.close()
        logHandle = nil
    }

    private func waitForExit(of p: Process, seconds: Double) async -> Bool {
        let deadline = Date().addingTimeInterval(seconds)
        while p.isRunning && Date() < deadline {
            try? await Task.sleep(for: .milliseconds(100))
        }
        return !p.isRunning
    }

    /// Only processes that listen on the Studio port AND are the Studio server get a SIGINT
    /// (`studio-server` in a repo, `-m studio_server` in the packaged app).
    private func stopOrphanedServer() {
        guard let pids = run("/usr/sbin/lsof", ["-nP", "-tiTCP:\(config.port)", "-sTCP:LISTEN"]) else { return }
        for line in pids.split(separator: "\n") {
            guard let pid = Int32(line.trimmingCharacters(in: .whitespaces)),
                  let cmd = run("/bin/ps", ["-o", "command=", "-p", String(pid)]),
                  cmd.contains("studio-server") || cmd.contains("-m studio_server") else { continue }
            log("Server process \(pid) was still running – SIGINT.")
            kill(pid, SIGINT)
        }
    }

    /// Name of the program that listens on the port, "" if macOS does not tell.
    private func portOwner() -> String {
        guard let out = run("/usr/sbin/lsof", ["-w", "-nP", "-iTCP:\(config.port)", "-sTCP:LISTEN", "-t"]),
              let pid = out.split(separator: "\n").first,
              let path = run("/bin/ps", ["-o", "comm=", "-p", String(pid)]) else { return "" }
        return URL(filePath: path.trimmingCharacters(in: .whitespacesAndNewlines)).lastPathComponent
    }

    private func run(_ tool: String, _ args: [String]) -> String? {
        let p = Process()
        p.executableURL = URL(filePath: tool)
        p.arguments = args
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = FileHandle.nullDevice
        guard (try? p.run()) != nil else { return nil }
        p.waitUntilExit()
        let out = String(decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
        return out.isEmpty ? nil : out
    }

    private func exitFailure(exitCode: Int32) -> StartFailure {
        let tail = lastLogLines(12)
        let lower = tail.lowercased()
        // The server prints these in English or German (startup.port_busy / startup.port_answers).
        let portBusy = lower.contains("port") && ["not free", "already answers", "nicht frei", "antwortet schon", "belegt"]
            .contains { lower.contains($0) }
        return .exited(code: exitCode, portOwner: portBusy ? portOwner() : nil, port: config.port, logTail: tail)
    }

    private func lastLogLines(_ n: Int) -> String {
        guard let data = try? Data(contentsOf: config.appLog) else { return "" }
        let lines = String(decoding: data.suffix(max(8000, n * 300)), as: UTF8.self)
            .split(separator: "\n", omittingEmptySubsequences: true)
        return lines.suffix(n).joined(separator: "\n")
    }

    /// The last `n` lines of app.log (the app's own lines and the server output), for the recovery screen.
    func logTail(_ n: Int) -> String { lastLogLines(n) }

    /// Writes a line to app.log. Log lines stay in English, whatever the UI language.
    private func log(_ message: String) {
        let stamp = ISO8601DateFormatter().string(from: Date())
        let line = "[\(stamp)] [App] \(message)\n"
        if let h = logHandle {
            try? h.write(contentsOf: Data(line.utf8))
        } else {
            try? FileManager.default.createDirectory(at: config.logDirectory, withIntermediateDirectories: true)
            if !FileManager.default.fileExists(atPath: config.appLog.path) {
                FileManager.default.createFile(atPath: config.appLog.path, contents: nil)
            }
            guard let h = try? FileHandle(forWritingTo: config.appLog) else { return }
            _ = try? h.seekToEnd()
            try? h.write(contentsOf: Data(line.utf8))
            try? h.close()
        }
    }
}

/// Carries a `StartFailure` out of `launch()`.
private struct StartFailureError: Error {
    let failure: StartFailure
}
