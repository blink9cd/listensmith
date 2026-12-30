import Foundation
import Testing

@testable import MonitorCore

/// Every event `parser` yields for `chunks`, fed in order.
private func events(of chunks: [Data]) -> [SSEEvent] {
  var parser = SSEParser()
  return chunks.flatMap { parser.feed($0) }
}

@Test func oneFrameGivesOneEvent() {
  let got = events(of: [Data("event: now\ndata: {\"state\":\"idle\"}\n\n".utf8)])
  #expect(got == [SSEEvent(name: "now", data: "{\"state\":\"idle\"}")])
}

@Test func aFrameSplitAtEveryByteParsesTheSame() {
  let frame = Data(Sample.playingFrame.utf8)
  let whole = events(of: [frame])
  #expect(whole.count == 1)
  for cut in 1..<frame.count {
    let split = events(of: [frame.prefix(cut), frame.suffix(from: cut)])
    #expect(split == whole, "split at byte \(cut)")
  }
}

@Test func aFrameFedOneByteAtATimeParses() {
  let frame = Data("event: now\r\ndata: é\r\n\r\n".utf8)
  let got = events(of: frame.map { Data([$0]) })
  #expect(got == [SSEEvent(name: "now", data: "é")])
}

@Test func twoFramesInOneChunkGiveTwoEvents() {
  let got = events(of: [Data("data: a\n\nevent: now\ndata: b\n\n".utf8)])
  #expect(got == [SSEEvent(name: "message", data: "a"), SSEEvent(name: "now", data: "b")])
}

@Test func dataLinesJoinWithNewlines() {
  let got = events(of: [Data("data: one\ndata:two\n\n".utf8)])
  #expect(got == [SSEEvent(name: "message", data: "one\ntwo")])
}

@Test func commentsAndOtherFieldsAreIgnored() {
  let got = events(of: [Data(": keepalive\n\nid: 7\nretry: 100\nnoise\ndata: x\n\n".utf8)])
  #expect(got == [SSEEvent(name: "message", data: "x")])
}

@Test func aBlankLineWithNoDataDispatchesNothingAndResetsTheName() {
  let got = events(of: [Data("event: now\n\ndata: x\n\n".utf8)])
  #expect(got == [SSEEvent(name: "message", data: "x")])
}

@Test func aLineThatIsNotUTF8IsDropped() {
  var bytes = Data("data: ".utf8)
  bytes.append(0xFF)
  bytes.append(contentsOf: Data("\n\ndata: ok\n\n".utf8))
  #expect(events(of: [bytes]) == [SSEEvent(name: "message", data: "ok")])
}

/// Every line `buffer` hands on for `bytes`, fed one byte at a time.
private func lines(of bytes: Data) -> [Data] {
  var buffer = SSELineBuffer()
  return bytes.compactMap { buffer.take($0) }
}

@Test func theLineBufferHandsOnEachWholeLineWithItsLineFeed() {
  let got = lines(of: Data("event: now\r\ndata: x\n\npartial".utf8))
  #expect(got == [Data("event: now\r\n".utf8), Data("data: x\n".utf8), Data("\n".utf8)])
}

@Test func theLineBufferKeepsALineAtTheParsersCap() {
  var bytes = Data(repeating: UInt8(ascii: "x"), count: SSEParser.maxLineBytes)
  bytes.append(UInt8(ascii: "\n"))
  #expect(lines(of: bytes) == [bytes])
}

@Test func theLineBufferDropsALinePastTheParsersCapAndGoesOn() {
  var bytes = Data(repeating: UInt8(ascii: "x"), count: SSEParser.maxLineBytes + 1)
  bytes.append(contentsOf: Data("\ndata: ok\n".utf8))
  #expect(lines(of: bytes) == [Data("data: ok\n".utf8)])
}

@Test func anOverlongLineIsDroppedAndParsingGoesOn() {
  let flood = Data(repeating: UInt8(ascii: "x"), count: SSEParser.maxLineBytes + 1)
  let got = events(of: [Data("data: ".utf8), flood, Data("\n\ndata: ok\n\n".utf8)])
  #expect(got == [SSEEvent(name: "message", data: "ok")])
}

@Test func anEventExceedingCumulativeByteCapIsDroppedAndParsingGoesOn() {
  let half = String(repeating: "a", count: SSEParser.maxEventBytes / 2 + 1)
  let frame = "event: huge\ndata: \(half)\ndata: \(half)\ndata: ignored\n\ndata: ok\n\n"
  let got = events(of: [Data(frame.utf8)])
  #expect(got == [SSEEvent(name: "message", data: "ok")])
}

@Test func anEventExceedingMaxLineCountIsDroppedAndParsingGoesOn() {
  let tooMany = Array(repeating: "data: x\n", count: SSEParser.maxEventLines + 1).joined()
  let frame = "event: spam\n\(tooMany)\ndata: ok\n\n"
  let got = events(of: [Data(frame.utf8)])
  #expect(got == [SSEEvent(name: "message", data: "ok")])
}
