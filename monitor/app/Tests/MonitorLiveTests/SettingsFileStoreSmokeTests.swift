import Foundation
import Testing

@testable import MonitorCore
@testable import MonitorLive

private func sampleSettingsPayload() throws -> Data {
  try MonitorSettings(
    format: 1, python: "/opt/sample/bin/python3", listensmith: "/opt/sample/listensmith.py",
    scrobbler: nil, relayURL: URL(string: "http://127.0.0.1:47832/")!
  ).encode()
}

@MainActor
@Test func settingsFileStoreWritesAtomicallyWithOwnerOnlyPermissions() throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("listensmith-settings-smoke-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: root) }

  let target = root.appendingPathComponent("nested/settings.json")
  let store = SettingsFileStore(fileURL: target)
  let prober = LocalFileProber()
  let payload = try sampleSettingsPayload()

  if case .failure(let error) = store.writeSettings(payload) {
    Issue.record("expected atomic write to succeed, got \(error)")
  }
  #expect(prober.isFile(atPath: target.path))
  #expect(!prober.isSymlink(atPath: target.path))

  let attrs = try FileManager.default.attributesOfItem(atPath: target.path)
  let perms = attrs[.posixPermissions] as? Int
  #expect(perms == 0o600)

  let parentAttrs = try FileManager.default.attributesOfItem(
    atPath: target.deletingLastPathComponent().path)
  #expect((parentAttrs[.posixPermissions] as? Int) == 0o700)

  let readBack = try MonitorSettings.decode(Data(contentsOf: target))
  #expect(readBack.python == "/opt/sample/bin/python3")
}

@MainActor
@Test func settingsFileStoreRefusesSymlinks() throws {
  let root = FileManager.default.temporaryDirectory
    .appendingPathComponent("listensmith-settings-smoke-\(UUID().uuidString)", isDirectory: true)
  defer { try? FileManager.default.removeItem(at: root) }
  try FileManager.default.createDirectory(
    at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])

  let prober = LocalFileProber()
  let payload = try sampleSettingsPayload()

  // Symlink parent directory is refused.
  let realDir = root.appendingPathComponent("real-dir", isDirectory: true)
  try FileManager.default.createDirectory(at: realDir, withIntermediateDirectories: true)
  let linkDir = root.appendingPathComponent("link-dir")
  try FileManager.default.createSymbolicLink(at: linkDir, withDestinationURL: realDir)
  let symlinkParentStore = SettingsFileStore(
    fileURL: linkDir.appendingPathComponent("settings.json"))
  if case .failure(.symlinkRefused) = symlinkParentStore.writeSettings(payload) {
    // Expected refusal.
  } else {
    Issue.record("expected symlink parent write to be refused")
  }

  // Symlink at the owning `listensmith` ancestor is also refused.
  let realOwner = root.appendingPathComponent("real-owner", isDirectory: true)
  try FileManager.default.createDirectory(at: realOwner, withIntermediateDirectories: true)
  let linkOwner = root.appendingPathComponent("listensmith")
  try FileManager.default.createSymbolicLink(at: linkOwner, withDestinationURL: realOwner)
  let symlinkAncestorStore = SettingsFileStore(
    fileURL: linkOwner.appendingPathComponent("monitor/settings.json"))
  if case .failure(.symlinkRefused) = symlinkAncestorStore.writeSettings(payload) {
    // Expected refusal.
  } else {
    Issue.record("expected symlink listensmith ancestor write to be refused")
  }

  // Symlink at target is refused without overwriting its target.
  let linkTarget = root.appendingPathComponent("real.txt")
  try Data("keep".utf8).write(to: linkTarget)
  let linkPath = root.appendingPathComponent("link-settings.json")
  try FileManager.default.createSymbolicLink(at: linkPath, withDestinationURL: linkTarget)
  #expect(prober.isSymlink(atPath: linkPath.path))

  let linkStore = SettingsFileStore(fileURL: linkPath)
  if case .failure(.symlinkRefused) = linkStore.writeSettings(payload) {
    // Expected refusal.
  } else {
    Issue.record("expected symlink write to be refused")
  }
  #expect(try String(contentsOf: linkTarget, encoding: .utf8) == "keep")
}
