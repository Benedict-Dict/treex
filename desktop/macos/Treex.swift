import AppKit

@main
enum Treex {
    static func main() {
        signal(SIGPIPE, SIG_IGN)
        let args = CommandLine.arguments
        if args.count == 3, args[1] == "--treex-volume-format" {
            let url = URL(fileURLWithPath: args[2], isDirectory: true)
            if let values = try? url.resourceValues(forKeys: [.volumeLocalizedFormatDescriptionKey]),
               let format = values.volumeLocalizedFormatDescription { print(format) }
            return
        }
        if args.count >= 4, args[1] == "--treex-package-facts" {
            printPackageFacts(identifier: args[2], paths: args.dropFirst(3))
            return
        }
        if args.count == 3, args[1] == "--treex-app-groups" {
            printAppGroups(at: args[2])
            return
        }
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        withExtendedLifetime(delegate) { app.run() }
    }
}
