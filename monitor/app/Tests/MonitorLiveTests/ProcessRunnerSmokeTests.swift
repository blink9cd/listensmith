import Foundation
import MonitorCore
import Testing

@testable import MonitorLive

// The live runner at its process boundary, over throwaway /bin/sh scripts in a temporary
// folder of the test's own. Nothing here reads or writes outside that folder.

/// A temporary folder holding one script, removed when the test ends.
private struct Scratch: ~Copyable {
  let folder: URL

  init() throws {
    folder = FileManager.default.temporaryDirectory
      .appendingPathComponent("monitor-smoke-\(UUID().uuidString)", isDirectory: true)
    try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  }

  deinit {
    try? FileManager.default.removeItem(at: folder)
  }

  /// A command running `body` with /bin/sh, stopped after `timeout` seconds.
  func script(_ body: String, timeout: Double = 10) throws -> Command {
    let file = folder.appendingPathComponent("script.sh")
    try Data(body.utf8).write(to: file)
    return Command(executable: "/bin/sh", arguments: [file.path], timeoutSeconds: timeout)
  }
}

/// Run `command` through the live runner and wait for its one report.
@MainActor
private func run(_ command: Command) async -> CommandOutcome {
  await withCheckedContinuation { continuation in
    ProcessCommandRunner().run(command) { continuation.resume(returning: $0) }
  }
}

/// Run `command` as `run` does, with the seconds it took on the monotonic clock.
@MainActor
private func timedRun(_ command: Command) async -> (CommandOutcome, Double) {
  let start = ProcessInfo.processInfo.systemUptime
  let result = await run(command)
  return (result, ProcessInfo.processInfo.systemUptime - start)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func anExitCodeAndItsOutputArrive() async throws {
  let scratch = try Scratch()
  let outcome = await run(try scratch.script("printf 'hello'\nexit 3\n"))
  #expect(outcome == .exited(code: 3, output: Data("hello".utf8)))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aMissingExecutableCouldNotStart() async throws {
  let scratch = try Scratch()
  let missing = scratch.folder.appendingPathComponent("no-such-program").path
  let outcome = await run(Command(executable: missing, arguments: [], timeoutSeconds: 5))
  guard case .couldNotStart = outcome else {
    Issue.record("expected couldNotStart, got \(outcome)")
    return
  }
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aCommandPastItsTimeoutIsStoppedInTime() async throws {
  let scratch = try Scratch()
  let command = try scratch.script("sleep 30\n", timeout: 1)
  let (outcome, seconds) = await timedRun(command)
  #expect(outcome == .timedOut)
  #expect(seconds < 1 + ProcessCommandRunner.graceSeconds + 2)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aChildHoldingStdoutCannotOutlastTheDeadline() async throws {
  // The regression for a hung status: a grandchild that inherited stdout keeps the pipe
  // open after the shell is killed, so waiting for end-of-file alone never returns.
  let scratch = try Scratch()
  let command = try scratch.script("sleep 30 &\nsleep 30\n", timeout: 1)
  let (outcome, seconds) = await timedRun(command)
  #expect(outcome == .timedOut)
  #expect(seconds < 1 + ProcessCommandRunner.graceSeconds + 2)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func anExitLeavingAChildHoldingStdoutStillReports() async throws {
  let scratch = try Scratch()
  let pidFile = scratch.folder.appendingPathComponent("child.pid")
  let command = try scratch.script(
    "sleep 30 &\necho $! > '\(pidFile.path)'\nprintf 'done'\nexit 0\n", timeout: 10)
  let (outcome, seconds) = await timedRun(command)
  #expect(outcome == .exited(code: 0, output: Data("done".utf8)))
  #expect(seconds < ProcessCommandRunner.graceSeconds + 2)
  // The stray child was in the command's process group, so it was killed with it.
  let text = try String(contentsOf: pidFile, encoding: .utf8)
  let pid = try #require(Int32(text.trimmingCharacters(in: .whitespacesAndNewlines)))
  #expect(await processGone(pid))
}

/// Whether `pid` is gone within two seconds, polled every 50 ms: a killed process is reaped
/// by its new parent a moment after the signal, not at once.
private func processGone(_ pid: Int32) async -> Bool {
  for _ in 0..<40 {
    if kill(pid, 0) == -1 { return true }
    try? await Task.sleep(for: .milliseconds(50))
  }
  return false
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func outputPastTheCapIsReadAndDropped() async throws {
  let scratch = try Scratch()
  let cap = ProcessCommandRunner.maxOutputBytes
  // Twice the cap, so the pipe would fill and stall the command if it were not drained.
  let command = try scratch.script(
    "head -c \(cap * 2) /dev/zero\nexit 0\n", timeout: 20)
  let outcome = await run(command)
  guard case .exited(let code, let output) = outcome else {
    Issue.record("expected an exit, got \(outcome)")
    return
  }
  #expect(code == 0)
  #expect(output.count == cap)
}
