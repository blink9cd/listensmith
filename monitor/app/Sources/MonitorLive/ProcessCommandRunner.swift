// The status commands, run as real processes.
//
// Excluded from coverage as a real-host seam: it only spawns a command, reads its output,
// and reports how it ended. Every judgment about the answer is MonitorCore's, and tested
// there; this file's behavior at the process boundary is proven by MonitorLiveTests.
import Foundation
import MonitorCore
import os

/// `CommandRunner` over `posix_spawn`: each command runs in a process group of its own,
/// with standard input and error on /dev/null and its output capped, and always reports by
/// its timeout plus `graceSeconds`.
///
/// The deadline, not end-of-file, ends the wait: a grandchild that inherited standard
/// output can hold the pipe open after the command itself is gone, so the reader polls
/// and gives up when told, and the whole process group is killed at the timeout.
@MainActor
public final class ProcessCommandRunner: CommandRunner {
  /// The most standard output kept, in bytes; a status answer is a few hundred. Output past
  /// it is read and dropped, so the pipe never fills and stalls the command.
  nonisolated public static let maxOutputBytes = 1 << 20
  /// How long to wait, after the timeout's kill or after the command exits, for the
  /// output to reach its end before reporting without it.
  nonisolated public static let graceSeconds: Double = 2

  /// A runner over real processes.
  public init() {}

  /// Run `command` off the main thread, then report on the main actor.
  public func run(
    _ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void
  ) {
    DispatchQueue.global(qos: .utility).async {
      let outcome = Self.runBlocking(command)
      Task { @MainActor in done(outcome) }
    }
  }

  /// Run `command` to its end or its timeout, blocking the calling thread for at most the
  /// timeout, plus `graceSeconds`, plus one second for the reader to stop.
  nonisolated static func runBlocking(_ command: Command) -> CommandOutcome {
    let spawned: SpawnedGroup
    do {
      spawned = try SpawnedGroup(command)
    } catch {
      return .couldNotStart(error.description)
    }
    let reader = OutputReader(descriptor: spawned.output, cap: maxOutputBytes)
    let exited = DispatchSemaphore(value: 0)
    let status = OSAllocatedUnfairLock<Int32?>(initialState: nil)
    Thread {
      let code = spawned.waitForExit()
      status.withLock { $0 = code }
      exited.signal()
    }.start()
    let deadline = DispatchTime.now() + command.timeoutSeconds
    let inTime = exited.wait(timeout: deadline) == .success
    if !inTime { spawned.killGroup() }
    // After an exit, a stray child may still hold the pipe; after a kill, the reader needs
    // a moment to see the end. Either way the wait is bounded, and anything left in the
    // group is killed so nothing outlives the report.
    if !reader.finished(within: graceSeconds) { spawned.killGroup() }
    let output = reader.stop()
    guard inTime, let code = status.withLock({ $0 }) else { return .timedOut }
    return .exited(code: code, output: output)
  }
}

/// Why a command could not start.
struct SpawnError: Error {
  /// What failed, with the system's reason.
  let description: String
}

/// A command spawned as the leader of a new process group, its standard output on a pipe.
private struct SpawnedGroup: Sendable {
  /// The command's process id, which is also its group id.
  let pid: pid_t
  /// The pipe's read end, nonblocking; the reader owns and closes it.
  let output: Int32

  /// Spawn `command`, or throw why it could not start.
  init(_ command: Command) throws(SpawnError) {
    var ends: [Int32] = [-1, -1]
    guard pipe(&ends) == 0 else { throw Self.failure("pipe", errno) }
    let (readEnd, writeEnd) = (ends[0], ends[1])
    let result = Self.spawn(command, stdout: writeEnd)
    close(writeEnd)
    let pid: pid_t
    switch result {
    case .success(let spawned):
      pid = spawned
    case .failure(let error):
      close(readEnd)
      throw error
    }
    _ = fcntl(readEnd, F_SETFL, fcntl(readEnd, F_GETFL) | O_NONBLOCK)
    self.pid = pid
    output = readEnd
  }

  /// Wait for the command itself to exit; its exit code, or 128 plus the killing signal.
  func waitForExit() -> Int32 {
    var status: Int32 = 0
    while waitpid(pid, &status, 0) == -1, errno == EINTR {}
    let signal = status & 0x7f
    return signal == 0 ? (status >> 8) & 0xff : 128 + signal
  }

  /// Kill every process in the command's group, strays included.
  func killGroup() {
    kill(-pid, SIGKILL)
  }

  /// `posix_spawn` of `command` in a new group, standard output on `stdout`, standard input
  /// and error on /dev/null, and no other descriptor inherited.
  private static func spawn(_ command: Command, stdout: Int32) -> Result<pid_t, SpawnError> {
    var actions: posix_spawn_file_actions_t?
    var attributes: posix_spawnattr_t?
    // Each init is checked before its destroy is armed: destroying one that was never
    // initialized is undefined.
    var code = posix_spawn_file_actions_init(&actions)
    guard code == 0 else { return .failure(failure("posix_spawn_file_actions_init", code)) }
    defer { posix_spawn_file_actions_destroy(&actions) }
    code = posix_spawnattr_init(&attributes)
    guard code == 0 else { return .failure(failure("posix_spawnattr_init", code)) }
    defer { posix_spawnattr_destroy(&attributes) }
    // A setup step that fails refuses the spawn, so a command never starts without its own
    // group or its redirections. Each `check` runs in order and the first failure stops.
    do throws(SpawnError) {
      try check(
        "posix_spawn_file_actions_addopen",
        posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, "/dev/null", O_RDONLY, 0))
      try check(
        "posix_spawn_file_actions_adddup2",
        posix_spawn_file_actions_adddup2(&actions, stdout, STDOUT_FILENO))
      try check(
        "posix_spawn_file_actions_addopen",
        posix_spawn_file_actions_addopen(&actions, STDERR_FILENO, "/dev/null", O_WRONLY, 0))
      try check(
        "posix_spawnattr_setflags",
        posix_spawnattr_setflags(
          &attributes, Int16(POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_CLOEXEC_DEFAULT)))
      try check("posix_spawnattr_setpgroup", posix_spawnattr_setpgroup(&attributes, 0))
    } catch {
      return .failure(error)
    }
    return launch(command, actions: &actions, attributes: &attributes)
  }

  /// Throw a spawn error naming `call` when its return `code` is not 0.
  private static func check(_ call: String, _ code: Int32) throws(SpawnError) {
    guard code == 0 else { throw failure(call, code) }
  }

  /// `posix_spawn` of `command` with the prepared `actions` and `attributes`.
  private static func launch(
    _ command: Command, actions: inout posix_spawn_file_actions_t?,
    attributes: inout posix_spawnattr_t?
  ) -> Result<pid_t, SpawnError> {
    let argv = [command.executable] + command.arguments
    var cArgs = argv.map { strdup($0) } + [nil]
    defer { for arg in cArgs { free(arg) } }
    var pid: pid_t = 0
    let code = posix_spawn(&pid, command.executable, &actions, &attributes, &cArgs, environ)
    return code == 0 ? .success(pid) : .failure(failure("posix_spawn", code))
  }

  /// A spawn error naming `call` and the system's text for `code`.
  private static func failure(_ call: String, _ code: Int32) -> SpawnError {
    SpawnError(description: "\(call): \(String(cString: strerror(code)))")
  }
}

/// Reads a nonblocking descriptor on its own thread until its end, a stop, or an error,
/// keeping at most `cap` bytes, and closes it when done.
private final class OutputReader: Sendable {
  /// What the reader has, and whether it has been told to stop.
  private struct State {
    var kept = Data()
    var stopped = false
  }

  /// How long one poll waits, in milliseconds, before checking for a stop.
  private static let pollMilliseconds: Int32 = 50
  /// How much one read takes.
  private static let readSize = 64 * 1024

  private let state = OSAllocatedUnfairLock(initialState: State())
  private let done = DispatchSemaphore(value: 0)

  /// A reader of `descriptor`, started at once.
  init(descriptor: Int32, cap: Int) {
    Thread { [self] in
      drain(descriptor, cap: cap)
      close(descriptor)
      done.signal()
    }.start()
  }

  /// Whether the output reached its end within `seconds`.
  func finished(within seconds: Double) -> Bool {
    guard done.wait(timeout: .now() + seconds) == .success else { return false }
    done.signal()  // Left signaled, so a later `stop` does not wait again.
    return true
  }

  /// Tell the reader to stop, wait for it (a poll at most), and return what it kept.
  func stop() -> Data {
    state.withLock { $0.stopped = true }
    _ = done.wait(timeout: .now() + .seconds(1))
    return state.withLock { $0.kept }
  }

  /// Read until end-of-file, an error, or a stop.
  private func drain(_ descriptor: Int32, cap: Int) {
    var buffer = [UInt8](repeating: 0, count: Self.readSize)
    while !state.withLock({ $0.stopped }) {
      var entry = pollfd(fd: descriptor, events: Int16(POLLIN), revents: 0)
      let ready = poll(&entry, 1, Self.pollMilliseconds)
      if ready == 0 || (ready < 0 && errno == EINTR) { continue }
      let count = read(descriptor, &buffer, buffer.count)
      if count < 0, errno == EAGAIN || errno == EINTR { continue }
      guard count > 0 else { return }
      let chunk = Data(buffer[0..<count])
      state.withLock { state in
        state.kept.append(chunk.prefix(max(cap - state.kept.count, 0)))
      }
    }
  }
}
