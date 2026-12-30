import Darwin
import Foundation

/// Why a settings file was refused.
public enum SettingsError: Error, Equatable, CustomStringConvertible {
  /// The file names a format this app does not read.
  case unsupportedFormat(Int)
  /// The path under this key is empty or not absolute.
  case relativePath(String)
  /// `relay_url` is not an http or https address with a host.
  case badRelayURL
  /// The file is not the settings JSON at all.
  case malformed

  /// One line saying what is wrong, for the menu's explaining row.
  public var description: String {
    switch self {
    case .unsupportedFormat(let format): "format \(format) is not supported"
    case .relativePath(let key): "\(key) is not an absolute path"
    case .badRelayURL: "relay_url is not an http address"
    case .malformed: "not the settings JSON"
    }
  }
}

/// What `monitor install` wrote: the interpreter, the scripts, and the relay's address.
public struct MonitorSettings: Equatable, Sendable {
  /// The one settings format this app reads.
  public static let supportedFormat = 1

  /// The settings format.
  public let format: Int
  /// The interpreter install ran under, which runs every status command.
  public let python: String
  /// The absolute path of `listensmith.py`.
  public let listensmith: String
  /// The absolute path of `scrobbler.py`, or nil when install was given none: listens
  /// can come from any client, and with no scrobbler there is no Scrobbler row.
  public let scrobbler: String?
  /// The relay's address, always ending in a slash so relative paths resolve under it.
  public let relayURL: URL

  /// Settings from their parts; `relayURL` is taken as given.
  public init(
    format: Int, python: String, listensmith: String, scrobbler: String?, relayURL: URL
  ) {
    self.format = format
    self.python = python
    self.listensmith = listensmith
    self.scrobbler = scrobbler
    self.relayURL = relayURL
  }

  /// The settings in `data`, checked as `monitor status` checks them: the format must be
  /// supported, each path absolute (the scrobbler's only when present, a null reading as
  /// absent), and `relay_url` an http or https address with a host.
  public static func decode(_ data: Data) throws(SettingsError) -> MonitorSettings {
    guard let raw = try? JSONDecoder().decode(RawSettings.self, from: data) else {
      throw .malformed
    }
    guard raw.format == supportedFormat else { throw .unsupportedFormat(raw.format) }
    // A relative path would be resolved against the app's own working folder, which is
    // not where install found the file. An absent scrobbler has no path to check.
    var named = [("python", raw.python), ("listensmith", raw.listensmith)]
    if let scrobbler = raw.scrobbler { named.append(("scrobbler", scrobbler)) }
    for (key, path) in named where !path.hasPrefix("/") {
      throw .relativePath(key)
    }
    guard let relay = relayBase(raw.relayURL) else { throw .badRelayURL }
    return MonitorSettings(
      format: raw.format, python: raw.python, listensmith: raw.listensmith,
      scrobbler: raw.scrobbler, relayURL: relay)
  }

  /// Encode these settings as indented UTF-8 JSON ending in a newline, matching
  /// `mon_layout.settings_document` so `MonitorSettings.decode` reads them back identically.
  public func encode() throws -> Data {
    let raw = RawSettings(
      format: format, python: python, listensmith: listensmith, scrobbler: scrobbler,
      relayURL: relayURL.absoluteString)
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    var data = try encoder.encode(raw)
    data.append(0x0A)
    return data
  }

  /// `text` as an http or https base address whose path ends in a slash, or nil.
  /// Rejects query, fragment, and userinfo components so relative routes always resolve cleanly.
  public static func normalizeRelayURL(_ text: String) -> URL? {
    guard var components = URLComponents(string: text),
      let scheme = components.scheme?.lowercased(), ["http", "https"].contains(scheme),
      let host = components.host, !host.isEmpty,
      components.port != 0,
      components.query == nil, components.fragment == nil,
      components.user == nil, components.password == nil
    else { return nil }
    components.scheme = scheme
    if !components.path.hasSuffix("/") {
      components.path += "/"
    }
    return components.url
  }

  /// `text` as an http or https base address ending in a slash, or nil.
  private static func relayBase(_ text: String) -> URL? {
    normalizeRelayURL(text)
  }

  /// The live page's address as the Mac reaches it, to open: `relay_url`. A tablet's copy
  /// is `TabletAddress`'s.
  public var pageURL: URL { relayURL }

  /// The relay's event stream.
  public var eventsURL: URL { relayURL.appendingPathComponent("events") }

  /// The cover for the track `key` names, `<relay>/art/<key>`, the key escaped into one
  /// path segment.
  public func artURL(key: String) -> URL {
    keyedURL(route: "art", key: key)
  }

  /// The lyrics for the track `key` names, `<relay>/lyrics/<key>`, the key escaped as
  /// `artURL` escapes it.
  public func lyricsURL(key: String) -> URL {
    keyedURL(route: "lyrics", key: key)
  }

  /// Where a lyrics nudge is saved: the relay's loopback origin, `http://127.0.0.1:<port>`,
  /// whatever host `relay_url` names, since the relay takes a write only from loopback with
  /// that `Host`. The port is `relay_url`'s own. A `relay_url` naming no port gives none
  /// (nil), and the Lyrics timing row's steps then do nothing: a scheme's default port is
  /// left out of `Host`, which the relay refuses, and `install` always writes a port.
  public var lyricsOffsetURL: URL? {
    guard let port = relayURL.port else { return nil }
    // Holds for every port: a loopback address and a fixed path always parse.
    return URL(string: "http://127.0.0.1:\(port)/1/lyrics-offset")!
  }

  /// Where playback control commands are posted (`POST /1/player-control`), on loopback.
  public var playerControlURL: URL? {
    guard let port = relayURL.port else { return nil }
    return URL(string: "http://127.0.0.1:\(port)/1/player-control")!
  }

  /// Where opt-in online lookup switches are read and updated (`GET`/`POST /1/lookup-prefs`).
  public var lookupPrefsURL: URL? {
    guard let port = relayURL.port else { return nil }
    return URL(string: "http://127.0.0.1:\(port)/1/lookup-prefs")!
  }

  /// Where per-track "wrong lyrics / never search" opt-outs are posted.
  public var lyricsNeverSearchURL: URL? {
    guard let port = relayURL.port else { return nil }
    return URL(string: "http://127.0.0.1:\(port)/1/lyrics-never-search")!
  }

  /// `<relay>/<route>/<key>`, the key escaped into one path segment.
  private func keyedURL(route: String, key: String) -> URL {
    // Both unwraps hold for every String: percent-encoding fails only on an unpaired
    // surrogate, which a Swift String cannot hold, and an escaped relative path always
    // parses against an http base.
    let segment = key.addingPercentEncoding(withAllowedCharacters: Self.segmentCharacters)!
    return URL(string: "\(route)/\(segment)", relativeTo: relayURL)!.absoluteURL
  }

  /// The characters a path segment keeps unescaped: RFC 3986's unreserved set.
  private static let segmentCharacters = CharacterSet(
    charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
}

/// The settings file's shape, before it is checked.
private struct RawSettings: Codable {
  let format: Int
  let python: String
  let listensmith: String
  let scrobbler: String?
  let relayURL: String

  enum CodingKeys: String, CodingKey {
    case format, python, listensmith, scrobbler
    case relayURL = "relay_url"
  }
}

/// Why the settings could not be used.
public enum SettingsProblem: Equatable, Sendable {
  /// There is no settings file: the Monitor was not installed by `monitor install`.
  case missing
  /// The file is there but could not be read or was refused, for the reason given.
  case invalid(String)
}

/// The settings as read at start: usable, or the reason they are not.
public enum SettingsLoad: Equatable, Sendable {
  /// The settings, read and checked.
  case loaded(MonitorSettings)
  /// No usable settings.
  case failed(SettingsProblem)

  /// Maximum number of bytes read from `settings.json` (64 KiB).
  public static let maxSettingsBytes = 64 * 1024

  /// The settings at `file`, read once without following symlinks and bounded to
  /// `maxSettingsBytes`.
  public static func read(from file: URL) -> SettingsLoad {
    let descriptor = open(file.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    if descriptor < 0 {
      if errno == ENOENT { return .failed(.missing) }
      return .failed(.invalid(String(cString: strerror(errno))))
    }
    defer { close(descriptor) }
    var info = stat()
    guard fstat(descriptor, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else {
      return .failed(.invalid("not a regular file"))
    }
    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: false)
    let data: Data
    do {
      data = try handle.read(upToCount: Self.maxSettingsBytes + 1) ?? Data()
    } catch {  // coverage: ignore: OS read failure on open regular file
      return .failed(.invalid(error.localizedDescription))
    }
    guard data.count <= Self.maxSettingsBytes else {
      return .failed(.invalid("settings file exceeds \(Self.maxSettingsBytes)-byte limit"))
    }
    do {
      return .loaded(try MonitorSettings.decode(data))
    } catch {
      return .failed(.invalid(error.description))
    }
  }
}
