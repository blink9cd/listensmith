// The lyrics fetch over URLSession and the two lyrics switches over UserDefaults.
//
// Excluded from coverage as a real-host seam: each only hands work to URLSession or
// UserDefaults. Following the track, dropping a stale answer, and decoding the lyrics are
// MonitorCore's `LyricsFeed`, and the switches' defaults are its `PreferencesBook`, both
// tested there.
import Foundation
import MonitorCore

import protocol MenubarKitCore.Cancellable

/// `HTTPFetcher` over its own ephemeral URLSession: no cache, no cookies, a timeout on
/// each request, and the body read only up to the byte cap.
@MainActor
public final class URLSessionFetcher: HTTPFetcher {
  private let session: URLSession

  /// A fetcher on its own ephemeral session.
  public init() {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
    session = URLSession(configuration: configuration)
  }

  /// Fetch `url` off the main thread, then call `done` on the main actor.
  public func fetch(
    _ url: URL, timeoutSeconds: Double, maxBytes: Int,
    done: @escaping @MainActor @Sendable (FetchOutcome) -> Void
  ) -> any Cancellable {
    let session = session
    let request = URLRequest(
      url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeoutSeconds)
    let task = Task.detached {
      let outcome = await BoundedRead.body(of: request, session: session, maxBytes: maxBytes)
      // Asked on the main actor, where the handle is canceled, so no cancel can fall between.
      try? await MainActor.run {
        try Task.checkCancellation()
        done(outcome)
      }
    }
    return TaskHandle(task: task)
  }
}

/// `PreferenceStore` over the app's own `UserDefaults.standard`.
@MainActor
public final class UserDefaultsPreferenceStore: PreferenceStore {
  /// A store over the standard defaults.
  public init() {}

  /// The value under `key`, or nil when it was never set (or holds something else).
  public func bool(forKey key: String) -> Bool? {
    UserDefaults.standard.object(forKey: key) as? Bool
  }

  /// Store `value` under `key`.
  public func set(_ value: Bool, forKey key: String) {
    UserDefaults.standard.set(value, forKey: key)
  }
}
