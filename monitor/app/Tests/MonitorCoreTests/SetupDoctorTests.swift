import Foundation
import Testing

import enum MenubarKitCore.CommandOutcome

@testable import MonitorCore

/// In-memory file prober for testing setup validation without touching the real filesystem.
@MainActor
private final class FakeFileProber: FileProber {
  var files: Set<String>
  var symlinks: Set<String>

  init(files: Set<String> = [], symlinks: Set<String> = []) {
    self.files = files
    self.symlinks = symlinks
  }

  func isFile(atPath path: String) -> Bool {
    files.contains(path)
  }

  func isSymlink(atPath path: String) -> Bool {
    symlinks.contains(path)
  }
}

/// In-memory settings writer recording the last written JSON bytes or failing on demand.
@MainActor
private final class FakeSettingsWriter: SettingsWriter {
  var written: [Data] = []
  var failure: SettingsWriteError?

  func writeSettings(_ data: Data) -> Result<Void, SettingsWriteError> {
    if let failure { return .failure(failure) }
    written.append(data)
    return .success(())
  }
}

@MainActor
@Test func settingsEncodeRoundTripsWithAndWithoutScrobbler() throws {
  let encoded = try Sample.settings.encode()
  let decoded = try MonitorSettings.decode(encoded)
  #expect(decoded == Sample.settings)

  let withoutScrobbler = try Sample.settingsWithoutScrobbler.encode()
  let decodedWithout = try MonitorSettings.decode(withoutScrobbler)
  #expect(decodedWithout == Sample.settingsWithoutScrobbler)
}

@MainActor
@Test func setupDraftInitializesFromExistingSettingsOrDefaults() {
  let empty = SetupDraft(from: nil)
  #expect(empty.python.isEmpty)
  #expect(empty.listensmith.isEmpty)
  #expect(empty.scrobbler.isEmpty)
  #expect(empty.relayURL == SetupDraft.defaultRelayURL)

  let loaded = SetupDraft(from: Sample.settings)
  #expect(loaded.python == Sample.settings.python)
  #expect(loaded.listensmith == Sample.settings.listensmith)
  #expect(loaded.scrobbler == Sample.settings.scrobbler)
  #expect(loaded.relayURL == Sample.settings.relayURL.absoluteString)

  let loadedNoScrobbler = SetupDraft(from: Sample.settingsWithoutScrobbler)
  #expect(loadedNoScrobbler.scrobbler.isEmpty)
}

@MainActor
@Test func validationErrorsAndWriteErrorsDescribeThemselves() {
  let pyPath = "/opt/sample/bin/python3"
  let lsPath = "/opt/sample/listensmith.py"
  let relay = "http://127.0.0.1:1"
  let target = "/opt/settings.json"
  let prober = FakeFileProber(files: [pyPath, lsPath])
  #expect(
    SetupDoctor.validate(
      draft: SetupDraft(python: "rel", listensmith: lsPath, scrobbler: "", relayURL: relay),
      settingsPath: target, prober: prober) == .failure(.relativePath("python")))
  #expect(
    SetupDoctor.validate(
      draft: SetupDraft(python: "/missing", listensmith: lsPath, scrobbler: "", relayURL: relay),
      settingsPath: target, prober: prober) == .failure(.missingFile("python")))
  #expect(
    SetupDoctor.validate(
      draft: SetupDraft(python: pyPath, listensmith: "rel", scrobbler: "", relayURL: relay),
      settingsPath: target, prober: prober) == .failure(.relativePath("listensmith")))
  #expect(
    SetupDoctor.validate(
      draft: SetupDraft(python: pyPath, listensmith: "/missing", scrobbler: "", relayURL: relay),
      settingsPath: target, prober: prober) == .failure(.missingFile("listensmith")))
  #expect(
    SetupDoctor.validate(
      draft: SetupDraft(python: pyPath, listensmith: lsPath, scrobbler: "rel", relayURL: relay),
      settingsPath: target, prober: prober) == .failure(.relativePath("scrobbler")))
  #expect(
    SetupDoctor.validate(
      draft: SetupDraft(python: pyPath, listensmith: lsPath, scrobbler: "", relayURL: "bad"),
      settingsPath: target, prober: prober) == .failure(.badRelayURL))
  #expect(
    SetupDoctor.validate(
      draft: SetupDraft(
        python: pyPath, listensmith: lsPath, scrobbler: "", relayURL: "http://127.0.0.1:0/"),
      settingsPath: target, prober: prober) == .failure(.badRelayURL))
  #expect(SetupValidationError.relativePath("python").description.contains("absolute"))
  #expect(SetupValidationError.missingFile("python").description.contains("existing"))
  #expect(SetupValidationError.badRelayURL.description.contains("http"))
  #expect(SetupValidationError.settingsIsSymlink.description.contains("symbolic link"))
  #expect(SettingsWriteError.symlinkRefused.description.contains("symbolic link"))
  #expect(SettingsWriteError.ioError("disk full").description == "disk full")
}

@MainActor
@Test func preflightChecksReportPassWarningAndFail() {
  let prober = FakeFileProber(
    files: ["/opt/sample/bin/python3", "/opt/sample/listensmith.py"],
    symlinks: [])
  let good = SetupDraft(
    python: "/opt/sample/bin/python3",
    listensmith: "/opt/sample/listensmith.py",
    scrobbler: "",
    relayURL: "http://127.0.0.1:47832/")
  let checks = SetupDoctor.preflightChecks(
    draft: good, settingsPath: "/opt/sample/settings.json", prober: prober)
  #expect(checks.count == 5)
  #expect(checks.allSatisfy { $0.status == .pass })

  let noPort = SetupDraft(
    python: "/opt/sample/bin/python3",
    listensmith: "/opt/sample/listensmith.py",
    scrobbler: "",
    relayURL: "http://127.0.0.1/")
  let warnChecks = SetupDoctor.preflightChecks(
    draft: noPort, settingsPath: "/opt/sample/settings.json", prober: prober)
  #expect(warnChecks.contains { $0.id == "relay" && $0.status == .warning })

  let badProber = FakeFileProber(files: [], symlinks: ["/opt/sample/settings.json"])
  let badDraft = SetupDraft(
    python: "python3",
    listensmith: "/missing/listensmith.py",
    scrobbler: "relative/scrobbler.py",
    relayURL: "ftp://example.com")
  let failChecks = SetupDoctor.preflightChecks(
    draft: badDraft, settingsPath: "/opt/sample/settings.json", prober: badProber)
  #expect(failChecks.filter { $0.status == .fail }.count == 5)
}

@MainActor
@Test func validateAndSaveWritesValidSettingsAndRefusesInvalidDrafts() throws {
  let prober = FakeFileProber(
    files: [
      "/opt/sample/bin/python3", "/opt/sample/listensmith.py", "/opt/sample/scrobbler.py",
    ])
  let writer = FakeSettingsWriter()
  let draft = SetupDraft(
    python: "  /opt/sample/bin/python3  ",
    listensmith: "/opt/sample/listensmith.py",
    scrobbler: "/opt/sample/scrobbler.py",
    relayURL: "http://127.0.0.1:47832")

  let saved = SetupDoctor.save(
    draft: draft, settingsPath: "/opt/sample/settings.json", prober: prober, writer: writer)
  guard case .saved(let settings) = saved else {
    Issue.record("expected save to succeed, got \(saved)")
    return
  }
  #expect(settings == Sample.settings)
  #expect(writer.written.count == 1)
  #expect(try MonitorSettings.decode(writer.written[0]) == Sample.settings)

  // Missing scrobbler file is refused.
  let badScrobbler = SetupDraft(
    python: "/opt/sample/bin/python3",
    listensmith: "/opt/sample/listensmith.py",
    scrobbler: "/opt/sample/missing-scrobbler.py",
    relayURL: "http://127.0.0.1:47832/")
  let refused = SetupDoctor.save(
    draft: badScrobbler, settingsPath: "/opt/sample/settings.json", prober: prober, writer: writer)
  guard case .failed(let message) = refused else {
    Issue.record("expected missing scrobbler to fail")
    return
  }
  #expect(message.contains("scrobbler"))

  // Symlink target is refused before writing.
  let symlinkProber = FakeFileProber(
    files: ["/opt/sample/bin/python3", "/opt/sample/listensmith.py"],
    symlinks: ["/opt/sample/settings.json"])
  let symlinkResult = SetupDoctor.validate(
    draft: SetupDraft(
      python: "/opt/sample/bin/python3",
      listensmith: "/opt/sample/listensmith.py",
      scrobbler: "",
      relayURL: "http://127.0.0.1:47832/"),
    settingsPath: "/opt/sample/settings.json",
    prober: symlinkProber)
  #expect(symlinkResult == .failure(.settingsIsSymlink))

  // Writer error propagates cleanly.
  writer.failure = .ioError("permission denied")
  let ioFailed = SetupDoctor.save(
    draft: draft, settingsPath: "/opt/sample/settings.json", prober: prober, writer: writer)
  #expect(ioFailed == .failed("Could not write settings: permission denied"))
}

@MainActor
@Test func controllerHotReloadsFromUnconfiguredToRunning() {
  let runner = FakeRunner()
  let source = FakeEventSource()
  let clock = FakeClock()
  let fetcher = FakeFetcher()
  let store = FakePreferenceStore()
  let controller = MonitorController(
    settings: .failed(.missing), runner: runner, source: source, clock: clock, fetcher: fetcher,
    poster: FakePoster(), tokens: FakeTokenReader(), preferences: store,
    acknowledgmentStore: FakeAcknowledgmentStore(), hostName: Sample.hostName)
  var changes = 0
  controller.onChange = { changes += 1 }
  controller.start()
  #expect(controller.currentSettings == nil)
  #expect(controller.settingsProblem == .missing)
  #expect(source.connections.isEmpty)

  controller.applySettings(Sample.settings)
  #expect(controller.currentSettings == Sample.settings)
  #expect(controller.settingsProblem == nil)
  #expect(source.connections.count == 1)
  #expect(changes >= 1)
  guard case .ready = controller.menu().content else {
    Issue.record("expected controller menu to transition to .ready after applySettings")
    return
  }

  var outcomeSeen: CommandOutcome?
  controller.runCommand(Sample.settings.linernotesReviewCommand()) { outcomeSeen = $0 }
  runner.answer(containing: "review", with: .timedOut)
  #expect(outcomeSeen == .timedOut)
}
