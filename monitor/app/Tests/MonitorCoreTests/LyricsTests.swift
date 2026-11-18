import Foundation
import Testing

@testable import MonitorCore

/// Lines starting at `starts`, each named after its index.
private func lines(_ starts: [Double]) -> [TimedLine] {
  starts.enumerated().map { TimedLine(milliseconds: $0.element, text: "line \($0.offset)") }
}

/// The answer `text` decodes to.
private func decoded(_ text: String) -> LyricsDoc? {
  LyricsDoc.decode(Data(text.utf8))
}

// MARK: decode

@Test func aTimedAnswerDecodesItsLinesAndIgnoresTheWords() {
  let text = """
    {"kind": "timed", "lines": [
      {"ms": 1200, "text": "paper boats", "words": [{"ms": 1200, "text": "paper"}]},
      {"ms": 2500.5, "text": "drift away"}
    ]}
    """
  let expected: [TimedLine] = [
    TimedLine(milliseconds: 1200, text: "paper boats"),
    TimedLine(milliseconds: 2500.5, text: "drift away"),
  ]
  #expect(decoded(text) == .timed(expected))
}

@Test func anEmptyTimedAnswerHasNoLines() {
  #expect(decoded("{\"kind\": \"timed\", \"lines\": []}") == .timed([]))
}

@Test func anUntimedAnswerIsItsText() {
  #expect(decoded("{\"kind\": \"untimed\", \"text\": \"one\\ntwo\"}") == .untimed("one\ntwo"))
}

@Test func aNoneAnswerIsNone() {
  #expect(decoded("{\"kind\": \"none\"}") == LyricsDoc.none)
}

@Test func extraKeysAreIgnored() {
  let text = """
    {"kind": "timed", "source": "x", "lines": [{"ms": 0, "text": "hum", "extra": 1}]}
    """
  #expect(decoded(text) == .timed([TimedLine(milliseconds: 0, text: "hum")]))
}

@Test(arguments: [
  "not json",
  "[1]",
  "{}",
  "{\"kind\": \"karaoke\"}",
  "{\"kind\": 3}",
  "{\"kind\": \"timed\"}",
  "{\"kind\": \"timed\", \"lines\": {}}",
  "{\"kind\": \"timed\", \"lines\": [{\"text\": \"no stamp\"}]}",
  "{\"kind\": \"timed\", \"lines\": [{\"ms\": 10}]}",
  "{\"kind\": \"timed\", \"lines\": [{\"ms\": 10, \"text\": \"ok\"}, {\"ms\": 20}]}",
  "{\"kind\": \"timed\", \"lines\": [{\"ms\": \"10\", \"text\": \"ok\"}]}",
  "{\"kind\": \"untimed\"}",
  "{\"kind\": \"untimed\", \"text\": 5}",
])
func aMalformedAnswerIsNil(text: String) {
  #expect(decoded(text) == nil)
}

// MARK: endMarkMs and stamps

@Test func theEndMarkUsesTheMedianOfAnOddNumberOfGaps() {
  // Gaps 1000, 5000, 2000: the median is 2000.
  #expect(LyricsTiming.endMarkMs(lines([0, 1000, 6000, 8000])) == 10000)
}

@Test func theEndMarkUsesTheMeanOfTheMiddleTwoForAnEvenNumberOfGaps() {
  // Gaps 1000, 4000, 2000, 3000: sorted 1000 2000 3000 4000, middle mean 2500.
  #expect(LyricsTiming.endMarkMs(lines([0, 1000, 5000, 7000, 10000])) == 12500)
}

@Test func twoLinesUseTheirOneGap() {
  #expect(LyricsTiming.endMarkMs(lines([500, 1250])) == 2000)
}

@Test func oneLineFallsBackToTheFixedLead() {
  #expect(LyricsTiming.endMarkMs(lines([3000])) == 3000 + LyricsTiming.endMarkFallbackMs)
}

@Test func noLinesFallBackFromZero() {
  #expect(LyricsTiming.endMarkMs([]) == LyricsTiming.endMarkFallbackMs)
  #expect(LyricsTiming.endMarkFallbackMs == 4000)
}

@Test func equalStampsGiveAZeroGap() {
  #expect(LyricsTiming.endMarkMs(lines([100, 100, 100])) == 100)
}

/// The end stamp carries no text: the bar and the box know it by its place, last, and show
/// the end mark for it.
@Test func theStampsAreTheLinesThenTheEndStamp() {
  let given = lines([0, 1000])
  #expect(LyricsTiming.stamps(given) == given + [TimedLine(milliseconds: 2000, text: "")])
}

@Test func noLinesStampOnlyTheEndStamp() {
  #expect(LyricsTiming.stamps([]) == [TimedLine(milliseconds: 4000, text: "")])
}

// MARK: currentIndex

@Test func beforeTheFirstStampIsMinusOne() {
  #expect(LyricsTiming.currentIndex(lines([500, 1000]), atMilliseconds: 499) == -1)
  #expect(LyricsTiming.currentIndex([], atMilliseconds: 0) == -1)
}

@Test func exactlyOnAStampIsThatStamp() {
  let stamps = lines([500, 1000, 1500])
  #expect(LyricsTiming.currentIndex(stamps, atMilliseconds: 500) == 0)
  #expect(LyricsTiming.currentIndex(stamps, atMilliseconds: 1000) == 1)
  #expect(LyricsTiming.currentIndex(stamps, atMilliseconds: 1499) == 1)
}

@Test func equalStampsPickTheLastOfThem() {
  #expect(LyricsTiming.currentIndex(lines([0, 700, 700, 900]), atMilliseconds: 700) == 2)
}

@Test func theScanStopsAtTheFirstLaterStamp() {
  // Out of order: the scan stops at 900 and never reaches the later 100.
  #expect(LyricsTiming.currentIndex(lines([0, 900, 100]), atMilliseconds: 500) == 0)
}

// MARK: barContent

@Test func theBarShowsTheCurrentLineTrimmed() {
  let given = [
    TimedLine(milliseconds: 0, text: "  low tide \n"),
    TimedLine(milliseconds: 1000, text: "salt air"),
  ]
  #expect(LyricsTiming.barContent(given, atMilliseconds: 10) == .line("low tide"))
  #expect(LyricsTiming.barContent(given, atMilliseconds: 1000) == .line("salt air"))
}

/// Regression: the bar showed the end mark before a song's first line, which read as
/// "ended" just as a new track began. It shows the start mark.
@Test func aNewTrackDoesNotReadAsEndedBeforeItsFirstLine() {
  #expect(LyricsTiming.barContent(lines([800, 1600]), atMilliseconds: 0) == .mark(.start))
  #expect(LyricsTiming.barContent([], atMilliseconds: 0) == .mark(.start))
}

@Test(arguments: ["", "   ", "\n\t"])
func theBarShowsTheGapMarkOnAWordlessLineMidSong(text: String) {
  let given = [
    TimedLine(milliseconds: 0, text: "before"), TimedLine(milliseconds: 1000, text: text),
    TimedLine(milliseconds: 2000, text: "after"),
  ]
  #expect(LyricsTiming.barContent(given, atMilliseconds: 1500) == .mark(.gap))
}

// MARK: the intro, matching the live page

/// Every wordless line before the first sung one folds into one start stamp at 0:00.
@Test func theWordlessOpeningFoldsIntoOneStartStampAtZero() {
  let given = [
    TimedLine(milliseconds: 0, text: ""), TimedLine(milliseconds: 4000, text: " "),
    TimedLine(milliseconds: 9000, text: "first"), TimedLine(milliseconds: 12000, text: ""),
  ]
  #expect(
    LyricsTiming.withIntro(given) == [
      TimedLine(milliseconds: 0, text: ""), TimedLine(milliseconds: 9000, text: "first"),
      TimedLine(milliseconds: 12000, text: ""),
    ])
  #expect(LyricsTiming.barContent(given, atMilliseconds: 5000) == .mark(.start))
  #expect(LyricsTiming.barContent(given, atMilliseconds: 12500) == .mark(.gap))
  #expect(
    LyricsTiming.boxRows(given) == [.mark(.start), .line("first"), .mark(.gap), .mark(.end)])
}

/// A song whose first line simply starts late gets the start stamp too, from 0:00.
@Test func aLateFirstLineGetsAStartStampAtZero() {
  let given = lines([800, 1600])
  #expect(LyricsTiming.withIntro(given) == [TimedLine(milliseconds: 0, text: "")] + given)
  #expect(
    LyricsTiming.boxRows(given) == [.mark(.start), .line("line 0"), .line("line 1"), .mark(.end)])
  #expect(LyricsTiming.stamps(given).map(\.milliseconds) == [0, 800, 1600, 2400])
}

/// A song sung from 0:00 has no intro, and lyrics with no sung line are left as they are.
@Test func noIntroWhenSungFromZeroOrNeverSung() {
  let sung = lines([0, 1000])
  #expect(LyricsTiming.withIntro(sung) == sung)
  let wordless = [TimedLine(milliseconds: 500, text: "")]
  #expect(LyricsTiming.withIntro(wordless) == wordless)
  #expect(LyricsTiming.boxRows(wordless) == [.mark(.gap), .mark(.end)])
  #expect(LyricsTiming.withIntro([]) == [])
}

@Test func theBarShowsTheEndMarkOnceTheEndStampIsCurrent() {
  let given = lines([0, 1000])
  #expect(LyricsTiming.barContent(given, atMilliseconds: 1999) == .line("line 1"))
  #expect(LyricsTiming.barContent(given, atMilliseconds: 2000) == .mark(.end))
  #expect(LyricsTiming.barContent(given, atMilliseconds: 90000) == .mark(.end))
}

@Test func theBarOfNoLinesEndsOnTheEndMark() {
  #expect(LyricsTiming.barContent([], atMilliseconds: 5000) == .mark(.end))
}

/// A line whose words read like the old end mark is still a line: only its place or its
/// emptiness makes a mark.
@Test func aLineThatLooksLikeAMarkStaysALine() {
  let given = [TimedLine(milliseconds: 0, text: "■")]
  #expect(LyricsTiming.barContent(given, atMilliseconds: 10) == .line("■"))
}

// MARK: boxRows

@Test func theBoxRowsAreTheLinesUntrimmedThenTheEndMark() {
  let given = [
    TimedLine(milliseconds: 0, text: "  low tide "), TimedLine(milliseconds: 900, text: " \t"),
  ]
  #expect(LyricsTiming.boxRows(given) == [.line("  low tide "), .mark(.gap), .mark(.end)])
  #expect(LyricsTiming.boxRows([]) == [.mark(.end)])
}

// MARK: nextChangeMs

@Test func theNextChangeIsTheFirstStampStrictlyAfter() {
  let stamps = lines([0, 1000, 1000, 2000])
  #expect(LyricsTiming.nextChangeMs(stamps, afterMilliseconds: -5) == 0)
  #expect(LyricsTiming.nextChangeMs(stamps, afterMilliseconds: 0) == 1000)
  #expect(LyricsTiming.nextChangeMs(stamps, afterMilliseconds: 1000) == 2000)
}

@Test func noLaterStampIsNoChange() {
  #expect(LyricsTiming.nextChangeMs(lines([0, 1000]), afterMilliseconds: 1000) == nil)
  #expect(LyricsTiming.nextChangeMs([], afterMilliseconds: 0) == nil)
}

// MARK: property

/// A deterministic linear congruential generator, so the spread is the same every run.
private struct SpreadGenerator {
  var state: UInt64

  /// The next value below `bound`.
  mutating func next(below bound: UInt64) -> UInt64 {
    state = state &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407
    return (state >> 33) % bound
  }
}

@Test func currentIndexAndNextChangeAgreeWithBruteForce() {
  var generator = SpreadGenerator(state: 35)
  for _ in 0..<300 {
    var start = 0.0
    var starts: [Double] = []
    for _ in 0..<Int(generator.next(below: 12)) {
      // Gaps of zero keep equal stamps in the spread.
      start += Double(generator.next(below: 4) * 250)
      starts.append(start)
    }
    let stamps = LyricsTiming.stamps(lines(starts))
    for _ in 0..<20 {
      let position = Double(generator.next(below: UInt64(start) + 6000)) - 500
      let expected = stamps.indices.filter { stamps[$0].milliseconds <= position }.max() ?? -1
      #expect(LyricsTiming.currentIndex(stamps, atMilliseconds: position) == expected)
      if let next = LyricsTiming.nextChangeMs(stamps, afterMilliseconds: position) {
        #expect(next > position)
      }
    }
  }
}
