import Foundation

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Reads and validates the shared Listensmith bearer token from `~/.config/listensmith/token`.
public enum TokenLoader {
  /// Maximum number of bytes read from the shared bearer token file (4 KiB).
  public static let maxTokenBytes = 4 * 1024
  /// Required hex character length of a Listensmith bearer token (32 bytes encoded as hex).
  public static let tokenLength = 64
  private static let lowercaseHex = Set("0123456789abcdef".utf8)
  private static let groupOrOtherMask: mode_t = 0o077

  /// Returns the validated 64-char lowercase hex token stored at `url`, refusing symlinks,
  /// non-regular files, wrong ownership, group/other permissions, and oversized or malformed files.
  public static func load(from url: URL) throws -> String {
    let descriptor = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    if descriptor < 0 {
      if errno == ENOENT {
        throw ConfigError.missingToken
      }
      throw ConfigError.unreadableToken
    }
    defer { close(descriptor) }

    var info = stat()
    guard fstat(descriptor, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else {
      throw ConfigError.unreadableToken
    }
    guard info.st_uid == getuid(), (info.st_mode & Self.groupOrOtherMask) == 0 else {
      throw ConfigError.insecureToken
    }

    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: false)
    let data: Data
    do {
      data = try handle.read(upToCount: Self.maxTokenBytes + 1) ?? Data()
    } catch {  // coverage: ignore: OS read failure on open regular file
      throw ConfigError.unreadableToken
    }
    if data.count > Self.maxTokenBytes {
      throw ConfigError.tokenTooLarge(maxBytes: Self.maxTokenBytes)
    }
    guard String(data: data, encoding: .utf8) != nil else {
      throw ConfigError.unreadableToken
    }
    if data.isEmpty
      || data.allSatisfy({ $0 == 0x20 || $0 == 0x09 || $0 == 0x0A || $0 == 0x0D })
    {
      throw ConfigError.emptyToken
    }
    let body = data.last == UInt8(ascii: "\n") ? data.dropLast() : data
    guard body.count == Self.tokenLength,
      body.allSatisfy(Self.lowercaseHex.contains),
      let token = String(bytes: body, encoding: .ascii)
    else {
      throw ConfigError.malformedToken
    }
    return token
  }
}
