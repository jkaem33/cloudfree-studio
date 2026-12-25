import AppKit
@preconcurrency import UserNotifications
import WebKit

/// Web notifications → macOS notifications.
///
/// A WKWebView does not know the web API `Notification`. Studio uses it for "B-0042 is done" when the window
/// is not in front. A small script replaces `window.Notification` and passes permission requests and
/// notifications on to UNUserNotificationCenter; a click on the notification ends up at the page's `onclick`.
/// The page writes the title and text in its own language; only the fallback title is the brand name.
@MainActor
final class NotificationBridge: NSObject, WKScriptMessageHandlerWithReply, UNUserNotificationCenterDelegate {
    weak var webView: WKWebView?
    var onClick: ((String) -> Void)?

    override init() {
        super.init()
        UNUserNotificationCenter.current().delegate = self
    }

    func install(into controller: WKUserContentController) {
        controller.addScriptMessageHandler(self, contentWorld: .page, name: "cloudfreeNotify")
        controller.addUserScript(WKUserScript(source: Self.shim, injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) async -> (Any?, String?) {
        guard message.frameInfo.isMainFrame, let body = message.body as? [String: Any], let action = body["action"] as? String else { return (nil, "invalid") }
        let center = UNUserNotificationCenter.current()
        switch action {
        case "permission":
            return (Self.webPermission(await Self.authorizationStatus()), nil)
        case "request":
            _ = try? await center.requestAuthorization(options: [.alert, .sound])
            return (Self.webPermission(await Self.authorizationStatus()), nil)
        case "show":
            let content = UNMutableNotificationContent()
            content.title = body["title"] as? String ?? "Cloudfree Studio"
            content.body = body["body"] as? String ?? ""
            if body["silent"] as? Bool != true { content.sound = .default }
            let id = body["id"] as? String ?? UUID().uuidString
            content.userInfo = ["id": id]
            // the same tag replaces the older notification, as in a browser
            let identifier = (body["tag"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? id
            try? await center.add(UNNotificationRequest(identifier: identifier, content: content, trigger: nil))
            return (true, nil)
        case "close":
            if let tag = body["tag"] as? String {
                center.removeDeliveredNotifications(withIdentifiers: [tag])
            }
            return (true, nil)
        default:
            return (nil, "unknown")
        }
    }

    /// Only the status leaves the callback: UNNotificationSettings is not Sendable on older SDKs.
    /// `@Sendable` is needed: macOS calls back on its own queue. The SDK of Xcode 16 does not say so, the compiler
    /// then ties the closure to the main actor, and the app is stopped at its first notification query.
    private static func authorizationStatus() async -> UNAuthorizationStatus {
        await withCheckedContinuation { continuation in
            UNUserNotificationCenter.current().getNotificationSettings { @Sendable settings in
                continuation.resume(returning: settings.authorizationStatus)
            }
        }
    }

    private static func webPermission(_ status: UNAuthorizationStatus) -> String {
        switch status {
        case .authorized, .provisional, .ephemeral: return "granted"
        case .denied: return "denied"
        default: return "default"
        }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async
        -> UNNotificationPresentationOptions {
        [.banner, .sound, .list]
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        let id = response.notification.request.content.userInfo["id"] as? String ?? ""
        await MainActor.run { self.onClick?(id) }
    }

    /// Replaces `window.Notification` with a bridge to the app. Same shape as the web API:
    /// `Notification.permission`, `Notification.requestPermission()`, `new Notification(title, {body, tag})`,
    /// `onclick`, `close()`.
    private static let shim = #"""
    (() => {
      const post = (msg) => window.webkit.messageHandlers.cloudfreeNotify.postMessage(msg);
      const live = new Map();
      let permission = 'default';
      post({ action: 'permission' }).then((p) => { permission = p; }).catch(() => {});
      class CloudfreeNotification extends EventTarget {
        constructor(title, options = {}) {
          super();
          this.title = String(title);
          this.body = options.body ? String(options.body) : '';
          this.tag = options.tag ? String(options.tag) : '';
          this.onclick = null;
          this._id = (crypto.randomUUID && crypto.randomUUID()) || String(Date.now() + Math.random());
          live.set(this._id, this);
          if (permission === 'granted') {
            post({ action: 'show', id: this._id, title: this.title, body: this.body, tag: this.tag, silent: !!options.silent }).catch(() => {});
          }
        }
        close() { live.delete(this._id); if (this.tag) post({ action: 'close', tag: this.tag }).catch(() => {}); }
        static get permission() { return permission; }
        static async requestPermission(callback) {
          try { permission = await post({ action: 'request' }); } catch (_) {}
          if (typeof callback === 'function') callback(permission);
          return permission;
        }
      }
      window.__cloudfreeNotificationClick = (id) => {
        const n = live.get(id);
        if (!n) return;
        const ev = new Event('click');
        n.dispatchEvent(ev);
        if (typeof n.onclick === 'function') n.onclick(ev);
      };
      Object.defineProperty(window, 'Notification', { value: CloudfreeNotification, configurable: true, writable: true });
    })();
    """#
}
