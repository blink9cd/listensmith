// Retained WKDownload delegate and native Dock window controller for Listensmith Live.
//
// Excluded from coverage as a real-host seam: AppKit, SwiftUI, and WebKit only.
import AppKit
import Foundation
import SwiftUI
import WebKit

/// Retains active `WKDownload` delegates outside any SwiftUI view lifecycle so view swaps
/// never orphan an in-flight download.
@MainActor
final class ActiveDownloadDelegate: NSObject, WKDownloadDelegate {
  private static var active: Set<ActiveDownloadDelegate> = []
  /// Foundation's `NSURLErrorDomain` user-abort code (`-999`), ignored on user-aborted saves.
  private static let urlErrorAbortedCode = -999

  private weak var window: NSWindow?
  private let onError: @MainActor (String?) -> Void

  private init(window: NSWindow?, onError: @escaping @MainActor (String?) -> Void) {
    self.window = window
    self.onError = onError
  }

  static func track(
    _ download: WKDownload, window: NSWindow?, onError: @escaping @MainActor (String?) -> Void
  ) {
    let delegate = ActiveDownloadDelegate(window: window, onError: onError)
    active.insert(delegate)
    download.delegate = delegate
  }

  func download(
    _ download: WKDownload,
    decideDestinationUsing response: URLResponse,
    suggestedFilename: String,
    completionHandler: @escaping @MainActor (URL?) -> Void
  ) {
    let filename = Self.sanitizedFilename(suggestedFilename)
    let panel = NSSavePanel()
    panel.nameFieldStringValue = filename
    if let window {
      panel.beginSheetModal(for: window) { choice in
        completionHandler(choice == .OK ? panel.url : nil)
      }
    } else {
      let choice = panel.runModal()
      completionHandler(choice == .OK ? panel.url : nil)
    }
  }

  func download(
    _ download: WKDownload,
    willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest,
    decisionHandler: @escaping @MainActor (WKDownload.RedirectPolicy) -> Void
  ) {
    guard let url = request.url, LoopbackWebView.Coordinator.isLoopbackWebURL(url) else {
      decisionHandler(.cancel)
      return
    }
    decisionHandler(.allow)
  }

  func downloadDidFinish(_ download: WKDownload) {
    Self.active.remove(self)
  }

  func download(
    _ download: WKDownload, didFailWithError error: any Error, resumeData: Data?
  ) {
    Self.active.remove(self)
    let nsError = error as NSError
    if nsError.domain == NSURLErrorDomain && nsError.code == Self.urlErrorAbortedCode {
      return
    }
    onError("Download failed: \(error.localizedDescription)")
  }

  private static func sanitizedFilename(_ raw: String) -> String {
    let safe = URL(fileURLWithPath: raw).lastPathComponent
    if safe.isEmpty || safe == "." || safe == ".." || safe == "/" {
      return "download"
    }
    return safe
  }
}

/// Native Dock window hosting the relay's live page (`Listensmith Live`).
@MainActor
final class LivePageWindowController {
  static let shared = LivePageWindowController()

  private var window: NSWindow?
  private var model: WebDockModel?

  private init() {}

  /// Show `url` inside the native `Listensmith Live` Dock window (reusing WKWebView).
  func show(url: URL) {
    if let target = window, let existing = model {
      if existing.url != url || existing.loadError != nil {
        existing.reload(url: url)
      }
      DockWindowCoordinator.shared.present(target)
      return
    }
    let createdModel = WebDockModel(url: url)
    let target = makeWindow(model: createdModel)
    model = createdModel
    window = target
    DockWindowCoordinator.shared.present(target)
  }

  private func makeWindow(model: WebDockModel) -> NSWindow {
    let created = NSWindow(
      contentRect: NSRect(x: 0, y: 0, width: 1120, height: 760),
      styleMask: [.titled, .closable, .resizable, .miniaturizable],
      backing: .buffered,
      defer: false
    )
    created.title = "Listensmith Live"
    created.minSize = NSSize(width: 640, height: 480)
    created.isReleasedWhenClosed = false
    created.center()
    created.contentView = NSHostingView(rootView: WebDockContentView(model: model))
    return created
  }
}
