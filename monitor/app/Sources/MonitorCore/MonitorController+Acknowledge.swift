// MARK: Acknowledging a health row

extension MonitorController {
  /// Keep `lines` quiet until something else is wrong with a tool, or this fails again.
  public func acknowledge(_ lines: [HealthLine]) {
    keepAcknowledgments { $0.acknowledge(lines.flatMap(\.problems)) }
    onChange?()
  }

  /// Show `line` as a problem again.
  public func undoAcknowledge(_ line: HealthLine) {
    keepAcknowledgments { kept in
      for problem in line.problems { kept.undo(problem.id) }
    }
    onChange?()
  }

  /// An answer changed the board: end the acknowledgments it ends, then redraw.
  func healthChanged() {
    // Only a configured controller has a board to hear from, so `running` is set here.
    keepAcknowledgments { running?.health.board.reconcile(&$0) }
    changed()
  }
}
