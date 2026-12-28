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

@Test func aTimedAnswerDecodesItsLinesAndOptionalWords() {
  let text = """
    {"kind": "timed", "lines": [
      {"ms": 1200, "text": "paper boats", "words": [{"ms": 1200, "text": "paper"}]},
      {"ms": 2500.5, "text": "drift away"}
    ]}
    """
  let expected: [TimedLine] = [
    TimedLine(
      milliseconds: 1200, text: "paper boats",
      words: [TimedWord(milliseconds: 1200, text: "paper")]),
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

// MARK: outroGapMs and stamps

@Test func theOutroGapUsesTheMedianOfAnOddNumberOfGaps() {
  // Gaps 1000, 5000, 2000: the median is 2000.
  #expect(LyricsTiming.outroGapMs(lines([0, 1000, 6000, 8000])) == 10000)
}

@Test func theOutroGapUsesTheMeanOfTheMiddleTwoForAnEvenNumberOfGaps() {
  // Gaps 1000, 4000, 2000, 3000: sorted 1000 2000 3000 4000, middle mean 2500.
  #expect(LyricsTiming.outroGapMs(lines([0, 1000, 5000, 7000, 10000])) == 12500)
}

@Test func twoLinesUseTheirOneGap() {
  #expect(LyricsTiming.outroGapMs(lines([500, 1250])) == 2000)
}

@Test func oneLineFallsBackToTheFixedLead() {
  #expect(LyricsTiming.outroGapMs(lines([3000])) == 3000 + LyricsTiming.outroGapFallbackMs)
}

@Test func noLinesFallBackFromZero() {
  #expect(LyricsTiming.outroGapMs([]) == LyricsTiming.outroGapFallbackMs)
  #expect(LyricsTiming.outroGapFallbackMs == 4000)
}

/// Equal stamps measure no gap, so the outro falls back to the fixed lead, as with too few
/// lines: a zero gap would put the outro stamp on the last line's own moment and hide it.
@Test func equalStampsGiveAZeroGap() {
  #expect(
    LyricsTiming.outroGapMs(lines([100, 100, 100])) == 100 + LyricsTiming.outroGapFallbackMs)
}

/// After a sung last line the stamps end on the outro gap stamp, wordless, at the moment the
/// old end stamp took: the gap mark, never the end, follows the last line.
@Test func theStampsAreTheLinesThenTheOutroGapStamp() {
  let given = lines([0, 1000])
  #expect(LyricsTiming.stamps(given) == given + [TimedLine(milliseconds: 2000, text: "")])
}

/// A last line already wordless is the outro itself, so no stamp is added after it; no lines
/// at all have no stamps.
@Test func aWordlessLastLineOrNoLinesAddNoOutroStamp() {
  let given = [TimedLine(milliseconds: 0, text: "sung"), TimedLine(milliseconds: 900, text: " ")]
  #expect(LyricsTiming.stamps(given) == given)
  #expect(LyricsTiming.stamps([]) == [])
}

// MARK: lineStartMs and currentIndex

@Test func lineStartMsLeadsSungLinesAndClampsTightGaps() {
  #expect(LyricsTiming.lineLeadMs == 500)
  let tight = [
    TimedLine(milliseconds: 0, text: ""),
    TimedLine(milliseconds: 800, text: "first"),
    TimedLine(milliseconds: 1100, text: "second"),
    TimedLine(milliseconds: 2500, text: "   "),
    TimedLine(milliseconds: 5000, text: "third"),
  ]
  #expect(LyricsTiming.lineStartMs(tight, at: 0) == 0)
  #expect(LyricsTiming.lineStartMs(tight, at: 1) == 400)
  #expect(LyricsTiming.lineStartMs(tight, at: 2) == 950)
  #expect(LyricsTiming.lineStartMs(tight, at: 3) == 2500)
  #expect(LyricsTiming.lineStartMs(tight, at: 4) == 4500)
  #expect(LyricsTiming.lineStartMs([TimedLine(milliseconds: 300, text: "solo")], at: 0) == 0)
}

@Test func beforeTheFirstStampIsMinusOne() {
  #expect(LyricsTiming.currentIndex(lines([1000, 2000]), atMilliseconds: 499) == -1)
  #expect(LyricsTiming.currentIndex(lines([1000, 2000]), atMilliseconds: 500) == 0)
  #expect(LyricsTiming.currentIndex([], atMilliseconds: 0) == -1)
}

@Test func exactlyOnAStampIsThatStamp() {
  let stamps = lines([500, 1000, 1500])
  #expect(LyricsTiming.currentIndex(stamps, atMilliseconds: 500) == 0)
  #expect(LyricsTiming.currentIndex(stamps, atMilliseconds: 1000) == 1)
  #expect(LyricsTiming.currentIndex(stamps, atMilliseconds: 1249) == 1)
  #expect(LyricsTiming.currentIndex(stamps, atMilliseconds: 1250) == 2)
}

@Test func equalStampsPickTheLastOfThem() {
  #expect(LyricsTiming.currentIndex(lines([0, 700, 700, 900]), atMilliseconds: 700) == 2)
}

@Test func theScanStopsAtTheFirstLaterStamp() {
  // Out of order: 900 leads to 450, so at 400 the scan stops before reaching the later 100.
  #expect(LyricsTiming.currentIndex(lines([0, 900, 100]), atMilliseconds: 400) == 0)
}

// MARK: barContent

@Test func theBarShowsTheCurrentLineTrimmed() {
  let given = [
    TimedLine(milliseconds: 0, text: "  low tide \n"),
    TimedLine(milliseconds: 1000, text: "salt air"),
  ]
  #expect(LyricsTiming.barContent(given, atMilliseconds: 10, ended: false) == .line("low tide"))
  #expect(LyricsTiming.barContent(given, atMilliseconds: 1000, ended: false) == .line("salt air"))
}

/// Regression: the bar showed the end mark before a song's first line, which read as
/// "ended" just as a new track began. It shows the start mark.
@Test func aNewTrackDoesNotReadAsEndedBeforeItsFirstLine() {
  #expect(
    LyricsTiming.barContent(lines([800, 1600]), atMilliseconds: 0, ended: false) == .mark(.start))
  #expect(LyricsTiming.barContent([], atMilliseconds: 0, ended: false) == .mark(.start))
}

@Test(arguments: ["", "   ", "\n\t"])
func theBarShowsTheGapMarkOnAWordlessLineMidSong(text: String) {
  let given = [
    TimedLine(milliseconds: 0, text: "before"), TimedLine(milliseconds: 1000, text: text),
    TimedLine(milliseconds: 2000, text: "after"),
  ]
  #expect(LyricsTiming.barContent(given, atMilliseconds: 1499, ended: false) == .mark(.gap))
  #expect(LyricsTiming.barContent(given, atMilliseconds: 1500, ended: false) == .line("after"))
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
  #expect(LyricsTiming.barContent(given, atMilliseconds: 5000, ended: false) == .mark(.start))
  #expect(LyricsTiming.barContent(given, atMilliseconds: 12500, ended: false) == .mark(.gap))
  #expect(
    LyricsTiming.boxRows(given) == [.mark(.start), .line("first"), .mark(.gap), .mark(.end)])
}

/// A song whose first line simply starts late gets the start stamp too, from 0:00.
@Test func aLateFirstLineGetsAStartStampAtZero() {
  let given = lines([800, 1600])
  #expect(LyricsTiming.withIntro(given) == [TimedLine(milliseconds: 0, text: "")] + given)
  #expect(
    LyricsTiming.boxRows(given) == [
      .mark(.start), .line("line 0"), .line("line 1"), .mark(.gap), .mark(.end),
    ])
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

/// Past the last line the bar shows the gap mark, however long after: only `ended` ends it.
@Test func theBarShowsTheGapMarkOnceTheOutroStampIsCurrent() {
  let given = lines([0, 1000])
  #expect(LyricsTiming.barContent(given, atMilliseconds: 1999, ended: false) == .line("line 1"))
  #expect(LyricsTiming.barContent(given, atMilliseconds: 2000, ended: false) == .mark(.gap))
  #expect(LyricsTiming.barContent(given, atMilliseconds: 90000, ended: false) == .mark(.gap))
}

/// Regression: lines sharing one stamp measured a zero gap, so the outro stamp fell on the
/// last line's own moment and hid it. The fallback lead keeps the last line current there.
@Test func theLastLineIsCurrentAtItsOwnMomentWhenTheGapIsZero() {
  let given = lines([100, 100, 100])
  #expect(LyricsTiming.barContent(given, atMilliseconds: 100, ended: false) == .line("line 2"))
  let outro = 100 + LyricsTiming.outroGapFallbackMs
  #expect(LyricsTiming.barContent(given, atMilliseconds: outro, ended: false) == .mark(.gap))
}

/// Timed lyrics with no lines never time an end: the start mark until the relay says ended.
@Test func theBarOfNoLinesHoldsTheStartMarkUntilEnded() {
  #expect(LyricsTiming.barContent([], atMilliseconds: 5000, ended: false) == .mark(.start))
  #expect(LyricsTiming.barContent([], atMilliseconds: 5000, ended: true) == .mark(.end))
}

/// The relay is authoritative: ended shows the end mark at any position, mid-song included.
@Test func endedShowsTheEndMarkAtAnyPosition() {
  let given = lines([0, 1000])
  for position in [-10.0, 0, 500, 1500, 2000, 90000] {
    #expect(LyricsTiming.barContent(given, atMilliseconds: position, ended: true) == .mark(.end))
  }
}

/// Regression: a song with a long instrumental outro showed the end mark at 3:51 of 4:18,
/// timed from its lyrics. The lines end at 3:51 and the gap mark holds through to the true
/// end; the end mark comes only when the relay says ended.
@Test func aLongOutroShowsTheGapMarkUntilTheRelaySaysEnded() {
  // Lines at 3:15, 3:27, and 3:39: a 12-second median gap, so the outro starts at 3:51.
  let given = lines([195_000, 207_000, 219_000])
  #expect(LyricsTiming.barContent(given, atMilliseconds: 230_999, ended: false) == .line("line 2"))
  for seconds in [231.0, 240, 250, 256, 257.9] {
    let position = LyricsTiming.milliseconds(seconds)
    #expect(LyricsTiming.barContent(given, atMilliseconds: position, ended: false) == .mark(.gap))
    #expect(LyricsTiming.boxCurrent(given, atMilliseconds: position, ended: false) == 4)
  }
  #expect(LyricsTiming.barContent(given, atMilliseconds: 258_000, ended: true) == .mark(.end))
  #expect(LyricsTiming.boxCurrent(given, atMilliseconds: 258_000, ended: true) == 5)
  #expect(LyricsTiming.boxRows(given).count == 6)
}

/// A line whose words read like the old end mark is still a line: only its place or its
/// emptiness makes a mark.
@Test func aLineThatLooksLikeAMarkStaysALine() {
  let given = [TimedLine(milliseconds: 0, text: "■")]
  #expect(LyricsTiming.barContent(given, atMilliseconds: 10, ended: false) == .line("■"))
}

// MARK: boxRows

@Test func theBoxRowsAreTheLinesUntrimmedThenTheEndMark() {
  let given = [
    TimedLine(milliseconds: 0, text: "  low tide "), TimedLine(milliseconds: 900, text: " \t"),
  ]
  #expect(LyricsTiming.boxRows(given) == [.line("  low tide "), .mark(.gap), .mark(.end)])
  #expect(LyricsTiming.boxRows([]) == [.mark(.end)])
}

/// After a sung last line the box shows the outro's gap row before the end row.
@Test func aSungLastLineGetsAnOutroGapRowBeforeTheEnd() {
  #expect(
    LyricsTiming.boxRows(lines([0, 1000])) == [
      .line("line 0"), .line("line 1"), .mark(.gap), .mark(.end),
    ])
}

// MARK: boxCurrent

/// The box's current row follows the stamps, nil before the first, and is the end row only
/// once ended, wherever the position is.
@Test func theBoxCurrentRowIsTheEndRowOnlyOnceEnded() {
  let given = lines([500, 1000])
  #expect(LyricsTiming.boxCurrent(given, atMilliseconds: 0, ended: false) == 0)
  #expect(LyricsTiming.boxCurrent(given, atMilliseconds: 1000, ended: false) == 2)
  #expect(LyricsTiming.boxCurrent(given, atMilliseconds: 90000, ended: false) == 3)
  #expect(LyricsTiming.boxCurrent(given, atMilliseconds: 600, ended: true) == 4)
  #expect(LyricsTiming.boxCurrent([], atMilliseconds: 600, ended: false) == nil)
  #expect(LyricsTiming.boxCurrent([], atMilliseconds: 600, ended: true) == 0)
}

// MARK: nextChangeMs

@Test func theNextChangeIsTheFirstEffectiveStartStrictlyAfter() {
  let stamps = lines([0, 1000, 1000, 2000])
  // Effective starts: 0, 500, 1000 (gap 0), 1500.
  #expect(LyricsTiming.nextChangeMs(stamps, afterMilliseconds: -5) == 0)
  #expect(LyricsTiming.nextChangeMs(stamps, afterMilliseconds: 0) == 500)
  #expect(LyricsTiming.nextChangeMs(stamps, afterMilliseconds: 500) == 1000)
  #expect(LyricsTiming.nextChangeMs(stamps, afterMilliseconds: 1000) == 1500)
}

@Test func noLaterStampIsNoChange() {
  #expect(LyricsTiming.nextChangeMs(lines([0, 1000]), afterMilliseconds: 500) == nil)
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
      let expected =
        stamps.indices.filter { LyricsTiming.lineStartMs(stamps, at: $0) <= position }.max() ?? -1
      #expect(LyricsTiming.currentIndex(stamps, atMilliseconds: position) == expected)
      if let next = LyricsTiming.nextChangeMs(stamps, afterMilliseconds: position) {
        #expect(next > position)
      }
    }
  }
}
