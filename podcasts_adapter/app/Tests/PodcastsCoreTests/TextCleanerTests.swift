import Foundation
import Testing

@testable import PodcastsCore

@Test func cleanNotesPrefersPlainOverHTMLAndNormalizesNewlines() {
  let result = TextCleaner.cleanNotes(
    plain: "  First line.\r\n\r\n\r\n\r\nSecond line.\rThird line.  \n",
    html: "<p>Ignored HTML</p>",
    maxBytes: TextCleaner.maxEpisodeNotesBytes
  )
  #expect(result == "First line.\n\nSecond line.\nThird line.")
}

@Test func cleanNotesFallsBackToHTMLWhenPlainIsNilOrBlank() {
  let html = """
    <style>body { color: red; }</style>
    <p>Hello &amp; welcome to &quot;Test&quot; &lt;Show&gt;!</p>
    <div>It&#39;s &apos;great&apos;&nbsp;here.<br>Next<br />line.</div>
    <ul><li>Item &#65;</li><li>Item &#x42;</li><li>Item &#X63;</li></ul>
    <script type="text/javascript">alert("ignored");</script>
    """
  let result = TextCleaner.cleanNotes(
    plain: "   \n\t  ",
    html: html,
    maxBytes: TextCleaner.maxEpisodeNotesBytes
  )
  #expect(
    result
      == "Hello & welcome to \"Test\" <Show>!\n\nIt's 'great' here.\nNext\nline.\n\nItem A\nItem B\nItem c"
  )
}

@Test func cleanNotesHandlesInvalidEntitiesAndEmptyInputs() {
  #expect(TextCleaner.cleanNotes(plain: nil, html: nil, maxBytes: 1024) == nil)
  #expect(TextCleaner.cleanNotes(plain: "   ", html: "<div>  <br> </div>", maxBytes: 1024) == nil)
  #expect(TextCleaner.cleanNotes(plain: "valid", html: nil, maxBytes: 0) == nil)

  // Single-pass decoding: &amp;lt; becomes &lt;, unknown/invalid entities stay literal.
  let raw = "&amp;lt; &unknown; &#; &#x; &#x110000; &#0; a & b &amp; c &unterminated"
  let result = TextCleaner.cleanNotes(plain: nil, html: raw, maxBytes: 1024)
  #expect(result == "&lt; &unknown; &#; &#x; &#x110000; &#0; a & b & c &unterminated")
}

@Test func cleanNotesTruncatesOnUTF8ScalarBoundaries() {
  // Each euro sign is 3 UTF-8 bytes; 4 signs = 12 bytes.
  let euros = "€€€€"
  #expect(TextCleaner.cleanNotes(plain: euros, html: nil, maxBytes: 12) == "€€€€")
  #expect(TextCleaner.cleanNotes(plain: euros, html: nil, maxBytes: 10) == "€€€")
  #expect(TextCleaner.cleanNotes(plain: euros, html: nil, maxBytes: 2) == nil)

  // Truncation that lands on trailing whitespace trims cleanly.
  #expect(TextCleaner.cleanNotes(plain: "abc   def", html: nil, maxBytes: 5) == "abc")
}

@Test func cleanNotesBoundsHugeRawHTMLBeforeRegexStripping() {
  let hugeHTML =
    "<p>Lead</p>" + String(repeating: "<span>x</span>", count: 30_000) + "<p>Tail</p>"
  #expect(hugeHTML.utf8.count > TextCleaner.maxRawInputChars)
  let cleaned = TextCleaner.cleanNotes(
    plain: nil,
    html: hugeHTML,
    maxBytes: 64
  )
  #expect(cleaned?.hasPrefix("Lead") == true)
  #expect((cleaned?.utf8.count ?? 0) <= 64)
}
