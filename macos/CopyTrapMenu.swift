import AppKit
import Foundation

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem!
    private var statusMenuItem: NSMenuItem!
    private var copyJoinMenuItem: NSMenuItem!
    private var serverProcess: Process?
    private var studentOrigin: String = ""
    private var openedInitial = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let btn = statusItem.button {
            if let img = NSImage(systemSymbolName: "shield.lefthalf.filled", accessibilityDescription: "CopyTrap") {
                img.isTemplate = true
                btn.image = img
                btn.title = " CopyTrap"
            } else {
                btn.title = "CT · CopyTrap"
            }
        }

        let menu = NSMenu()
        statusMenuItem = NSMenuItem(title: "Starting CopyTrap Classroom…", action: nil, keyEquivalent: "")
        statusMenuItem.isEnabled = false
        menu.addItem(statusMenuItem)
        menu.addItem(.separator())

        menu.addItem(makeItem("Open Teacher Library", action: #selector(openLibrary), key: "o"))
        menu.addItem(makeItem("Open Projector Join Screen", action: #selector(openProjector), key: "p"))
        menu.addItem(makeItem("Open Teacher Dashboard", action: #selector(openDashboard), key: "d"))
        menu.addItem(makeItem("Open Canvas & LTI Hub", action: #selector(openCanvas), key: "l"))
        menu.addItem(.separator())

        copyJoinMenuItem = makeItem("Copy Student Join Link", action: #selector(copyStudentJoin), key: "c")
        menu.addItem(copyJoinMenuItem)
        menu.addItem(makeItem("Restart Classroom Server", action: #selector(restartServer), key: "r"))
        menu.addItem(.separator())
        menu.addItem(makeItem("Quit CopyTrap Classroom", action: #selector(quitApp), key: "q"))

        statusItem.menu = menu
        startServer()

        // Stop the server on SIGTERM too (force quit, logout), not only via the Quit menu.
        signal(SIGTERM, SIG_IGN)
        let term = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        term.setEventHandler { [weak self] in
            self?.stopServer()
            exit(0)
        }
        term.resume()
        termSource = term
    }

    private var termSource: DispatchSourceSignal?

    func applicationWillTerminate(_ notification: Notification) {
        stopServer()
    }

    private func makeItem(_ title: String, action: Selector, key: String) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.target = self
        return item
    }

    private func locateProjectRoot() -> URL? {
        let fm = FileManager.default
        if let resURL = Bundle.main.resourceURL {
            if fm.fileExists(atPath: resURL.appendingPathComponent("server.py").path) {
                return resURL
            }
        }
        var dir = Bundle.main.bundleURL.deletingLastPathComponent()
        for _ in 0..<4 {
            if fm.fileExists(atPath: dir.appendingPathComponent("server.py").path) {
                return dir
            }
            dir = dir.deletingLastPathComponent()
        }
        return nil
    }

    private func locatePython() -> String {
        let candidates = ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]
        let fm = FileManager.default
        for path in candidates where fm.isExecutableFile(atPath: path) {
            return path
        }
        return "/usr/bin/env"
    }

    private func startServer() {
        guard let root = locateProjectRoot() else {
            statusMenuItem.title = "Error: server.py not found"
            return
        }

        let py = locatePython()
        let proc = Process()
        if root == Bundle.main.resourceURL {
            var environment = ProcessInfo.processInfo.environment
            environment["COPYTRAP_BUNDLED"] = "1"
            proc.environment = environment
        }
        proc.currentDirectoryURL = root
        proc.executableURL = URL(fileURLWithPath: py)
        proc.arguments = py.hasSuffix("/env")
            ? ["python3", "-u", "server.py", "--classroom"]
            : ["-u", "server.py", "--classroom"]

        let pipe = Pipe()
        proc.standardOutput = pipe
        proc.standardError = pipe

        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else { return }
            for line in text.split(separator: "\n") {
                if line.hasPrefix("Student address:") {
                    let addr = line.replacingOccurrences(of: "Student address:", with: "").trimmingCharacters(in: .whitespaces)
                    DispatchQueue.main.async {
                        self?.studentOrigin = addr
                        self?.statusMenuItem.title = "Classroom Live · " + addr
                    }
                } else if line.hasPrefix("CopyTrap") && line.contains("http://") {
                    DispatchQueue.main.async {
                        guard let self else { return }
                        if !self.openedInitial {
                            self.openedInitial = true
                            self.openURL("http://127.0.0.1:7410/")
                        }
                    }
                }
            }
        }

        proc.terminationHandler = { [weak self] p in
            DispatchQueue.main.async {
                if self?.serverProcess === p {
                    self?.statusMenuItem.title = "Server stopped (code \(p.terminationStatus))"
                    self?.serverProcess = nil
                }
            }
        }

        do {
            try proc.run()
            serverProcess = proc
            statusMenuItem.title = "Starting server on port 7410…"
            DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) { [weak self] in
                guard let self else { return }
                if !self.openedInitial && self.serverProcess != nil {
                    self.openedInitial = true
                    self.openURL("http://127.0.0.1:7410/")
                }
            }
        } catch {
            statusMenuItem.title = "Failed to start: \(error.localizedDescription)"
        }
    }

    private func stopServer() {
        if let p = serverProcess, p.isRunning {
            p.terminate()
            p.waitUntilExit()
        }
        serverProcess = nil
    }

    private func openURL(_ raw: String) {
        if let u = URL(string: raw) {
            NSWorkspace.shared.open(u)
        }
    }

    @objc private func openLibrary() { openURL("http://127.0.0.1:7410/") }
    @objc private func openProjector() { openURL("http://127.0.0.1:7410/projector.html?quiz=demo") }
    @objc private func openDashboard() { openURL("http://127.0.0.1:7410/teacher.html?quiz=demo") }
    @objc private func openCanvas() { openURL("http://127.0.0.1:7410/canvas.html") }

    @objc private func copyStudentJoin() {
        let base = studentOrigin.isEmpty ? "http://127.0.0.1:7411" : studentOrigin
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(base + "/join", forType: .string)
    }

    @objc private func restartServer() {
        stopServer()
        openedInitial = false
        startServer()
    }

    @objc private func quitApp() {
        stopServer()
        NSApp.terminate(nil)
    }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    let delegate = AppDelegate()
    app.delegate = delegate
    app.run()
}
