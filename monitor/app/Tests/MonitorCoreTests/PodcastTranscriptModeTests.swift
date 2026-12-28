import Darwin
import Foundation
import Testing

@testable import MonitorCore

/// In-memory transcript mode store for controller tests, with optional write failure.
private final class FakeTranscriptModeStore: PodcastTranscriptModeStoring, @unchecked Sendable {
  struct WriteFailure: Error, LocalizedError {
    var errorDescription: String? { "disk full" }
  }

  var mode: PodcastTranscriptMode
  var written: [PodcastTranscriptMode] = []
  var shouldFailWrite = false
  var readError: PodcastTranscriptModeError?

  init(mode: PodcastTranscriptMode = .lines) {
    self.mode = mode
  }

  func read() -> PodcastTranscriptMode {
    mode
  }

  func readResult() -> Result<PodcastTranscriptMode, PodcastTranscriptModeError> {
    if let readError { return .failure(readError) }
    return .success(mode)
  }

  func write(_ mode: PodcastTranscriptMode) throws {
    if shouldFailWrite { throw WriteFailure() }
    self.mode = mode
    written.append(mode)
  }
}

/// Build a temporary folder unique to one test and return its URL.
private func makeTempDir() throws -> URL {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("listensmith-podcast-mode-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
  return dir
}

@MainActor
private func makeController(
  transcriptStore: (any PodcastTranscriptModeStoring)? = nil,
  podcastsInstalled: @escaping @MainActor () -> Bool = { false }
) -> MonitorController {
  MonitorController(
    settings: .loaded(Sample.settings), runner: FakeRunner(), source: FakeEventSource(),
    clock: FakeClock(), fetcher: FakeFetcher(), poster: FakePoster(),
    tokens: FakeTokenReader(), preferences: FakePreferenceStore(),
    acknowledgmentStore: FakeAcknowledgmentStore(), hostName: Sample.hostName,
    podcastsInstalled: podcastsInstalled,
    podcastTranscriptModeStore: transcriptStore)
}

@Test func modeLabelsAndCaseOrder() {
  #expect(PodcastTranscriptMode.allCases == [.lines, .words, .off])
  #expect(PodcastTranscriptMode.allCases.map(\.label) == ["Line", "Word", "Off"])
}

@Test func errorDescriptionsAreHumanReadable() {
  let errors: [PodcastTranscriptModeError] = [
    .fileTooLarge(maxBytes: 65536), .malformedConfig, .symlinkRefused,
    .unreadableConfig("denied"), .writeFailed("readonly"),
  ]
  for error in errors { #expect(error.errorDescription != nil) }
}

@Test func defaultConfigURLPointsToListensmithPodcastsJSON() {
  let store = PodcastsConfigTranscriptModeStore()
  #expect(store.configURL.path.hasSuffix("/.config/listensmith/podcasts.json"))
}

@Test func storeReadFallsBackToLinesOnMissingOversizedOrInvalidFiles() throws {
  let dir = try makeTempDir()
  defer { try? FileManager.default.removeItem(at: dir) }

  let missingURL = dir.appendingPathComponent("missing.json")
  #expect(PodcastsConfigTranscriptModeStore(configURL: missingURL).read() == .lines)
  #expect(PodcastsConfigTranscriptModeStore(configURL: missingURL).readResult() == .success(.lines))

  let malformedURL = dir.appendingPathComponent("malformed.json")
  try Data("{not json".utf8).write(to: malformedURL)
  #expect(PodcastsConfigTranscriptModeStore(configURL: malformedURL).read() == .lines)
  #expect(
    PodcastsConfigTranscriptModeStore(configURL: malformedURL).readResult()
      == .failure(.malformedConfig))

  let arrayURL = dir.appendingPathComponent("array.json")
  try Data("[\"words\"]".utf8).write(to: arrayURL)
  #expect(PodcastsConfigTranscriptModeStore(configURL: arrayURL).read() == .lines)

  let absentKeyURL = dir.appendingPathComponent("absent.json")
  try Data("{\"store_port\": 47831}".utf8).write(to: absentKeyURL)
  #expect(PodcastsConfigTranscriptModeStore(configURL: absentKeyURL).read() == .lines)

  let badTypeURL = dir.appendingPathComponent("badtype.json")
  try Data("{\"transcript_mode\": 42}".utf8).write(to: badTypeURL)
  #expect(PodcastsConfigTranscriptModeStore(configURL: badTypeURL).read() == .lines)

  let unknownValueURL = dir.appendingPathComponent("unknown.json")
  try Data("{\"transcript_mode\": \"sentences\"}".utf8).write(to: unknownValueURL)
  #expect(PodcastsConfigTranscriptModeStore(configURL: unknownValueURL).read() == .lines)

  let oversizedURL = dir.appendingPathComponent("oversized.json")
  let padding = String(repeating: " ", count: PodcastsConfigTranscriptModeStore.maxConfigBytes)
  try Data("{\"transcript_mode\":\"words\"\(padding)}".utf8).write(to: oversizedURL)
  #expect(PodcastsConfigTranscriptModeStore(configURL: oversizedURL).read() == .lines)
  #expect(
    PodcastsConfigTranscriptModeStore(configURL: oversizedURL).readResult()
      == .failure(.fileTooLarge(maxBytes: PodcastsConfigTranscriptModeStore.maxConfigBytes)))
}

@Test func storeReadParsesValidModesCaseInsensitively() throws {
  let dir = try makeTempDir()
  defer { try? FileManager.default.removeItem(at: dir) }

  let url = dir.appendingPathComponent("podcasts.json")
  let store = PodcastsConfigTranscriptModeStore(configURL: url)

  try Data("{\"transcript_mode\": \"lines\"}".utf8).write(to: url)
  #expect(store.read() == .lines)

  try Data("{\"transcript_mode\": \"words\"}".utf8).write(to: url)
  #expect(store.read() == .words)

  try Data("{\"transcript_mode\": \"off\"}".utf8).write(to: url)
  #expect(store.read() == .off)

  try Data("{\"transcript_mode\": \"  WORDS \\n\"}".utf8).write(to: url)
  #expect(store.read() == .words)
}

@Test func storeWriteCreatesParentDirAndFileWithPrivatePermissions() throws {
  let dir = try makeTempDir()
  defer { try? FileManager.default.removeItem(at: dir) }

  let nestedDir = dir.appendingPathComponent("nested/config", isDirectory: true)
  let configURL = nestedDir.appendingPathComponent("podcasts.json")
  let store = PodcastsConfigTranscriptModeStore(configURL: configURL)

  try store.write(.words)
  #expect(store.read() == .words)

  let fileAttrs = try FileManager.default.attributesOfItem(atPath: configURL.path)
  #expect((fileAttrs[.posixPermissions] as? NSNumber)?.intValue == 0o600)
  let dirAttrs = try FileManager.default.attributesOfItem(atPath: nestedDir.path)
  #expect((dirAttrs[.posixPermissions] as? NSNumber)?.intValue == 0o700)

  // Existing loose parent permissions (0755) are tightened unconditionally to 0700.
  let looseDir = dir.appendingPathComponent("loose", isDirectory: true)
  try FileManager.default.createDirectory(at: looseDir, withIntermediateDirectories: true)
  try FileManager.default.setAttributes(
    [.posixPermissions: NSNumber(value: Int16(0o755))], ofItemAtPath: looseDir.path)
  try PodcastsConfigTranscriptModeStore(configURL: looseDir.appendingPathComponent("podcasts.json"))
    .write(.lines)
  let tightened = try FileManager.default.attributesOfItem(atPath: looseDir.path)
  #expect((tightened[.posixPermissions] as? NSNumber)?.intValue == 0o700)
}

@Test func storeWritePreservesExistingConfigKeys() throws {
  let dir = try makeTempDir()
  defer { try? FileManager.default.removeItem(at: dir) }

  let configURL = dir.appendingPathComponent("podcasts.json")
  let initial: [String: Any] = [
    "store_port": 47831,
    "relay_port": 47832,
    "device": "Sample Mac",
    "device_type": "mac",
    "db_path": "/tmp/sample.sqlite",
  ]
  let initialData = try JSONSerialization.data(withJSONObject: initial, options: [.sortedKeys])
  try initialData.write(to: configURL)

  let store = PodcastsConfigTranscriptModeStore(configURL: configURL)
  try store.write(.off)
  #expect(store.read() == .off)

  let updatedData = try Data(contentsOf: configURL)
  let updated = try #require(
    JSONSerialization.jsonObject(with: updatedData) as? [String: Any])
  #expect(updated["transcript_mode"] as? String == "off")
  #expect(updated["store_port"] as? Int == 47831)
  #expect(updated["relay_port"] as? Int == 47832)
  #expect(updated["device"] as? String == "Sample Mac")
  #expect(updated["device_type"] as? String == "mac")
  #expect(updated["db_path"] as? String == "/tmp/sample.sqlite")
}

@Test func storeWriteRefusesMalformedOversizedAndUnreadableExistingFiles() throws {
  let dir = try makeTempDir()
  defer { try? FileManager.default.removeItem(at: dir) }

  let emptyURL = dir.appendingPathComponent("empty.json")
  try Data().write(to: emptyURL)
  #expect(throws: PodcastTranscriptModeError.malformedConfig) {
    try PodcastsConfigTranscriptModeStore(configURL: emptyURL).write(.lines)
  }

  let malformedURL = dir.appendingPathComponent("malformed.json")
  let originalBytes = Data("not-json".utf8)
  try originalBytes.write(to: malformedURL)
  #expect(throws: PodcastTranscriptModeError.malformedConfig) {
    try PodcastsConfigTranscriptModeStore(configURL: malformedURL).write(.lines)
  }
  #expect(try Data(contentsOf: malformedURL) == originalBytes)

  let oversizedURL = dir.appendingPathComponent("oversized.json")
  let bigBytes = Data(
    repeating: 0x20, count: PodcastsConfigTranscriptModeStore.maxConfigBytes + 1)
  try bigBytes.write(to: oversizedURL)
  #expect(
    throws: PodcastTranscriptModeError.fileTooLarge(
      maxBytes: PodcastsConfigTranscriptModeStore.maxConfigBytes)
  ) {
    try PodcastsConfigTranscriptModeStore(configURL: oversizedURL).write(.off)
  }

  let dirAsFileURL = dir.appendingPathComponent("dir-as-config.json")
  try FileManager.default.createDirectory(at: dirAsFileURL, withIntermediateDirectories: true)
  #expect(throws: (any Error).self) {
    try PodcastsConfigTranscriptModeStore(configURL: dirAsFileURL).write(.off)
  }
}

@Test func storeWriteEnforces0600Over0644AndRefusesSymlinks() throws {
  let dir = try makeTempDir()
  defer { try? FileManager.default.removeItem(at: dir) }

  // Overwriting an existing 0644 file must result in 0600 permissions.
  let configURL = dir.appendingPathComponent("podcasts.json")
  try Data("{\"store_port\": 47831}\n".utf8).write(to: configURL)
  try FileManager.default.setAttributes(
    [.posixPermissions: NSNumber(value: Int16(0o644))], ofItemAtPath: configURL.path)
  let store = PodcastsConfigTranscriptModeStore(configURL: configURL)
  try store.write(.words)
  let updatedAttrs = try FileManager.default.attributesOfItem(atPath: configURL.path)
  #expect((updatedAttrs[.posixPermissions] as? NSNumber)?.intValue == 0o600)
  #expect(store.read() == .words)

  // Symlink at the target config path is refused on write and falls back on read.
  let targetFile = dir.appendingPathComponent("real-target.json")
  let sentinel = Data("{\"transcript_mode\": \"off\"}\n".utf8)
  try sentinel.write(to: targetFile)
  let linkFile = dir.appendingPathComponent("link-podcasts.json")
  try FileManager.default.createSymbolicLink(at: linkFile, withDestinationURL: targetFile)
  let linkStore = PodcastsConfigTranscriptModeStore(configURL: linkFile)
  #expect(linkStore.read() == .lines)
  #expect(linkStore.readResult() == .failure(.symlinkRefused))
  #expect(throws: PodcastTranscriptModeError.symlinkRefused) {
    try linkStore.write(.words)
  }
  #expect(try Data(contentsOf: targetFile) == sentinel)

  // Symlink at the parent directory is refused on write.
  let realParent = dir.appendingPathComponent("real-parent", isDirectory: true)
  try FileManager.default.createDirectory(at: realParent, withIntermediateDirectories: true)
  let linkParent = dir.appendingPathComponent("link-parent", isDirectory: true)
  try FileManager.default.createSymbolicLink(at: linkParent, withDestinationURL: realParent)
  let parentLinkStore = PodcastsConfigTranscriptModeStore(
    configURL: linkParent.appendingPathComponent("podcasts.json"))
  #expect(throws: PodcastTranscriptModeError.symlinkRefused) {
    try parentLinkStore.write(.words)
  }
  #expect(throws: PodcastTranscriptModeError.symlinkRefused) {
    let dirFd = try PodcastsConfigTranscriptModeStore.openPrivateDirectory(at: linkParent.path)
    close(dirFd)
  }
  #expect(throws: (any Error).self) {
    let dirFd = try PodcastsConfigTranscriptModeStore.openPrivateDirectory(
      at: dir.appendingPathComponent("missing-dir").path)
    close(dirFd)
  }
  // atomicRename surfaces writeFailed when the source temp file is absent.
  let dirFd = try PodcastsConfigTranscriptModeStore.openPrivateDirectory(at: dir.path)
  defer { close(dirFd) }
  #expect(throws: (any Error).self) {
    try PodcastsConfigTranscriptModeStore.atomicRename(
      in: dirFd, from: "does-not-exist.tmp", to: configURL.lastPathComponent)
  }
}

@Test func storeWriteFailsCleanlyOnBlockedOrReadOnlyParent() throws {
  let dir = try makeTempDir()
  defer { try? FileManager.default.removeItem(at: dir) }

  let blockerFile = dir.appendingPathComponent("blocker")
  try Data("x".utf8).write(to: blockerFile)
  let blockedStore = PodcastsConfigTranscriptModeStore(
    configURL: blockerFile.appendingPathComponent("podcasts.json"))
  #expect(throws: (any Error).self) {
    try blockedStore.write(.off)
  }

  let readOnlyDir = dir.appendingPathComponent("readonly", isDirectory: true)
  try FileManager.default.createDirectory(at: readOnlyDir, withIntermediateDirectories: true)
  try FileManager.default.setAttributes(
    [.posixPermissions: NSNumber(value: Int16(0o500))], ofItemAtPath: readOnlyDir.path)
  defer {
    try? FileManager.default.setAttributes(
      [.posixPermissions: NSNumber(value: Int16(0o700))], ofItemAtPath: readOnlyDir.path)
  }
  #expect(throws: (any Error).self) {
    try PodcastsConfigTranscriptModeStore(
      configURL: readOnlyDir.appendingPathComponent("nested/podcasts.json")
    ).write(.words)
  }
  let roFd = open(readOnlyDir.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW)
  defer { if roFd >= 0 { close(roFd) } }
  #expect(throws: (any Error).self) {
    try PodcastsConfigTranscriptModeStore.writePrivateFile(
      Data("{}".utf8), in: roFd, name: "file.tmp")
  }
  #expect(try FileManager.default.contentsOfDirectory(atPath: readOnlyDir.path).isEmpty)
}

@MainActor
@Test func controllerReadsUpdatesSurfacesErrorsAndRefreshesOnMenuOpened() {
  let store = FakeTranscriptModeStore(mode: .words)
  let controller = makeController(transcriptStore: store)
  var changes = 0
  controller.onChange = { changes += 1 }

  #expect(controller.podcastTranscriptMode == .words)
  #expect(controller.podcastTranscriptModeError == nil)

  // Setting the already-active mode is a no-op.
  controller.setPodcastTranscriptMode(.words)
  #expect(store.written.isEmpty)
  #expect(changes == 0)

  controller.setPodcastTranscriptMode(.off)
  #expect(controller.podcastTranscriptMode == .off)
  #expect(controller.podcastTranscriptModeError == nil)
  #expect(store.written == [.off])
  #expect(changes == 1)

  // When the store write fails, the controller keeps the last persisted mode and surfaces an error.
  store.shouldFailWrite = true
  controller.setPodcastTranscriptMode(.lines)
  #expect(controller.podcastTranscriptMode == .off)
  #expect(controller.podcastTranscriptModeError?.contains("disk full") == true)
  #expect(store.written == [.off])
  #expect(changes == 2)
  store.shouldFailWrite = false
  controller.setPodcastTranscriptMode(.lines)
  #expect(controller.podcastTranscriptMode == .lines)
  #expect(controller.podcastTranscriptModeError == nil)
  #expect(changes == 3)
  store.mode = .words
  controller.menuOpened()
  #expect(controller.podcastTranscriptMode == .words)
  #expect(changes == 4)
  controller.menuOpened()
  #expect(changes == 4)
  store.shouldFailWrite = true
  controller.setPodcastTranscriptMode(.off)
  #expect(controller.podcastTranscriptModeError != nil)
  #expect(changes == 5)
  controller.menuOpened()
  #expect(controller.podcastTranscriptModeError == nil)
  #expect(changes == 6)
  store.shouldFailWrite = true
  store.readError = .malformedConfig
  controller.setPodcastTranscriptMode(.off)
  #expect(controller.podcastTranscriptModeError != nil)
  #expect(changes == 7)
  controller.menuOpened()
  #expect(controller.podcastTranscriptModeError != nil)
  #expect(changes == 7)
  store.readError = nil
  controller.menuOpened()
  #expect(controller.podcastTranscriptModeError == nil)
  #expect(changes == 8)
}

@MainActor
@Test func controllerExposesPodcastsInstalledState() {
  #expect(!makeController(podcastsInstalled: { false }).isPodcastsInstalled)
  #expect(makeController(podcastsInstalled: { true }).isPodcastsInstalled)
}

@MainActor
@Test func controllerWithoutStoreDefaultsToLinesAndUpdatesInMemory() {
  let controller = makeController(transcriptStore: nil)
  var changes = 0
  controller.onChange = { changes += 1 }
  #expect(controller.podcastTranscriptMode == .lines)
  controller.setPodcastTranscriptMode(.words)
  #expect(controller.podcastTranscriptMode == .words)
  #expect(controller.podcastTranscriptModeError == nil)
  #expect(changes == 1)
}
