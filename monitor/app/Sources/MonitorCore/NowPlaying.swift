import Foundation

/// The relay's play state.
public enum PlayState: String, Sendable, Decodable {
  /// Nothing is playing.
  case idle
  /// A track is playing and its position moves.
  case playing
  /// A track is paused.
  case paused
  /// The relay has not heard from the scrobbler lately.
  case stale
}

/// The track a view names. Every key is optional: the relay omits one it does not know.
public struct RelayTrack: Equatable, Sendable, Decodable {
  /// The artist.
  public let artist: String?
  /// The track's title.
  public let title: String?
  /// The album.
  public let album: String?
  /// The track's length in seconds.
  public let durationSeconds: Double?
  /// The album's year.
  public let year: Int?
  /// Whether the track is favorited in Music.
  public let favorited: Bool?

  enum CodingKeys: String, CodingKey {
    case artist, title, album, year, favorited
    case durationSeconds = "duration_seconds"
  }

  /// A track from its parts, each absent by default.
  public init(
    artist: String? = nil, title: String? = nil, album: String? = nil,
    durationSeconds: Double? = nil, year: Int? = nil, favorited: Bool? = nil
  ) {
    self.artist = artist
    self.title = title
    self.album = album
    self.durationSeconds = durationSeconds
    self.year = year
    self.favorited = favorited
  }
}

/// One `now` event's view: `{"state": "idle"}` when idle, else the state, position, rate,
/// track, key, and whether there is art. The lyrics and artist panel are not read.
public struct RelayView: Equatable, Sendable, Decodable {
  /// The play state.
  public let state: PlayState
  /// The position when the relay sent the view, in seconds.
  public let positionSeconds: Double?
  /// How fast the position moves while playing; 1 when absent.
  public let rate: Double?
  /// The track, when the relay has a record of it.
  public let track: RelayTrack?
  /// The opaque key the relay's `/art/<key>` takes.
  public let key: String?
  /// Whether the relay has art for the key.
  public let art: Bool?

  enum CodingKeys: String, CodingKey {
    case state, rate, track, key, art
    case positionSeconds = "position_seconds"
  }

  /// A view from its parts, each but the state absent by default.
  public init(
    state: PlayState, positionSeconds: Double? = nil, rate: Double? = nil,
    track: RelayTrack? = nil, key: String? = nil, art: Bool? = nil
  ) {
    self.state = state
    self.positionSeconds = positionSeconds
    self.rate = rate
    self.track = track
    self.key = key
    self.art = art
  }

  /// The view in an event's `data`, or nil when it is not one.
  public static func decode(_ text: String) -> RelayView? {
    try? JSONDecoder().decode(RelayView.self, from: Data(text.utf8))
  }
}

/// A view and when it arrived, on the clock's monotonic seconds.
public struct ArrivedView: Equatable, Sendable {
  /// The view.
  public let view: RelayView
  /// When it arrived.
  public let arrivedAt: Double

  /// A view that arrived at `arrivedAt`.
  public init(view: RelayView, arrivedAt: Double) {
    self.view = view
    self.arrivedAt = arrivedAt
  }

  /// The position at `now`, as the live page's `position.js` counts it: the view's
  /// position plus the time since arrival times the rate while playing, held still in
  /// any other state, kept within 0 and the duration when one is known.
  public func position(at now: Double) -> Double {
    var seconds = view.positionSeconds ?? 0
    if view.state == .playing {
      seconds += (now - arrivedAt) * (view.rate ?? 1)
    }
    if let duration = view.track?.durationSeconds {
      seconds = min(seconds, duration)
    }
    return max(seconds, 0)
  }
}
