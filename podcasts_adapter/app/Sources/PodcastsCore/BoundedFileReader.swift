import Foundation

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Bounded file reader that rejects directories and files exceeding a caller-specified byte cap.
public enum BoundedFileReader {
  /// Reads up to `maxBytes` from a regular file at `url`, returning `nil` if the file is missing,
  /// is a symlink or non-regular file (e.g., a directory or FIFO), or exceeds `maxBytes`.
  public static func readData(at url: URL, maxBytes: Int) -> Data? {
    readDataWithMtime(at: url, maxBytes: maxBytes)?.data
  }

  /// Opens `url` once, inspects `fstat` on the open descriptor to verify it is a regular file
  /// within `maxBytes`, and returns both its bytes and modification timestamp from the same
  /// descriptor (avoiding TOCTOU between `stat` and read).
  public static func readDataWithMtime(
    at url: URL,
    maxBytes: Int
  ) -> (data: Data, modifiedAt: Date)? {
    guard maxBytes >= 0 else {
      return nil
    }
    let descriptor = open(url.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK)
    guard descriptor >= 0 else {
      return nil
    }
    let handle = FileHandle(fileDescriptor: descriptor, closeOnDealloc: true)

    var fileStat = stat()
    guard fstat(descriptor, &fileStat) == 0 else {  // coverage: ignore: fstat on valid open fd
      return nil
    }
    guard (fileStat.st_mode & S_IFMT) == S_IFREG,
      fileStat.st_size >= 0,
      fileStat.st_size <= Int64(maxBytes)
    else {
      return nil
    }

    let data: Data
    do {
      data = try handle.read(upToCount: maxBytes + 1) ?? Data()
    } catch {  // coverage: ignore: OS read failure on open regular file
      return nil
    }
    guard data.count <= maxBytes else {  // coverage: ignore: concurrent file growth after fstat
      return nil
    }

    #if canImport(Darwin)
      let mtimeSeconds =
        Double(fileStat.st_mtimespec.tv_sec)
        + Double(fileStat.st_mtimespec.tv_nsec) / 1_000_000_000.0
    #else
      let mtimeSeconds =
        Double(fileStat.st_mtim.tv_sec)
        + Double(fileStat.st_mtim.tv_nsec) / 1_000_000_000.0
    #endif
    return (data, Date(timeIntervalSince1970: mtimeSeconds))
  }
}
