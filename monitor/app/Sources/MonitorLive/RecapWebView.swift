// WKWebView wrapper for the Recap window with a `recapShare` bridge and external-link routing.
//
// Excluded from coverage as a real-host seam: AppKit, SwiftUI, and WebKit only.
import AppKit
import Foundation
import SwiftUI
import UniformTypeIdentifiers
import WebKit

/// WKWebView wrapper with a `recapShare` bridge for native clipboard copy and PNG save.
struct RecapWebView: NSViewRepresentable {
  let html: String
  let nonce: Int
  let onError: @MainActor (String) -> Void

  func makeCoordinator() -> Coordinator { Coordinator(onError: onError) }

  func makeNSView(context: Context) -> WKWebView {
    let config = WKWebViewConfiguration()
    config.userContentController.add(context.coordinator, name: "recapShare")
    let webView = WKWebView(frame: .zero, configuration: config)
    webView.navigationDelegate = context.coordinator
    webView.uiDelegate = context.coordinator
    webView.setValue(false, forKey: "drawsBackground")
    return webView
  }

  func updateNSView(_ webView: WKWebView, context: Context) {
    context.coordinator.onError = onError
    if context.coordinator.lastNonce != nonce {
      context.coordinator.lastNonce = nonce
      webView.loadHTMLString(html, baseURL: nil)
    }
  }

  static func dismantleNSView(_ webView: WKWebView, coordinator: Coordinator) {
    webView.configuration.userContentController.removeScriptMessageHandler(forName: "recapShare")
  }

  @MainActor
  final class Coordinator: NSObject, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate {
    private static let pngPrefix = "data:image/png;base64,"
    private static let maxBase64Bytes = 16 * 1024 * 1024
    var lastNonce = -1
    var onError: @MainActor (String) -> Void

    init(onError: @escaping @MainActor (String) -> Void) {
      self.onError = onError
    }

    func webView(
      _ webView: WKWebView,
      decidePolicyFor navigationAction: WKNavigationAction,
      decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void
    ) {
      guard let targetURL = navigationAction.request.url else {
        decisionHandler(.allow)
        return
      }
      if targetURL.absoluteString == "about:blank" {
        decisionHandler(.allow)
        return
      }
      if Self.isWebURL(targetURL) {
        NSWorkspace.shared.open(targetURL)
      }
      decisionHandler(.cancel)
    }

    func webView(
      _ webView: WKWebView,
      createWebViewWith configuration: WKWebViewConfiguration,
      for navigationAction: WKNavigationAction,
      windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
      if let targetURL = navigationAction.request.url, Self.isWebURL(targetURL) {
        NSWorkspace.shared.open(targetURL)
      }
      return nil
    }

    private static func isWebURL(_ url: URL) -> Bool {
      guard let scheme = url.scheme?.lowercased() else { return false }
      return scheme == "http" || scheme == "https"
    }

    func userContentController(
      _ userContentController: WKUserContentController, didReceive message: WKScriptMessage
    ) {
      guard message.frameInfo.isMainFrame,
        let body = message.body as? [String: Any],
        let action = body["action"] as? String
      else { return }
      if action == "copy", let text = body["text"] as? String {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
      } else if action == "savePng",
        let rawName = body["filename"] as? String,
        let dataUrl = body["dataUrl"] as? String,
        dataUrl.hasPrefix(Self.pngPrefix)
      {
        let base64 = String(dataUrl.dropFirst(Self.pngPrefix.count))
        guard base64.utf8.count <= Self.maxBase64Bytes else {
          onError("PNG export exceeds the 16 MiB size limit.")
          return
        }
        guard let data = Data(base64Encoded: base64) else {
          onError("Could not decode PNG image data.")
          return
        }
        let safe = URL(fileURLWithPath: rawName).lastPathComponent
        let filename =
          (safe.isEmpty || safe == "." || safe == ".." || safe == "/")
          ? "listensmith-recap.png" : safe
        let panel = NSSavePanel()
        panel.nameFieldStringValue = filename
        panel.allowedContentTypes = [.png]
        let saveHandler: @MainActor (NSApplication.ModalResponse) -> Void = { [onError] choice in
          guard choice == .OK, let url = panel.url else { return }
          do {
            try data.write(to: url, options: .atomic)
          } catch {
            onError("Could not save PNG: \(error.localizedDescription)")
          }
        }
        if let window = message.webView?.window {
          panel.beginSheetModal(for: window, completionHandler: saveHandler)
        } else {
          saveHandler(panel.runModal())
        }
      }
    }
  }
}
