import Foundation
import Testing

@testable import MonitorCore

private let samplePlaysJSON = Data(
  """
  {
    "format": 1,
    "plays": [{
      "submission_client": "scrobbler",
      "play_id": "00000000-0000-4000-8000-000000000001",
      "listened_at": 1700000000,
      "artist_name": "Mara Vell", "track_name": "Glass Harbor",
      "release_name": "Low Tide Letters", "piece_count": 1,
      "active_correction": {
        "id": "00000000-0000-4000-8000-000000000099",
        "submission_client": "scrobbler",
        "play_id": "00000000-0000-4000-8000-000000000001",
        "kind": "amend", "amend": {"artist_name": "Mara Vell"},
        "made_at": 1700000100, "undone_at": null
      }
    }]
  }
  """.utf8)

private let sampleCorrectionsJSON = Data(
  """
  {
    "format": 1,
    "corrections": [{
      "id": "00000000-0000-4000-8000-000000000099",
      "submission_client": "scrobbler",
      "play_id": "00000000-0000-4000-8000-000000000001",
      "kind": "ignore", "amend": null, "made_at": 1700000100, "undone_at": null
    }]
  }
  """.utf8)

@Test func decodesRecentPlaysAndCorrectionsSnapshots() throws {
  let plays = try StorePlaysSnapshot.decode(samplePlaysJSON)
  #expect(plays.plays.count == 1)
  #expect(plays.plays[0].id == "scrobbler:00000000-0000-4000-8000-000000000001")
  #expect(plays.plays[0].artistName == "Mara Vell")
  #expect(plays.plays[0].activeCorrection?.kind == "amend")
  #expect(plays.plays[0].activeCorrection?.amendSummary == #"artist_name: "Mara Vell""#)

  let corrections = try StoreCorrectionsSnapshot.decode(sampleCorrectionsJSON)
  #expect(corrections.corrections.count == 1)
  #expect(corrections.corrections[0].isActive)
  #expect(corrections.corrections[0].amendSummary == nil)
}

@Test func rejectsMalformedStoreSnapshots() {
  #expect(throws: StorePlayEditError.malformedResponse) {
    _ = try StorePlaysSnapshot.decode(Data("bad".utf8))
  }
  #expect(throws: StorePlayEditError.unsupportedFormat(9)) {
    _ = try StorePlaysSnapshot.decode(Data(#"{"format": 9, "plays": []}"#.utf8))
  }
  #expect(throws: StorePlayEditError.malformedResponse) {
    _ = try StoreCorrectionsSnapshot.decode(Data("bad".utf8))
  }
  #expect(throws: StorePlayEditError.unsupportedFormat(3)) {
    _ = try StoreCorrectionsSnapshot.decode(Data(#"{"format": 3, "corrections": []}"#.utf8))
  }
}

@Test func buildsValidStorePlayEditCommands() throws {
  let recentCmd = StorePlayEditCommands.recentPlaysCommand(settings: Sample.settings, limit: 25)
  #expect(
    recentCmd.arguments == [
      Sample.settings.listensmith, "store", "correct", "--recent", "--limit=25", "--json",
    ])

  let listCmd = StorePlayEditCommands.listCorrectionsCommand(settings: Sample.settings)
  #expect(
    listCmd.arguments == [
      Sample.settings.listensmith, "store", "correct", "--list", "--json",
    ])

  let playID = "00000000-0000-4000-8000-000000000001"
  let ignoreCmd = try StorePlayEditCommands.ignoreCommand(
    settings: Sample.settings, client: "--scrobbler", playID: playID
  ).get()
  #expect(
    ignoreCmd.arguments == [
      Sample.settings.listensmith, "store", "correct",
      "--client=--scrobbler", "--play-id=\(playID)", "--ignore",
    ])

  let amendDraft = StoreAmendDraft(
    artistName: "-Mara Vell", trackName: "Glass Harbor (Live)",
    releaseName: "Harbor Sessions", clearReleaseName: false,
    additionalInfoJSON: #"{"ls_genre": "Indie"}"#)
  let amendCmd = try StorePlayEditCommands.amendCommand(
    settings: Sample.settings, client: "-cli", playID: playID, draft: amendDraft
  ).get()
  #expect(amendCmd.arguments.contains("--client=-cli"))
  #expect(amendCmd.arguments.contains { $0.hasPrefix("--amend-json=") })

  let clearReleaseCmd = try StorePlayEditCommands.amendCommand(
    settings: Sample.settings, client: "scrobbler", playID: playID,
    draft: StoreAmendDraft(
      artistName: "", trackName: "", releaseName: "", clearReleaseName: true,
      additionalInfoJSON: "")
  ).get()
  #expect(clearReleaseCmd.arguments.contains(#"--amend-json={"release_name":null}"#))

  let undoID = "00000000-0000-4000-8000-000000000099"
  let undoCmd = try StorePlayEditCommands.undoCommand(
    settings: Sample.settings, correctionID: undoID
  ).get()
  #expect(
    undoCmd.arguments == [Sample.settings.listensmith, "store", "correct", "--undo=\(undoID)"])
}

@Test func refusesInvalidStorePlayEditsAndDescribesErrors() {
  let playID = "00000000-0000-4000-8000-000000000001"
  let emptyDraft = StoreAmendDraft(
    artistName: "", trackName: "", releaseName: "", clearReleaseName: false,
    additionalInfoJSON: "")
  #expect(
    StorePlayEditCommands.ignoreCommand(settings: Sample.settings, client: " ", playID: playID)
      == .failure(.blankClient))
  #expect(
    StorePlayEditCommands.ignoreCommand(
      settings: Sample.settings, client: "scrobbler", playID: "BAD") == .failure(.invalidPlayID))
  #expect(
    StorePlayEditCommands.undoCommand(settings: Sample.settings, correctionID: "BAD")
      == .failure(.invalidCorrectionID))
  #expect(
    StorePlayEditCommands.amendCommand(
      settings: Sample.settings, client: " ", playID: playID, draft: emptyDraft)
      == .failure(.blankClient))
  #expect(
    StorePlayEditCommands.amendCommand(
      settings: Sample.settings, client: "scrobbler", playID: "BAD", draft: emptyDraft)
      == .failure(.invalidPlayID))
  #expect(
    StorePlayEditCommands.amendCommand(
      settings: Sample.settings, client: "scrobbler", playID: playID, draft: emptyDraft)
      == .failure(.emptyAmend))
  #expect(
    StorePlayEditCommands.amendCommand(
      settings: Sample.settings, client: "scrobbler", playID: playID,
      draft: StoreAmendDraft(
        artistName: "", trackName: "", releaseName: "", clearReleaseName: false,
        additionalInfoJSON: "not-json")) == .failure(.invalidAdditionalInfo))
  #expect(
    StorePlayEditCommands.amendCommand(
      settings: Sample.settings, client: "scrobbler", playID: playID,
      draft: StoreAmendDraft(
        artistName: "", trackName: "", releaseName: "", clearReleaseName: false,
        additionalInfoJSON: #"{"ls_play_id": "x"}"#))
      == .failure(.forbiddenAdditionalInfoKey("ls_play_id")))
  #expect(
    StorePlayEditCommands.amendCommand(
      settings: Sample.settings, client: "scrobbler", playID: playID,
      draft: StoreAmendDraft(
        artistName: "", trackName: "", releaseName: "", clearReleaseName: false,
        additionalInfoJSON: #"{"duration_ms": 123}"#))
      == .failure(.forbiddenAdditionalInfoKey("duration_ms")))
}

@Test func refusesNULBytesAndFormatsAllAmendDisplayValues() throws {
  let playID = "00000000-0000-4000-8000-000000000001"
  #expect(
    StorePlayEditCommands.ignoreCommand(
      settings: Sample.settings, client: "bad\0client", playID: playID)
      == .failure(.containsNUL("client")))
  #expect(
    StorePlayEditCommands.amendCommand(
      settings: Sample.settings, client: "bad\0client", playID: playID,
      draft: StoreAmendDraft(
        artistName: "A", trackName: "", releaseName: "", clearReleaseName: false,
        additionalInfoJSON: ""))
      == .failure(.containsNUL("client")))
  #expect(
    StorePlayEditCommands.amendCommand(
      settings: Sample.settings, client: "scrobbler", playID: playID,
      draft: StoreAmendDraft(
        artistName: "Bad\0Artist", trackName: "", releaseName: "", clearReleaseName: false,
        additionalInfoJSON: ""))
      == .failure(.containsNUL("artist_name")))

  let richJSON = Data(
    """
    {
      "format": 1,
      "corrections": [{
        "id": "00000000-0000-4000-8000-000000000099",
        "submission_client": "scrobbler",
        "play_id": "00000000-0000-4000-8000-000000000001",
        "kind": "amend",
        "amend": {
          "a_bool": true, "b_false": false, "c_int": 3, "d_double": 1.5,
          "e_null": null, "f_obj": {"k": "v"}, "g_arr": ["x"]
        },
        "made_at": 1700000100, "undone_at": null
      }]
    }
    """.utf8)
  let decoded = try StoreCorrectionsSnapshot.decode(richJSON)
  let summary = try #require(decoded.corrections[0].amendSummary)
  #expect(summary.contains("a_bool: true"))
  #expect(summary.contains("b_false: false"))
  #expect(summary.contains("c_int: 3"))
  #expect(summary.contains("d_double: 1.5"))
  #expect(summary.contains("e_null: null"))
  #expect(summary.contains(#"f_obj: {k: "v"}"#))
  #expect(summary.contains(#"g_arr: ["x"]"#))
}

@Test func storePlayEditErrorsDescribeThemselves() {
  #expect(StorePlayEditError.malformedResponse.description.contains("store"))
  #expect(StorePlayEditError.unsupportedFormat(9).description.contains("9"))
  #expect(StorePlayEditError.blankClient.description.contains("blank"))
  #expect(StorePlayEditError.containsNUL("client").description.contains("NUL"))
  #expect(StorePlayEditError.invalidPlayID.description.contains("UUID"))
  #expect(StorePlayEditError.invalidCorrectionID.description.contains("UUID"))
  #expect(StorePlayEditError.emptyAmend.description.contains("field"))
  #expect(StorePlayEditError.invalidAdditionalInfo.description.contains("JSON"))
  #expect(
    StorePlayEditError.forbiddenAdditionalInfoKey("ls_play_id").description.contains("ls_play_id"))
}
