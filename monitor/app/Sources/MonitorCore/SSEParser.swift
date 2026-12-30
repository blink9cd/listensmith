import Foundation

/// One server-sent event: its name and its data lines, joined.
public struct SSEEvent: Equatable, Sendable {
  /// The `event:` field, or "message" when the frame named none.
  public let name: String
  /// The `data:` lines, joined with newlines.
  public let data: String

  /// An event named `name` carrying `data`.
  public init(name: String, data: String) {
    self.name = name
    self.data = data
  }
}

/// Turns an event stream's bytes, in chunks cut anywhere, into events.
///
/// Lines end in LF, with an optional CR before it, which is what the relay sends; a lone
/// CR is not a line end here. Bytes are held until their line is complete, so a chunk cut
/// inside a line, or inside a UTF-8 character, parses the same as the whole.
public struct SSEParser: Sendable {
  /// The longest line kept, in bytes. A longer one (no relay frame comes near it) is
  /// dropped up to its line end, so a stream without newlines cannot grow memory unbounded.
  public static let maxLineBytes = 1 << 20
  /// Maximum cumulative UTF-8 bytes accepted across all `data:` lines of a single event frame.
  public static let maxEventBytes = 1 << 20
  /// Maximum number of `data:` lines accepted in a single event frame.
  public static let maxEventLines = 4096

  /// The line not yet ended.
  private var lines = SSELineBuffer()
  /// The current frame's event name.
  private var name = ""
  /// The current frame's data lines.
  private var dataLines: [String] = []
  /// Cumulative UTF-8 bytes held in `dataLines` (including joining newlines).
  private var dataBytes = 0
  /// Whether the current event frame exceeded the cumulative byte or line cap and is dropped.
  private var droppingEvent = false

  /// A parser with nothing held.
  public init() {}

  /// Take `chunk`, returning each event its bytes complete, in order.
  public mutating func feed(_ chunk: Data) -> [SSEEvent] {
    var events: [SSEEvent] = []
    for byte in chunk {
      guard let whole = lines.take(byte) else { continue }
      if let event = take(line: whole.dropLast()) { events.append(event) }
    }
    return events
  }

  private static let carriageReturn = UInt8(ascii: "\r")

  /// Apply one complete line, its LF gone; a blank one ends the frame, giving its event if
  /// it had data.
  private mutating func take(line bytes: Data) -> SSEEvent? {
    let trimmed = bytes.last == Self.carriageReturn ? bytes.dropLast() : bytes
    // A line that is not UTF-8 is not something the relay sends: it is dropped, not
    // repaired into a data line nobody wrote.
    guard let text = String(bytes: trimmed, encoding: .utf8) else { return nil }
    if text.isEmpty { return dispatch() }
    guard !droppingEvent else { return nil }
    guard !text.hasPrefix(":") else { return nil }
    let (field, value) = Self.split(text)
    if field == "event" { name = value }
    if field == "data" {
      let separatorBytes = dataLines.isEmpty ? 0 : 1
      let addedBytes = value.utf8.count + separatorBytes
      if dataLines.count >= Self.maxEventLines || dataBytes + addedBytes > Self.maxEventBytes {
        droppingEvent = true
        dataLines.removeAll()
        dataBytes = 0
        return nil
      }
      dataLines.append(value)
      dataBytes += addedBytes
    }
    return nil
  }

  /// End the frame: its event when it carried data, and a clean slate either way.
  private mutating func dispatch() -> SSEEvent? {
    defer {
      name = ""
      dataLines = []
      dataBytes = 0
      droppingEvent = false
    }
    guard !droppingEvent, !dataLines.isEmpty else { return nil }
    return SSEEvent(name: name.isEmpty ? "message" : name, data: dataLines.joined(separator: "\n"))
  }

  /// A field line's name and value: split at the first colon, one space after it dropped.
  /// A line without a colon is a field with an empty value.
  private static func split(_ text: String) -> (String, String) {
    guard let colon = text.firstIndex(of: ":") else { return (text, "") }
    var value = text[text.index(after: colon)...]
    if value.hasPrefix(" ") { value = value.dropFirst() }
    return (String(text[..<colon]), String(value))
  }
}

/// Cuts a byte stream into whole lines, holding at most `SSEParser.maxLineBytes` of one.
///
/// A line ends at LF. One that grows past the cap is dropped up to its LF, and the next
/// line is kept again, so a stream without newlines cannot grow memory unbounded. The
/// parser reads through one, and so does the live event source, which hands the parser
/// whole lines.
public struct SSELineBuffer: Sendable {
  private static let lineFeed = UInt8(ascii: "\n")

  /// The bytes of the line not yet ended.
  private var line = Data()
  /// Whether the line now arriving overran the cap and is being dropped.
  private var dropping = false

  /// A buffer with nothing held.
  public init() {}

  /// Take `byte`; the whole line, its LF included, when `byte` ends one that was kept.
  public mutating func take(_ byte: UInt8) -> Data? {
    guard byte == Self.lineFeed else {
      hold(byte)
      return nil
    }
    let kept = dropping ? nil : line + [byte]
    line.removeAll(keepingCapacity: true)
    dropping = false
    return kept
  }

  /// Keep `byte` on the current line, unless the line is over its cap.
  private mutating func hold(_ byte: UInt8) {
    guard !dropping else { return }
    guard line.count < SSEParser.maxLineBytes else {
      dropping = true
      line.removeAll()
      return
    }
    line.append(byte)
  }
}
