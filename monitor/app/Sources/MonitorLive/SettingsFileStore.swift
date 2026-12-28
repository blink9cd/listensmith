// Real-host file prober and atomic settings writer for the in-app Setup & Doctor flow.
//
// Excluded from coverage as a real-host seam: touches the local filesystem and POSIX rename.
import Darwin
import Foundation
import MonitorCore

/// Checks local paths on the real filesystem.
@MainActor
public final class LocalFileProber: FileProber {
  /// Create a prober over `FileManager.default`.
  public init() {}

  /// Whether `path` exists and is a regular file (following symlinks for executables/scripts).
  public func isFile(atPath path: String) -> Bool {
    var isDir: ObjCBool = false
    return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && !isDir.boolValue
  }

  /// Whether `path` itself is a symbolic link, checked via `lstat`.
  public func isSymlink(atPath path: String) -> Bool {
    var info = stat()
    guard lstat(path, &info) == 0 else { return false }
    return (info.st_mode & S_IFMT) == S_IFLNK
  }
}

/// Atomically writes `settings.json` with mode 0600 inside a 0700 parent folder.
@MainActor
public final class SettingsFileStore: SettingsWriter {
  /// Target `settings.json` file URL.
  public let fileURL: URL

  /// Create a writer targeting `fileURL`.
  public init(fileURL: URL) {
    self.fileURL = fileURL
  }

  /// Create a new private (0600) temp file in `directory` using `O_EXCL | O_NOFOLLOW | O_CLOEXEC`,
  /// `fchmod`, `EINTR`-safe writes, and `fsync`; unlinks on any failure.
  public static func writePrivateTempFile(
    in directory: URL, name: String, data: Data
  ) -> Result<URL, SettingsWriteError> {
    let tempURL = directory.appendingPathComponent(name)
    let fileDescriptor = open(
      tempURL.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
    guard fileDescriptor >= 0 else {
      return .failure(.ioError(String(cString: strerror(errno))))
    }
    let writeResult = writeAllPrivate(fileDescriptor: fileDescriptor, data: data)
    close(fileDescriptor)
    if case .failure(let err) = writeResult {
      try? FileManager.default.removeItem(at: tempURL)
      return .failure(err)
    }
    return .success(tempURL)
  }

  /// Create a new private (0600) temp file inside `dirFd` using
  /// `openat(..., O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)`,
  /// `fchmod`, `EINTR`-safe writes, and `fsync`; unlinks via `unlinkat` on any failure.
  public static func writePrivateTempFile(
    in dirFd: Int32, name: String, data: Data
  ) -> Result<String, SettingsWriteError> {
    let fileDescriptor = openat(
      dirFd, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
    guard fileDescriptor >= 0 else {
      return .failure(.ioError(String(cString: strerror(errno))))
    }
    let writeResult = writeAllPrivate(fileDescriptor: fileDescriptor, data: data)
    close(fileDescriptor)
    if case .failure(let err) = writeResult {
      _ = unlinkat(dirFd, name, 0)
      return .failure(err)
    }
    return .success(name)
  }

  /// Atomically replace `destination` with `source` inside `dirFd` via `renameat`,
  /// unlinking `source` via `unlinkat` on failure.
  public static func renamePrivateTempFile(
    in dirFd: Int32, from source: String, to destination: String
  ) -> Result<Void, SettingsWriteError> {
    if renameat(dirFd, source, dirFd, destination) != 0 {
      let message = String(cString: strerror(errno))
      _ = unlinkat(dirFd, source, 0)
      return .failure(.ioError(message))
    }
    return .success(())
  }

  /// Enforce mode 0600, write all bytes retrying on `EINTR`, and `fsync`.
  private static func writeAllPrivate(
    fileDescriptor: Int32, data: Data
  ) -> Result<Void, SettingsWriteError> {
    if fchmod(fileDescriptor, 0o600) != 0 {
      return .failure(.ioError(String(cString: strerror(errno))))
    }
    return data.withUnsafeBytes { buffer in
      var written = 0
      while written < buffer.count {
        let count = write(
          fileDescriptor, buffer.baseAddress!.advanced(by: written), buffer.count - written)
        if count < 0 {
          if errno == EINTR { continue }
          return .failure(.ioError(String(cString: strerror(errno))))
        }
        written += count
      }
      if fsync(fileDescriptor) != 0 {
        return .failure(.ioError(String(cString: strerror(errno))))
      }
      return .success(())
    }
  }

  /// Whether `path` itself is a symbolic link.
  private static func isSymlink(_ path: String) -> Bool {
    var info = stat()
    guard lstat(path, &info) == 0 else { return false }
    return (info.st_mode & S_IFMT) == S_IFLNK
  }

  /// Open `directory` without following symlinks and enforce mode `0700` on the open descriptor.
  /// Caller owns the returned file descriptor and must close it.
  public static func openPrivateDirectory(at directory: URL) -> Result<Int32, SettingsWriteError> {
    let dirFd = open(directory.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
    guard dirFd >= 0 else {
      let code = errno
      if isSymlink(directory.path) {
        return .failure(.symlinkRefused)
      }
      return .failure(.ioError(String(cString: strerror(code))))
    }
    guard fchmod(dirFd, 0o700) == 0 else {
      let code = errno
      close(dirFd)
      return .failure(.ioError(String(cString: strerror(code))))
    }
    return .success(dirFd)
  }

  /// Refuse symlinks at target or parent, create parent 0700, write temp file 0600,
  /// atomically rename, and `fsync` the parent directory.
  public func writeSettings(_ data: Data) -> Result<Void, SettingsWriteError> {
    let targetPath = fileURL.path
    let parent = fileURL.deletingLastPathComponent()
    if Self.isSymlink(targetPath) || Self.isSymlink(parent.path) {
      return .failure(.symlinkRefused)
    }
    do {
      try FileManager.default.createDirectory(
        at: parent, withIntermediateDirectories: true,
        attributes: [.posixPermissions: NSNumber(value: Int16(0o700))])
    } catch {
      return .failure(.ioError(error.localizedDescription))
    }
    let dirFd: Int32
    switch Self.openPrivateDirectory(at: parent) {
    case .success(let descriptor): dirFd = descriptor
    case .failure(let error): return .failure(error)
    }
    defer { close(dirFd) }
    let tempName = ".settings-\(UUID().uuidString).tmp"
    let staged = Self.writePrivateTempFile(in: dirFd, name: tempName, data: data)
    guard case .success = staged else {
      return staged.map { _ in () }
    }
    let renamed = Self.renamePrivateTempFile(
      in: dirFd, from: tempName, to: fileURL.lastPathComponent)
    if case .failure = renamed {
      return renamed
    }
    _ = fsync(dirFd)
    return .success(())
  }
}
