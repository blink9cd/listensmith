import Foundation

import protocol MenubarKitCore.Cancellable
import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome
import protocol MenubarKitCore.CommandRunner
import protocol MenubarKitCore.MenubarClock
import struct MenubarKitCore.Patience
import enum MenubarKitCore.StatusTime

/// Keeps the health board fresh: every tool is asked at start, every interval after, and
/// whenever the menu opens. An answer with a problem its row does not already show is
/// held, and the tool asked again `recheckSeconds` later: its next answer is the one shown,
/// so a moment's busy store never blinks the dot.
///
/// A command that only ran out of time says nothing about its tool, so its row keeps the last
/// answer, good or bad, until the kit's `Patience` calls it overdue. It never asks for a
/// recheck, and a recheck that is itself slow shows the answer it was to settle.
@MainActor
public final class HealthMonitor {
  /// Seconds between refreshes.
  public static let intervalSeconds: Double = 60
  /// Seconds before a tool whose answer has a new problem is asked again.
  public static let recheckSeconds: Double = 5

  /// The rows as last answered, one per tool the settings can ask.
  public private(set) var board: HealthBoard
  /// Called after each answer changes the board.
  public var onChange: (@MainActor () -> Void)?
  /// Called with the new row whenever a recorded answer changes a row's light, so the live
  /// layer can log it.
  public var onLightChange: (@MainActor (HealthRow) -> Void)?

  /// The settings used to rebuild status commands when optional services appear or disappear.
  private let settings: MonitorSettings
  /// Probes whether the optional Apple Music adapter is currently installed.
  private let appleMusicInstalled: @MainActor () -> Bool
  /// Probes whether the optional Spotify adapter is currently installed.
  private let spotifyInstalled: @MainActor () -> Bool
  /// Probes whether the optional Podcasts adapter is currently installed.
  private let podcastsInstalled: @MainActor () -> Bool
  /// Each tool the settings can ask, with its status command, in the menu's order.
  private var commands: [(tool: Tool, command: Command)]
  private let runner: any CommandRunner
  private let clock: any MenubarClock
  /// The wall clock and the calendar a held answer's time is worded by.
  private let date: @MainActor () -> Date
  private let calendar: Calendar
  /// Each tool's last answer, and how long it has been slow.
  private var patience: [Tool: Patience<HealthAnswer>] = [:]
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
  /// tool the settings cannot ask (the scrobbler, when they name none) has no row. `date`
  /// and `calendar` word when a held answer came.
  public init(
    settings: MonitorSettings, runner: any CommandRunner, clock: any MenubarClock,
    date: @escaping @MainActor () -> Date = { Date() }, calendar: Calendar = .current,
    appleMusicInstalled: @escaping @MainActor () -> Bool = { false },
    spotifyInstalled: @escaping @MainActor () -> Bool = { false },
    podcastsInstalled: @escaping @MainActor () -> Bool = { false }
  ) {
    self.settings = settings
    self.appleMusicInstalled = appleMusicInstalled
    self.spotifyInstalled = spotifyInstalled
    self.podcastsInstalled = podcastsInstalled
    let initial = settings.statusCommands(
      appleMusicInstalled: appleMusicInstalled(),
      spotifyInstalled: spotifyInstalled(),
      podcastsInstalled: podcastsInstalled())
    commands = initial
    board = HealthBoard(tools: initial.map(\.tool))
    self.runner = runner
    self.clock = clock
    self.date = date
    self.calendar = calendar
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

  /// Ask every tool not already being asked, syncing optional tools first.
  public func refresh() {
    syncOptionalTools()
    for (tool, command) in commands { ask(tool, command) }
  }

  /// Add or remove optional tools (Apple Music, Spotify, Podcasts) when install state changes.
  private func syncOptionalTools() {
    let active = settings.statusCommands(
      appleMusicInstalled: appleMusicInstalled(),
      spotifyInstalled: spotifyInstalled(),
      podcastsInstalled: podcastsInstalled())
    let activeTools = active.map(\.tool)
    guard activeTools != commands.map(\.tool) else { return }
    let removed = Set(commands.map(\.tool)).subtracting(activeTools)
    for tool in removed {
      held.removeValue(forKey: tool)?.cancel()
      patience.removeValue(forKey: tool)
      asking.remove(tool)
    }
    commands = active
    board.setTools(activeTools)
    onChange?()
  }

  /// Run `tool`'s status `command`, unless it is already running.
  private func ask(_ tool: Tool, _ command: Command) {
    guard !asking.contains(tool) else { return }
    asking.insert(tool)
    runner.run(command) { [weak self] outcome in
      self?.record(tool, command, outcome)
    }
  }

  /// Put `tool`'s answer on the board and say so, or hold a first answer with a problem its
  /// row does not show, and ask `command` again. Any later result, the recheck's or another
  /// ask's, settles it.
  private func record(_ tool: Tool, _ command: Command, _ outcome: CommandOutcome) {
    asking.remove(tool)
    guard commands.contains(where: { $0.tool == tool }) else { return }
    let answer = HealthJudge.answer(for: tool, outcome: outcome)
    let shown = row(for: tool, answer: answer)
    let before = board.row(for: tool)
    let isNew = shown.problems.contains { !before.problems.contains($0) }
    if answer != nil, !stopped, isNew, held[tool] == nil {
      held[tool] = clock.once(after: Self.recheckSeconds) { [weak self] in
        self?.ask(tool, command)
      }
      return
    }
    held.removeValue(forKey: tool)?.cancel()
    board.record(shown)
    if shown.light != before.light { onLightChange?(shown) }
    onChange?()
  }

  /// The row to show for `tool` now that it gave `answer`, or nil when it was only slow. A
  /// held first answer is kept here too, so it stands if its recheck is slow.
  private func row(for tool: Tool, answer: HealthRow?) -> HealthRow {
    let now = date()
    var kept = patience[tool] ?? Patience()
    let standing =
      answer.map { kept.answered(HealthAnswer(row: $0, date: now), at: clock.now) }
      ?? kept.slow(at: clock.now)
    patience[tool] = kept
    return HealthJudge.row(for: tool, standing: standing) {
      StatusTime.text($0, now: now, calendar: calendar)
    }
  }
}
