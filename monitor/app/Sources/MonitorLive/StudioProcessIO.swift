// Non-isolated child-process lifecycle and single-owner non-blocking stderr reader for Studio.
//
// Excluded from coverage as a real-host seam: Darwin POSIX I/O and Foundation Process only.
import Darwin
import Foundation

/// Thread-safe bounded tail buffer for capturing child-process stderr on startup failure.
final class StderrTailBuffer: @unchecked Sendable {
  private static let maxBytes = 4096
  private let lock = NSLock()
  private var data = Data()

  func append(_ chunk: Data) {
    guard !chunk.isEmpty else { return }
    lock.lock()
    defer { lock.unlock() }
    data.append(chunk)
    if data.count > Self.maxBytes {
      data.removeFirst(data.count - Self.maxBytes)
    }
  }

  func reset() {
    lock.lock()
    defer { lock.unlock() }
    data.removeAll(keepingCapacity: true)
  }

  func tailText() -> String {
    lock.lock()
    let snapshot = data
    lock.unlock()
    // Lossy UTF-8 decoding preserves truncated 4 KiB stderr tails instead of returning "".
    // swiftlint:disable:next optional_data_string_conversion
    let decoded = String(decoding: snapshot, as: UTF8.self)
    return decoded.trimmingCharacters(in: .whitespacesAndNewlines)
  }
}

/// Single-owner non-blocking stderr pipe reader backed by `DispatchSourceRead` on a serial queue.
final class StderrPipeReader: @unchecked Sendable {
  private static let maxDrainBytes = 64 * 1024
  private static let eventReadBudget = 16 * 1024
  private let pipe: Pipe
  private let queue = DispatchQueue(
    label: "local.listensmith.monitor.studio-stderr", qos: .utility)
  private let source: DispatchSourceRead
  let buffer: StderrTailBuffer
  private let descriptor: Int32
  private var isClosed = false

  init(pipe: Pipe, buffer: StderrTailBuffer = StderrTailBuffer()) {
    self.pipe = pipe
    self.buffer = buffer
    let readHandle = pipe.fileHandleForReading
    let fileDescriptor = readHandle.fileDescriptor
    self.descriptor = fileDescriptor
    let flags = fcntl(fileDescriptor, F_GETFL)
    if flags >= 0 {
      _ = fcntl(fileDescriptor, F_SETFL, flags | O_NONBLOCK)
    }
    let readSource = DispatchSource.makeReadSource(fileDescriptor: fileDescriptor, queue: queue)
    self.source = readSource
    readSource.setCancelHandler {
      _ = readHandle
    }
    readSource.setEventHandler { [weak self] in
      guard let self, !self.isClosed else { return }
      self.readAvailable(maxBytes: Self.eventReadBudget, deadline: nil)
    }
    readSource.resume()
  }

  func stop() {
    queue.async { [self] in closeOnQueue() }
  }

  func drainAndStop() async {
    await withCheckedContinuation { continuation in
      queue.async { [self] in
        if !isClosed {
          source.cancel()
          isClosed = true
          readAvailable(maxBytes: Self.maxDrainBytes, deadline: Date().addingTimeInterval(0.1))
        }
        continuation.resume()
      }
    }
  }

  private func closeOnQueue() {
    guard !isClosed else { return }
    isClosed = true
    source.cancel()
  }

  private func readAvailable(maxBytes: Int, deadline: Date?) {
    var totalRead = 0
    var chunk = [UInt8](repeating: 0, count: 4096)
    while totalRead < maxBytes {
      if let deadline, Date() >= deadline { break }
      let count = Darwin.read(descriptor, &chunk, chunk.count)
      if count > 0 {
        buffer.append(Data(chunk.prefix(count)))
        totalRead += count
      } else if count == 0 {
        closeOnQueue()
        break
      } else if errno == EINTR {
        continue
      } else {
        break
      }
    }
  }
}

/// Single-owner lock-guarded termination wrapper around a child `Process`.
/// Serializes `terminate()` and `SIGKILL` so async restarts and `willTerminate` never race.
final class TerminableProcess: @unchecked Sendable {
  let process: Process
  private let lock = NSLock()
  private var terminationClaimed = false
  private var sigkillSent = false

  init(_ process: Process) {
    self.process = process
  }

  /// Send `SIGTERM` at most once if the process is still running with a valid PID.
  @discardableResult
  func terminateOnce() -> Bool {
    lock.lock()
    defer { lock.unlock() }
    guard !terminationClaimed else { return false }
    terminationClaimed = true
    guard process.isRunning, process.processIdentifier > 0 else { return false }
    process.terminate()
    return true
  }

  /// Send `SIGKILL` at most once if the process is still running with a valid PID.
  @discardableResult
  func forceKillOnce() -> Bool {
    lock.lock()
    defer { lock.unlock() }
    guard !sigkillSent else { return false }
    let pid = process.processIdentifier
    guard process.isRunning, pid > 0 else { return false }
    sigkillSent = true
    _ = kill(pid, SIGKILL)
    return true
  }
}

/// Non-isolated child-process lifecycle helpers for Studio.
enum StudioProcessIO {
  static func terminateAsync(_ target: TerminableProcess, stderrReader: StderrPipeReader?) async {
    await Task.detached(priority: .utility) {
      if target.process.isRunning {
        target.terminateOnce()
        let deadline = Date().addingTimeInterval(1.5)
        while target.process.isRunning && Date() < deadline {
          try? await Task.sleep(nanoseconds: 25_000_000)
        }
        if target.process.isRunning {
          target.forceKillOnce()
          let killDeadline = Date().addingTimeInterval(0.25)
          while target.process.isRunning && Date() < killDeadline {
            try? await Task.sleep(nanoseconds: 25_000_000)
          }
        }
      }
      stderrReader?.stop()
    }.value
  }

  static func terminateSynchronously(_ target: TerminableProcess, stderrReader: StderrPipeReader?) {
    if target.process.isRunning {
      target.terminateOnce()
      let deadline = Date().addingTimeInterval(0.5)
      while target.process.isRunning && Date() < deadline {
        usleep(25_000)
      }
      if target.process.isRunning {
        target.forceKillOnce()
        let killDeadline = Date().addingTimeInterval(0.1)
        while target.process.isRunning && Date() < killDeadline {
          usleep(25_000)
        }
      }
    }
    stderrReader?.stop()
  }
}
