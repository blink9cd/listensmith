import Foundation

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Internal helper for durable, atomic POSIX file replacement (`O_EXCL` temp file, `fsync`,
/// `renameat`) shared by `QueueStore`, `StatusStore`, `WatermarkStore`, and `InstanceLock`.
enum AtomicWrite {
  private static let privateFileMode: mode_t = 0o600
  private static let privateFolderMode: mode_t = 0o700
  private static let groupOrOtherMask: mode_t = 0o077

  /// Creates `directory` (and any missing parents) without following symlinks at or below
  /// `owned` (defaulting to `directory`), verifying owner-only (`0700`) permissions.
  static func ensureDirectory(_ directory: URL, owning owned: URL? = nil) throws {
    let dirFD = try openPrivateDirectory(
      directory,
      owning: owned,
      makeError: { _, code in NSError(domain: NSPOSIXErrorDomain, code: Int(code)) }
    )
    _ = close(dirFD)
  }

  /// Opens `directory` (creating missing components via `mkdirat` + `openat` with `O_NOFOLLOW`),
  /// verifying that the resulting directory is owned by the current user and has no group/other
  /// permission bits set.
  static func openPrivateDirectory<E: Error>(
    _ directory: URL,
    owning owned: URL? = nil,
    makeError: (_ call: String, _ code: Int32) -> E
  ) throws -> Int32 {
    let target = directory.standardizedFileURL
    let root = (owned ?? directory).standardizedFileURL
    let (base, names) = try missingLevels(of: target, owning: root, makeError: makeError)
    var descriptor = open(base.path, O_RDONLY | O_DIRECTORY | O_CLOEXEC)
    guard descriptor >= 0 else {
      throw makeError("open folder", errno)
    }
    for name in names {
      let parent = descriptor
      defer { _ = close(parent) }
      descriptor = try openLevel(name, in: parent, makeError: makeError)
    }
    var info = stat()
    guard fstat(descriptor, &info) == 0,
      info.st_uid == getuid(),
      (info.st_mode & groupOrOtherMask) == 0
    else {
      _ = close(descriptor)
      throw makeError("folder check", EPERM)
    }
    return descriptor
  }

  private static func openLevel<E: Error>(
    _ name: String,
    in parent: Int32,
    makeError: (_ call: String, _ code: Int32) -> E
  ) throws -> Int32 {
    let made = mkdirat(parent, name, privateFolderMode) == 0
    guard made || errno == EEXIST else {
      throw makeError("mkdir", errno)
    }
    let flags = O_RDONLY | O_NOFOLLOW | O_DIRECTORY | O_CLOEXEC
    let descriptor = openat(parent, name, flags)
    guard descriptor >= 0 else {
      throw makeError("open folder", errno)
    }
    if made {
      _ = fchmod(descriptor, privateFolderMode)
    }
    return descriptor
  }

  private static func missingLevels<E: Error>(
    of folder: URL,
    owning owned: URL,
    makeError: (_ call: String, _ code: Int32) -> E
  ) throws -> (URL, [String]) {
    let parts = folder.pathComponents
    let floor = owned.pathComponents.count - 1
    guard floor > 0, parts.starts(with: owned.pathComponents), !parts.contains("..") else {
      throw makeError("folder path", EINVAL)
    }
    var base = folder.deletingLastPathComponent()
    var names = [folder.lastPathComponent]
    var info = stat()
    while base.pathComponents.count > floor || lstat(base.path, &info) != 0 {
      names.insert(base.lastPathComponent, at: 0)
      base = base.deletingLastPathComponent()
    }
    return (base, names)
  }

  /// Writes `data` atomically to `destination` using a sibling temp file with `tempPrefix`,
  /// anchored on the verified parent directory descriptor (`openat`/`unlinkat`/`renameat`/`fsync`).
  ///
  /// Any POSIX failure is mapped via `makeError(call, errno)` so each store preserves its
  /// typed public error enum.
  static func write<E: Error>(
    _ data: Data,
    to destination: URL,
    tempPrefix: String,
    makeError: (_ call: String, _ code: Int32) -> E
  ) throws {
    let directory = destination.deletingLastPathComponent()
    let dirFD = try openPrivateDirectory(directory, makeError: makeError)
    defer { _ = close(dirFD) }

    let tempName = tempPrefix + UUID().uuidString
    let flags = O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC
    let fileDescriptor = openat(dirFD, tempName, flags, privateFileMode)
    guard fileDescriptor >= 0 else {
      throw makeError("open", errno)
    }

    var renamed = false
    defer {
      if !renamed {
        _ = unlinkat(dirFD, tempName, 0)
      }
    }

    do {
      defer { _ = close(fileDescriptor) }
      try writeAll(data, to: fileDescriptor, makeError: makeError)
      if fsync(fileDescriptor) != 0 {  // coverage: ignore: disk fsync error
        throw makeError("fsync", errno)
      }
    }

    if renameat(dirFD, tempName, dirFD, destination.lastPathComponent) != 0 {
      throw makeError("rename", errno)
    }
    renamed = true
    if fsync(dirFD) != 0 {  // coverage: ignore: disk fsync error on directory
      throw makeError("fsync", errno)
    }
  }

  /// Flushes `directory` metadata to disk so a preceding rename survives a power loss.
  static func syncDirectory<E: Error>(
    _ directory: URL,
    makeError: (_ call: String, _ code: Int32) -> E
  ) throws {
    let dirFD = try openPrivateDirectory(directory, makeError: makeError)
    defer { _ = close(dirFD) }
    if fsync(dirFD) != 0 {  // coverage: ignore: disk fsync error on directory
      throw makeError("fsync", errno)
    }
  }

  private static func writeAll<E: Error>(
    _ data: Data,
    to fileDescriptor: Int32,
    makeError: (_ call: String, _ code: Int32) -> E
  ) throws {
    try data.withUnsafeBytes { raw in
      var offset = 0
      while offset < raw.count {
        guard let base = raw.baseAddress else {  // coverage: ignore: non-empty Data
          break
        }
        let written = posixWrite(fileDescriptor, base.advanced(by: offset), raw.count - offset)
        if written < 0 {  // coverage: ignore: disk write error or EINTR
          if errno == EINTR { continue }  // coverage: ignore: EINTR retry
          throw makeError("write", errno)
        }
        offset += written
      }
    }
  }

  /// Reads up to `maxBytes` from a regular file at `url` without following symlinks.
  static func readBounded<E: Error>(
    from url: URL,
    maxBytes: Int,
    makeError: (_ call: String, _ code: Int32) -> E,
    tooLargeError: E
  ) throws -> Data {
    let fileDescriptor = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
    guard fileDescriptor >= 0 else {
      throw makeError("open", errno)
    }
    defer { _ = close(fileDescriptor) }

    var info = stat()
    guard fstat(fileDescriptor, &info) == 0 else {  // coverage: ignore: fstat on valid open fd
      throw makeError("fstat", errno)
    }
    guard (info.st_mode & S_IFMT) == S_IFREG else {
      throw makeError("fstat", EINVAL)
    }

    var data = Data()
    var buffer = [UInt8](repeating: 0, count: 4096)
    let limit = maxBytes + 1
    while data.count < limit {
      let remaining = min(buffer.count, limit - data.count)
      let count = posixRead(fileDescriptor, &buffer, remaining)
      if count < 0 {  // coverage: ignore: OS read failure or EINTR on open regular file
        if errno == EINTR { continue }  // coverage: ignore: EINTR retry
        throw makeError("read", errno)
      }
      if count == 0 {
        break
      }
      data.append(buffer, count: count)
    }
    guard data.count <= maxBytes else {
      throw tooLargeError
    }
    return data
  }
}

private func posixRead(
  _ fileDescriptor: Int32, _ buffer: UnsafeMutableRawPointer, _ count: Int
) -> Int {
  read(fileDescriptor, buffer, count)
}

private func posixWrite(_ fileDescriptor: Int32, _ buffer: UnsafeRawPointer, _ count: Int) -> Int {
  write(fileDescriptor, buffer, count)
}
