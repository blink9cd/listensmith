import Foundation

/// A one-connection HTTP listener the test itself owns, on 127.0.0.1 at a port the kernel
/// picks. It reaches no host service: it exists only so the real event source can be
/// proven at its socket boundary.
///
/// Every blocking call is bounded: `poll` waits 50 ms at a time, and the accepted socket
/// reads and writes with a 2 s timeout. `stop` closes every descriptor. The serving thread
/// holds the server until it has answered, so `deinit` cannot be relied on to stop it: each
/// test's `defer { server.stop() }` is what keeps a failing test from leaving a listener.
final class LoopbackServer: @unchecked Sendable {
  /// The port the kernel gave the listener.
  let port: Int
  private let listener: Int32
  private let lock = NSLock()
  private var stopped = false
  private let finished = DispatchSemaphore(value: 0)
  /// How long one poll of the listener waits, in milliseconds.
  private static let pollMilliseconds: Int32 = 50
  /// The read and write timeout on the accepted socket, in seconds.
  private static let socketTimeoutSeconds = 2
  /// The most of a request read.
  private static let maxRequestBytes = 65_536

  /// A listener answering one connection with `reply`, then closing it; when `holdOpen` is true,
  /// keeps the accepted connection open without replying until `stop()` is called.
  init(reply: Data, holdOpen: Bool = false) throws {
    listener = try Self.bindLoopback()
    port = try Self.boundPort(of: listener)
    Thread { [self] in serve(reply, holdOpen: holdOpen) }.start()
  }

  deinit {
    stop()
  }

  /// Stop serving and close the listener; safe to call more than once.
  func stop() {
    let first = lock.withLock {
      defer { stopped = true }
      return !stopped
    }
    guard first else { return }
    _ = finished.wait(timeout: .now() + .seconds(5))
    close(listener)
  }

  private var isStopped: Bool {
    lock.withLock { stopped }
  }

  /// The request bytes read from the one connection: its head, and the body its
  /// `Content-Length` states. Empty until a request has been read.
  var received: Data {
    lock.withLock { request }
  }
  private var request = Data()

  /// Accept one connection, read its request head, write `reply` (or hold open until stopped),
  /// and close.
  private func serve(_ reply: Data, holdOpen: Bool) {
    defer { finished.signal() }
    while !isStopped {
      var entry = pollfd(fd: listener, events: Int16(POLLIN), revents: 0)
      guard poll(&entry, 1, Self.pollMilliseconds) > 0 else { continue }
      let connection = accept(listener, nil, nil)
      guard connection >= 0 else { continue }
      Self.configure(connection)
      let read = Self.readRequest(connection)
      lock.withLock { request = read }
      if holdOpen {
        while !isStopped {
          var peer = pollfd(fd: connection, events: Int16(POLLIN), revents: 0)
          if poll(&peer, 1, Self.pollMilliseconds) > 0 { break }
        }
      } else {
        Self.writeAll(reply, to: connection)
      }
      close(connection)
      return
    }
  }

  /// A stream socket bound to 127.0.0.1 at port 0 and listening.
  private static func bindLoopback() throws -> Int32 {
    let descriptor = socket(AF_INET, SOCK_STREAM, 0)
    guard descriptor >= 0 else { throw POSIXError(.EIO) }
    var address = sockaddr_in()
    address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    address.sin_family = sa_family_t(AF_INET)
    address.sin_port = 0
    address.sin_addr.s_addr = in_addr_t(INADDR_LOOPBACK).bigEndian
    let bound = withUnsafePointer(to: &address) {
      $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
        bind(descriptor, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
      }
    }
    guard bound == 0, listen(descriptor, 4) == 0 else {
      close(descriptor)
      throw POSIXError(.EADDRNOTAVAIL)
    }
    return descriptor
  }

  /// The port `descriptor` is bound to.
  private static func boundPort(of descriptor: Int32) throws -> Int {
    var address = sockaddr_in()
    var length = socklen_t(MemoryLayout<sockaddr_in>.size)
    let named = withUnsafeMutablePointer(to: &address) {
      $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(descriptor, $0, &length) }
    }
    guard named == 0 else { throw POSIXError(.EIO) }
    return Int(UInt16(bigEndian: address.sin_port))
  }

  /// No SIGPIPE when the client has gone, and bounded reads and writes.
  private static func configure(_ connection: Int32) {
    var enabled: Int32 = 1
    setsockopt(connection, SOL_SOCKET, SO_NOSIGPIPE, &enabled, socklen_t(MemoryLayout<Int32>.size))
    var timeout = timeval(tv_sec: socketTimeoutSeconds, tv_usec: 0)
    let size = socklen_t(MemoryLayout<timeval>.size)
    setsockopt(connection, SOL_SOCKET, SO_RCVTIMEO, &timeout, size)
    setsockopt(connection, SOL_SOCKET, SO_SNDTIMEO, &timeout, size)
  }

  /// Read until the request head's blank line and then the body its `Content-Length`
  /// states, the cap, or the timeout; return what was read.
  private static func readRequest(_ connection: Int32) -> Data {
    var data = Data()
    let end = Data("\r\n\r\n".utf8)
    while data.count < maxRequestBytes, data.range(of: end) == nil {
      guard readMore(connection, into: &data) else { return data }
    }
    guard let headEnd = data.range(of: end)?.upperBound else { return data }
    let wanted = headEnd + statedLength(in: data[..<headEnd])
    while data.count < min(wanted, maxRequestBytes) {
      guard readMore(connection, into: &data) else { return data }
    }
    return data
  }

  /// Append one read's bytes to `data`; false at the end of the stream, an error, or a
  /// timeout.
  private static func readMore(_ connection: Int32, into data: inout Data) -> Bool {
    var buffer = [UInt8](repeating: 0, count: 4096)
    let count = read(connection, &buffer, buffer.count)
    if count <= 0 { return false }
    data.append(contentsOf: buffer[0..<count])
    return true
  }

  /// The `Content-Length` a request head states, or 0 when it states none.
  private static func statedLength(in head: Data) -> Int {
    let lines = (String(bytes: head, encoding: .utf8) ?? "").split(separator: "\r\n")
    let prefix = "content-length:"
    for line in lines where line.lowercased().hasPrefix(prefix) {
      return Int(line.dropFirst(prefix.count).trimmingCharacters(in: .whitespaces)) ?? 0
    }
    return 0
  }

  /// Write every byte of `data`, stopping at the first error.
  private static func writeAll(_ data: Data, to connection: Int32) {
    var offset = 0
    while offset < data.count {
      let written = data[offset...].withUnsafeBytes { write(connection, $0.baseAddress, $0.count) }
      if written <= 0 { return }
      offset += written
    }
  }
}
