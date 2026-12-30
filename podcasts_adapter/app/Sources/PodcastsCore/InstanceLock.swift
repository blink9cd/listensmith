import Foundation

#if canImport(Darwin)
  import Darwin
#elseif canImport(Glibc)
  import Glibc
#endif

/// Outcome of attempting to acquire the adapter's single-instance `flock` lock.
public enum InstanceLockAttempt: Sendable {
  /// Lock acquired; keep the `InstanceLock` alive for the lifetime of the process.
  case acquired(InstanceLock)
  /// Another process already holds the exclusive lock.
  case held
  /// Lock file or parent directory could not be opened safely (e.g., symlink or permission error).
  case unopenable
}

/// Exclusive single-instance `flock` lock backed by a private `0600` `O_NOFOLLOW` file.
public final class InstanceLock: Sendable {
  private static let privateFileMode: mode_t = 0o600
  private static let groupOrOtherMask: mode_t = 0o077

  private let descriptor: Int32

  private init(descriptor: Int32) {
    self.descriptor = descriptor
  }

  /// Acquires a non-blocking exclusive `flock` on `url` without following symlinks on the parent
  /// directory or lock file itself, verifying owner-only permissions on both.
  public static func acquire(at url: URL) -> InstanceLockAttempt {
    let directory = url.deletingLastPathComponent()
    let dirFD: Int32
    do {
      dirFD = try AtomicWrite.openPrivateDirectory(
        directory,
        makeError: { _, code in NSError(domain: NSPOSIXErrorDomain, code: Int(code)) }
      )
    } catch {
      return .unopenable
    }
    defer { _ = close(dirFD) }

    let flags = O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC
    let fileDescriptor = openat(dirFD, url.lastPathComponent, flags, privateFileMode)
    guard fileDescriptor >= 0 else {
      return .unopenable
    }

    var info = stat()
    guard fstat(fileDescriptor, &info) == 0,
      (info.st_mode & S_IFMT) == S_IFREG,
      info.st_uid == getuid(),
      (info.st_mode & groupOrOtherMask) == 0,
      fchmod(fileDescriptor, privateFileMode) == 0
    else {
      _ = close(fileDescriptor)
      return .unopenable
    }

    guard flock(fileDescriptor, LOCK_EX | LOCK_NB) == 0 else {
      let err = errno
      _ = close(fileDescriptor)
      // Both Darwin and Linux glibc define EWOULDBLOCK == EAGAIN; other errnos are kernel errors.
      guard err == EWOULDBLOCK
      else {  // coverage: ignore: kernel flock error
        return .unopenable
      }
      return .held
    }
    return .acquired(InstanceLock(descriptor: fileDescriptor))
  }

  deinit {
    _ = close(descriptor)
  }
}
