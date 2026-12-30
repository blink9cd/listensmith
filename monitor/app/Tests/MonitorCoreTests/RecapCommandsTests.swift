import Foundation
import MenubarKitCore
import Testing

@testable import MonitorCore

private let sampleSettings = MonitorSettings(
  format: 1,
  python: "/usr/bin/python3",
  listensmith: "/opt/listensmith/listensmith.py",
  scrobbler: nil,
  relayURL: URL(string: "http://127.0.0.1:47832/")!
)

@Test func buildsYearHtmlCommandWithFallbackOutputPath() throws {
  let draft = RecapDraft(
    periodMode: .year,
    yearText: "2026",
    rankBy: .count,
    topText: "10",
    format: .html,
    outputPath: ""
  )
  let built = try RecapCommands.command(
    settings: sampleSettings, draft: draft, fallbackDirectory: "/tmp/recap"
  ).get()
  #expect(built.outputPath == "/tmp/recap/listensmith-recap.html")
  #expect(built.command.executable == "/usr/bin/python3")
  #expect(
    built.command.arguments == [
      "/opt/listensmith/listensmith.py", "recap",
      "--year=2026",
      "--format=html",
      "--by=count",
      "--top=10",
      "--out=/tmp/recap/listensmith-recap.html",
    ])
  #expect(built.command.timeoutSeconds == RecapCommands.timeoutSeconds)
}

@Test func buildsDateRangeAndAllTimeCommandsWithExplicitOutput() throws {
  let rangeDraft = RecapDraft(
    periodMode: .range,
    fromDate: "2026-01-01",
    toDate: "2026-06-30",
    rankBy: .time,
    topText: "5",
    format: .json,
    outputPath: "/tmp/out.json"
  )
  let rangeBuilt = try RecapCommands.command(
    settings: sampleSettings, draft: rangeDraft, fallbackDirectory: "/tmp/recap/"
  ).get()
  #expect(rangeBuilt.outputPath == "/tmp/out.json")
  #expect(
    rangeBuilt.command.arguments == [
      "/opt/listensmith/listensmith.py", "recap",
      "--from=2026-01-01",
      "--to=2026-06-30",
      "--format=json",
      "--by=time",
      "--top=5",
      "--out=/tmp/out.json",
    ])

  let allDraft = RecapDraft(
    periodMode: .allTime, topText: " 25 ", format: .text, outputPath: "-dash-out.md",
    storePath: "  -dash-store.sqlite3  "
  )
  let allBuilt = try RecapCommands.command(
    settings: sampleSettings, draft: allDraft, fallbackDirectory: "/tmp/recap/"
  ).get()
  #expect(allBuilt.outputPath == "-dash-out.md")
  #expect(
    allBuilt.command.arguments == [
      "/opt/listensmith/listensmith.py", "recap",
      "--store=-dash-store.sqlite3",
      "--format=text",
      "--by=count",
      "--top=25",
      "--out=-dash-out.md",
    ])

  let fallbackTextBuilt = try RecapCommands.command(
    settings: sampleSettings,
    draft: RecapDraft(periodMode: .allTime, topText: "10", format: .text, outputPath: ""),
    fallbackDirectory: "/tmp/recap/"
  ).get()
  #expect(fallbackTextBuilt.outputPath == "/tmp/recap/listensmith-recap.md")
}

@Test func omitsStoreFlagWhenStorePathIsBlank() throws {
  let draft = RecapDraft(periodMode: .allTime, storePath: "   \n  ")
  let built = try RecapCommands.command(
    settings: sampleSettings, draft: draft, fallbackDirectory: "/tmp/recap"
  ).get()
  #expect(!built.command.arguments.contains { $0.hasPrefix("--store=") || $0 == "--store" })
}

@Test func refusesInvalidRecapDraftInputsAndDescribesErrors() {
  let cases: [(RecapDraft, RecapCommandError)] = [
    (RecapDraft(periodMode: .year, yearText: "abc"), .invalidYear),
    (RecapDraft(periodMode: .year, yearText: "1900"), .invalidYear),
    (RecapDraft(periodMode: .year, yearText: "+2026"), .invalidYear),
    (RecapDraft(periodMode: .year, yearText: "٢٠٢٦"), .invalidYear),
    (RecapDraft(periodMode: .range, fromDate: "2026-13-40", toDate: ""), .invalidFromDate),
    (RecapDraft(periodMode: .range, fromDate: "2026-+1-+1", toDate: ""), .invalidFromDate),
    (RecapDraft(periodMode: .range, fromDate: "", toDate: "bad"), .invalidToDate),
    (
      RecapDraft(periodMode: .range, fromDate: "2026-05-01", toDate: "2026-01-01"),
      .invertedRange
    ),
    (RecapDraft(periodMode: .allTime, topText: "0"), .invalidTop),
    (RecapDraft(periodMode: .allTime, topText: "-3"), .invalidTop),
    (RecapDraft(periodMode: .allTime, topText: "+10"), .invalidTop),
    (RecapDraft(periodMode: .allTime, topText: "１０"), .invalidTop),
    (RecapDraft(periodMode: .allTime, topText: "abc"), .invalidTop),
    (RecapDraft(periodMode: .allTime, topText: "   "), .invalidTop),
    (RecapDraft(periodMode: .allTime, outputPath: "bad\0path"), .nulByte),
    (RecapDraft(periodMode: .allTime, storePath: "bad\0store"), .nulByte),
    (RecapDraft(periodMode: .allTime, storePath: "/tmp/a\nb.sqlite3"), .invalidStorePath),
  ]
  for (draft, expected) in cases {
    let result = RecapCommands.command(
      settings: sampleSettings, draft: draft, fallbackDirectory: "/tmp/recap"
    )
    #expect(result == .failure(expected))
    #expect(!expected.message.isEmpty)
  }
}

@Test func feedbackMapsEveryCommandOutcome() {
  #expect(
    RecapCommands.feedback(
      for: .exited(code: 0, output: Data(), errorTail: ""), outputPath: "/tmp/r.html"
    ) == .succeeded(outputPath: "/tmp/r.html"))
  #expect(
    RecapCommands.feedback(
      for: .exited(code: 1, output: Data(), errorTail: ""), outputPath: "/tmp/r.html"
    ) == .empty)
  #expect(
    RecapCommands.feedback(
      for: .exited(code: 2, output: Data(), errorTail: "store missing"), outputPath: "/tmp/r.html"
    ) == .error("store missing"))
  #expect(
    RecapCommands.feedback(
      for: .exited(code: 2, output: Data(), errorTail: ""), outputPath: "/tmp/r.html"
    ) == .error("Recap failed with exit code 2."))
  #expect(
    RecapCommands.feedback(for: .timedOut, outputPath: "/tmp/r.html")
      == .error("Recap timed out."))
  #expect(
    RecapCommands.feedback(for: .couldNotStart("missing python"), outputPath: "/tmp/r.html")
      == .error("Could not start recap: missing python"))
}

@Test func defaultOutputPathHandlesExtensionsAndTrailingSlashes() {
  #expect(
    RecapCommands.defaultOutputPath(format: .html, directory: "/tmp/dir/")
      == "/tmp/dir/listensmith-recap.html")
  #expect(
    RecapCommands.defaultOutputPath(format: .text, directory: "/tmp/dir")
      == "/tmp/dir/listensmith-recap.md")
  #expect(
    RecapCommands.defaultOutputPath(format: .json, directory: "/tmp/dir")
      == "/tmp/dir/listensmith-recap.json")
  #expect(RecapFormat.html.fileExtension == "html")
  #expect(RecapFormat.text.fileExtension == "md")
  #expect(RecapFormat.json.fileExtension == "json")
}
