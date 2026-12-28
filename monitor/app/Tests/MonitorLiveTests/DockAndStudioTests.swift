// Smoke tests for LoopbackWebView navigation policy (H3) and StderrPipeReader (M13).
import Foundation
import Testing

@testable import MonitorLive

@MainActor
@Test func navigationDecisionEnforcesLoopbackOnlyDownloadsAndSchemes() throws {
  let loopbackHTTP = try #require(URL(string: "http://127.0.0.1:47833/"))
  let loopbackLocalhost = try #require(URL(string: "http://localhost:47832/export"))
  let aboutBlank = try #require(URL(string: "about:blank"))
  let externalHTTPS = try #require(URL(string: "https://example.com/docs"))
  let fileURL = try #require(URL(string: "file:///etc/hosts"))
  let dataURL = try #require(URL(string: "data:text/html,hello"))
  let jsURL = try #require(URL(string: "javascript:alert(1)"))
  let customURL = try #require(URL(string: "custom-app://open"))

  // Missing URL is always canceled.
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: nil, shouldPerformDownload: false)
      == .cancel)
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: nil, shouldPerformDownload: true)
      == .cancel)

  // Downloads are only permitted for loopback HTTP/HTTPS origins.
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: loopbackHTTP, shouldPerformDownload: true)
      == .download)
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(
      for: loopbackLocalhost, shouldPerformDownload: true) == .download)
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: externalHTTPS, shouldPerformDownload: true)
      == .cancel)
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: fileURL, shouldPerformDownload: true)
      == .cancel)

  // Regular navigations allow loopback and about:blank, open external web externally, block others.
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: loopbackHTTP, shouldPerformDownload: false)
      == .allow)
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: aboutBlank, shouldPerformDownload: false)
      == .allow)
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: externalHTTPS, shouldPerformDownload: false)
      == .openExternally(externalHTTPS))
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: fileURL, shouldPerformDownload: false)
      == .cancel)
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: dataURL, shouldPerformDownload: false)
      == .cancel)
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: jsURL, shouldPerformDownload: false)
      == .cancel)
  #expect(
    LoopbackWebView.Coordinator.navigationDecision(for: customURL, shouldPerformDownload: false)
      == .cancel)
}

@Test func stderrPipeReaderCapturesAndDrainsWithoutBlocking() async throws {
  let pipe = Pipe()
  let buffer = StderrTailBuffer()
  let reader = StderrPipeReader(pipe: pipe, buffer: buffer)

  try pipe.fileHandleForWriting.write(contentsOf: Data("studio error line 1\n".utf8))
  try pipe.fileHandleForWriting.write(contentsOf: Data("studio error line 2\n".utf8))
  try pipe.fileHandleForWriting.close()

  await reader.drainAndStop()
  let text = buffer.tailText()
  #expect(text.contains("studio error line 1"))
  #expect(text.contains("studio error line 2"))
}

@Test func stderrTailBufferPreservesTailAcrossTruncatedMultibyteUTF8() {
  let buffer = StderrTailBuffer()
  // Fill 4096 bytes with a 3-byte UTF-8 em-dash straddling the 4 KiB truncation boundary.
  let prefix = Data(repeating: UInt8(ascii: "a"), count: 4094)
  let emDash = Data("—".utf8)  // 3 bytes: E2 80 94
  let suffix = Data("fatal studio error\n".utf8)
  buffer.append(prefix)
  buffer.append(emDash)
  buffer.append(suffix)

  let text = buffer.tailText()
  #expect(!text.isEmpty)
  #expect(text.contains("fatal studio error"))
}

@Test func terminableProcessGuardsUnstartedAndSerializesConcurrentTermination() async throws {
  // Unstarted process (pid == 0) is a safe no-op.
  let unstarted = TerminableProcess(Process())
  #expect(!unstarted.terminateOnce())
  #expect(!unstarted.forceKillOnce())

  // Running child process survives concurrent async and sync termination without crashing.
  let proc = Process()
  proc.executableURL = URL(fileURLWithPath: "/bin/sleep")
  proc.arguments = ["30"]
  try proc.run()
  let terminable = TerminableProcess(proc)

  async let asyncStop: Void = StudioProcessIO.terminateAsync(terminable, stderrReader: nil)
  StudioProcessIO.terminateSynchronously(terminable, stderrReader: nil)
  await asyncStop

  #expect(!proc.isRunning)
  #expect(!terminable.terminateOnce())
  #expect(!terminable.forceKillOnce())
}
