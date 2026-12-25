import AppKit

/// Shown instead of Studio when the server did not start: what failed (the last lines of the log),
/// Try Again, Open Log Folder, Run Diagnostics and Copy Details.
///
/// System colors only, so it follows light and dark mode. Every result is said in words ("OK",
/// "Problem"), not by color alone, and VoiceOver announces the failure and each result.
@MainActor
final class RecoveryView: NSView, NSTextViewDelegate {
    var onRetry: (() -> Void)?
    /// Something visible changed (diagnostics finished, details copied): for the test dump.
    var onChanged: (() -> Void)?

    private let config: AppConfig
    private var failure: StartFailure?
    private var logTail = ""
    private(set) var report: DiagnosticsReport?
    private var diagnosing = false
    private var statusText: (() -> String)?

    private let icon = NSImageView()
    private let title = NSTextField(labelWithString: "")
    private let message = NSTextField(wrappingLabelWithString: "")
    private let logHeading = NSTextField(labelWithString: "")
    private let logScroll = LogTextView.scrollableTextView()
    private let diagHeading = NSTextField(labelWithString: "")
    private let diagScroll = LogTextView.scrollableTextView()
    private let diagBox = NSStackView()
    private let spinner = NSProgressIndicator()
    private let status = NSTextField(wrappingLabelWithString: "")
    let retryButton = NSButton(title: "", target: nil, action: nil)
    private let logButton = NSButton(title: "", target: nil, action: nil)
    private let diagButton = NSButton(title: "", target: nil, action: nil)
    private let copyButton = NSButton(title: "", target: nil, action: nil)

    private var logText: NSTextView { logScroll.documentView as! NSTextView }
    private var diagText: NSTextView { diagScroll.documentView as! NSTextView }

    init(config: AppConfig) {
        self.config = config
        super.init(frame: .zero)
        wantsLayer = true

        icon.image = NSApp.applicationIconImage
        icon.imageScaling = .scaleProportionallyUpOrDown
        icon.setAccessibilityElement(false)
        title.font = .systemFont(ofSize: 17, weight: .semibold)
        title.textColor = .labelColor
        title.alignment = .center
        title.setAccessibilityRole(.staticText)
        message.font = .systemFont(ofSize: 13)
        message.textColor = .labelColor
        message.alignment = .center
        message.isSelectable = !AppConfig.restricted
        message.maximumNumberOfLines = 8

        for heading in [logHeading, diagHeading] {
            heading.font = .systemFont(ofSize: 12, weight: .semibold)
            heading.textColor = .labelColor
        }
        for scroll in [logScroll, diagScroll] {
            scroll.borderType = .lineBorder
            scroll.hasVerticalScroller = true
            scroll.autohidesScrollers = false
            scroll.translatesAutoresizingMaskIntoConstraints = false
            let text = scroll.documentView as! NSTextView
            text.isEditable = false
            text.isSelectable = true
            text.isRichText = false
            text.delegate = self
            text.font = .monospacedSystemFont(ofSize: 11, weight: .regular)
            text.textColor = .labelColor
            text.backgroundColor = .textBackgroundColor
            text.drawsBackground = true
            text.textContainerInset = NSSize(width: 6, height: 6)
        }
        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.isDisplayedWhenStopped = false
        status.font = .systemFont(ofSize: 12)
        status.textColor = .labelColor
        status.alignment = .center

        retryButton.bezelStyle = .push
        retryButton.keyEquivalent = "\r" // the default button: Return
        retryButton.target = self
        retryButton.action = #selector(retryTapped)
        for (button, action) in [(logButton, #selector(logTapped)), (diagButton, #selector(diagnoseTapped)),
                                 (copyButton, #selector(copyTapped))] {
            button.bezelStyle = .push
            button.target = self
            button.action = action
        }

        let logBox = NSStackView(views: [logHeading, logScroll])
        logBox.orientation = .vertical
        logBox.alignment = .leading
        logBox.spacing = 4
        let diagRow = NSStackView(views: [diagHeading, spinner])
        diagRow.spacing = 6
        diagBox.setViews([diagRow, diagScroll], in: .leading)
        diagBox.orientation = .vertical
        diagBox.alignment = .leading
        diagBox.spacing = 4
        let buttons = NSStackView(views: [logButton, diagButton, copyButton, retryButton])
        buttons.spacing = 8

        let stack = NSStackView(views: [icon, title, message, logBox, diagBox, buttons, status])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 12
        stack.setCustomSpacing(14, after: icon)
        stack.setCustomSpacing(18, after: message)
        stack.detachesHiddenViews = true
        stack.translatesAutoresizingMaskIntoConstraints = false
        addSubview(stack)

        func low(_ c: NSLayoutConstraint) -> NSLayoutConstraint { c.priority = .defaultLow; return c }
        NSLayoutConstraint.activate([
            icon.widthAnchor.constraint(equalToConstant: 64),
            icon.heightAnchor.constraint(equalToConstant: 64),
            stack.centerXAnchor.constraint(equalTo: centerXAnchor),
            stack.leadingAnchor.constraint(greaterThanOrEqualTo: leadingAnchor, constant: 40),
            stack.topAnchor.constraint(greaterThanOrEqualTo: topAnchor, constant: 24),
            stack.bottomAnchor.constraint(lessThanOrEqualTo: bottomAnchor, constant: -24),
            stack.widthAnchor.constraint(lessThanOrEqualToConstant: 760),
            low(stack.widthAnchor.constraint(equalToConstant: 760)),
            low(stack.centerYAnchor.constraint(equalTo: centerYAnchor)),
            message.widthAnchor.constraint(lessThanOrEqualTo: stack.widthAnchor),
            status.widthAnchor.constraint(lessThanOrEqualTo: stack.widthAnchor),
            logBox.widthAnchor.constraint(equalTo: stack.widthAnchor),
            diagBox.widthAnchor.constraint(equalTo: stack.widthAnchor),
            logScroll.widthAnchor.constraint(equalTo: logBox.widthAnchor),
            diagScroll.widthAnchor.constraint(equalTo: diagBox.widthAnchor),
            logScroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 90),
            low(logScroll.heightAnchor.constraint(equalToConstant: 260)),
            diagScroll.heightAnchor.constraint(greaterThanOrEqualToConstant: 70),
            low(diagScroll.heightAnchor.constraint(equalToConstant: 170)),
        ])
        render()
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not supported") }

    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() { layer?.backgroundColor = NSColor.windowBackgroundColor.cgColor }

    /// Offline and Enterprise: the log goes to no service outside this Mac either (see `StudioWebView`).
    func textView(_ view: NSTextView, menu: NSMenu, for event: NSEvent, at charIndex: Int) -> NSMenu? {
        if AppConfig.restricted { LocalMenu.reduce(menu, keep: LocalMenu.isLocal) }
        return menu
    }

    // MARK: State

    /// A new failure: earlier diagnostics and notes are dropped, VoiceOver announces it.
    func show(_ failure: StartFailure, logTail: String) {
        self.failure = failure
        self.logTail = logTail
        report = nil
        statusText = nil
        render()
        logText.scrollToEndOfDocument(nil)
        announce("\(failure.title). \(failure.summary)")
    }

    /// Shows everything again in the current language.
    func applyLanguage() { render() }

    private func render() {
        title.stringValue = failure?.title ?? Text.recoveryTitle
        message.stringValue = failure?.summary ?? ""
        logHeading.stringValue = Text.whatFailed
        logText.string = logTail.isEmpty ? Text.logEmpty : logTail
        logText.setAccessibilityLabel(Text.logTailLabel)
        diagHeading.stringValue = Text.diagnosticsTitle
        diagText.setAccessibilityLabel(Text.diagnosticsTitle)
        if diagnosing {
            diagText.string = Text.diagnosticsRunning
            spinner.startAnimation(nil)
        } else {
            spinner.stopAnimation(nil)
            diagText.string = report?.text(port: config.port) ?? ""
        }
        diagBox.isHidden = !diagnosing && report == nil
        retryButton.title = Text.tryAgain
        logButton.title = Text.openLogFolder
        diagButton.title = Text.runDiagnostics
        diagButton.isEnabled = !diagnosing
        copyButton.title = Text.copyDetails
        // Both would take content out of the encrypted workspace (Finder, clipboard).
        logButton.isHidden = AppConfig.enterprise
        copyButton.isHidden = AppConfig.enterprise
        status.stringValue = statusText?() ?? ""
        status.isHidden = status.stringValue.isEmpty
        setAccessibilityLabel(failure?.title ?? Text.recoveryTitle)
    }

    /// Title, message, log and diagnostics as text (test dump).
    var text: String {
        var parts = [title.stringValue, message.stringValue, "-- \(logHeading.stringValue)", logText.string]
        if !diagText.string.isEmpty { parts += ["-- \(diagHeading.stringValue)", diagText.string] }
        if !status.stringValue.isEmpty { parts.append(status.stringValue) }
        return parts.joined(separator: "\n")
    }

    // MARK: Actions

    @objc private func retryTapped() { onRetry?() }

    /// Shows app.log (or else studio.log) selected in the Finder; the folder if neither exists yet.
    @objc private func logTapped() {
        guard !AppConfig.restricted else { return AppDelegate.tellLogFolder(config.logDirectory) }
        let fm = FileManager.default
        if let file = [config.appLog, config.studioLog].first(where: { fm.fileExists(atPath: $0.path) }) {
            NSWorkspace.shared.activateFileViewerSelecting([file])
        } else {
            try? fm.createDirectory(at: config.logDirectory, withIntermediateDirectories: true)
            NSWorkspace.shared.open(config.logDirectory)
        }
    }

    @objc private func diagnoseTapped() { runDiagnostics() }

    func runDiagnostics(then next: (() -> Void)? = nil) {
        guard !diagnosing else { return }
        diagnosing = true
        render()
        Task { @MainActor in
            let foreign = if case .otherStudio = failure { true } else { false }
            let result = await Diagnostics.run(config: config, foreign: foreign)
            report = result
            diagnosing = false
            statusText = { Text.diagnosticsDone(problems: result.problems) }
            render()
            announce(Text.diagnosticsDone(problems: result.problems))
            onChanged?()
            next?()
        }
    }

    /// Copies the details for a bug report. Runs the diagnostics first if they have not run yet.
    @objc private func copyTapped() {
        guard report != nil else {
            runDiagnostics { [weak self] in self?.copyDetails() }
            return
        }
        copyDetails()
    }

    private func copyDetails() {
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        pasteboard.setString(detailsText, forType: .string)
        statusText = { Text.detailsCopied }
        render()
        announce(Text.detailsCopied)
        onChanged?()
    }

    /// App version, macOS, chip, port, paths (home folder as "~"), failure, diagnostics and log tail.
    var detailsText: String {
        let info = Bundle.main.infoDictionary ?? [:]
        let version = info["CFBundleShortVersionString"] as? String ?? "?"
        let build = info["CFBundleVersion"] as? String ?? "?"
        var lines = [
            Text.detailsHeader,
            "",
            "\(Text.detailsApp): Cloudfree \(version) (\(build))",
            "macOS: \(ProcessInfo.processInfo.operatingSystemVersionString)",
            "Chip: \(Self.chip ?? Text.unknown)",
            "Port: \(config.port)",
            "\(Text.repoLabel): \(config.repo.path)",
            "STUDIO_HOME: \(config.studioHome.path)",
            "",
            "\(Text.detailsFailure):",
            failure?.summary ?? "",
            "",
            "\(Text.diagnosticsTitle):",
            report?.text(port: config.port) ?? Text.detailsNoDiagnostics,
            "",
            "\(Text.detailsLog):",
            logTail.isEmpty ? Text.logEmpty : logTail,
        ]
        if lines.last == "" { lines.removeLast() }
        return Diagnostics.tildePath(lines.joined(separator: "\n")) + "\n"
    }

    private static var chip: String? {
        var size = 0
        guard sysctlbyname("machdep.cpu.brand_string", nil, &size, nil, 0) == 0, size > 0 else { return nil }
        var buffer = [CChar](repeating: 0, count: size)
        guard sysctlbyname("machdep.cpu.brand_string", &buffer, &size, nil, 0) == 0 else { return nil }
        return String(decoding: buffer.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
    }

    private func announce(_ text: String) {
        NSAccessibility.post(element: NSApp as Any, notification: .announcementRequested, userInfo: [
            .announcement: text,
            .priority: NSAccessibilityPriorityLevel.high.rawValue,
        ])
    }

    /// Tests only (CLOUDFREE_SNAPSHOT): the view as a PNG.
    func writeSnapshot(to path: String) {
        guard let rep = bitmapImageRepForCachingDisplay(in: bounds) else { return }
        cacheDisplay(in: bounds, to: rep)
        try? rep.representation(using: .png, properties: [:])?.write(to: URL(filePath: path))
    }
}

/// The log on the error page. Look Up by a tap with three fingers can search the web, see `StudioWebView`.
private final class LogTextView: NSTextView {
    override func quickLook(with event: NSEvent) {
        if !AppConfig.restricted { super.quickLook(with: event) }
    }
}
