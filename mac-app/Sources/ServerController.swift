import Foundation

/// Why the server did not start. The text is built when it is shown, so it follows a language change.
enum StartFailure: Sendable {
    case startScriptMissing(path: String)
    case launchFailed(reason: String)
    case exited(code: Int32, portBusy: Bool, port: Int, logTail: String)
    case timeout

    /// What failed, without the log lines (the recovery screen shows those separately).
    @MainActor var summary: String {
        switch self {
        case .startScriptMissing(let path):
            return Text.couldNotStart(Text.startScriptMissing(path))
        case .launchFailed(let reason):
            return Text.couldNotStart(reason)
        case .exited(let code, let portBusy, let port, _):
            var text = Text.exitedAtStart(code: code)
            if portBusy { text += " " + Text.portBusy(port) }
            return text
        case .timeout:
            return Text.startTimeout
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
/// - Stopping: SIGINT (like Ctrl+C), the server shuts down cleanly and unloads the chat model. SIGTERM only after 15 s.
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
    /// Set while quitting: an exit is expected then.
    private var stopping = false
    /// A server the app started exited with code 75: start it again.
    var onRestartRequested: (() -> Void)?

    init(config: AppConfig) { self.config = config }

    func ensureRunning(_ done: @escaping @MainActor (StartResult) -> Void) {
        Task { @MainActor in
            if await StudioStatus.fetch(config: config) != nil {
                ownsServer = false
                log("Studio was already running – the app attaches to it.")
                done(.success)
                return
            }
            do {
                try launch()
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
                if await StudioStatus.fetch(config: config) != nil {
                    serverUp = true
                    done(.success)
                    return
                }
                if let p = process, !p.isRunning {
                    done(.failure(exitFailure(exitCode: p.terminationStatus)))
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
        env["STUDIO_PORT"] = String(config.port)
        p.environment = env
        p.standardOutput = handle
        p.standardError = handle
        p.standardInput = FileHandle.nullDevice
        p.terminationHandler = { [weak self] proc in
            let code = proc.terminationStatus
            let pid = proc.processIdentifier
            Task { @MainActor in self?.processExited(pid: pid, code: code) }
        }
        log("Starting Cloudfree Studio (\(config.startScript.path)) …")
        try p.run()
        process = p
        ownsServer = true
    }

    private func processExited(pid: Int32, code: Int32) {
        log("Server exited (code \(code)).")
        // Only the server started last counts, and only once it had answered: exit code 75 during
        // the start is an ordinary start failure (ensureRunning reports it).
        guard let current = process, current.processIdentifier == pid else { return }
        let wasUp = serverUp
        serverUp = false
        guard code == Self.restartExitCode, wasUp, !stopping else { return }
        log("Server asked for a restart (exit code 75, after an update) – starting it again.")
        process = nil
        ownsServer = false
        onRestartRequested?()
    }

    /// Stops the server if the app started it. Returns once it is gone.
    func stop() async {
        stopping = true
        guard ownsServer, let p = process else { return }
        if p.isRunning {
            log("Stopping server (SIGINT) …")
            p.interrupt()
            if await waitForExit(of: p, seconds: 15) == false {
                log("Server does not respond – SIGTERM.")
                p.terminate()
                _ = await waitForExit(of: p, seconds: 5)
            }
        }
        // Safety net: if uv did not pass the signal on, the Python server is still running.
        stopOrphanedServer()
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

    /// Only processes that listen on the Studio port AND are called studio-server get a SIGINT.
    private func stopOrphanedServer() {
        guard let pids = run("/usr/sbin/lsof", ["-nP", "-tiTCP:\(config.port)", "-sTCP:LISTEN"]) else { return }
        for line in pids.split(separator: "\n") {
            guard let pid = Int32(line.trimmingCharacters(in: .whitespaces)),
                  let cmd = run("/bin/ps", ["-o", "command=", "-p", String(pid)]),
                  cmd.contains("studio-server") else { continue }
            log("Server process \(pid) was still running – SIGINT.")
            kill(pid, SIGINT)
        }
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
        return .exited(code: exitCode, portBusy: portBusy, port: config.port, logTail: tail)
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
