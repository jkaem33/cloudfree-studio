import Foundation

/// Startet und stoppt den Studio-Server.
///
/// - Läuft schon ein Studio auf dem Port (z. B. per `./start.sh` im Terminal), nutzt die App es nur mit und
///   stoppt es beim Beenden nicht (`ownsServer == false`).
/// - Sonst startet sie `start.sh` wie im Terminal und wartet, bis /api/status antwortet. Beim ersten Start
///   kann `start.sh` noch die Oberfläche bauen, deshalb ist die Wartezeit großzügig.
/// - Stoppen: SIGINT (wie Ctrl+C), der Server fährt sauber herunter und entlädt Qwen. Erst nach 15 s SIGTERM.
@MainActor
final class ServerController {
    enum StartResult { case success, failure(String) }

    private let config: AppConfig
    private var process: Process?
    private var logHandle: FileHandle?
    private(set) var ownsServer = false

    init(config: AppConfig) { self.config = config }

    func ensureRunning(_ done: @escaping @MainActor (StartResult) -> Void) {
        Task { @MainActor in
            if await StudioStatus.fetch(config: config) != nil {
                ownsServer = false
                log("Studio lief schon – die App nutzt es mit.")
                done(.success)
                return
            }
            do {
                try launch()
            } catch {
                done(.failure("Cloudfree Studio ließ sich nicht starten: \(error.localizedDescription)"))
                return
            }
            let deadline = Date().addingTimeInterval(240)
            while Date() < deadline {
                try? await Task.sleep(for: .milliseconds(500))
                if await StudioStatus.fetch(config: config) != nil {
                    done(.success)
                    return
                }
                if let p = process, !p.isRunning {
                    done(.failure(failureText(exitCode: p.terminationStatus)))
                    return
                }
            }
            done(.failure("Cloudfree Studio hat nach 4 Minuten nicht geantwortet. Details stehen im Protokoll."))
        }
    }

    private func launch() throws {
        let fm = FileManager.default
        guard fm.isExecutableFile(atPath: config.startScript.path) else {
            throw NSError(domain: "Cloudfree", code: 1, userInfo: [NSLocalizedDescriptionKey: "start.sh fehlt unter \(config.startScript.path)."])
        }
        try fm.createDirectory(at: config.logDirectory, withIntermediateDirectories: true)
        if !fm.fileExists(atPath: config.appLog.path) { fm.createFile(atPath: config.appLog.path, contents: nil) }
        let handle = try FileHandle(forWritingTo: config.appLog)
        try handle.seekToEnd()
        logHandle = handle

        let p = Process()
        p.executableURL = URL(filePath: "/bin/bash")
        p.arguments = [config.startScript.path]
        p.currentDirectoryURL = config.repo
        var env = ProcessInfo.processInfo.environment
        // Aus dem Finder gestartet fehlt der Terminal-PATH: Homebrew (uv, npm) und ~/.local/bin ergänzen.
        let home = fm.homeDirectoryForCurrentUser.path
        let extra = ["/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "\(home)/.local/bin", "\(home)/.cargo/bin"]
        env["PATH"] = (extra + [env["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin"]).joined(separator: ":")
        env["CLOUDFREE_APP"] = "1"
        env["STUDIO_PORT"] = String(config.port)
        p.environment = env
        p.standardOutput = handle
        p.standardError = handle
        p.standardInput = FileHandle.nullDevice
        p.terminationHandler = { [weak self] proc in
            let code = proc.terminationStatus
            Task { @MainActor in self?.processExited(code: code) }
        }
        log("Starte Cloudfree Studio (\(config.startScript.path)) …")
        try p.run()
        process = p
        ownsServer = true
    }

    private func processExited(code: Int32) {
        log("Server beendet (Code \(code)).")
    }

    /// Stoppt den Server, wenn die App ihn gestartet hat. Kehrt zurück, wenn er weg ist.
    func stop() async {
        guard ownsServer, let p = process else { return }
        if p.isRunning {
            log("Stoppe Server (SIGINT) …")
            p.interrupt()
            if await waitForExit(of: p, seconds: 15) == false {
                log("Server reagiert nicht – SIGTERM.")
                p.terminate()
                _ = await waitForExit(of: p, seconds: 5)
            }
        }
        // Sicherheitsnetz: falls uv das Signal nicht weitergegeben hat, läuft der Python-Server noch.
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

    /// Nur Prozesse, die auf dem Studio-Port lauschen UND studio-server heißen, bekommen ein SIGINT.
    private func stopOrphanedServer() {
        guard let pids = run("/usr/sbin/lsof", ["-nP", "-tiTCP:\(config.port)", "-sTCP:LISTEN"]) else { return }
        for line in pids.split(separator: "\n") {
            guard let pid = Int32(line.trimmingCharacters(in: .whitespaces)),
                  let cmd = run("/bin/ps", ["-o", "command=", "-p", String(pid)]),
                  cmd.contains("studio-server") else { continue }
            log("Server-Prozess \(pid) lief noch – SIGINT.")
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

    private func failureText(exitCode: Int32) -> String {
        let tail = lastLogLines(12)
        var text = "Cloudfree Studio hat sich beim Start beendet (Code \(exitCode))."
        if tail.contains("Port") && tail.contains("belegt") { text += " Der Port \(config.port) ist belegt." }
        if !tail.isEmpty { text += "\n\n" + tail }
        return text
    }

    private func lastLogLines(_ n: Int) -> String {
        guard let data = try? Data(contentsOf: config.appLog) else { return "" }
        let lines = String(decoding: data.suffix(8000), as: UTF8.self).split(separator: "\n", omittingEmptySubsequences: true)
        return lines.suffix(n).joined(separator: "\n")
    }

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
