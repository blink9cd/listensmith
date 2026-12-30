import Foundation
import Testing

@testable import MonitorCore

/// A settings file body with `relay` as its address, `format` as its format, and each path
/// in `paths` in place of the sample's. With `scrobbler` false the body has no `scrobbler`
/// key, as install writes it when it finds no scrobbler.
private func settingsJSON(
  relay: String = "http://127.0.0.1:47832/", format: Int = 1, paths: [String: String] = [:],
  scrobbler: Bool = true
) -> Data {
  let python = paths["python"] ?? "/opt/sample/bin/python3"
  let listensmith = paths["listensmith"] ?? "/opt/sample/listensmith.py"
  let script = paths["scrobbler"] ?? "/opt/sample/scrobbler.py"
  let scrobblerKey = scrobbler ? "\"scrobbler\": \"\(script)\"," : ""
  return Data(
    """
    {"format": \(format), "python": "\(python)",
     "listensmith": "\(listensmith)", \(scrobblerKey)
     "relay_url": "\(relay)"}
    """.utf8)
}

@Test func settingsWithoutAScrobblerDecodeWithNone() throws {
  let settings = try MonitorSettings.decode(settingsJSON(scrobbler: false))
  #expect(settings == Sample.settingsWithoutScrobbler)
  #expect(settings.scrobbler == nil)
}

@Test func aNullScrobblerDecodesAsNone() throws {
  let data = Data(
    """
    {"format": 1, "python": "/opt/sample/bin/python3",
     "listensmith": "/opt/sample/listensmith.py", "scrobbler": null,
     "relay_url": "http://127.0.0.1:47832/"}
    """.utf8)
  #expect(try MonitorSettings.decode(data).scrobbler == nil)
}

@Test(arguments: ["python", "listensmith", "scrobbler"])
func aRelativePathIsRefused(key: String) {
  #expect(throws: SettingsError.relativePath(key)) {
    try MonitorSettings.decode(settingsJSON(paths: [key: "bin/sample"]))
  }
}

@Test(arguments: ["python", "listensmith", "scrobbler"])
func anEmptyPathIsRefused(key: String) {
  #expect(throws: SettingsError.relativePath(key)) {
    try MonitorSettings.decode(settingsJSON(paths: [key: ""]))
  }
}

@Test func aRelativePathExplainsItself() {
  #expect(SettingsError.relativePath("python").description == "python is not an absolute path")
}

/// A fresh folder of the test's own, removed when the test ends.
private func withTemporaryFolder(_ body: (URL) throws -> Void) throws {
  let folder = FileManager.default.temporaryDirectory
    .appendingPathComponent("monitor-tests-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: folder) }
  try body(folder)
}

@Test func settingsDecodeEveryKey() throws {
  let settings = try MonitorSettings.decode(settingsJSON())
  #expect(settings == Sample.settings)
}

@Test func anAddressWithoutItsSlashGainsOne() throws {
  let settings = try MonitorSettings.decode(settingsJSON(relay: "http://127.0.0.1:47832"))
  #expect(settings.relayURL.absoluteString == "http://127.0.0.1:47832/")
}

@Test func anotherFormatIsRefused() {
  #expect(throws: SettingsError.unsupportedFormat(2)) {
    try MonitorSettings.decode(settingsJSON(format: 2))
  }
}

@Test(arguments: [
  "ftp://127.0.0.1/",
  "not a url",
  "http:///no-host",
  "http://127.0.0.1:0/",
  "http://127.0.0.1:47832/?x=1",
  "http://127.0.0.1:47832/#frag",
  "http://user@127.0.0.1:47832/",
])
func anAddressThatIsNotHTTPIsRefused(relay: String) {
  #expect(throws: SettingsError.badRelayURL) {
    try MonitorSettings.decode(settingsJSON(relay: relay))
  }
}

@Test func malformedJSONIsRefused() {
  #expect(throws: SettingsError.self) {
    try MonitorSettings.decode(Data("{\"format\": 1".utf8))
  }
}

@Test func theRelayAddressesDeriveFromRelayURL() {
  let settings = Sample.settings
  #expect(settings.pageURL.absoluteString == "http://127.0.0.1:47832/")
  #expect(settings.eventsURL.absoluteString == "http://127.0.0.1:47832/events")
  #expect(settings.artURL(key: "k-7f3a").absoluteString == "http://127.0.0.1:47832/art/k-7f3a")
}

@Test func anArtKeyIsEscapedIntoOnePathSegment() {
  let url = Sample.settings.artURL(key: "a/b c")
  #expect(url.absoluteString == "http://127.0.0.1:47832/art/a%2Fb%20c")
}

@Test func theLyricsURLIsTheRelaysLyricsForTheKeyEscapedLikeArt() {
  let settings = Sample.settings
  #expect(
    settings.lyricsURL(key: "k-7f3a").absoluteString == "http://127.0.0.1:47832/lyrics/k-7f3a")
  #expect(
    settings.lyricsURL(key: "a/b c").absoluteString == "http://127.0.0.1:47832/lyrics/a%2Fb%20c")
}

@Test func aRelayUnderAPathKeepsIt() throws {
  let settings = try MonitorSettings.decode(settingsJSON(relay: "https://192.0.2.10/live"))
  #expect(settings.eventsURL.absoluteString == "https://192.0.2.10/live/events")
}

@Test func aMissingFileLoadsAsMissing() throws {
  try withTemporaryFolder { folder in
    let load = SettingsLoad.read(from: folder.appendingPathComponent("settings.json"))
    #expect(load == .failed(.missing))
  }
}

@Test func aPresentFileLoads() throws {
  try withTemporaryFolder { folder in
    let file = folder.appendingPathComponent("settings.json")
    try settingsJSON().write(to: file)
    #expect(SettingsLoad.read(from: file) == .loaded(Sample.settings))
  }
}

@Test func anUnreadableFileLoadsAsInvalid() throws {
  try withTemporaryFolder { folder in
    // A folder where the file should be: present, but not readable as a file.
    let file = folder.appendingPathComponent("settings.json", isDirectory: true)
    try FileManager.default.createDirectory(at: file, withIntermediateDirectories: false)
    guard case .failed(.invalid) = SettingsLoad.read(from: file) else {
      Issue.record("a folder in the file's place should be invalid")
      return
    }
  }
}

@Test func aBadFileLoadsAsInvalidWithItsReason() throws {
  try withTemporaryFolder { folder in
    let file = folder.appendingPathComponent("settings.json")
    try settingsJSON(format: 3).write(to: file)
    #expect(SettingsLoad.read(from: file) == .failed(.invalid("format 3 is not supported")))
  }
}

@Test func eachSettingsErrorExplainsItself() {
  #expect(SettingsError.unsupportedFormat(4).description == "format 4 is not supported")
  #expect(SettingsError.badRelayURL.description == "relay_url is not an http address")
  #expect(SettingsError.malformed.description == "not the settings JSON")
}

@Test func symlinkAndOversizedSettingsFilesLoadAsInvalid() throws {
  try withTemporaryFolder { folder in
    let real = folder.appendingPathComponent("real.json")
    try settingsJSON().write(to: real)
    let link = folder.appendingPathComponent("link.json")
    try FileManager.default.createSymbolicLink(at: link, withDestinationURL: real)
    guard case .failed(.invalid) = SettingsLoad.read(from: link) else {
      Issue.record("a symlinked settings file should be invalid")
      return
    }

    let oversized = folder.appendingPathComponent("oversized.json")
    try Data(repeating: 0x20, count: SettingsLoad.maxSettingsBytes + 1).write(to: oversized)
    guard case .failed(.invalid(let reason)) = SettingsLoad.read(from: oversized) else {
      Issue.record("an oversized settings file should be invalid")
      return
    }
    #expect(reason.contains("limit"))

    let empty = folder.appendingPathComponent("empty.json")
    try Data().write(to: empty)
    #expect(SettingsLoad.read(from: empty) == .failed(.invalid("not the settings JSON")))
  }
}
