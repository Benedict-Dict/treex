import WebKit

let homeURL = URL(string: "treex://app/")!

final class Assets: NSObject, WKURLSchemeHandler {
    private struct Resource: Decodable {
        let file: String
        let mime: String
    }

    private let folder: URL
    private let files: [String: Resource]

    init(folder: URL) throws {
        self.folder = folder
        let data = try Data(contentsOf: folder.appendingPathComponent("manifest.json"))
        files = try JSONDecoder().decode([String: Resource].self, from: data)
        guard files["/"] != nil, files.values.allSatisfy({ resource in
            resource.file.split(separator: "/", omittingEmptySubsequences: false)
                .allSatisfy { !$0.isEmpty && $0 != "." && $0 != ".." }
        }) else { throw CocoaError(.fileReadCorruptFile) }
        super.init()
    }

    func webView(_ webView: WKWebView, start task: any WKURLSchemeTask) {
        guard let url = task.request.url, url.host == homeURL.host, task.request.httpMethod == "GET",
              let resource = files[url.path],
              let body = try? Data(contentsOf: folder.appendingPathComponent(resource.file)),
              let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: [
                  "Content-Type": "\(resource.mime); charset=utf-8",
                  "Access-Control-Allow-Origin": "*",
                  "Content-Security-Policy": "default-src 'self' treex:; connect-src 'none'; object-src 'none'; frame-src 'none'",
              ]) else {
            task.didFailWithError(URLError(.resourceUnavailable))
            return
        }
        task.didReceive(response)
        task.didReceive(body)
        task.didFinish()
    }

    func webView(_ webView: WKWebView, stop task: any WKURLSchemeTask) {}
}
