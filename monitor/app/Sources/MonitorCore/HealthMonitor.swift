import Foundation
import protocol MenubarKitCore.Cancellable
import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome
import protocol MenubarKitCore.CommandRunner
import protocol MenubarKitCore.MenubarClock

/// Keeps the health board fresh: every tool is asked at start, every interval after, and
/// whenever the menu opens. An answer that would light the dot on a row not already lit is
/// held, and the tool asked again `recheckSeconds` later: its next answer is the one shown,
/// so a moment's busy store never blinks the dot.
@MainActor
public final class HealthMonitor {
  /// Seconds between refreshes.
  public static let intervalSeconds: Double = 60
  /// Seconds before a tool whose answer would light the dot is asked again.
  public static let recheckSeconds: Double = 5

  /// The rows as last answered, one per tool the settings can ask.
  public private(set) var board: HealthBoard
  /// Called after each answer changes the board.
  public var onChange: (@MainActor () -> Void)?
  /// Called with the new row whenever a recorded answer changes a row's light, so the live
  /// layer can log it.
  public var onLightChange: (@MainActor (HealthRow) -> Void)?

  /// Each tool the settings can ask, with its status command, in the menu's order.
  private let commands: [(tool: Tool, command: Command)]
  private let runner: any CommandRunner
  private let clock: any MenubarClock
  /// The repeating refresh, while started.
  private var timer: (any Cancellable)?
  /// The tools whose command is still running, so a slow one is never asked twice.
  private var asking: Set<Tool> = []
  /// The tools whose answer is held until their next one, with the recheck's timer.
  private var held: [Tool: any Cancellable] = [:]
  /// Whether `stop` was called since the last `start`: an answer arriving then is shown
  /// at once, since a recheck it armed would outlive the stop.
  private var stopped = false

  /// A monitor running `settings`' status commands through `runner`, timed by `clock`. A
  /// tool the settings cannot ask (the scrobbler, when they name none) has no row.
  public init(settings: MonitorSettings, runner: any CommandRunner, clock: any MenubarClock) {
    commands = settings.statusCommands
    board = HealthBoard(tools: commands.map(\.tool))
    self.runner = runner
    self.clock = clock
  }

  /// Ask every tool now, then every `intervalSeconds`. Starting again keeps one timer.
  public func start() {
    stopped = false
    refresh()
    guard timer == nil else { return }
    timer = clock.repeating(every: Self.intervalSeconds) { [weak self] in self?.refresh() }
  }

  /// Stop the repeating refresh and any recheck. Commands already running still report,
  /// each answer shown as it comes, with no recheck armed.
  public func stop() {
    stopped = true
    timer?.cancel()
    timer = nil
    for recheck in held.values { recheck.cancel() }
    held.removeAll()
  }

  /// Ask every tool not already being asked.
  public func refresh() {
    for (tool, command) in commands { ask(tool, command) }
  }

  /// Run `tool`'s status `command`, unless it is already running.
  private func ask(_ tool: Tool, _ command: Command) {
    guard !asking.contains(tool) else { return }
    asking.insert(tool)
    runner.run(command) { [weak self] outcome in
      self?.record(tool, command, outcome)
    }
  }

  /// Put `tool`'s answer on the board and say so, or hold a first answer that would light
  /// the dot and ask `command` again. Any later answer, the recheck's or another ask's,
  /// settles it.
  private func record(_ tool: Tool, _ command: Command, _ outcome: CommandOutcome) {
    asking.remove(tool)
    let row = HealthJudge.row(for: tool, outcome: outcome)
    let before = board.row(for: tool)
    if !stopped, row.lightsDot, !before.lightsDot, held[tool] == nil {
      held[tool] = clock.once(after: Self.recheckSeconds) { [weak self] in
        self?.ask(tool, command)
      }
      return
    }
    held.removeValue(forKey: tool)?.cancel()
    board.record(row)
    if row.light != before.light { onLightChange?(row) }
    onChange?()
  }
}
