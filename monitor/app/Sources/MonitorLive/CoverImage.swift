// The menu's cover, loaded over its own ephemeral URLSession, so no art reaches a disk cache.
//
// Excluded from coverage as a real-host seam: it only fetches the address `MenuModel`
// worked out (MonitorCore, tested there) and draws the bytes. SwiftUI's `AsyncImage` loads
// through the shared session, whose cache may keep the art under the app's caches folder;
// this loader keeps it in memory only, as the event stream's session does, and reads at
// most `CoverLoader.maxBytes` of it (`BoundedRead`, smoke-tested in `CoverLoaderSmokeTests`).
import AppKit
import SwiftUI

/// Loads one cover at a time and holds it in memory only.
@MainActor
final class CoverLoader: ObservableObject {
  /// The longest a cover load may take, in seconds; the relay is on this Mac.
  static let timeoutSeconds: Double = 10

  /// The session every cover load shares: ephemeral, with no URL cache at all, so nothing
  /// it fetches is written to disk.
  static let session: URLSession = {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.urlCache = nil
    configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
    configuration.timeoutIntervalForRequest = timeoutSeconds
    return URLSession(configuration: configuration)
  }()

  /// The most of a cover read, in bytes: the relay's own cap on the art it serves,
  /// `rl_tags.MAX_ART_BYTES` (32 MiB), so no cover the relay sends is refused, while an
  /// answer from anywhere else `relay_url` might point stops there rather than filling memory.
  static let maxBytes = 32 * 1024 * 1024

  /// The cover now shown; nil while it loads, when it failed, or when there is none.
  @Published private(set) var image: NSImage?

  /// Load the cover at `url`, replacing the one held; none for a nil `url`, a failure, or
  /// an answer over `maxBytes` (the tests pass a small cap).
  func load(_ url: URL?, maxBytes: Int = CoverLoader.maxBytes) async {
    image = nil
    guard let url else { return }
    let request = URLRequest(
      url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: Self.timeoutSeconds)
    let outcome = await BoundedRead.body(of: request, session: Self.session, maxBytes: maxBytes)
    guard case .fetched(let data) = outcome else { return }
    // A load the view has replaced (its `url` changed) must not overwrite the newer one.
    guard (try? Task.checkCancellation()) != nil else { return }
    image = NSImage(data: data)
  }
}

/// A square cover from the relay, or a plain tile while it loads or when there is none.
struct CoverImage: View {
  /// The cover's address, or nil for the plain tile.
  let url: URL?
  /// The tile's side, in points.
  let side: CGFloat

  @StateObject private var loader = CoverLoader()

  var body: some View {
    Group {
      if let image = loader.image {
        Image(nsImage: image).resizable().scaledToFill()
      } else {
        Rectangle().fill(.quaternary)
      }
    }
    .frame(width: side, height: side)
    .clipShape(RoundedRectangle(cornerRadius: 4))
    .task(id: url) { await loader.load(url) }
  }
}
