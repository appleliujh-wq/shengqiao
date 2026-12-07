import SwiftUI
import WebKit

@main
struct ShengqiaoApp: App {
    var body: some Scene {
        WindowGroup { PhoneView() }
    }
}

struct PhoneView: UIViewRepresentable {
    final class Coordinator: NSObject, WKUIDelegate, WKNavigationDelegate {
        var startURL: URL?
        func webViewWebContentProcessDidTerminate(_ view: WKWebView) {
            if let url = startURL { view.load(URLRequest(url: url)) }
        }
        func webView(_ view: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = action.request.url, url.scheme == "http", url.host == "127.0.0.1", url.port == startURL?.port else {
                decisionHandler(.cancel)
                return
            }
            decisionHandler(.allow)
        }
        func webView(_ view: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType, decisionHandler: @escaping (WKPermissionDecision) -> Void) {
            let local = origin.host == "127.0.0.1" && origin.port == startURL?.port && frame.isMainFrame
            decisionHandler(local ? .grant : .deny)
        }
    }
    func makeCoordinator() -> Coordinator { Coordinator() }
    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = []
        config.websiteDataStore = .nonPersistent()
        let view = WKWebView(frame: .zero, configuration: config)
        view.uiDelegate = context.coordinator
        view.navigationDelegate = context.coordinator
        do {
            var dir = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask, appropriateFor: nil, create: true)
            dir.appendPathComponent("TestDevice", isDirectory: true)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try dir.setResourceValues(values)
            guard let addr = dir.path.withCString({ StartBridge(UnsafeMutablePointer(mutating: $0)) }) else { throw CocoaError(.fileReadUnknown) }
            defer { free(addr) }
            guard let url = URL(string: String(cString: addr)) else { throw CocoaError(.fileReadCorruptFile) }
            context.coordinator.startURL = url
            view.load(URLRequest(url: url))
        } catch {
            view.navigationDelegate = nil
            view.loadHTMLString("<h2>声桥无法打开本机测试号存储，请重新启动。</h2>", baseURL: nil)
        }
        return view
    }
    func updateUIView(_ view: WKWebView, context: Context) {}
}

