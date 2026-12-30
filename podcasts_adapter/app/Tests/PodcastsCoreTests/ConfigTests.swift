import Foundation
import Testing

@testable import PodcastsCore

private let validHexToken = String(repeating: "a1", count: 32)

private func writePrivateFile(_ data: Data, to url: URL) throws {
  try data.write(to: url)
  try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
}

private func makeConfigTempDir(prefix: String) throws -> URL {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("\(prefix)-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
  return dir
}

@Test func configLoadsDefaultsOptionalFieldsAndDbPath() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-defaults")
  defer { try? FileManager.default.removeItem(at: root) }

  let paths = AdapterPaths(home: root)
  #expect(paths.configFile.lastPathComponent == "podcasts.json")
  #expect(paths.watermarkFile.lastPathComponent == "watermark.json")
  #expect(paths.defaultDatabaseFile.lastPathComponent == "MTLibrary.sqlite")

  let defaults = try AdapterConfig.load(from: paths.configFile)
  #expect(defaults.storePort == 47_831)
  #expect(defaults.relayPort == 47_832)
  #expect(defaults.device == nil)
  #expect(defaults.deviceType == nil)
  #expect(defaults.dbPath == nil)
  #expect(defaults.transcriptMode == .lines)
  #expect(defaults.storeSubmitURL.absoluteString == "http://127.0.0.1:47831/1/submit-listens")
  #expect(defaults.relaySubmitURL.absoluteString == "http://127.0.0.1:47832/1/submit-listens")
  #expect(
    defaults.relaySupplementURL.absoluteString == "http://127.0.0.1:47832/1/now-playing-supplement"
  )
  #expect(
    defaults.resolvedDatabaseURL(defaultURL: paths.defaultDatabaseFile) == paths.defaultDatabaseFile
  )

  try FileManager.default.createDirectory(
    at: paths.configFile.deletingLastPathComponent(),
    withIntermediateDirectories: true
  )
  let customJSON = """
    {
      "store_port": 48001,
      "relay_port": 48002,
      "device": "  Desk Mac  ",
      "device_type": "desktop",
      "db_path": "  /tmp/custom-podcasts.sqlite  ",
      "transcript_mode": "  WORDS  "
    }
    """
  try Data(customJSON.utf8).write(to: paths.configFile)
  let custom = try AdapterConfig.load(from: paths.configFile)
  #expect(custom.storePort == 48_001)
  #expect(custom.relayPort == 48_002)
  #expect(custom.device == "Desk Mac")
  #expect(custom.deviceType == "desktop")
  #expect(custom.dbPath == "/tmp/custom-podcasts.sqlite")
  #expect(custom.transcriptMode == .words)
  #expect(
    custom.resolvedDatabaseURL(defaultURL: paths.defaultDatabaseFile).path
      == "/tmp/custom-podcasts.sqlite"
  )

  let encoded = try JSONEncoder().encode(custom)
  let decoded = try JSONDecoder().decode(AdapterConfig.self, from: encoded)
  #expect(decoded == custom)
}

@Test func configDeviceIdentityAndExplicitPaths() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-explicit")
  defer { try? FileManager.default.removeItem(at: root) }

  let config = try AdapterConfig(device: "Desk Mac", deviceType: "desktop")
  #expect(config.deviceIdentity == DeviceIdentity(device: "Desk Mac", deviceType: "desktop"))

  let paths = AdapterPaths(
    configFile: root.appendingPathComponent("podcasts.json"),
    tokenFile: root.appendingPathComponent("token"),
    dataDir: root.appendingPathComponent("data")
  )
  #expect(paths.defaultDatabaseFile.lastPathComponent == "MTLibrary.sqlite")
}

@Test func configValidatesErrors() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-validation")
  defer { try? FileManager.default.removeItem(at: root) }

  let paths = AdapterPaths(home: root)
  try FileManager.default.createDirectory(
    at: paths.configFile.deletingLastPathComponent(),
    withIntermediateDirectories: true
  )

  try Data(#"{"store_port": 0}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidPort(name: "store_port", value: 0)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data(#"{"store_port": 80}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidPort(name: "store_port", value: 80)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data(#"{"relay_port": 70000}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidPort(name: "relay_port", value: 70_000)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data(#"{"store_port": 48001, "relay_port": 48001}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidPort(name: "relay_port", value: 48_001)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data(#"{"unexpected_key": 1}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.unknownKey("unexpected_key")) {
    try AdapterConfig.load(from: paths.configFile)
  }

  let longDevice = String(repeating: "a", count: AdapterConfig.maxDeviceLength + 1)
  try Data(#"{"device": "\#(longDevice)"}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidDevice(longDevice)) {
    try AdapterConfig.load(from: paths.configFile)
  }

  #expect(throws: ConfigError.invalidDevice("Desk\nMac")) {
    _ = try AdapterConfig(device: "Desk\nMac")
  }

  try Data(#"{"device_type": "watch"}"#.utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidDeviceType("watch")) {
    try AdapterConfig.load(from: paths.configFile)
  }

  try Data("not-json".utf8).write(to: paths.configFile)
  #expect(throws: ConfigError.invalidConfigJSON) {
    try AdapterConfig.load(from: paths.configFile)
  }
}

@Test func configCreatesDirsAndLoadsToken() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-dirs-token")
  defer { try? FileManager.default.removeItem(at: root) }

  let paths = AdapterPaths(home: root)
  try FileManager.default.createDirectory(
    at: paths.configFile.deletingLastPathComponent(),
    withIntermediateDirectories: true
  )

  try paths.ensureDataDirectories()
  for dir in [paths.queueDir, paths.refusedDir, paths.stateDir, paths.logsDir] {
    var isDir: ObjCBool = false
    #expect(FileManager.default.fileExists(atPath: dir.path, isDirectory: &isDir))
    #expect(isDir.boolValue)
  }

  #expect(throws: ConfigError.missingToken) {
    try TokenLoader.load(from: paths.tokenFile)
  }
  try writePrivateFile(Data("  \n".utf8), to: paths.tokenFile)
  #expect(throws: ConfigError.emptyToken) {
    try TokenLoader.load(from: paths.tokenFile)
  }
  try writePrivateFile(Data("\(validHexToken)\n".utf8), to: paths.tokenFile)
  #expect(try TokenLoader.load(from: paths.tokenFile) == validHexToken)
  try writePrivateFile(Data(validHexToken.utf8), to: paths.tokenFile)
  #expect(try TokenLoader.load(from: paths.tokenFile) == validHexToken)
}

@Test func configParsesTranscriptModeValuesAndRejectsUnknown() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-transcript-mode")
  defer { try? FileManager.default.removeItem(at: root) }

  let configFile = root.appendingPathComponent("podcasts.json")
  for (raw, expected) in [
    ("lines", TranscriptMode.lines),
    ("words", TranscriptMode.words),
    ("off", TranscriptMode.off),
    ("   ", TranscriptMode.lines),
  ] {
    try Data(#"{"transcript_mode": "\#(raw)"}"#.utf8).write(to: configFile)
    let loaded = try AdapterConfig.load(from: configFile)
    #expect(loaded.transcriptMode == expected)
  }

  try Data(#"{"transcript_mode": "karaoke"}"#.utf8).write(to: configFile)
  #expect(throws: ConfigError.invalidTranscriptMode("karaoke")) {
    try AdapterConfig.load(from: configFile)
  }
}

@Test func configRefusesSymlinksNonRegularFilesAndOversizedConfigs() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-config-bounded")
  defer { try? FileManager.default.removeItem(at: root) }

  let target = root.appendingPathComponent("real.json")
  try Data(#"{"store_port": 48001}"#.utf8).write(to: target)
  let symlink = root.appendingPathComponent("link.json")
  try FileManager.default.createSymbolicLink(at: symlink, withDestinationURL: target)
  #expect(throws: ConfigError.unreadableConfig) {
    try AdapterConfig.load(from: symlink)
  }

  let dirAsFile = root.appendingPathComponent("dir.json", isDirectory: true)
  try FileManager.default.createDirectory(at: dirAsFile, withIntermediateDirectories: true)
  #expect(throws: ConfigError.unreadableConfig) {
    try AdapterConfig.load(from: dirAsFile)
  }

  let oversized = root.appendingPathComponent("oversized.json")
  let padding = String(repeating: " ", count: AdapterConfig.maxConfigBytes)
  try Data("{\"store_port\": 48001\(padding)}".utf8).write(to: oversized)
  #expect(throws: ConfigError.configTooLarge(maxBytes: AdapterConfig.maxConfigBytes)) {
    try AdapterConfig.load(from: oversized)
  }

  let empty = root.appendingPathComponent("empty.json")
  try Data().write(to: empty)
  #expect(throws: ConfigError.invalidConfigJSON) {
    try AdapterConfig.load(from: empty)
  }
}

@Test func tokenLoaderRefusesSymlinksNonRegularInvalidUtf8AndOversizedFiles() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-token-bounded")
  defer { try? FileManager.default.removeItem(at: root) }

  let realToken = root.appendingPathComponent("real-token")
  try writePrivateFile(Data("\(validHexToken)\n".utf8), to: realToken)
  let symlinkToken = root.appendingPathComponent("link-token")
  try FileManager.default.createSymbolicLink(at: symlinkToken, withDestinationURL: realToken)
  #expect(throws: ConfigError.unreadableToken) {
    try TokenLoader.load(from: symlinkToken)
  }

  let dirAsToken = root.appendingPathComponent("dir-token", isDirectory: true)
  try FileManager.default.createDirectory(at: dirAsToken, withIntermediateDirectories: true)
  #expect(throws: ConfigError.unreadableToken) {
    try TokenLoader.load(from: dirAsToken)
  }

  let openPermsToken = root.appendingPathComponent("open-token")
  try Data("\(validHexToken)\n".utf8).write(to: openPermsToken)
  try FileManager.default.setAttributes(
    [.posixPermissions: 0o644], ofItemAtPath: openPermsToken.path)
  #expect(throws: ConfigError.insecureToken) {
    try TokenLoader.load(from: openPermsToken)
  }

  let badHexToken = root.appendingPathComponent("bad-hex-token")
  for bad in [
    "short", String(repeating: "A", count: 64), "\(validHexToken)\n\n", " \(validHexToken)",
  ] {
    try writePrivateFile(Data(bad.utf8), to: badHexToken)
    #expect(throws: ConfigError.malformedToken) {
      try TokenLoader.load(from: badHexToken)
    }
  }

  let oversizedToken = root.appendingPathComponent("big-token")
  try writePrivateFile(
    Data(repeating: 0x61, count: TokenLoader.maxTokenBytes + 1),
    to: oversizedToken
  )
  #expect(throws: ConfigError.tokenTooLarge(maxBytes: TokenLoader.maxTokenBytes)) {
    try TokenLoader.load(from: oversizedToken)
  }

  let badUtf8 = root.appendingPathComponent("bad-utf8-token")
  try writePrivateFile(Data([0xFF, 0xFE, 0xFD]), to: badUtf8)
  #expect(throws: ConfigError.unreadableToken) {
    try TokenLoader.load(from: badUtf8)
  }

  let zeroByteToken = root.appendingPathComponent("zero-byte-token")
  try writePrivateFile(Data(), to: zeroByteToken)
  #expect(throws: ConfigError.emptyToken) {
    try TokenLoader.load(from: zeroByteToken)
  }
}

@Test func instanceLockAcquiresRefusesSecondHolderAndRefusesSymlink() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-lock")
  defer { try? FileManager.default.removeItem(at: root) }

  let lockURL = root.appendingPathComponent("state/adapter.lock")
  guard case .acquired(let first) = InstanceLock.acquire(at: lockURL) else {
    Issue.record("expected initial lock acquisition to succeed")
    return
  }
  withExtendedLifetime(first) {
    guard case .held = InstanceLock.acquire(at: lockURL) else {
      Issue.record("expected second lock acquisition to report .held")
      return
    }
  }

  let linkLock = root.appendingPathComponent("state/link.lock")
  try FileManager.default.createSymbolicLink(at: linkLock, withDestinationURL: lockURL)
  guard case .unopenable = InstanceLock.acquire(at: linkLock) else {
    Issue.record("expected symlink lock acquisition to report .unopenable")
    return
  }

  // Group-accessible lock file is refused.
  let openLock = root.appendingPathComponent("state/group-readable.lock")
  try Data().write(to: openLock)
  try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: openLock.path)
  guard case .unopenable = InstanceLock.acquire(at: openLock) else {
    Issue.record("expected group-readable lock file to report .unopenable")
    return
  }

  // Group-accessible parent directory is refused by InstanceLock and ensureDataDirectories.
  let openDir = root.appendingPathComponent("open-dir", isDirectory: true)
  try FileManager.default.createDirectory(at: openDir, withIntermediateDirectories: true)
  try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: openDir.path)
  guard case .unopenable = InstanceLock.acquire(at: openDir.appendingPathComponent("adapter.lock"))
  else {
    Issue.record("expected group-accessible parent dir to report .unopenable")
    return
  }

  let symlinkedDataDir = root.appendingPathComponent("data-link")
  try FileManager.default.createSymbolicLink(at: symlinkedDataDir, withDestinationURL: openDir)
  let badPaths = AdapterPaths(
    configFile: root.appendingPathComponent("podcasts.json"),
    tokenFile: root.appendingPathComponent("token"),
    dataDir: symlinkedDataDir
  )
  #expect(throws: (any Error).self) {
    try badPaths.ensureDataDirectories()
  }
}

@Test func configLoadRejectsWrongValueType() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-cfg-type")
  defer { try? FileManager.default.removeItem(at: root) }

  let badTypeConfig = root.appendingPathComponent("podcasts.json")
  try Data(#"{"store_port":"not-a-number"}"#.utf8).write(to: badTypeConfig)
  #expect(throws: ConfigError.invalidConfigJSON) {
    _ = try AdapterConfig.load(from: badTypeConfig)
  }
}

@Test func atomicWriteEnsureDirectoryRejectsBadDirectories() throws {
  let root = try makeConfigTempDir(prefix: "podcasts-atomic-dir")
  defer { try? FileManager.default.removeItem(at: root) }

  // Target outside owning root -> EINVAL.
  #expect(throws: NSError(domain: NSPOSIXErrorDomain, code: Int(EINVAL))) {
    try AtomicWrite.ensureDirectory(
      root.appendingPathComponent("a"),
      owning: root.appendingPathComponent("b")
    )
  }

  // Regular file as base parent -> open(O_DIRECTORY) fails ENOTDIR.
  let fileParent = root.appendingPathComponent("file-parent")
  try Data("x".utf8).write(to: fileParent)
  #expect(throws: NSError(domain: NSPOSIXErrorDomain, code: Int(ENOTDIR))) {
    try AtomicWrite.ensureDirectory(
      fileParent.appendingPathComponent("child"),
      owning: fileParent.appendingPathComponent("child")
    )
  }

  // Read-only parent directory (0o500) -> mkdirat fails EACCES.
  let readOnlyParent = root.appendingPathComponent("ro-parent")
  try FileManager.default.createDirectory(
    at: readOnlyParent, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o500])
  defer {
    try? FileManager.default.setAttributes(
      [.posixPermissions: 0o700], ofItemAtPath: readOnlyParent.path)
  }
  #expect(throws: NSError(domain: NSPOSIXErrorDomain, code: Int(EACCES))) {
    try AtomicWrite.ensureDirectory(
      readOnlyParent.appendingPathComponent("child"),
      owning: readOnlyParent.appendingPathComponent("child")
    )
  }
}
