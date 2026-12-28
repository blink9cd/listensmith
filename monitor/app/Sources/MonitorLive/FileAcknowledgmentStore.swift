// Shared file-backed acknowledgment store reading and writing `acks.json` in the exact
// format used by `mon_ack.py` (`{"format": 1, "acks": {"<tool>": ["<cause>", ...]}}`).
// Legacy pre-L18 string-valued `acks` entries are still accepted on read.
//
// Excluded from coverage as a real-host seam: touches the local filesystem, POSIX rename,
// and optional one-time migration from `UserDefaults`.
import Darwin
import Foundation
import MenubarKitCore
import MonitorCore

/// Persists health-problem acknowledgments in `~/.local/share/listensmith/monitor/acks.json`,
/// shared 1-for-1 with the `listensmith monitor ack` / `unack` CLI.
@MainActor
public final class FileAcknowledgmentStore: AcknowledgmentStore {
  /// The one `acks.json` schema format version, matching `mon_ack.ACKS_FORMAT`.
  public static let supportedFormat = 1
  /// Maximum bytes read from `acks.json`, matching `mon_ack.ACKS_MAX_BYTES`.
  public static let maxBytes = 64 * 1024
  /// Legacy separator used when reading pre-L18 string-valued `acks.json` entries.
  public nonisolated static let signatureSeparator = "; "
  /// Home-relative path of the shared acknowledgment file, matching `mon_ack.ACKS_RELATIVE_PATH`.
  public static let relativePath = ".local/share/listensmith/monitor/acks.json"

  /// One tool's stored causes: encoded as an array of strings, decoding either an array or a
  /// legacy `"; "`-joined string for backward compatibility.
  private struct StoredCauses: Codable {
    let causes: [String]

    init(causes: [String]) {
      self.causes = causes
    }

    init(from decoder: any Decoder) throws {
      let container = try decoder.singleValueContainer()
      if let list = try? container.decode([String].self) {
        guard !list.isEmpty, list.allSatisfy({ !$0.isEmpty }) else {
          throw DecodingError.dataCorruptedError(
            in: container, debugDescription: "causes list must contain non-empty strings")
        }
        self.causes = list
        return
      }
      if let legacy = try? container.decode(String.self) {
        let parsed = legacy.components(separatedBy: FileAcknowledgmentStore.signatureSeparator)
          .filter { !$0.isEmpty }
        guard !parsed.isEmpty else {
          throw DecodingError.dataCorruptedError(
            in: container, debugDescription: "legacy signature must not be empty")
        }
        self.causes = parsed
        return
      }
      throw DecodingError.dataCorruptedError(
        in: container, debugDescription: "acks value must be a list of strings or a string")
    }

    func encode(to encoder: any Encoder) throws {
      var container = encoder.singleValueContainer()
      try container.encode(causes)
    }
  }

  /// On-disk JSON representation matching `mon_ack.py`.
  private struct Document: Codable {
    let format: Int
    let acks: [String: StoredCauses]
  }

  /// Target `acks.json` file URL.
  public let fileURL: URL
  /// Optional legacy `UserDefaults` migrated once when `acks.json` does not exist yet.
  private let legacyDefaults: UserDefaults?
  /// Key inside `legacyDefaults` holding pre-migration acknowledgments.
  private let legacyKey: String

  /// Default `acks.json` location under `home`.
  public static func defaultURL(
    home: URL = FileManager.default.homeDirectoryForCurrentUser
  ) -> URL {
    home.appendingPathComponent(relativePath)
  }

  /// Create a file-backed store at `fileURL`, optionally migrating once from `legacyDefaults`.
  public init(
    fileURL: URL = FileAcknowledgmentStore.defaultURL(),
    legacyDefaults: UserDefaults? = nil,
    legacyKey: String = UserDefaultsAcknowledgmentStore.defaultKey
  ) {
    self.fileURL = fileURL
    self.legacyDefaults = legacyDefaults
    self.legacyKey = legacyKey
  }

  /// Load acknowledgments from `acks.json`, migrating once from `legacyDefaults` if absent.
  /// Returns empty on missing, symlinked, oversized, or malformed files.
  public func load() -> Acknowledgments {
    let targetPath = fileURL.path
    let parentPath = fileURL.deletingLastPathComponent().path
    if Self.isSymlink(targetPath) || Self.isSymlink(parentPath) {
      return Acknowledgments()
    }
    if !FileManager.default.fileExists(atPath: targetPath) {
      return migrateLegacyIfPresent()
    }
    guard let data = Self.readNoFollow(path: targetPath, maxBytes: Self.maxBytes),
      let document = try? JSONDecoder().decode(Document.self, from: data),
      document.format == Self.supportedFormat
    else {
      return Acknowledgments()
    }
    var loaded = Acknowledgments()
    for (toolKey, entry) in document.acks {
      guard Tool(rawValue: toolKey) != nil else {
        return Acknowledgments()
      }
      for cause in entry.causes {
        loaded.acknowledge(Problem(id: "\(toolKey): \(cause)", cause: cause, light: .attention))
      }
    }
    return loaded
  }

  /// Atomically write `acknowledgments` to `acks.json` with mode 0600 inside a 0700 folder.
  public func save(_ acknowledgments: Acknowledgments) {
    _ = persist(acknowledgments)
  }

  /// Atomically write `acknowledgments` to `acks.json`, returning true only if committed.
  @discardableResult
  public func persist(_ acknowledgments: Acknowledgments) -> Bool {
    let targetPath = fileURL.path
    let parent = fileURL.deletingLastPathComponent()
    if Self.isSymlink(targetPath) || Self.isSymlink(parent.path) {
      return false
    }
    guard let payload = Self.encodeDocument(from: acknowledgments) else { return false }
    do {
      try FileManager.default.createDirectory(
        at: parent, withIntermediateDirectories: true,
        attributes: [.posixPermissions: NSNumber(value: Int16(0o700))])
    } catch {
      return false
    }
    guard case .success(let dirFd) = SettingsFileStore.openPrivateDirectory(at: parent) else {
      return false
    }
    defer { close(dirFd) }
    let tempName = ".acks-\(UUID().uuidString).tmp"
    let fileName = fileURL.lastPathComponent
    guard
      case .success = SettingsFileStore.writePrivateTempFile(
        in: dirFd, name: tempName, data: payload)
    else { return false }
    if Self.isSymlink(in: dirFd, name: fileName) {
      _ = unlinkat(dirFd, tempName, 0)
      return false
    }
    guard
      case .success = SettingsFileStore.renamePrivateTempFile(
        in: dirFd, from: tempName, to: fileName)
    else { return false }
    _ = fsync(dirFd)
    return true
  }

  /// Migrate non-empty legacy `UserDefaults` acknowledgments once when `acks.json` is absent.
  private func migrateLegacyIfPresent() -> Acknowledgments {
    guard let legacyDefaults else { return Acknowledgments() }
    let migrated = Acknowledgments(stored: legacyDefaults.object(forKey: legacyKey))
    guard !migrated.isEmpty else { return Acknowledgments() }
    if persist(migrated) {
      legacyDefaults.removeObject(forKey: legacyKey)
    }
    return migrated
  }

  /// Convert `Acknowledgments` entries into `mon_ack.py`'s `{"format": 1, "acks": ...}` JSON.
  private static func encodeDocument(from acknowledgments: Acknowledgments) -> Data? {
    var causesByTool: [String: Set<String>] = [:]
    for (id, fields) in acknowledgments.stored {
      guard let tool = Tool.allCases.first(where: { id.hasPrefix("\($0.rawValue): ") }) else {
        continue
      }
      let storedCauses = (fields["causes"] as? [String])?.filter { !$0.isEmpty } ?? []
      if !storedCauses.isEmpty {
        causesByTool[tool.rawValue, default: []].formUnion(storedCauses)
      } else {
        let suffix = String(id.dropFirst(tool.rawValue.count + 2))
        if !suffix.isEmpty {
          causesByTool[tool.rawValue, default: []].insert(suffix)
        }
      }
    }
    var acks: [String: StoredCauses] = [:]
    for (tool, causes) in causesByTool where !causes.isEmpty {
      acks[tool] = StoredCauses(causes: causes.sorted())
    }
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    guard var data = try? encoder.encode(Document(format: supportedFormat, acks: acks)) else {
      return nil
    }
    data.append(0x0A)
    return data
  }

  /// Whether `path` itself is a symbolic link, checked via `lstat`.
  private static func isSymlink(_ path: String) -> Bool {
    var info = stat()
    guard lstat(path, &info) == 0 else { return false }
    return (info.st_mode & S_IFMT) == S_IFLNK
  }

  /// Whether `name` inside `dirFd` is a symbolic link, checked via `fstatat(AT_SYMLINK_NOFOLLOW)`.
  private static func isSymlink(in dirFd: Int32, name: String) -> Bool {
    var info = stat()
    guard fstatat(dirFd, name, &info, AT_SYMLINK_NOFOLLOW) == 0 else { return false }
    return (info.st_mode & S_IFMT) == S_IFLNK
  }

  /// Read up to `maxBytes` from `path` without following symlinks; nil on error or oversize.
  private static func readNoFollow(path: String, maxBytes: Int) -> Data? {
    let fileDescriptor = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard fileDescriptor >= 0 else { return nil }
    defer { close(fileDescriptor) }
    var info = stat()
    guard fstat(fileDescriptor, &info) == 0,
      (info.st_mode & S_IFMT) == S_IFREG,
      info.st_size <= maxBytes
    else { return nil }
    var data = Data()
    var buffer = [UInt8](repeating: 0, count: 4096)
    while true {
      let count = read(fileDescriptor, &buffer, buffer.count)
      if count < 0 {
        if errno == EINTR { continue }
        return nil
      }
      if count == 0 { break }
      data.append(buffer, count: count)
      if data.count > maxBytes { return nil }
    }
    return data
  }
}
