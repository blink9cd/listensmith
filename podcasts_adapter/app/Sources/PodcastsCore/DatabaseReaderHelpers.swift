import Foundation
import SQLite3

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Low-level SQLite column decoding and POSIX stat/access helpers for `SQLitePodcastsReader`.
extension SQLitePodcastsReader {
  internal static func optionalText(_ stmt: OpaquePointer, index: Int32) -> String? {
    guard sqlite3_column_type(stmt, index) != SQLITE_NULL,
      let cString = sqlite3_column_text(stmt, index)
    else {
      return nil
    }
    return String(cString: cString)
  }

  internal static func nonEmptyText(_ stmt: OpaquePointer, index: Int32) -> String? {
    guard let text = optionalText(stmt, index: index), !text.isEmpty else {
      return nil
    }
    return text
  }

  internal static func optionalInt64(_ stmt: OpaquePointer, index: Int32) -> Int64? {
    guard sqlite3_column_type(stmt, index) != SQLITE_NULL else {
      return nil
    }
    return sqlite3_column_int64(stmt, index)
  }

  internal static func optionalDouble(_ stmt: OpaquePointer, index: Int32) -> Double? {
    let colType = sqlite3_column_type(stmt, index)
    guard colType == SQLITE_FLOAT || colType == SQLITE_INTEGER else { return nil }
    let value = sqlite3_column_double(stmt, index)
    return (value.isFinite && abs(value) <= 1e15) ? value : nil
  }

  internal static func sqliteReadOnlyURI(for path: String) -> String {
    let encoded =
      path
      .replacingOccurrences(of: "%", with: "%25")
      .replacingOccurrences(of: "?", with: "%3F")
      .replacingOccurrences(of: "#", with: "%23")
    return "file:\(encoded)?mode=ro"
  }

  internal static func needsMissingShmFallback(for dbURL: URL) -> Bool {
    let fileManager = FileManager.default
    let walExists = fileManager.fileExists(atPath: dbURL.path + "-wal")
    let shmExists = fileManager.fileExists(atPath: dbURL.path + "-shm")
    return walExists && !shmExists
  }

  /// Returns true when a SQLite error code signals OS or TCC authorization denial.
  internal static func isAuthorizationError(code: Int32) -> Bool {
    let primary = code & 0xFF
    return primary == SQLITE_AUTH || primary == SQLITE_PERM
  }

  internal static func canOpenReadOnly(at path: String) -> Int32? {
    let fileDescriptor = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC)
    if fileDescriptor >= 0 {
      close(fileDescriptor)
      return nil
    }
    return errno
  }

  internal static func isPermissionDenied(at path: String) -> Bool {
    if let err = canOpenReadOnly(at: path) {
      return permissionDeniedErrors.contains(err)
    }
    let walPath = path + "-wal"
    if access(walPath, F_OK) == 0, let walErr = canOpenReadOnly(at: walPath) {
      return permissionDeniedErrors.contains(walErr)
    }
    return false
  }

  internal static func statFile(at path: String, required: Bool) throws -> FileStat? {
    var info = stat()
    if stat(path, &info) == 0 {
      #if canImport(Darwin)
        let mtimeSec = Int64(info.st_mtimespec.tv_sec)
        let mtimeNsec = Int64(info.st_mtimespec.tv_nsec)
      #else
        let mtimeSec = Int64(info.st_mtim.tv_sec)
        let mtimeNsec = Int64(info.st_mtim.tv_nsec)
      #endif
      return FileStat(
        size: Int64(info.st_size),
        mtimeSeconds: mtimeSec,
        mtimeNanoseconds: mtimeNsec
      )
    }

    let err = errno
    if err == EACCES || err == EPERM {
      throw DatabaseAccessError.permissionDenied
    }
    if err == ENOENT || err == ENOTDIR {
      if required {
        throw DatabaseAccessError.notFound
      }
      return nil
    }
    throw DatabaseAccessError.sqliteError(err, String(cString: strerror(err)))
  }
}
