import Foundation
import Testing

import enum MenubarKitCore.CommandOutcome

@testable import MonitorCore

@Test func buildsValidStoreMaintenanceCommands() throws {
  let importCmd = try StoreMaintenanceCommands.importCommand(
    settings: Sample.settings, path: "  /tmp/records/export.json \n"
  ).get()
  #expect(importCmd.executable == Sample.settings.python)
  #expect(
    importCmd.arguments == [
      Sample.settings.listensmith, "store", "import", "--path=/tmp/records/export.json",
    ])

  let dashImport = try StoreMaintenanceCommands.importCommand(
    settings: Sample.settings, path: "-leading-dash.json"
  ).get()
  #expect(
    dashImport.arguments == [
      Sample.settings.listensmith, "store", "import", "--path=-leading-dash.json",
    ])
  #expect(importCmd.timeoutSeconds == 300.0)

  let exportDefault = StoreMaintenanceCommands.exportCommand(settings: Sample.settings)
  #expect(exportDefault.executable == Sample.settings.python)
  #expect(exportDefault.arguments == [Sample.settings.listensmith, "store", "export"])
  #expect(exportDefault.timeoutSeconds == 300.0)

  let exportIfDue = StoreMaintenanceCommands.exportCommand(settings: Sample.settings, ifDue: true)
  #expect(
    exportIfDue.arguments == [Sample.settings.listensmith, "store", "export", "--if-due"])
  #expect(exportIfDue.timeoutSeconds == 300.0)

  let validateCmd = try StoreMaintenanceCommands.validateRecordCommand(
    settings: Sample.settings, path: " /tmp/records/listen.json "
  ).get()
  let expectedContract = URL(fileURLWithPath: Sample.settings.listensmith)
    .deletingLastPathComponent()
    .appendingPathComponent("contract/contract.py").path
  #expect(validateCmd.executable == Sample.settings.python)
  #expect(
    validateCmd.arguments == [
      expectedContract, "--record=/tmp/records/listen.json", "--json",
    ])
}

@Test func rejectsInvalidStoreMaintenancePathsAndDescribesErrors() {
  #expect(
    StoreMaintenanceCommands.importCommand(settings: Sample.settings, path: "   ")
      == .failure(.blankPath))
  #expect(
    StoreMaintenanceCommands.importCommand(settings: Sample.settings, path: "/tmp/bad\0path")
      == .failure(.containsNUL))
  #expect(
    StoreMaintenanceCommands.validateRecordCommand(settings: Sample.settings, path: "\n\t")
      == .failure(.blankPath))
  #expect(
    StoreMaintenanceCommands.validateRecordCommand(
      settings: Sample.settings, path: "/tmp/bad\0.json")
      == .failure(.containsNUL))

  #expect(StoreMaintenanceError.blankPath.description.contains("path"))
  #expect(StoreMaintenanceError.containsNUL.description.contains("NUL"))
}

@Test func decodesContractValidationFindingsAndErrors() {
  let validOutcome = CommandOutcome.exited(code: 0, output: Data("[]\n".utf8), errorTail: "")
  #expect(StoreMaintenanceCommands.decodeValidationFindings(validOutcome) == .valid)

  let findingsJSON = Data(
    """
    [
      {"path": "payload/0/listened_at", "message": "is required"},
      {"path": "", "message": "a baseline must be a JSON object"}
    ]
    """.utf8)
  let invalidOutcome = CommandOutcome.exited(code: 1, output: findingsJSON, errorTail: "")
  let expectedFindings = [
    ContractFinding(path: "payload/0/listened_at", message: "is required"),
    ContractFinding(path: "", message: "a baseline must be a JSON object"),
  ]
  #expect(
    StoreMaintenanceCommands.decodeValidationFindings(invalidOutcome)
      == .invalid(expectedFindings))
  #expect(expectedFindings[0].displayLine == "payload/0/listened_at: is required")
  #expect(expectedFindings[1].displayLine == "a baseline must be a JSON object")

  let malformedExit1 = CommandOutcome.exited(
    code: 1, output: Data("not-json".utf8), errorTail: "parse error\n")
  #expect(
    StoreMaintenanceCommands.decodeValidationFindings(malformedExit1) == .error("parse error"))

  let emptyExit1 = CommandOutcome.exited(code: 1, output: Data("[]".utf8), errorTail: "")
  #expect(
    StoreMaintenanceCommands.decodeValidationFindings(emptyExit1)
      == .error("Validation failed (exit 1)"))

  let unreadable = CommandOutcome.exited(
    code: 2, output: Data(), errorTail: "error: missing.json: No such file\n")
  #expect(
    StoreMaintenanceCommands.decodeValidationFindings(unreadable)
      == .error("error: missing.json: No such file"))

  let silentExit2 = CommandOutcome.exited(code: 2, output: Data(), errorTail: "  ")
  #expect(
    StoreMaintenanceCommands.decodeValidationFindings(silentExit2)
      == .error("Validation failed (exit 2)"))

  #expect(
    StoreMaintenanceCommands.decodeValidationFindings(.timedOut)
      == .error("Validation timed out"))
  #expect(
    StoreMaintenanceCommands.decodeValidationFindings(.couldNotStart("enoent"))
      == .error("Could not start validation: enoent"))
}

@Test func exposesRecentLimitOptionsAndFormatsMaintenanceOutcomes() {
  #expect(StoreMaintenanceCommands.recentLimitOptions == [25, 50, 100, 250])
  #expect(StoreMaintenanceCommands.defaultRecentLimit == 50)

  let okWithStdout = StoreMaintenanceCommands.formatOutcome(
    .exited(code: 0, output: Data("Imported 12 plays\n".utf8), errorTail: ""), action: "Import")
  #expect(okWithStdout.succeeded)
  #expect(okWithStdout.summary == "Import succeeded.")
  #expect(okWithStdout.logText == "Imported 12 plays")

  let okSilent = StoreMaintenanceCommands.formatOutcome(
    .exited(code: 0, output: Data(), errorTail: ""), action: "Export")
  #expect(okSilent.succeeded)
  #expect(okSilent.summary == "Export succeeded.")
  #expect(okSilent.logText == "Export completed with no output.")

  let okInvalidUTF8 = StoreMaintenanceCommands.formatOutcome(
    .exited(code: 0, output: Data([0xFF, 0xFE]), errorTail: ""), action: "Import")
  #expect(okInvalidUTF8.succeeded)
  #expect(okInvalidUTF8.logText == "Import completed with no output.")

  let okBoth = StoreMaintenanceCommands.formatOutcome(
    .exited(code: 0, output: Data("done".utf8), errorTail: "note"), action: "Import")
  #expect(okBoth.succeeded)
  #expect(okBoth.logText == "done\nnote")

  let failWithOutput = StoreMaintenanceCommands.formatOutcome(
    .exited(code: 1, output: Data("row 1".utf8), errorTail: "bad format"), action: "Import")
  #expect(!failWithOutput.succeeded)
  #expect(failWithOutput.summary == "Import failed (exit 1).")
  #expect(failWithOutput.logText == "row 1\nbad format")

  let failSilent = StoreMaintenanceCommands.formatOutcome(
    .exited(code: 2, output: Data(), errorTail: " "), action: "Export")
  #expect(!failSilent.succeeded)
  #expect(failSilent.summary == "Export failed (exit 2).")
  #expect(failSilent.logText == "Export failed (exit 2).")

  let timedOut = StoreMaintenanceCommands.formatOutcome(.timedOut, action: "Export")
  #expect(!timedOut.succeeded)
  #expect(timedOut.summary == "Export timed out.")
  #expect(timedOut.logText == "Export timed out.")

  let couldNotStart = StoreMaintenanceCommands.formatOutcome(
    .couldNotStart("missing python"), action: "Import")
  #expect(!couldNotStart.succeeded)
  #expect(couldNotStart.summary == "Could not start import: missing python")
  #expect(couldNotStart.logText == "Could not start import: missing python")
}
