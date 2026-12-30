// Native Dock window hosting Listensmith Studio (`127.0.0.1:47833`), launching the local
// server on demand, polling `/api/health` before loading WKWebView, and surfacing startup errors.
//
// Excluded from coverage as a real-host seam: AppKit, SwiftUI, URLSession, and Process only.
import AppKit
import Foundation
import MonitorCore
import SwiftUI

/// Native Dock window hosting Listensmith Studio (`127.0.0.1:47833`), launching it on demand.
@MainActor
final class StudioWindowController {
  static let shared = StudioWindowController()
  static let defaultPort = 47833
  private static let healthPollDelays: [Double] = [
    0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.5, 0.6,
  ]

  private struct InFlightTermination {
    let process: TerminableProcess
    let reader: StderrPipeReader?
    let task: Task<Void, Never>
  }

  private var window: NSWindow?
  private var model: WebDockModel?
  private var studioProcess: TerminableProcess?
  private var stderrReader: StderrPipeReader?
  private var stderrBuffer: StderrTailBuffer?
  private var terminating: InFlightTermination?
  private var runningPython: String?
  private var runningListensmith: String?
  private var attachedExternal = false
  private var startupTask: Task<Void, Never>?
  private var startupToken = 0
  private var terminateObserver: NSObjectProtocol?

  private init() {}

  /// Ensure the loopback Studio server is up and show `Listensmith Studio` in the Dock.
  func show(state: AppState) {
    guard let url = URL(string: "http://127.0.0.1:\(Self.defaultPort)/") else { return }
    let (target, activeModel) = ensureWindow(url: url, state: state)
    guard let settings = state.controller.currentSettings else {
      attachedExternal = false
      activeModel.isStarting = false
      activeModel.webViewReady = false
      activeModel.loadError = "Monitor settings are not loaded yet. Open Setup & Doctor first."
      DockWindowCoordinator.shared.present(target)
      return
    }
    let sameInstance =
      (studioProcess?.process.isRunning == true || attachedExternal)
      && runningPython == settings.python
      && runningListensmith == settings.listensmith
    if sameInstance && activeModel.isStarting {
      DockWindowCoordinator.shared.present(target)
      return
    }
    if sameInstance && activeModel.webViewReady && activeModel.loadError == nil {
      DockWindowCoordinator.shared.present(target)
      return
    }
    DockWindowCoordinator.shared.present(target)
    startAndPoll(
      settings: settings, url: url, model: activeModel,
      forceRestart: !sameInstance || !activeModel.webViewReady
        || (attachedExternal && activeModel.loadError != nil))
  }

  private func ensureWindow(url: URL, state: AppState) -> (NSWindow, WebDockModel) {
    if let existingWindow = window, let existingModel = model {
      existingModel.onRetry = { [weak self] in self?.retry(state: state) }
      return (existingWindow, existingModel)
    }
    let createdModel = WebDockModel(url: url, webViewReady: false)
    createdModel.onRetry = { [weak self] in self?.retry(state: state) }
    let createdWindow = makeWindow(model: createdModel)
    model = createdModel
    window = createdWindow
    return (createdWindow, createdModel)
  }

  private func retry(state: AppState) {
    guard let url = URL(string: "http://127.0.0.1:\(Self.defaultPort)/"), let activeModel = model
    else { return }
    guard let settings = state.controller.currentSettings else {
      attachedExternal = false
      activeModel.isStarting = false
      activeModel.webViewReady = false
      activeModel.loadError = "Monitor settings are not loaded yet. Open Setup & Doctor first."
      return
    }
    let sameInstance =
      (studioProcess?.process.isRunning == true || attachedExternal)
      && runningPython == settings.python
      && runningListensmith == settings.listensmith
    if sameInstance && activeModel.webViewReady && activeModel.loadError == nil {
      activeModel.reload(url: url)
      return
    }
    startAndPoll(
      settings: settings, url: url, model: activeModel,
      forceRestart: !sameInstance || !activeModel.webViewReady
        || (attachedExternal && activeModel.loadError != nil))
  }

  private func startAndPoll(
    settings: MonitorSettings, url: URL, model: WebDockModel, forceRestart: Bool
  ) {
    startupTask?.cancel()
    startupToken += 1
    let token = startupToken
    model.webViewReady = false
    model.isStarting = true
    model.startingMessage = "Starting Listensmith Studio…"
    model.loadError = nil

    startupTask = Task { [weak self] in
      await self?.runStartup(
        settings: settings, pageURL: url, model: model, forceRestart: forceRestart, token: token)
    }
  }

  private func runStartup(
    settings: MonitorSettings, pageURL: URL, model: WebDockModel, forceRestart: Bool, token: Int
  ) async {
    guard let healthURL = URL(string: "http://127.0.0.1:\(Self.defaultPort)/api/health") else {
      model.isStarting = false
      return
    }
    let session = URLSession(
      configuration: BoundedRead.makeLoopbackConfiguration(
        requestTimeout: 1.0, resourceTimeout: 2.0))
    defer { session.invalidateAndCancel() }

    guard await awaitInFlightTermination(token: token) else { return }
    if forceRestart {
      attachedExternal = false
      guard await terminatePreviousProcess(token: token) else { return }
      if await checkHealth(session: session, url: healthURL) {
        guard startupToken == token else { return }
        attachExternalInstance(settings: settings, pageURL: pageURL, model: model)
        return
      }
      guard startupToken == token else { return }
      if let launchError = launchStudioProcess(settings: settings) {
        model.isStarting = false
        model.webViewReady = false
        model.loadError = launchError
        return
      }
    }

    await pollUntilHealthy(
      session: session, healthURL: healthURL, pageURL: pageURL, model: model, token: token)
  }

  private func launchStudioProcess(settings: MonitorSettings) -> String? {
    stderrBuffer = nil
    attachedExternal = false
    let buffer = StderrTailBuffer()
    let pipe = Pipe()
    let reader = StderrPipeReader(pipe: pipe, buffer: buffer)
    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: settings.python)
    proc.arguments = [settings.listensmith, "studio", "serve", "--port", "\(Self.defaultPort)"]
    proc.standardOutput = FileHandle.nullDevice
    proc.standardError = pipe
    do {
      try proc.run()
    } catch {
      reader.stop()
      return "Could not start Listensmith Studio: \(error.localizedDescription)"
    }
    try? pipe.fileHandleForWriting.close()
    studioProcess = TerminableProcess(proc)
    stderrReader = reader
    stderrBuffer = buffer
    runningPython = settings.python
    runningListensmith = settings.listensmith
    installTerminateCleanup()
    return nil
  }

  private func detachStudioProcess() -> (process: TerminableProcess, reader: StderrPipeReader?)? {
    let proc = studioProcess
    let reader = stderrReader
    studioProcess = nil
    stderrReader = nil
    stderrBuffer = nil
    runningPython = nil
    runningListensmith = nil
    attachedExternal = false
    guard let proc else {
      reader?.stop()
      return nil
    }
    return (proc, reader)
  }

  private func stopStudioProcessSynchronously() {
    if let activeTermination = terminating {
      terminating = nil
      StudioProcessIO.terminateSynchronously(
        activeTermination.process, stderrReader: activeTermination.reader)
    }
    if let previous = detachStudioProcess() {
      StudioProcessIO.terminateSynchronously(previous.process, stderrReader: previous.reader)
    }
  }

  private func drainStderr() async {
    guard let reader = stderrReader else { return }
    stderrReader = nil
    await reader.drainAndStop()
  }

  private func pollUntilHealthy(
    session: URLSession, healthURL: URL, pageURL: URL, model: WebDockModel, token: Int
  ) async {
    for delay in Self.healthPollDelays {
      guard startupToken == token else { return }
      if let proc = studioProcess?.process, !proc.isRunning {
        await drainStderr()
        guard startupToken == token else { return }
        model.isStarting = false
        model.webViewReady = false
        model.loadError = failureMessage(
          prefix: "Listensmith Studio exited during startup (exit \(proc.terminationStatus)).")
        return
      }
      if await checkHealth(session: session, url: healthURL) {
        guard startupToken == token else { return }
        if let proc = studioProcess?.process, !proc.isRunning {
          await drainStderr()
          guard startupToken == token else { return }
          model.isStarting = false
          model.webViewReady = false
          model.loadError = failureMessage(
            prefix: "Listensmith Studio exited during startup (exit \(proc.terminationStatus)).")
          return
        }
        model.isStarting = false
        model.loadError = nil
        model.webViewReady = true
        model.reload(url: pageURL)
        return
      }
      do {
        try await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
      } catch {
        return
      }
    }
    guard startupToken == token else { return }
    model.isStarting = false
    model.webViewReady = false
    model.loadError = failureMessage(
      prefix: "Listensmith Studio did not respond on 127.0.0.1:\(Self.defaultPort).")
  }

  private func failureMessage(prefix: String) -> String {
    let tail = stderrBuffer?.tailText() ?? ""
    return tail.isEmpty ? prefix : "\(prefix)\n\n\(tail)"
  }
}

extension StudioWindowController {
  private func awaitInFlightTermination(token: Int) async -> Bool {
    if let activeTermination = terminating {
      await activeTermination.task.value
    }
    return startupToken == token
  }

  private func terminatePreviousProcess(token: Int) async -> Bool {
    guard let previous = detachStudioProcess() else { return startupToken == token }
    let termTask = Task {
      await StudioProcessIO.terminateAsync(previous.process, stderrReader: previous.reader)
    }
    terminating = InFlightTermination(
      process: previous.process, reader: previous.reader, task: termTask)
    await termTask.value
    if terminating?.process === previous.process {
      terminating = nil
    }
    return startupToken == token
  }

  private func attachExternalInstance(
    settings: MonitorSettings, pageURL: URL, model: WebDockModel
  ) {
    stderrBuffer = nil
    attachedExternal = true
    runningPython = settings.python
    runningListensmith = settings.listensmith
    model.isStarting = false
    model.loadError = nil
    model.webViewReady = true
    model.reload(url: pageURL)
  }

  private static let healthMaxBytes = 4096

  /// Validate a Studio `/api/health` JSON body: requires `"ok": true`, non-empty `"version"`,
  /// boolean `"store_exists"`, and non-negative integer `"play_count"`.
  nonisolated static func isValidHealthPayload(_ data: Data) -> Bool {
    guard let marker = try? JSONDecoder().decode(StudioHealthMarker.self, from: data) else {
      return false
    }
    return marker.isOk && !marker.version.isEmpty && marker.playCount >= 0
  }

  private func checkHealth(session: URLSession, url: URL) async -> Bool {
    let request = URLRequest(
      url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 1.0)
    let outcome = await BoundedRead.body(
      of: request, session: session, maxBytes: Self.healthMaxBytes)
    guard case .fetched(let data) = outcome else { return false }
    return Self.isValidHealthPayload(data)
  }

  private func installTerminateCleanup() {
    guard terminateObserver == nil else { return }
    terminateObserver = NotificationCenter.default.addObserver(
      forName: NSApplication.willTerminateNotification,
      object: nil,
      queue: .main
    ) { [weak self] _ in
      MainActor.assumeIsolated {
        self?.stopStudioProcessSynchronously()
      }
    }
  }

  private func makeWindow(model: WebDockModel) -> NSWindow {
    let created = NSWindow(
      contentRect: NSRect(x: 0, y: 0, width: 1080, height: 760),
      styleMask: [.titled, .closable, .resizable, .miniaturizable],
      backing: .buffered,
      defer: false
    )
    created.title = "Listensmith Studio"
    created.minSize = NSSize(width: 720, height: 520)
    created.isReleasedWhenClosed = false
    created.center()
    created.contentView = NSHostingView(rootView: WebDockContentView(model: model))
    return created
  }
}

private struct StudioHealthMarker: Decodable {
  let isOk: Bool
  let version: String
  let storeExists: Bool
  let playCount: Int

  enum CodingKeys: String, CodingKey {
    case isOk = "ok"
    case version
    case storeExists = "store_exists"
    case playCount = "play_count"
  }
}
