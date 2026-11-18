import Foundation
import Testing

@testable import MonitorCore

/// A full `status --json` answer, in the shape every role prints.
private let planExample = Data(
  """
  {
    "format": 1,
    "tool": "store",
    "exit_code": 1,
    "verdict": "needs attention",
    "summary": "queue has 3 waiting",
    "rows": [["listens", "1200"], ["newest listen", "2026-11-17 09:39"]],
    "reasons": [{"kind": "needs attention", "text": "queue has 3 waiting"}]
  }
  """.utf8)

@Test func thePlanExampleDecodes() throws {
  let report = try HealthReport.decode(planExample)
  #expect(report.tool == "store")
  #expect(report.exitCode == 1)
  #expect(report.verdict == "needs attention")
  #expect(report.summary == "queue has 3 waiting")
  #expect(
    report.rows == [
      StatusRow(label: "listens", value: "1200"),
      StatusRow(label: "newest listen", value: "2026-11-17 09:39"),
    ])
  #expect(report.reasons == [StatusReason(kind: "needs attention", text: "queue has 3 waiting")])
}

@Test(arguments: [("scrobbler", 0), ("relay", 1), ("store", 2), ("linernotes", 0)])
func eachToolAndExitDecodes(tool: String, exit: Int) throws {
  let report = try HealthReport.decode(Sample.status(tool, exit: exit))
  #expect(report.tool == tool)
  #expect(report.exitCode == exit)
}

@Test func aHealthyAnswerHasNoReasons() throws {
  let report = try HealthReport.decode(Sample.status("relay", exit: 0))
  #expect(report.summary == "healthy")
  #expect(report.reasons.isEmpty)
}

@Test(arguments: [
  "{\"format\": 2, \"tool\": \"store\", \"exit_code\": 0, \"verdict\": \"healthy\","
    + " \"summary\": \"healthy\", \"rows\": [], \"reasons\": []}",
  "{\"format\": 1, \"tool\": \"store\", \"exit_code\": 3, \"verdict\": \"healthy\","
    + " \"summary\": \"healthy\", \"rows\": [], \"reasons\": []}",
  "{\"format\": 1, \"tool\": \"store\", \"exit_code\": 0, \"verdict\": \"healthy\","
    + " \"summary\": \"healthy\", \"rows\": [[\"one\"]], \"reasons\": []}",
  "{\"format\": 1, \"tool\": \"store\", \"exit_code\": 0, \"verdict\": \"healthy\","
    + " \"summary\": \"healthy\", \"rows\": [[\"a\", \"b\", \"c\"]], \"reasons\": []}",
  "{\"format\": 1, \"tool\": \"store\"}",
  "Traceback (most recent call last):",
  "",
])
func anythingElseIsRefused(text: String) {
  #expect(throws: (any Error).self) {
    try HealthReport.decode(Data(text.utf8))
  }
}
