import Darwin
import Foundation
import MenubarKitCore
import Testing

@testable import MonitorCore
@testable import MonitorLive

@MainActor
@Test func fileAcknowledgmentStoreMatchesMonAckSchemaAndPermissions() throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("listensmith-acks-smoke-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: root) }

  let target = root.appendingPathComponent("monitor/acks.json")
  let store = FileAcknowledgmentStore(fileURL: target)

  // Absent file loads as empty.
  #expect(store.load().isEmpty)

  var acks = Acknowledgments()
  acks.acknowledge(Problem(id: "relay: zebra error", cause: "zebra error", light: .attention))
  acks.acknowledge(Problem(id: "relay: alpha error", cause: "alpha error", light: .unknown))
  acks.acknowledge(Problem(id: "store: disk full", cause: "disk full", light: .attention))
  store.save(acks)

  // Verify 0700 parent dir and 0600 file.
  let fileAttrs = try FileManager.default.attributesOfItem(atPath: target.path)
  #expect((fileAttrs[.posixPermissions] as? Int) == 0o600)
  let dirAttrs = try FileManager.default.attributesOfItem(
    atPath: target.deletingLastPathComponent().path)
  #expect((dirAttrs[.posixPermissions] as? Int) == 0o700)

  // Verify exact mon_ack.py JSON schema: {"format": 1, "acks": {"<tool>": ["<cause>", ...]}}.
  let raw = try Data(contentsOf: target)
  let object = try #require(try JSONSerialization.jsonObject(with: raw) as? [String: Any])
  #expect((object["format"] as? Int) == 1)
  let savedAcks = try #require(object["acks"] as? [String: [String]])
  #expect(
    savedAcks == [
      "relay": ["alpha error", "zebra error"],
      "store": ["disk full"],
    ])

  // Round-trip load suppresses both attention and unknown problems for those causes.
  let loaded = store.load()
  #expect(
    loaded.suppresses(Problem(id: "relay: alpha error", cause: "alpha error", light: .unknown)))
  #expect(
    loaded.suppresses(
      Problem(id: "relay: zebra error", cause: "zebra error", light: .attention)))
  #expect(loaded.suppresses(Problem(id: "store: disk full", cause: "disk full", light: .attention)))
  #expect(!loaded.suppresses(Problem(id: "store: other", cause: "other", light: .attention)))

  // Clearing writes an empty acks map.
  store.save(Acknowledgments())
  #expect(store.load().isEmpty)
}

@MainActor
@Test func fileAcknowledgmentStoreRefusesSymlinksAndMalformedJSON() throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("listensmith-acks-symlink-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: root) }
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)

  // Symlink at target is refused on both save and load.
  let realFile = root.appendingPathComponent("real.json")
  try Data("keep".utf8).write(to: realFile)
  let linkFile = root.appendingPathComponent("acks.json")
  try FileManager.default.createSymbolicLink(at: linkFile, withDestinationURL: realFile)

  let linkStore = FileAcknowledgmentStore(fileURL: linkFile)
  var acks = Acknowledgments()
  acks.acknowledge(Problem(id: "store: err", cause: "err", light: .attention))
  linkStore.save(acks)
  #expect(try String(contentsOf: realFile, encoding: .utf8) == "keep")
  #expect(linkStore.load().isEmpty)

  // Symlink at parent directory is also refused on both save and load.
  let realDir = root.appendingPathComponent("real-dir", isDirectory: true)
  try FileManager.default.createDirectory(at: realDir, withIntermediateDirectories: true)
  let linkDir = root.appendingPathComponent("link-dir")
  try FileManager.default.createSymbolicLink(at: linkDir, withDestinationURL: realDir)
  let parentLinkStore = FileAcknowledgmentStore(
    fileURL: linkDir.appendingPathComponent("acks.json"))
  #expect(!parentLinkStore.persist(acks))
  #expect(parentLinkStore.load().isEmpty)

  // Malformed JSON, unknown tool key, or invalid cause shapes load safely as empty.
  let badFile = root.appendingPathComponent("bad.json")
  let badPayloads = [
    #"{"format": 1, "acks": {"unknown": ["err"]}}"#,
    #"{"format": 1, "acks": {"relay": []}}"#,
    #"{"format": 1, "acks": {"relay": [""]}}"#,
    #"{"format": 1, "acks": {"relay": [123]}}"#,
    #"{"format": 1, "acks": {"relay": 123}}"#,
    #"{"format": 1, "acks": {"relay": ""}}"#,
    #"{"format": 1, "acks": {"relay": "; "}}"#,
    "not-json",
  ]
  for payload in badPayloads {
    try Data(payload.utf8).write(to: badFile)
    #expect(FileAcknowledgmentStore(fileURL: badFile).load().isEmpty)
  }

  // Named pipe (FIFO) is rejected without blocking via O_NONBLOCK + S_IFREG check.
  let fifoPath = root.appendingPathComponent("acks.fifo")
  #expect(mkfifo(fifoPath.path, 0o600) == 0)
  #expect(FileAcknowledgmentStore(fileURL: fifoPath).load().isEmpty)
}

@MainActor
@Test func fileAcknowledgmentStoreMigratesLegacyUserDefaultsOnce() throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("listensmith-acks-migrate-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: root) }

  let suiteName = "local.listensmith.test.acks.\(UUID().uuidString)"
  let defaults = try #require(UserDefaults(suiteName: suiteName))
  defer { defaults.removePersistentDomain(forName: suiteName) }

  let legacyStore = UserDefaultsAcknowledgmentStore(defaults: defaults)
  var legacy = Acknowledgments()
  legacy.acknowledge(
    Problem(id: "linernotes: stale cache", cause: "stale cache", light: .attention))
  legacyStore.save(legacy)

  let target = root.appendingPathComponent("acks.json")
  let fileStore = FileAcknowledgmentStore(fileURL: target, legacyDefaults: defaults)
  let loaded = fileStore.load()

  #expect(
    loaded.suppresses(
      Problem(id: "linernotes: stale cache", cause: "stale cache", light: .attention)))
  #expect(FileManager.default.fileExists(atPath: target.path))
  #expect(defaults.object(forKey: UserDefaultsAcknowledgmentStore.defaultKey) == nil)
}

@MainActor
@Test func fileAcknowledgmentStorePreservesLegacyDefaultsWhenSaveFails() throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("listensmith-acks-migrate-fail-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: root) }
  try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)

  // Put a regular file where the parent directory must be so persist() fails cleanly.
  let blockingFile = root.appendingPathComponent("not-a-dir")
  try Data("block".utf8).write(to: blockingFile)
  let target = blockingFile.appendingPathComponent("acks.json")

  let suiteName = "local.listensmith.test.acks.fail.\(UUID().uuidString)"
  let defaults = try #require(UserDefaults(suiteName: suiteName))
  defer { defaults.removePersistentDomain(forName: suiteName) }

  let legacyStore = UserDefaultsAcknowledgmentStore(defaults: defaults)
  var legacy = Acknowledgments()
  legacy.acknowledge(Problem(id: "relay: down", cause: "down", light: .attention))
  legacyStore.save(legacy)

  let fileStore = FileAcknowledgmentStore(fileURL: target, legacyDefaults: defaults)
  #expect(!fileStore.persist(legacy))
  let loaded = fileStore.load()
  #expect(loaded.suppresses(Problem(id: "relay: down", cause: "down", light: .attention)))
  // Legacy UserDefaults key must remain intact because acks.json was not written.
  #expect(defaults.object(forKey: UserDefaultsAcknowledgmentStore.defaultKey) != nil)
}

@MainActor
@Test func fileAcknowledgmentStorePreservesSemicolonCausesAndReadsLegacyStrings() throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("listensmith-acks-semicolon-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: root) }

  let target = root.appendingPathComponent("acks.json")
  let store = FileAcknowledgmentStore(fileURL: target)

  // L18: A single cause containing "; " must round-trip intact without splitting.
  let tricky = "relay failed; retry pending"
  var acks = Acknowledgments()
  acks.acknowledge(Problem(id: "relay: \(tricky)", cause: tricky, light: .attention))
  #expect(store.persist(acks))

  let reloaded = store.load()
  #expect(reloaded.suppresses(Problem(id: "relay: \(tricky)", cause: tricky, light: .attention)))
  #expect(
    !reloaded.suppresses(
      Problem(id: "relay: relay failed", cause: "relay failed", light: .attention)))

  // Backward compatibility: mixed array (with duplicates) and legacy string entries load cleanly.
  let mixedJSON =
    #"{"format": 1, "acks": {"relay": "first; second", "store": ["disk full", "disk full"]}}"#
  try Data(mixedJSON.utf8).write(to: target)
  let mixedLoaded = store.load()
  #expect(mixedLoaded.suppresses(Problem(id: "relay: first", cause: "first", light: .attention)))
  #expect(mixedLoaded.suppresses(Problem(id: "relay: second", cause: "second", light: .attention)))
  #expect(
    mixedLoaded.suppresses(
      Problem(id: "store: disk full", cause: "disk full", light: .attention)))
}
