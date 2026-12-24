import AppKit
import WebKit

extension AppDelegate: WKScriptMessageHandlerWithReply, WKNavigationDelegate {
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage,
                               replyHandler: @escaping (Any?, String?) -> Void) {
        guard message.frameInfo.isMainFrame, message.webView?.url == homeURL, let backend, !quitting else {
            replyHandler(nil, "The request is not allowed.")
            return
        }
        if let request = message.body as? [String: Any], request["target"] as? String == "/window",
           request["method"] as? String == "PUT", let state = request["state"] as? [String: Any] {
            updateWindow(state)
            replyHandler(["status": 200], nil)
            return
        }
        if let request = message.body as? [String: Any], request["target"] as? String == "/clipboard",
           request["method"] as? String == "PUT", let text = request["text"] as? String {
            let clipboard = NSPasteboard.general
            clipboard.clearContents()
            let status = clipboard.setString(text, forType: .string) ? 200 : 503
            replyHandler(["status": status], nil)
            return
        }
        backend.send(message.body, reply: replyHandler)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(navigationAction.targetFrame?.isMainFrame == true && navigationAction.request.url == homeURL
                        ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        showFailure(error.localizedDescription)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if !quitting { webView.reload() }
    }
}
