import Darwin
import Foundation

/// How the optional Podcasts adapter delivers episode transcripts to the relay.
public enum PodcastTranscriptMode: String, CaseIterable, Equatable, Sendable {
  /// Group transcript words into readable lines.
  case lines
  /// Emit word-timed tokens for karaoke-style highlighting.
  case words
  /// Do not load or send podcast transcripts.
  case off

  /// Short label shown in the Settings segmented picker.
  public var label: String {
    switch self {
    case .lines: "Line"
    case .words: "Word"
    case .off: "Off"
    }
  }
}

/// Errors thrown when reading or writing `podcasts.json` safely.
public enum PodcastTranscriptModeError: Error, LocalizedError, Equatable, Sendable {
  /// The existing config file exceeds `PodcastsConfigTranscriptModeStore.maxConfigBytes`.
  case fileTooLarge(maxBytes: Int)
  /// The existing config file is not a valid JSON object.
  case malformedConfig
  /// The existing config file or its parent directory is a symbolic link.
  case symlinkRefused
  /// The existing config file could not be read from disk.
  case unreadableConfig(String)
  /// Creating or writing the private temporary file failed.
  case writeFailed(String)

  /// Human-readable description shown in the Settings error line.
  public var errorDescription: String? {
    switch self {
    case .fileTooLarge(let maxBytes):
      "podcasts.json exceeds the \(maxBytes)-byte limit."
    case .malformedConfig:
      "podcasts.json is malformed; refusing to overwrite existing settings."
    case .symlinkRefused:
      "podcasts.json or its parent directory is a symbolic link; refusing to overwrite."
    case .unreadableConfig(let reason):
      "Could not read podcasts.json: \(reason)"
    case .writeFailed(let reason):
      "Could not write podcasts.json: \(reason)"
    }
  }
}

/// Reads and writes the Podcasts adapter's transcript mode setting.
public protocol PodcastTranscriptModeStoring: Sendable {
  /// Read the persisted transcript mode, falling back to `.lines` when absent or invalid.
  func read() -> PodcastTranscriptMode
  /// Read the persisted transcript mode, returning `.success(.lines)` when absent and
  /// `.failure` when the config file is a symlink, oversized, malformed, or unreadable.
  func readResult() -> Result<PodcastTranscriptMode, PodcastTranscriptModeError>
  /// Persist `mode` to backing storage.
  func write(_ mode: PodcastTranscriptMode) throws
}

/// Persists `transcript_mode` in the Podcasts adapter's JSON config (`podcasts.json`),
/// preserving every other key in the file and writing atomically with `0600` permissions.
public struct PodcastsConfigTranscriptModeStore: PodcastTranscriptModeStoring {
  /// JSON key for the transcript mode inside `podcasts.json`.
  public static let key = "transcript_mode"
  /// Maximum number of bytes read from `podcasts.json` (64 KiB).
  public static let maxConfigBytes = 64 * 1024

  /// Default config location under the current user's home directory.
  public static var defaultConfigURL: URL {
    FileManager.default.homeDirectoryForCurrentUser
      .appendingPathComponent(".config/listensmith/podcasts.json")
  }

  /// Target `podcasts.json` file URL.
  public let configURL: URL

  /// Create a store targeting `configURL` (default `~/.config/listensmith/podcasts.json`).
  public init(configURL: URL = PodcastsConfigTranscriptModeStore.defaultConfigURL) {
    self.configURL = configURL
  }

  /// Read `transcript_mode` from `configURL`, returning `.lines` when the file is missing,
  /// unreadable, oversized, malformed, or holds an unrecognized value.
  public func read() -> PodcastTranscriptMode {
    (try? readResult().get()) ?? .lines
  }

  /// Read `transcript_mode` from `configURL`, returning `.success(.lines)` when absent and
  /// `.failure` when the file or parent is a symlink, oversized, malformed, or unreadable.
  public func readResult() -> Result<PodcastTranscriptMode, PodcastTranscriptModeError> {
    let parent = configURL.deletingLastPathComponent()
    if Self.isSymlink(configURL.path) || Self.isSymlink(parent.path) {
      return .failure(.symlinkRefused)
    }
    do {
      guard let data = try readBoundedData() else {
        return .success(.lines)
      }
      guard let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
        return .failure(.malformedConfig)
      }
      guard let raw = object[Self.key] as? String else {
        return .success(.lines)
      }
      let normalized = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
      return .success(PodcastTranscriptMode(rawValue: normalized) ?? .lines)
    } catch let error as PodcastTranscriptModeError {
      return .failure(error)
    } catch {  // coverage: ignore: readBoundedData only throws PodcastTranscriptModeError
      return .failure(.unreadableConfig(error.localizedDescription))
    }
  }

  /// Update `transcript_mode` in `configURL`, creating its parent directory (`0700`) when
  /// needed, refusing symlinks at the target or parent, preserving all existing JSON keys,
  /// refusing to overwrite an unreadable or malformed existing file, and replacing the file
  /// atomically via POSIX `rename` (`0600`) with `fsync` on both file and parent directory.
  public func write(_ mode: PodcastTranscriptMode) throws {
    let targetPath = configURL.path
    let parent = configURL.deletingLastPathComponent()
    if Self.isSymlink(targetPath) || Self.isSymlink(parent.path) {
      throw PodcastTranscriptModeError.symlinkRefused
    }

    let fileManager = FileManager.default
    var dict: [String: Any]
    if let existingData = try readBoundedData() {
      guard let parsed = try? JSONSerialization.jsonObject(with: existingData) as? [String: Any]
      else {
        throw PodcastTranscriptModeError.malformedConfig
      }
      dict = parsed
    } else {
      dict = [:]
    }
    dict[Self.key] = mode.rawValue

    try fileManager.createDirectory(
      at: parent, withIntermediateDirectories: true,
      attributes: [.posixPermissions: NSNumber(value: Int16(0o700))])
    let dirFd = try Self.openPrivateDirectory(at: parent.path)
    defer { close(dirFd) }

    var data = try JSONSerialization.data(
      withJSONObject: dict, options: [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes])
    data.append(0x0A)

    let tempName = ".podcasts-\(UUID().uuidString).tmp"
    let fileName = configURL.lastPathComponent
    do {
      try Self.writePrivateFile(data, in: dirFd, name: tempName)
      try Self.atomicRename(in: dirFd, from: tempName, to: fileName)
      _ = fsync(dirFd)
    } catch {  // coverage: ignore: OS temp-file write or rename failure after 0700 parent check
      _ = unlinkat(dirFd, tempName, 0)
      throw error
    }
  }

  private static func isSymlink(_ path: String) -> Bool {
    var info = stat()
    guard lstat(path, &info) == 0 else { return false }
    return (info.st_mode & S_IFMT) == S_IFLNK
  }

  private func readBoundedData() throws -> Data? {
    let descriptor = open(configURL.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    if descriptor < 0 {
      if errno == ENOENT {
        return nil
      }
      if errno == ELOOP {  // coverage: ignore: TOCTOU symlink race after lstat precheck
        throw PodcastTranscriptModeError.symlinkRefused
      }
      throw PodcastTranscriptModeError.unreadableConfig(String(cString: strerror(errno)))
    }
    defer { close(descriptor) }

    var info = stat()
    guard fstat(descriptor, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else {
      throw PodcastTranscriptModeError.unreadableConfig("not a regular file")
    }

    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: false)
    let data: Data
    do {
      data = try handle.read(upToCount: Self.maxConfigBytes + 1) ?? Data()
    } catch {  // coverage: ignore: OS read failure on open regular file
      throw PodcastTranscriptModeError.unreadableConfig(error.localizedDescription)
    }
    if data.count > Self.maxConfigBytes {
      throw PodcastTranscriptModeError.fileTooLarge(maxBytes: Self.maxConfigBytes)
    }
    return data
  }

  static func writePrivateFile(_ data: Data, in dirFd: Int32, name: String) throws {
    let descriptor = openat(
      dirFd, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, S_IRUSR | S_IWUSR)
    guard descriptor >= 0 else {
      throw PodcastTranscriptModeError.writeFailed(String(cString: strerror(errno)))
    }
    defer { close(descriptor) }
    guard fchmod(descriptor, 0o600) == 0 else {  // coverage: ignore: OS fchmod error on owned fd
      throw PodcastTranscriptModeError.writeFailed(String(cString: strerror(errno)))
    }
    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: false)
    try handle.write(contentsOf: data)
    guard fsync(descriptor) == 0 else {  // coverage: ignore: OS fsync error on owned fd
      throw PodcastTranscriptModeError.writeFailed(String(cString: strerror(errno)))
    }
  }

  static func atomicRename(in dirFd: Int32, from source: String, to destination: String) throws {
    guard renameat(dirFd, source, dirFd, destination) == 0 else {
      throw PodcastTranscriptModeError.writeFailed(String(cString: strerror(errno)))
    }
  }

  static func openPrivateDirectory(at path: String) throws -> Int32 {
    let dirFd = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    guard dirFd >= 0 else {
      let code = errno
      if isSymlink(path) {
        throw PodcastTranscriptModeError.symlinkRefused
      }
      throw PodcastTranscriptModeError.writeFailed(String(cString: strerror(code)))
    }
    guard fchmod(dirFd, 0o700) == 0 else {  // coverage: ignore: OS fchmod error on owned dir fd
      let code = errno
      close(dirFd)
      throw PodcastTranscriptModeError.writeFailed(String(cString: strerror(code)))
    }
    return dirFd
  }
}
