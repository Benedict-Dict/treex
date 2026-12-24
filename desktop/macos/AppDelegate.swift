import AppKit
import WebKit

final class AppDelegate: NSObject, NSApplicationDelegate {
    private(set) var window: TreeWindow?
    private(set) var backend: Backend?
    private(set) var quitting = false
    var menuState = MenuState()

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.mainMenu = menu()
        let resources = Bundle.main.resourceURL!
        let web = resources.appendingPathComponent("web", isDirectory: true)
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        do {
            config.setURLSchemeHandler(try Assets(folder: web), forURLScheme: homeURL.scheme!)
        } catch {
            NSAlert(error: error).runModal()
            NSApp.terminate(nil)
            return
        }
        config.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "treex")
        let browser = WKWebView(frame: .zero, configuration: config)
        browser.navigationDelegate = self

        let frame = NSRect(x: 0, y: 0, width: 1240, height: 800)
        let window = TreeWindow(contentRect: frame, styleMask: [.titled, .closable, .miniaturizable, .resizable],
                              backing: .buffered, defer: false)
        window.title = "Treex"
        window.isReleasedWhenClosed = false
        window.contentMinSize = NSSize(width: 800, height: 540)
        window.contentView = browser
        window.collectionBehavior = [.fullScreenPrimary]
        if !window.setFrameUsingName("Treex.Main") { window.center() }
        window.setFrameAutosaveName("Treex.Main")
        self.window = window
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        do {
            let executable = resources.appendingPathComponent("backend/treex-backend")
            backend = try Backend(executable: executable, data: try dataDirectory(), root: argument("--root")) { [weak self] in
                guard let self else { return }
                if self.quitting {
                    NSApp.reply(toApplicationShouldTerminate: true)
                } else {
                    self.showFailure(self.local(
                        "Проверь, доступна ли папка данных и не открыта ли она в другом экземпляре Treex.",
                        "Check that the data folder is available and not open in another copy of Treex."))
                }
            }
            browser.load(URLRequest(url: homeURL))
        } catch {
            showFailure(error.localizedDescription)
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let backend, backend.isRunning else { return .terminateNow }
        quitting = true
        backend.stop()
        return .terminateLater
    }

    private func argument(_ name: String) -> String? {
        let args = CommandLine.arguments
        guard let index = args.firstIndex(of: name), index + 1 < args.count else { return nil }
        return args[index + 1]
    }

    private func dataDirectory() throws -> URL {
        if let path = argument("--data-dir") { return URL(fileURLWithPath: path, isDirectory: true) }
        let manager = FileManager.default
        let portable = Bundle.main.bundleURL.deletingLastPathComponent().appendingPathComponent("Treex Data", isDirectory: true)
        var directory: ObjCBool = false
        if manager.fileExists(atPath: portable.path, isDirectory: &directory), directory.boolValue,
           manager.isWritableFile(atPath: portable.path) { return portable }
        return try manager.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
            .appendingPathComponent("Treex", isDirectory: true)
    }

    func showFailure(_ detail: String) {
        guard let window, !quitting else { return }
        let alert = NSAlert()
        alert.messageText = local("Treex не удалось запустить", "Treex could not start")
        alert.informativeText = detail
        alert.addButton(withTitle: local("Закрыть", "Close"))
        alert.beginSheetModal(for: window) { _ in NSApp.terminate(nil) }
    }
}
