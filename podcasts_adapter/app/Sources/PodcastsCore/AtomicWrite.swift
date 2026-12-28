import Foundation

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Internal helper for durable, atomic POSIX file replacement (`O_EXCL` temp file, `fsync`,
/// `rename`) shared by `QueueStore`, `StatusStore`, and `WatermarkStore`.
enum AtomicWrite {
  private static let privateFileMode: mode_t = 0o600
  private static let privateFolderMode: Int = 0o700

  /// Creates `directory` (and any missing parents) with owner-only (`0700`) permissions.
  static func ensureDirectory(_ directory: URL) throws {
    try FileManager.default.createDirectory(
      at: directory,
      withIntermediateDirectories: true,
      attributes: [.posixPermissions: privateFolderMode]
    )
  }

  /// Writes `data` atomically to `destination` using a sibling temp file with `tempPrefix`.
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
    try ensureDirectory(directory)

    let tempURL = directory.appendingPathComponent(tempPrefix + UUID().uuidString)
    let flags = O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC
    let fileDescriptor = open(tempURL.path, flags, privateFileMode)
    guard fileDescriptor >= 0 else {
      throw makeError("open", errno)
    }

    var renamed = false
    defer {
      if !renamed {
        _ = unlink(tempURL.path)
      }
    }

    do {
      defer { _ = close(fileDescriptor) }
      try writeAll(data, to: fileDescriptor, makeError: makeError)
      if fsync(fileDescriptor) != 0 {  // coverage: ignore: disk fsync error
        throw makeError("fsync", errno)
      }
    }

    if rename(tempURL.path, destination.path) != 0 {
      throw makeError("rename", errno)
    }
    renamed = true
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
