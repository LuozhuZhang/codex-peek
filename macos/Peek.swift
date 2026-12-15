import AppKit
import WebKit

final class ActivityWindow: NSObject, NSApplicationDelegate, WKNavigationDelegate, NSWindowDelegate,
  WKScriptMessageHandler
{
  let window = NSWindow(
    contentRect: .zero, styleMask: [.titled, .closable, .resizable, .miniaturizable],
    backing: .buffered, defer: false)
  let web = WKWebView()
  var worker: Process?
  var input: Pipe?

  func userContentController(
    _ controller: WKUserContentController, didReceive message: WKScriptMessage
  ) {
    guard let id = message.body as? String, UUID(uuidString: id) != nil else { return }
    try? input?.fileHandleForWriting.write(contentsOf: Data((id + "\n").utf8))
  }
  var quitting = false

  func applicationDidFinishLaunching(_ notification: Notification) {
    let visible = NSScreen.main!.visibleFrame
    let width: CGFloat = 366
    window.setFrame(
      NSRect(x: visible.maxX - width, y: visible.minY, width: width, height: visible.height),
      display: false)
    window.minSize = NSSize(width: 310, height: 350)
    window.title = "Codex Peek"
    window.titleVisibility = .hidden
    window.titlebarAppearsTransparent = true
    window.isReleasedWhenClosed = false
    window.delegate = self
    window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
    web.navigationDelegate = self
    web.configuration.userContentController.add(self, name: "describe")
    window.contentView = web
    let url = Bundle.main.url(
      forResource: "panel", withExtension: "html", subdirectory: "plugins/peek")!
    web.loadFileURL(url, allowingReadAccessTo: url)
    window.makeKeyAndOrderFront(nil)
    NSWorkspace.shared.notificationCenter.addObserver(
      self, selector: #selector(setLevel), name: NSWorkspace.didActivateApplicationNotification,
      object: nil)
    setLevel()
  }

  @objc func setLevel() {
    let front = NSWorkspace.shared.frontmostApplication
    window.level =
      (front?.bundleIdentifier == "com.openai.codex" || front?.processIdentifier == getpid())
      ? .floating : .normal
  }

  func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool
  {
    window.makeKeyAndOrderFront(nil)
    return true
  }

  func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
    startReader()
  }

  func startReader() {
    guard !quitting && worker == nil else { return }
    let task = Process()
    task.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
    task.arguments = [
      "-I", "-B",
      Bundle.main.path(forResource: "activity", ofType: "py", inDirectory: "plugins/peek")!,
      "--stream",
    ]
    let pipe = Pipe()
    task.standardOutput = pipe
    input = Pipe()
    task.standardInput = input
    do { try task.run() } catch {
      web.evaluateJavaScript("receiveActivity({error:'Cannot launch the local reader.'})")
      return
    }
    worker = task
    DispatchQueue.global(qos: .utility).async {
      let input = pipe.fileHandleForReading
      var pending = Data()
      while true {
        let data = input.availableData
        if data.isEmpty { break }
        pending.append(data)
        while let end = pending.firstIndex(of: 10) {
          let raw = String(decoding: pending[..<end], as: UTF8.self)
          pending.removeSubrange(...end)
          DispatchQueue.main.async {
            self.web.callAsyncJavaScript(
              "window.receiveActivity(JSON.parse(raw))", arguments: ["raw": raw], in: nil,
              in: .page, completionHandler: nil)
          }
        }
      }
      DispatchQueue.main.async {
        guard !self.quitting else { return }
        self.input = nil
        self.worker = nil
        self.web.evaluateJavaScript("receiveActivity({error:'Reader disconnected. Retrying…'})")
        DispatchQueue.main.asyncAfter(deadline: .now() + 4) { self.startReader() }
      }
    }
  }
  func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
    worker?.terminate()
    web.reload()
  }
  func windowWillClose(_ notification: Notification) { NSApp.terminate(nil) }
  func applicationWillTerminate(_ notification: Notification) {
    quitting = true
    if worker?.isRunning == true { worker?.terminate() }
  }
}

let app = NSApplication.shared
let delegate = ActivityWindow()
app.delegate = delegate
app.setActivationPolicy(.accessory)
let menu = NSMenu()
let main = NSMenuItem()
menu.addItem(main)
main.submenu = NSMenu()
main.submenu!.addItem(
  withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
main.submenu!.addItem(
  withTitle: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
app.mainMenu = menu
app.run()
