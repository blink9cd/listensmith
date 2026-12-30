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

  private static let privateFolderMode: mode_t = 0o700
  private static let groupOrOtherMask: mode_t = 0o077

  /// Open `directory` (creating missing components via `mkdirat` + `openat` with
  /// `O_NOFOLLOW | O_DIRECTORY | O_CLOEXEC`), verifying that the resulting directory is owned
  /// by the current user and has no group/other permission bits set. When `owning` is provided
  /// and is an ancestor of `directory`, `owning` itself and every descendant level below it
  /// are opened without following symlinks. Caller owns the returned file descriptor and must
  /// close it.
  public static func openPrivateDirectory(
    at directory: URL, owning owned: URL? = nil
  ) -> Result<Int32, SettingsWriteError> {
    let target = directory.standardizedFileURL
    let base: URL
    let names: [String]
    switch missingLevels(of: target, owning: owned?.standardizedFileURL) {
    case .success(let pair): (base, names) = pair
    case .failure(let error): return .failure(error)
    }
    var dirFd = open(base.path, O_RDONLY | O_DIRECTORY | O_CLOEXEC)
    guard dirFd >= 0 else {
      return .failure(.ioError(String(cString: strerror(errno))))
    }
    for name in names {
      let parentFd = dirFd
      defer { close(parentFd) }
      switch openLevel(name, in: parentFd) {
      case .success(let childFd): dirFd = childFd
      case .failure(let error): return .failure(error)
      }
    }
    var dirInfo = stat()
    guard fstat(dirFd, &dirInfo) == 0 else {
      let code = errno
      close(dirFd)
      return .failure(.ioError(String(cString: strerror(code))))
    }
    guard dirInfo.st_uid == getuid() else {
      close(dirFd)
      return .failure(.ioError("settings directory is not owned by the current user"))
    }
    guard (dirInfo.st_mode & groupOrOtherMask) == 0 else {
      close(dirFd)
      return .failure(.ioError("settings directory has group or other permissions set"))
    }
    return .success(dirFd)
  }

  /// Create `name` inside `parentFd` with mode `0700` if absent, then open it without
  /// following symlinks.
  private static func openLevel(_ name: String, in parentFd: Int32) -> Result<
    Int32, SettingsWriteError
  > {
    let made = mkdirat(parentFd, name, privateFolderMode) == 0
    guard made || errno == EEXIST else {
      return .failure(.ioError(String(cString: strerror(errno))))
    }
    let childFd = openat(parentFd, name, O_RDONLY | O_NOFOLLOW | O_DIRECTORY | O_CLOEXEC)
    guard childFd >= 0 else {
      let code = errno
      var entryInfo = stat()
      if fstatat(parentFd, name, &entryInfo, AT_SYMLINK_NOFOLLOW) == 0,
        (entryInfo.st_mode & S_IFMT) == S_IFLNK
      {
        return .failure(.symlinkRefused)
      }
      return .failure(.ioError(String(cString: strerror(code))))
    }
    if made {
      _ = fchmod(childFd, privateFolderMode)
    }
    return .success(childFd)
  }

  /// Find the deepest existing ancestor above `owning` (or `folder` when nil) and the component
  /// names below it, so `owning` and every descendant level are opened without following symlinks.
  private static func missingLevels(
    of folder: URL, owning owned: URL? = nil
  ) -> Result<(URL, [String]), SettingsWriteError> {
    let parts = folder.pathComponents
    let floor: Int
    if let root = owned, parts.starts(with: root.pathComponents) {
      floor = root.pathComponents.count - 1
    } else {
      floor = parts.count - 1
    }
    guard floor > 0, !parts.contains("..") else {
      return .failure(.ioError(String(cString: strerror(EINVAL))))
    }
    var base = folder.deletingLastPathComponent()
    var names = [folder.lastPathComponent]
    var info = stat()
    while base.pathComponents.count > floor || lstat(base.path, &info) != 0 {
      names.insert(base.lastPathComponent, at: 0)
      base = base.deletingLastPathComponent()
    }
    return .success((base, names))
  }

  /// Verify via `fstatat(AT_SYMLINK_NOFOLLOW)` that `name` inside `dirFd` is not a symlink
  /// and, if present, is owned by the current user.
  private static func checkTargetEntry(in dirFd: Int32, name: String) -> Result<
    Void, SettingsWriteError
  > {
    var info = stat()
    if fstatat(dirFd, name, &info, AT_SYMLINK_NOFOLLOW) != 0 {
      if errno == ENOENT { return .success(()) }
      return .failure(.ioError(String(cString: strerror(errno))))
    }
    if (info.st_mode & S_IFMT) == S_IFLNK {
      return .failure(.symlinkRefused)
    }
    guard info.st_uid == getuid() else {
      return .failure(.ioError("settings file is not owned by the current user"))
    }
    return .success(())
  }

  /// Refuse symlinks at target or parent, create parent 0700, write temp file 0600,
  /// atomically rename, and `fsync` the parent directory.
  public func writeSettings(_ data: Data) -> Result<Void, SettingsWriteError> {
    let parent = fileURL.deletingLastPathComponent()
    let grandparent = parent.deletingLastPathComponent()
    let owning = grandparent.lastPathComponent == "listensmith" ? grandparent : nil
    let dirFd: Int32
    switch Self.openPrivateDirectory(at: parent, owning: owning) {
    case .success(let descriptor): dirFd = descriptor
    case .failure(let error): return .failure(error)
    }
    defer { close(dirFd) }
    let targetName = fileURL.lastPathComponent
    if case .failure(let error) = Self.checkTargetEntry(in: dirFd, name: targetName) {
      return .failure(error)
    }
    let tempName = ".settings-\(UUID().uuidString).tmp"
    let staged = Self.writePrivateTempFile(in: dirFd, name: tempName, data: data)
    guard case .success = staged else {
      return staged.map { _ in () }
    }
    if case .failure(let error) = Self.checkTargetEntry(in: dirFd, name: targetName) {
      _ = unlinkat(dirFd, tempName, 0)
      return .failure(error)
    }
    let renamed = Self.renamePrivateTempFile(in: dirFd, from: tempName, to: targetName)
    if case .failure = renamed {
      return renamed
    }
    if fsync(dirFd) != 0 {
      return .failure(.ioError(String(cString: strerror(errno))))
    }
    return .success(())
  }
}
