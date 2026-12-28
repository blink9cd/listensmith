import Foundation
import Testing

@testable import PodcastsCore

private func makeTTMLTempDir(prefix: String) throws -> URL {
  let dir = FileManager.default.temporaryDirectory
    .appendingPathComponent("\(prefix)-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
  return dir
}

@Test func parseTimestampHandlesSecondsMinutesHoursAndRejectsInvalid() {
  #expect(TTMLParser.parseTimestampMs("0") == 0)
  #expect(TTMLParser.parseTimestampMs("2") == 2_000)
  #expect(TTMLParser.parseTimestampMs("2.100") == 2_100)
  #expect(TTMLParser.parseTimestampMs("1:02") == 62_000)
  #expect(TTMLParser.parseTimestampMs("1:02.560") == 62_560)
  #expect(TTMLParser.parseTimestampMs("1:07:57.400") == 4_077_400)
  #expect(TTMLParser.parseTimestampMs("  0:05.25  ") == 5_250)

  // Invalid or out-of-range inputs.
  #expect(TTMLParser.parseTimestampMs("") == nil)
  #expect(TTMLParser.parseTimestampMs("-1.0") == nil)
  #expect(TTMLParser.parseTimestampMs("+1.0") == nil)
  #expect(TTMLParser.parseTimestampMs("1:2:3:4") == nil)
  #expect(TTMLParser.parseTimestampMs("abc") == nil)
  #expect(TTMLParser.parseTimestampMs(".") == nil)
  #expect(TTMLParser.parseTimestampMs("1:") == nil)
  #expect(TTMLParser.parseTimestampMs(":05.0") == nil)
  #expect(TTMLParser.parseTimestampMs("x:05.0") == nil)
  #expect(TTMLParser.parseTimestampMs("x:01:02.0") == nil)
  #expect(TTMLParser.parseTimestampMs("1:xx:02.0") == nil)
  #expect(TTMLParser.parseTimestampMs("1:xx.0") == nil)
  #expect(TTMLParser.parseTimestampMs("1:02.3.4") == nil)
  #expect(TTMLParser.parseTimestampMs("1e5") == nil)
  #expect(TTMLParser.parseTimestampMs("9999999999.0") == nil)
}

@Test func resolveTranscriptURLAcceptsValidAndRejectsBadInputs() throws {
  let container = try makeTTMLTempDir(prefix: "podcasts-ttml-resolve")
  defer { try? FileManager.default.removeItem(at: container) }

  let ttmlDir = container.appendingPathComponent("Library/Cache/Assets/TTML", isDirectory: true)
  try FileManager.default.createDirectory(at: ttmlDir, withIntermediateDirectories: true)

  let valid = TTMLParser.resolveTranscriptURL(
    containerURL: container,
    transcriptIdentifier: "PodcastContent/v4/aa/bb/transcript",
    storeTrackId: 100_001
  )
  #expect(valid?.lastPathComponent == "transcript-100001.ttml")

  let invalidInputs: [(String, Int64)] = [
    ("", 100_001),
    ("valid", 0),
    ("/etc/passwd", 100_001),
    ("bad\0name", 100_001),
    ("../outside", 100_001),
  ]
  for (identifier, trackId) in invalidInputs {
    #expect(
      TTMLParser.resolveTranscriptURL(
        containerURL: container,
        transcriptIdentifier: identifier,
        storeTrackId: trackId
      ) == nil
    )
  }
}

@Test func resolveTranscriptURLBlocksSymlinkEscapeAndUsesDefaultInits() throws {
  let container = try makeTTMLTempDir(prefix: "podcasts-ttml-symlink")
  defer { try? FileManager.default.removeItem(at: container) }

  let ttmlDir = container.appendingPathComponent("Library/Cache/Assets/TTML", isDirectory: true)
  try FileManager.default.createDirectory(at: ttmlDir, withIntermediateDirectories: true)

  let outsideFile = container.appendingPathComponent("secret.ttml")
  try Data("secret".utf8).write(to: outsideFile)
  let symlinkPath = ttmlDir.appendingPathComponent("escape-42.ttml")
  try FileManager.default.createSymbolicLink(at: symlinkPath, withDestinationURL: outsideFile)
  #expect(
    TTMLParser.resolveTranscriptURL(
      containerURL: container,
      transcriptIdentifier: "escape",
      storeTrackId: 42
    ) == nil
  )

  let dirAsTTML = ttmlDir.appendingPathComponent("dir_entry-42.ttml", isDirectory: true)
  try FileManager.default.createDirectory(at: dirAsTTML, withIntermediateDirectories: true)
  #expect(
    TTMLParser.resolveTranscriptURL(
      containerURL: container,
      transcriptIdentifier: "dir_entry",
      storeTrackId: 42
    ) == nil
  )

  let defaultWord = TranscriptWord(ms: 100, text: "Hi")
  #expect(defaultWord.end == nil && defaultWord.space)
  let defaultLine = TranscriptLine(ms: 100, text: "Hi")
  #expect(defaultLine.end == nil && defaultLine.words.isEmpty)
}

@Test func parseExtractsApplePodcastsWordsSentencesAndEnforcesInvariants() throws {
  let xml = """
    <?xml version="1.0" encoding="UTF-8"?>
    <tt xmlns="http://www.w3.org/ns/ttml" xmlns:podcasts="http://podcasts.apple.com/transcript-ttml-internal">
      <body>
        <div>
          <p begin="1.000" end="5.000">
            <span podcasts:unit="sentence" begin="1.200" end="4.500">
              <span podcasts:unit="word" begin="1.200" end="1.600">Welcome</span>
              <span podcasts:unit="word" begin="1.600" end="1.500"> to</span>
              <span podcasts:unit="word" begin="1.500" end="2.000">   </span>
              <span podcasts:unit="word" begin="1.400" end="2.500"> <span>the</span> show.</span>
            </span>
            <span unit="sentence" begin="0.500" end="0.200">
              Plain fallback sentence without words.
            </span>
            <span podcasts:unit="sentence" begin="bad" end="6.000">
              Ignored invalid begin.
            </span>
            <span podcasts:unit="sentence" begin="6.000" end="7.000">
              <span podcasts:unit="word" begin="bad" end="6.500">   </span>
              <span>   </span>
            </span>
          </p>
        </div>
      </body>
    </tt>
    """
  let transcript = try #require(TTMLParser.parse(data: Data(xml.utf8)))
  #expect(transcript.lines.count == 2)

  let line1 = transcript.lines[0]
  #expect(line1.ms == 1_200)
  #expect(line1.end == 4_500)
  #expect(line1.text == "Welcome to the show.")
  #expect(line1.words.count == 3)
  #expect(line1.words[0] == TranscriptWord(ms: 1_200, end: 1_600, text: "Welcome", space: true))
  // end < ms clamped to ms
  #expect(line1.words[1] == TranscriptWord(ms: 1_600, end: 1_600, text: "to", space: true))
  // non-decreasing word.ms clamped to previous word.ms (1600)
  #expect(line1.words[2] == TranscriptWord(ms: 1_600, end: 2_500, text: "the show.", space: true))

  let line2 = transcript.lines[1]
  // non-decreasing line.ms clamped to previous line.ms (1200) and end clamped to ms (1200)
  #expect(line2.ms == 1_200)
  #expect(line2.end == 1_200)
  #expect(line2.text == "Plain fallback sentence without words.")
  #expect(line2.words.isEmpty)
}

@Test func parseReturnsNilOnMalformedXMLOrEmptyTranscript() {
  #expect(TTMLParser.parse(data: Data("<tt><unclosed>".utf8)) == nil)
  #expect(TTMLParser.parse(data: Data("<tt><body></body></tt>".utf8)) == nil)
}

@Test func parseHandlesSpaceBetweenWordsFalseHrefAndBlocksExternalEntities() throws {
  let xml = """
    <?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE tt [<!ENTITY ext SYSTEM "file:///etc/hosts">]>
    <tt xmlns="http://www.w3.org/ns/ttml" xmlns:podcasts="http://podcasts.apple.com/transcript-ttml-internal">
      <body podcasts:spaceBetweenWords="false">
        <div>
          <p begin="1.000" end="5.000">
            <span podcasts:unit="sentence" begin="1.000" end="3.000">
              <span podcasts:unit="word" begin="1.000" end="1.400">Visit</span>\
              <span podcasts:unit="word" begin="1.400" end="2.000" href="example.com"> example.com</span>\
              <span podcasts:unit="word" begin="2.000" end="2.500">!</span>
            </span>
          </p>
        </div>
      </body>
    </tt>
    """
  let transcript = try #require(TTMLParser.parse(data: Data(xml.utf8)))
  #expect(transcript.lines.count == 1)
  let line = transcript.lines[0]
  #expect(line.text == "Visit example.com!")
  #expect(line.words.count == 3)
  #expect(line.words[0] == TranscriptWord(ms: 1_000, end: 1_400, text: "Visit", space: true))
  #expect(
    line.words[1] == TranscriptWord(ms: 1_400, end: 2_000, text: "example.com", space: false)
  )
  #expect(line.words[2] == TranscriptWord(ms: 2_000, end: 2_500, text: "!", space: true))
}

@Test func parseAbortsOnInternalEntityDeclaration() {
  let xml = """
    <?xml version="1.0" encoding="UTF-8"?>
    <!DOCTYPE tt [<!ENTITY lol "xxxx">]>
    <tt xmlns="http://www.w3.org/ns/ttml">
      <body><div><p>
        <span unit="sentence" begin="1.000" end="2.000">&lol;</span>
      </p></div></body>
    </tt>
    """
  #expect(TTMLParser.parse(data: Data(xml.utf8)) == nil)
}

@Test func parseCapsTranscriptAtMaxLinesAndAbortsEarly() throws {
  var xml = "<tt><body><div><p>"
  for index in 0..<(TTMLParser.maxLines + 2) {
    xml += "<span unit=\"sentence\" begin=\"\(index)\">L</span>"
  }
  // Trailing unclosed tag proves parsing aborted at maxLines without scanning the rest.
  xml += "<unclosed-after-cap></p></div></body></tt>"
  let transcript = try #require(TTMLParser.parse(data: Data(xml.utf8)))
  #expect(transcript.lines.count == TTMLParser.maxLines)
}
