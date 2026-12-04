// Kikitori: a native window around the local Kikitori web app (http://localhost:8097).
// Starts the server if it isn't running (the server keeps running after the app quits so
// queued episodes keep processing).
import Cocoa
import WebKit

let port = 8097
let home = URL(string: "http://localhost:\(port)/")!

func projectDir() -> String {
    if let p = Bundle.main.object(forInfoDictionaryKey: "StudyProjectDir") as? String { return p }
    return NSHomeDirectory() + "/Documents/workspace/kikitori"
}

func serverUp() -> Bool {
    var req = URLRequest(url: URL(string: "http://localhost:\(port)/api/ping")!)
    req.timeoutInterval = 0.5
    let sem = DispatchSemaphore(value: 0)
    var ok = false
    URLSession.shared.dataTask(with: req) { _, resp, _ in
        ok = (resp as? HTTPURLResponse)?.statusCode == 200
        sem.signal()
    }.resume()
    _ = sem.wait(timeout: .now() + 1)
    return ok
}

func startServer() {
    let dir = projectDir()
    let logDir = dir + "/logs"
    try? FileManager.default.createDirectory(atPath: logDir, withIntermediateDirectories: true)
    let p = Process()
    p.executableURL = URL(fileURLWithPath: "/bin/zsh")
    // nohup + & so the server outlives the app (processing jobs keep going)
    // the start and the exit status go in logs/server.log, so a server that fails to come up leaves a trace.
    // Apps don't get your shell's PATH, so look for uv where its installers put it (Homebrew, the uv installer, cargo).
    let stamp = "$(date '+%Y-%m-%d %H:%M:%S')"
    let path = "$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.cargo/bin"
    p.arguments = ["-c", "cd '\(dir)' && export PATH=\"\(path)\" && { echo \"\(stamp) [app] starting server\"; nohup uv run python -m kikitori.server --port \(port); rc=$?; echo \"\(stamp) [app] server stopped (exit $rc)\"; } >> logs/server.log 2>&1 &"]
    try? p.run()
    p.waitUntilExit()
}

// App events (full screen, minimize, web view crashes) go to the server's event log (logs/server.log)
// next to the player's own events.
func logEvent(_ detail: String) {
    var req = URLRequest(url: URL(string: "http://localhost:\(port)/api/log")!)
    req.httpMethod = "POST"
    req.setValue("application/json", forHTTPHeaderField: "Content-Type")
    req.httpBody = try? JSONSerialization.data(withJSONObject: [
        "src": "app", "ev": detail, "at": Date().timeIntervalSince1970 * 1000])
    URLSession.shared.dataTask(with: req).resume()
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate,
                         WKScriptMessageHandler {
    var window: NSWindow!
    var web: WKWebView!
    var minimizeAfterFullScreen = false
    var fullscreenObserver: NSKeyValueObservation?
    var lastServerStart = Date.distantPast
    var failedLoads = 0

    func applicationDidFinishLaunching(_ note: Notification) {
        buildMenu()
        let cfg = WKWebViewConfiguration()
        cfg.mediaTypesRequiringUserActionForPlayback = []
        cfg.preferences.isElementFullscreenEnabled = true
        cfg.applicationNameForUserAgent = "KikitoriApp/1.0"
        cfg.preferences.setValue(true, forKey: "developerExtrasEnabled")
        // the page asks for full screen through this (window.webkit.messageHandlers.kikitori)
        cfg.userContentController.add(self, name: "kikitori")
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")  // no white flash before the page paints

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1280, height: 800),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "Kikitori"
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.backgroundColor = NSColor(red: 0.05, green: 0.06, blue: 0.08, alpha: 1)
        window.minSize = NSSize(width: 720, height: 480)
        window.contentView = web
        window.center()
        window.setFrameAutosaveName("KikitoriMain")
        window.collectionBehavior = [.fullScreenPrimary]
        window.delegate = self
        window.makeKeyAndOrderFront(nil)

        // The player's full screen (F) moves the web view into WebKit's own full-screen window.
        fullscreenObserver = web.observe(\.fullscreenState) { [weak self] web, _ in
            DispatchQueue.main.async {
                guard let self else { return }
                switch web.fullscreenState {
                case .inFullscreen: logEvent("player full screen on")
                case .notInFullscreen: logEvent("player full screen off")
                default: return
                }
                self.continueMinimize()
            }
        }

        showStatus("Starting Kikitori…")
        connect()
    }

    // Load the app once the server answers, starting the server if it's down (again every 15s while it stays down).
    func connect() {
        DispatchQueue.global().async {
            if !serverUp() {
                var start = false
                DispatchQueue.main.sync {
                    start = Date().timeIntervalSince(self.lastServerStart) > 15
                    if start { self.lastServerStart = Date() }
                }
                if start { startServer() }
                for _ in 0..<40 { if serverUp() { break }; Thread.sleep(forTimeInterval: 0.25) }
            }
            DispatchQueue.main.async { self.web.load(URLRequest(url: home)) }
        }
    }

    // Shown instead of an empty window while the server isn't answering.
    func showStatus(_ text: String) {
        web.loadHTMLString("<html><body style='margin:0;height:100vh;display:grid;place-items:center;" +
            "background:#0d0f14;color:#9aa3b5;font:15px -apple-system,sans-serif;text-align:center'>\(text)</body></html>",
            baseURL: nil)
    }

    // The page's full-screen button and F key use the window's own full screen in the app.
    func userContentController(_ uc: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.body as? String == "toggleFullScreen" { window.toggleFullScreen(nil) }
    }

    func tellPageFullScreen() {
        web.evaluateJavaScript("window.Player && Player.setAppFullscreen(\(window.styleMask.contains(.fullScreen)))")
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }

    // Links that leave the app (Jisho, etc.) open in the default browser.
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = action.request.url, url.host != "localhost", url.scheme?.hasPrefix("http") == true {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if webView.url?.host == "localhost" { failedLoads = 0; tellPageFullScreen() }
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { retry() }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { retry() }
    func retry() {
        failedLoads += 1
        if failedLoads == 6 {
            showStatus("Can't reach the Kikitori server yet; still trying.<br><br>Details: logs/server.log in the project folder")
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { self.connect() }
    }

    // A crashed web content process leaves a blank, dead window: note it and reload.
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        logEvent("web view process ended unexpectedly; reloading")
        webView.reload()
    }

    // ⌘M: macOS won't minimize a full-screen window, so leave full screen first, then minimize.
    // Either full screen can be on: the player's (F) or the window's (⌃⌘F / green button).
    @objc func minimize() {
        logEvent("⌘M")
        minimizeAfterFullScreen = true
        continueMinimize()
    }

    func continueMinimize() {
        guard minimizeAfterFullScreen else { return }
        switch web.fullscreenState {
        case .inFullscreen: web.evaluateJavaScript("document.exitFullscreen()"); return
        case .enteringFullscreen, .exitingFullscreen: return  // fullscreenState fires again when it settles
        default: break
        }
        if window.styleMask.contains(.fullScreen) {
            window.toggleFullScreen(nil)  // windowDidExitFullScreen continues
            return
        }
        minimizeAfterFullScreen = false
        // after a full-screen exit, let the Space switch finish or the minimize is ignored
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) { self.window.miniaturize(nil) }
    }

    func windowDidEnterFullScreen(_ n: Notification) { logEvent("window full screen on"); tellPageFullScreen() }
    func windowDidExitFullScreen(_ n: Notification) {
        logEvent("window full screen off"); tellPageFullScreen(); continueMinimize()
    }
    func windowDidMiniaturize(_ n: Notification) { logEvent("minimized") }
    func windowDidDeminiaturize(_ n: Notification) { logEvent("restored from Dock") }

    @objc func reload() { web.reload() }
    @objc func goHome() { web.load(URLRequest(url: home)) }

    func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem(); main.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "About Kikitori", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "Hide Kikitori", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "Quit Kikitori", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        let editItem = NSMenuItem(); main.addItem(editItem)
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit

        let viewItem = NSMenuItem(); main.addItem(viewItem)
        let view = NSMenu(title: "View")
        view.addItem(withTitle: "Library", action: #selector(goHome), keyEquivalent: "l")
        view.addItem(withTitle: "Reload", action: #selector(reload), keyEquivalent: "r")
        let fs = view.addItem(withTitle: "Enter Full Screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        fs.keyEquivalentModifierMask = [.control, .command]
        viewItem.submenu = view

        let winItem = NSMenuItem(); main.addItem(winItem)
        let win = NSMenu(title: "Window")
        win.addItem(withTitle: "Minimize", action: #selector(minimize), keyEquivalent: "m")
        win.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        NSApp.mainMenu = main
        NSApp.windowsMenu = win
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
