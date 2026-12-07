import SwiftUI
import WebKit
import Security

private enum ServiceKeyAction: Sendable {
    case read, save(String), delete

    init?(_ body: Any) {
        guard let values = body as? [String: String] else { return nil }
        switch values["action"] {
        case "read": self = .read
        case "save":
            guard let key = values["key"], !key.isEmpty, key.utf8.count <= 4096 else { return nil }
            self = .save(key)
        case "delete": self = .delete
        default: return nil
        }
    }

    func perform() -> (key: String?, status: OSStatus) {
        let item: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "org.shengqiao.volcengine",
            kSecAttrAccount as String: "simultaneous-interpretation",
            kSecAttrSynchronizable as String: false
        ]
        switch self {
        case .read:
            var query = item
            query[kSecReturnData as String] = true
            query[kSecMatchLimit as String] = kSecMatchLimitOne
            var value: CFTypeRef?
            let status = SecItemCopyMatching(query as CFDictionary, &value)
            if status == errSecItemNotFound { return ("", errSecSuccess) }
            guard status == errSecSuccess else { return (nil, status) }
            guard let bytes = value as? Data, let key = String(data: bytes, encoding: .utf8) else {
                return (nil, errSecDecode)
            }
            return (key, errSecSuccess)
        case .save(let key):
            let data = Data(key.utf8)
            let changes = [kSecValueData as String: data]
            let status = SecItemUpdate(item as CFDictionary, changes as CFDictionary)
            if status != errSecItemNotFound { return (nil, status) }
            var newItem = item
            newItem[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            newItem[kSecValueData as String] = data
            return (nil, SecItemAdd(newItem as CFDictionary, nil))
        case .delete:
            let status = SecItemDelete(item as CFDictionary)
            return (nil, status == errSecItemNotFound ? errSecSuccess : status)
        }
    }
}

@main
struct ShengqiaoApp: App {
    var body: some Scene {
        WindowGroup { PhoneView() }
    }
}

struct PhoneView: UIViewRepresentable {
    final class Coordinator: NSObject, WKUIDelegate, WKNavigationDelegate, WKScriptMessageHandlerWithReply {
        var startURL: URL?
        private let keyQueue = DispatchQueue(label: "org.shengqiao.keychain")
        func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage,
                                   replyHandler: @escaping @MainActor @Sendable (Any?, String?) -> Void) {
            let frame = message.frameInfo
            let origin = frame.securityOrigin
            guard let port = startURL?.port, frame.isMainFrame,
                  origin.protocol == "http", origin.host == "127.0.0.1", origin.port == port,
                  let url = frame.request.url, url.scheme == "http", url.host == origin.host,
                  url.port == port, url.path == "/", message.name == "shengqiaoKey",
                  let action = ServiceKeyAction(message.body) else {
                replyHandler(nil, "无法处理钥匙串请求。")
                return
            }
            keyQueue.async {
                let (key, status) = action.perform()
                DispatchQueue.main.async {
                    if status == errSecInteractionNotAllowed {
                        replyHandler(nil, "请解锁 iPhone 后再试。")
                    } else if status != errSecSuccess {
                        replyHandler(nil, "iPhone 钥匙串操作失败，请重试。")
                    } else if let key {
                        replyHandler(key, nil)
                    } else {
                        replyHandler(true, nil)
                    }
                }
            }
        }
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
        if let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String,
           let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String {
            config.applicationNameForUserAgent = "ShengqiaoIOS/\(version)-\(build)"
        }
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = []
        config.websiteDataStore = .nonPersistent()
        config.userContentController.addScriptMessageHandler(context.coordinator, contentWorld: .page, name: "shengqiaoKey")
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

