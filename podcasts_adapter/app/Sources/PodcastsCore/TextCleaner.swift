import Foundation

/// Normalizes and strips HTML from Apple Podcasts episode notes and show descriptions
/// into bounded plain UTF-8 text matching `relay`'s supplement limits.
public enum TextCleaner {
  /// Maximum UTF-8 byte length for `episode_notes` (32 KiB).
  public static let maxEpisodeNotesBytes = 32 * 1024
  /// Maximum UTF-8 byte length for `show_notes` (16 KiB).
  public static let maxShowNotesBytes = 16 * 1024
  /// Maximum raw HTML character prefix processed before regex stripping (256 KiB).
  public static let maxRawInputChars = 256 * 1024

  private static let maxEntityLength = 12
  private static let scriptStylePattern =
    #"(?is)<(?:script|style)\b[^>]*>.*?</(?:script|style)\s*>"#
  private static let lineBreakTagPattern = #"(?i)<br\s*/?>|</(?:p|div|li)\s*>"#
  private static let anyTagPattern = #"<[^>]+>"#
  private static let extraNewlinesPattern = #"\n{3,}"#

  /// Returns cleaned plain-text notes bounded to `maxBytes` UTF-8 bytes, or `nil` when empty.
  ///
  /// Prefers `plain` when non-empty after normalization; otherwise strips HTML from `html`.
  public static func cleanNotes(plain: String?, html: String?, maxBytes: Int) -> String? {
    guard maxBytes > 0 else {
      return nil
    }
    if let plain, let normalized = normalize(plain) {
      return truncateUTF8(normalized, maxBytes: maxBytes)
    }
    if let html, let normalized = normalize(stripHTML(html)) {
      return truncateUTF8(normalized, maxBytes: maxBytes)
    }
    return nil
  }

  private static func stripHTML(_ raw: String) -> String {
    let bounded = prefixUTF8(raw, maxBytes: maxRawInputChars)
    let withoutBlocks = bounded.replacingOccurrences(
      of: scriptStylePattern,
      with: "",
      options: .regularExpression
    )
    let withBreaks = withoutBlocks.replacingOccurrences(
      of: lineBreakTagPattern,
      with: "\n",
      options: .regularExpression
    )
    let withoutTags = withBreaks.replacingOccurrences(
      of: anyTagPattern,
      with: "",
      options: .regularExpression
    )
    return decodeEntities(withoutTags)
  }

  private static func decodeEntities(_ text: String) -> String {
    guard text.contains("&") else {
      return text
    }
    var output = ""
    output.reserveCapacity(text.count)
    var index = text.startIndex
    while index < text.endIndex {
      if text[index] == "&", let (decoded, nextIndex) = matchEntity(in: text, from: index) {
        output.append(decoded)
        index = nextIndex
      } else {
        output.append(text[index])
        index = text.index(after: index)
      }
    }
    return output
  }

  private static func matchEntity(
    in text: String,
    from ampersand: String.Index
  ) -> (String, String.Index)? {
    var cursor = text.index(after: ampersand)
    var length = 0
    while cursor < text.endIndex && length <= maxEntityLength {
      let char = text[cursor]
      if char == ";" {
        let body = String(text[text.index(after: ampersand)..<cursor])
        if let decoded = decodeSingleEntity(body) {
          return (decoded, text.index(after: cursor))
        }
        return nil
      }
      if char == "&" {
        return nil
      }
      cursor = text.index(after: cursor)
      length += 1
    }
    return nil
  }

  private static func decodeSingleEntity(_ body: String) -> String? {
    switch body {
    case "amp": return "&"
    case "lt": return "<"
    case "gt": return ">"
    case "quot": return "\""
    case "apos": return "'"
    case "nbsp": return " "
    default: break
    }
    guard body.hasPrefix("#") else {
      return nil
    }
    let digits = body.dropFirst()
    let codePoint: UInt32?
    if digits.hasPrefix("x") || digits.hasPrefix("X") {
      codePoint = UInt32(digits.dropFirst(), radix: 16)
    } else {
      codePoint = UInt32(digits, radix: 10)
    }
    guard let value = codePoint, value > 0, let scalar = Unicode.Scalar(value) else {
      return nil
    }
    return String(scalar)
  }

  private static func normalize(_ raw: String) -> String? {
    let lineFed =
      raw
      .replacingOccurrences(of: "\r\n", with: "\n")
      .replacingOccurrences(of: "\r", with: "\n")
    let collapsed = lineFed.replacingOccurrences(
      of: extraNewlinesPattern,
      with: "\n\n",
      options: .regularExpression
    )
    let trimmed = collapsed.trimmingCharacters(in: .whitespacesAndNewlines)
    return trimmed.isEmpty ? nil : trimmed
  }

  private static func prefixUTF8(_ text: String, maxBytes: Int) -> String {
    if text.utf8.count <= maxBytes {
      return text
    }
    var usedBytes = 0
    var scalars = String.UnicodeScalarView()
    for scalar in text.unicodeScalars {
      let scalarBytes = scalar.utf8.count
      if usedBytes + scalarBytes > maxBytes {
        break
      }
      scalars.append(scalar)
      usedBytes += scalarBytes
    }
    return String(scalars)
  }

  private static func truncateUTF8(_ text: String, maxBytes: Int) -> String? {
    let truncated = prefixUTF8(text, maxBytes: maxBytes)
      .trimmingCharacters(in: .whitespacesAndNewlines)
    return truncated.isEmpty ? nil : truncated
  }
}
