import Foundation

/// macOS Automation permission state for scripting Spotify desktop.
public enum AutomationState: String, Codable, Equatable, Sendable {
  /// Permission has not yet been checked (for example, Spotify has not been seen running).
  case unknown
  /// macOS granted Automation permission to send AppleEvents to Spotify.
  case granted
  /// macOS denied Automation permission; the adapter runs in notice-only mode.
  case denied
}

/// Checks or requests macOS Automation permission for Spotify desktop.
public protocol AutomationGate: Sendable {
  /// Returns the current Automation state, optionally prompting the user when undecided.
  func checkPermission(askUserIfNeeded: Bool) async -> AutomationState
}

/// Errors returned by an `AppleScriptReader` when reading Spotify's current track fails.
public enum AppleScriptReadError: Error, Equatable, Sendable {
  /// Spotify is not running; AppleScript was not invoked.
  case spotifyNotRunning
  /// `NSAppleScript` failed with an optional AppleScript error code.
  case scriptFailed(code: Int?)
  /// `NSAppleScript` returned an empty or missing string result.
  case emptyResult
}

/// Reads the current Spotify playback state as a raw unit-separated AppleScript reply.
public protocol AppleScriptReader: Sendable {
  /// Reads the 12 `\u{1F}`-separated fields expected by `AppleScriptParser.parse(_:)`.
  func readCurrentTrack() async -> Result<String, Error>
}

/// Constants and single-round-trip AppleScript source shared between `SpotifyCore` and `SpotifyApp`.
public enum SpotifyAppleScript {
  /// macOS bundle identifier for the Spotify desktop application.
  public static let spotifyBundleIdentifier = "com.spotify.client"
  /// Distributed notification posted by Spotify desktop on playback changes.
  public static let playbackNoticeName = "com.spotify.client.PlaybackStateChanged"

  /// Single-round-trip AppleScript returning 12 `\u{1F}`-separated fields matching
  /// `AppleScriptParser.parse(_:)`:
  /// `state, position, id, name, artist, album, albumArtist, durationMs,
  /// trackNumber, discNumber, artworkUrl, spotifyUrl`.
  ///
  /// Guards on `is not running` as defense-in-depth so the script itself never launches Spotify,
  /// bounds execution with `with timeout of 5 seconds`, and escapes `%` and `\u{1F}` in text
  /// fields so track metadata containing the unit separator cannot split fields.
  public static let currentTrackSource = #"""
    on escapeField(theText)
      set savedDelims to AppleScript's text item delimiters
      set AppleScript's text item delimiters to "%"
      set theParts to text items of theText
      set AppleScript's text item delimiters to "%25"
      set theText to theParts as text
      set AppleScript's text item delimiters to (character id 31)
      set theParts to text items of theText
      set AppleScript's text item delimiters to "%1F"
      set theText to theParts as text
      set AppleScript's text item delimiters to savedDelims
      return theText
    end escapeField
    if application "Spotify" is not running then
      return ""
    end if
    with timeout of 5 seconds
      tell application "Spotify"
        set sep to character id 31
        set st to (player state as text)
        if st is "stopped" then
          return st & sep & sep & sep & sep & sep & sep & sep & sep & sep & sep & sep
        end if
        set pos to ""
        try
          set pos to (player position as text)
        end try
        set t to current track
        set tid to ""
        try
          set tid to my escapeField(id of t as text)
        end try
        set tname to ""
        try
          set tname to my escapeField(name of t as text)
        end try
        set tartist to ""
        try
          set tartist to my escapeField(artist of t as text)
        end try
        set talbum to ""
        try
          set talbum to my escapeField(album of t as text)
        end try
        set talbumArtist to ""
        try
          set talbumArtist to my escapeField(album artist of t as text)
        end try
        set tdur to ""
        try
          set tdur to (duration of t as text)
        end try
        set tnum to ""
        try
          set tnum to (track number of t as text)
        end try
        set dnum to ""
        try
          set dnum to (disc number of t as text)
        end try
        set tart to ""
        try
          set tart to my escapeField(artwork url of t as text)
        end try
        set turl to ""
        try
          set turl to my escapeField(spotify url of t as text)
        end try
        set out to st & sep & pos & sep & tid & sep & tname & sep & tartist & sep & talbum
        set out to out & sep & talbumArtist & sep & tdur & sep & tnum & sep & dnum
        return out & sep & tart & sep & turl
      end tell
    end timeout
    """#
}
