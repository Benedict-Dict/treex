import Foundation

final class Backend {
    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let writes = DispatchQueue(label: "app.treex.backend.writes")
    // Accessed only on the main thread.
    private var pending: [Int: (Any?, String?) -> Void] = [:]
    private var lastID = 0

    var isRunning: Bool { process.isRunning }

    init(executable: URL, data: URL, root: String?, onExit: @escaping () -> Void) throws {
        process.executableURL = executable
        process.arguments = ["--data-dir", data.path, "--groups-helper", Bundle.main.executableURL!.path]
            + (root.map { ["--root", $0] } ?? [])
        process.standardInput = input
        process.standardOutput = output
        process.terminationHandler = { _ in DispatchQueue.main.async(execute: onExit) }
        try process.run()
        let replies = output.fileHandleForReading
        Thread.detachNewThread { [weak self] in
            Backend.readReplies(from: replies) { response in
                DispatchQueue.main.async { self?.receive(response) }
            }
            DispatchQueue.main.async { self?.failPending() }
        }
    }

    func send(_ request: Any, reply: @escaping (Any?, String?) -> Void) {
        lastID += 1
        let id = lastID
        guard var numbered = request as? [String: Any] else {
            reply(nil, "Invalid Treex request.")
            return
        }
        numbered["id"] = id
        guard JSONSerialization.isValidJSONObject(numbered),
              var line = try? JSONSerialization.data(withJSONObject: numbered), line.count <= 65_536 else {
            reply(nil, "Invalid Treex request.")
            return
        }
        line.append(10)
        let message = line
        pending[id] = reply
        writes.async {
            do {
                try self.input.fileHandleForWriting.write(contentsOf: message)
            } catch {
                DispatchQueue.main.async { self.pending.removeValue(forKey: id)?(nil, Backend.noReply) }
            }
        }
    }

    private static let noReply = "Could not get a reply from Treex."

    private func receive(_ response: [String: Any]) {
        guard let id = response["id"] as? Int else { return }
        pending.removeValue(forKey: id)?(response, nil)
    }

    private func failPending() {
        let replies = pending.values
        pending = [:]
        replies.forEach { $0(nil, Backend.noReply) }
    }

    private static func readReplies(from handle: FileHandle, receive: ([String: Any]) -> Void) {
        var buffer = Data()
        while true {
            let bytes = handle.availableData
            guard !bytes.isEmpty else { return }
            buffer.append(bytes)
            while let end = buffer.firstIndex(of: 10) {
                let line = buffer[..<end]
                if let response = try? JSONSerialization.jsonObject(with: line) as? [String: Any] { receive(response) }
                buffer.removeSubrange(...end)
            }
        }
    }

    func stop() {
        writes.async { try? self.input.fileHandleForWriting.close() }
    }
}
