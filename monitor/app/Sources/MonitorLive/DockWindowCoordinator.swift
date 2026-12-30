// Shared Dock-window coordinator and native WKWebView window for Listensmith Live.
//
// Opening any registered Dock window promotes Monitor to a regular Dock app
// (`NSApp.setActivationPolicy(.regular)`) so it appears in the Dock and Cmd-Tab;
// closing the last open Dock window returns Monitor to menu-bar-only (`.accessory`).
//
// Excluded from coverage as a real-host seam: AppKit, SwiftUI, and WebKit only.
import AppKit
import Foundation
import MonitorCore
import SwiftUI
import WebKit

/// Tracks open Dock-promoted windows and toggles Monitor's activation policy cleanly.
@MainActor
final class DockWindowCoordinator: NSObject, NSWindowDelegate {
  static let shared = DockWindowCoordinator()

  private final class WeakWindow {
    weak var window: NSWindow?
    init(_ window: NSWindow) { self.window = window }
  }

  private var openWindows: [(id: ObjectIdentifier, ref: WeakWindow)] = []
  private var keepInDock = true

  private override init() {
    super.init()
  }

  /// Update whether Monitor stays in the Dock after all windows close.
  func setKeepInDock(_ keep: Bool) {
    keepInDock = keep
    openWindows.removeAll { $0.ref.window == nil }
    if keep {
      if NSApp.activationPolicy() != .regular {
        NSApp.setActivationPolicy(.regular)
      }
    } else if openWindows.isEmpty && NSApp.activationPolicy() != .accessory {
      NSApp.setActivationPolicy(.accessory)
    }
  }

  /// Register `window`, promote Monitor into the Dock, deminiaturize if needed, and front it.
  func present(_ window: NSWindow) {
    window.delegate = self
    let id = ObjectIdentifier(window)
    openWindows.removeAll { $0.id == id || $0.ref.window == nil }
    openWindows.append((id: id, ref: WeakWindow(window)))
    if NSApp.activationPolicy() != .regular {
      NSApp.setActivationPolicy(.regular)
    }
    if window.isMiniaturized {
      window.deminiaturize(nil)
    }
    window.makeKeyAndOrderFront(nil)
    NSApp.activate(ignoringOtherApps: true)
  }

  /// Deminiaturize and front the most recently presented open Dock window, if any.
  func reopenExistingWindow() -> Bool {
    openWindows.removeAll { $0.ref.window == nil }
    guard let target = openWindows.last?.ref.window else { return false }
    present(target)
    return true
  }

  func windowWillClose(_ notification: Notification) {
    guard let closing = notification.object as? NSWindow else { return }
    let id = ObjectIdentifier(closing)
    openWindows.removeAll { $0.id == id || $0.ref.window == nil }
    if !keepInDock && openWindows.isEmpty && NSApp.activationPolicy() != .accessory {
      NSApp.setActivationPolicy(.accessory)
    }
  }
}

/// Observable model so a reused Dock window updates URL, startup state, and errors cleanly.
@MainActor
final class WebDockModel: ObservableObject {
  @Published var url: URL
  @Published var reloadNonce = 0
  @Published var webViewReady: Bool
  @Published var isStarting = false
  @Published var startingMessage = "Starting…"
  @Published var loadError: String?
  var onRetry: (() -> Void)?

  init(url: URL, webViewReady: Bool = true) {
    self.url = url
    self.webViewReady = webViewReady
  }

  func reload(url newURL: URL? = nil) {
    if let newURL { url = newURL }
    loadError = nil
    reloadNonce += 1
  }
}

/// Navigation policy outcome for `LoopbackWebView.Coordinator`.
enum LoopbackNavigationDecision: Equatable {
  case allow
  case download
  case openExternally(URL)
  case cancel
}

/// Reusable WKWebView host for a loopback Listensmith web surface (Live or Studio).
struct LoopbackWebView: NSViewRepresentable {
  let url: URL
  let reloadNonce: Int
  let onError: @MainActor (String?) -> Void

  func makeNSView(context: Context) -> WKWebView {
    let config = WKWebViewConfiguration()
    let view = WKWebView(frame: .zero, configuration: config)
    view.uiDelegate = context.coordinator
    view.navigationDelegate = context.coordinator
    context.coordinator.onError = onError
    context.coordinator.lastURL = url
    context.coordinator.lastNonce = reloadNonce
    view.load(URLRequest(url: url))
    return view
  }

  func updateNSView(_ view: WKWebView, context: Context) {
    context.coordinator.onError = onError
    if context.coordinator.lastURL != url || context.coordinator.lastNonce != reloadNonce {
      context.coordinator.lastURL = url
      context.coordinator.lastNonce = reloadNonce
      view.load(URLRequest(url: url))
    }
  }

  func makeCoordinator() -> Coordinator { Coordinator(onError: onError) }

  @MainActor
  final class Coordinator: NSObject, WKUIDelegate, WKNavigationDelegate {
    private static let loopbackHosts: Set<String> = ["127.0.0.1", "localhost", "::1"]
    /// Foundation's `NSURLErrorDomain` user-abort code (`-999`), ignored on superseded loads.
    private static let urlErrorAbortedCode = -999

    var lastURL: URL?
    var lastNonce = -1
    var onError: @MainActor (String?) -> Void

    init(onError: @escaping @MainActor (String?) -> Void) {
      self.onError = onError
    }

    func webView(
      _ webView: WKWebView,
      createWebViewWith configuration: WKWebViewConfiguration,
      for navigationAction: WKNavigationAction,
      windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
      guard let targetURL = navigationAction.request.url else { return nil }
      if navigationAction.shouldPerformDownload {
        if Self.isLoopbackWebURL(targetURL) {
          let window = webView.window
          let errorHandler = onError
          webView.startDownload(using: navigationAction.request) { download in
            ActiveDownloadDelegate.track(download, window: window, onError: errorHandler)
          }
        }
        return nil
      }
      if Self.isLoopbackWebURL(targetURL) {
        webView.load(navigationAction.request)
      } else if Self.isOffLoopbackWebURL(targetURL) {
        NSWorkspace.shared.open(targetURL)
      }
      return nil
    }

    func webView(
      _ webView: WKWebView,
      runOpenPanelWith parameters: WKOpenPanelParameters,
      initiatedByFrame frame: WKFrameInfo,
      completionHandler: @escaping @MainActor ([URL]?) -> Void
    ) {
      let panel = NSOpenPanel()
      panel.allowsMultipleSelection = parameters.allowsMultipleSelection
      panel.canChooseDirectories = parameters.allowsDirectories
      panel.canChooseFiles = true
      if let window = webView.window {
        panel.beginSheetModal(for: window) { response in
          completionHandler(response == .OK ? panel.urls : nil)
        }
      } else {
        let response = panel.runModal()
        completionHandler(response == .OK ? panel.urls : nil)
      }
    }

    static func navigationDecision(
      for targetURL: URL?, shouldPerformDownload: Bool
    ) -> LoopbackNavigationDecision {
      guard let targetURL else { return .cancel }
      if shouldPerformDownload {
        return isLoopbackWebURL(targetURL) ? .download : .cancel
      }
      if isLoopbackWebURL(targetURL) || targetURL.absoluteString == "about:blank" {
        return .allow
      }
      if isOffLoopbackWebURL(targetURL) {
        return .openExternally(targetURL)
      }
      return .cancel
    }

    func webView(
      _ webView: WKWebView,
      decidePolicyFor navigationAction: WKNavigationAction,
      decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void
    ) {
      let decision = Self.navigationDecision(
        for: navigationAction.request.url,
        shouldPerformDownload: navigationAction.shouldPerformDownload)
      switch decision {
      case .allow:
        decisionHandler(.allow)
      case .download:
        decisionHandler(.download)
      case .openExternally(let targetURL):
        NSWorkspace.shared.open(targetURL)
        decisionHandler(.cancel)
      case .cancel:
        decisionHandler(.cancel)
      }
    }

    func webView(
      _ webView: WKWebView,
      decidePolicyFor navigationResponse: WKNavigationResponse,
      decisionHandler: @escaping @MainActor (WKNavigationResponsePolicy) -> Void
    ) {
      if Self.shouldDownload(navigationResponse) {
        decisionHandler(.download)
      } else {
        decisionHandler(.allow)
      }
    }

    func webView(
      _ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload
    ) {
      ActiveDownloadDelegate.track(download, window: webView.window, onError: onError)
    }

    func webView(
      _ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload
    ) {
      ActiveDownloadDelegate.track(download, window: webView.window, onError: onError)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
      onError(nil)
    }

    func webView(
      _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
      withError error: any Error
    ) {
      reportNavigationError(error)
    }

    func webView(
      _ webView: WKWebView, didFail navigation: WKNavigation!, withError error: any Error
    ) {
      reportNavigationError(error)
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
      onError("The web view content process terminated unexpectedly.")
    }

    private func reportNavigationError(_ error: any Error) {
      let nsError = error as NSError
      if nsError.domain == NSURLErrorDomain && nsError.code == Self.urlErrorAbortedCode {
        return
      }
      onError(error.localizedDescription)
    }

    static func isLoopbackWebURL(_ url: URL) -> Bool {
      guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else {
        return false
      }
      guard let host = url.host?.lowercased() else { return false }
      return loopbackHosts.contains(host)
    }

    private static func isOffLoopbackWebURL(_ url: URL) -> Bool {
      guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else {
        return false
      }
      guard let host = url.host?.lowercased() else { return false }
      return !loopbackHosts.contains(host)
    }

    private static func shouldDownload(_ navigationResponse: WKNavigationResponse) -> Bool {
      if !navigationResponse.canShowMIMEType { return true }
      if navigationResponse.response.mimeType?.lowercased() == "image/svg+xml" { return true }
      if let http = navigationResponse.response as? HTTPURLResponse,
        let disposition = http.value(forHTTPHeaderField: "Content-Disposition")?.lowercased(),
        disposition.contains("attachment")
      {
        return true
      }
      return false
    }
  }
}

/// Minimal chrome around a loopback web view: Reload, Open in Browser, startup spinner, and errors.
struct WebDockContentView: View {
  @ObservedObject var model: WebDockModel

  var body: some View {
    VStack(spacing: 0) {
      HStack(spacing: 10) {
        Text(model.url.absoluteString)
          .font(.caption.monospaced())
          .foregroundStyle(.secondary)
          .lineLimit(1)
        Spacer()
        Button("Reload") { retryOrReload() }
          .controlSize(.small)
          .disabled(model.isStarting)
        Button("Open in Browser") { NSWorkspace.shared.open(model.url) }
          .controlSize(.small)
      }
      .padding(.horizontal, 12)
      .padding(.vertical, 6)
      Divider()
      bodyContent
    }
  }

  @ViewBuilder
  private var bodyContent: some View {
    if model.isStarting {
      VStack(spacing: 10) {
        ProgressView()
        Text(model.startingMessage).foregroundStyle(.secondary)
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
    } else if !model.webViewReady {
      VStack(spacing: 12) {
        Image(systemName: "exclamationmark.triangle.fill")
          .font(.title2)
          .foregroundStyle(.orange)
        Text(model.loadError ?? "Service is unavailable.")
          .font(.callout)
          .multilineTextAlignment(.center)
          .textSelection(.enabled)
          .frame(maxWidth: 520)
        Button("Retry") { retryOrReload() }
          .buttonStyle(.borderedProminent)
      }
      .padding(24)
      .frame(maxWidth: .infinity, maxHeight: .infinity)
    } else {
      VStack(spacing: 0) {
        if let error = model.loadError {
          HStack(spacing: 10) {
            Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
            Text(error)
              .font(.callout)
              .textSelection(.enabled)
              .frame(maxWidth: .infinity, alignment: .leading)
            Button("Retry") { retryOrReload() }
              .controlSize(.small)
          }
          .padding(.horizontal, 12)
          .padding(.vertical, 8)
          .background(Color.orange.opacity(0.12))
          Divider()
        }
        LoopbackWebView(url: model.url, reloadNonce: model.reloadNonce) { error in
          model.loadError = error
        }
      }
    }
  }

  private func retryOrReload() {
    if let onRetry = model.onRetry {
      onRetry()
    } else {
      model.reload()
    }
  }
}
