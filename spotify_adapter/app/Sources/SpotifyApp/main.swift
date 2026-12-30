#if os(macOS)
  import Darwin
  import Foundation
  import SpotifyCore
  import os

  private let log = Logger(subsystem: AdapterConfig.bundleIdentifier, category: "app")

  /// Manages poll/drain timers, workspace observers, and clean `SIGINT`/`SIGTERM` shutdown
  /// for `Listensmith Spotify.app`.
  @MainActor
  private final class DaemonRunner {
    private let coordinator: Coordinator
    private let observer: SpotifyWorkspaceObserver
    private var pollTimer: Timer?
    private var drainTimer: Timer?
    private var signalSources: [DispatchSourceSignal] = []
    private var stopped = false
    private var pollInFlight = false

    init(coordinator: Coordinator, observer: SpotifyWorkspaceObserver) {
      self.coordinator = coordinator
      self.observer = observer
    }

    func start() {
      installSignalHandlers()
      observer.start(
        onLaunch: { [weak self] in
          Task { @MainActor [weak self] in
            guard let self, !self.stopped else { return }
            await self.coordinator.handleSpotifyLaunched(at: Date())
          }
        },
        onTerminate: { [weak self] in
          guard let self, !self.stopped else { return }
          self.coordinator.handleSpotifyTerminated(at: Date())
        },
        onNotice: { [weak self] parsed in
          Task { @MainActor [weak self] in
            guard let self, !self.stopped else { return }
            await self.coordinator.handleParsedNotice(parsed, at: Date())
          }
        }
      )
      Task { @MainActor [weak self] in
        guard let self, !self.stopped else { return }
        await self.coordinator.start(
          spotifyInitiallyRunning: SpotifyWorkspaceObserver.isSpotifyRunning(),
          at: Date()
        )
      }
      scheduleTimers()
    }

    private func scheduleTimers() {
      let poll = Timer.scheduledTimer(
        withTimeInterval: Coordinator.pollInterval,
        repeats: true
      ) { [weak self] _ in
        Task { @MainActor [weak self] in
          guard let self, !self.stopped, !self.pollInFlight else { return }
          self.pollInFlight = true
          defer { self.pollInFlight = false }
          await self.coordinator.handlePollTick(at: Date())
        }
      }
      poll.tolerance = Coordinator.pollInterval * 0.1
      pollTimer = poll

      let drain = Timer.scheduledTimer(
        withTimeInterval: Coordinator.drainInterval,
        repeats: true
      ) { [weak self] _ in
        Task { @MainActor [weak self] in
          guard let self, !self.stopped else { return }
          await self.coordinator.handleDrainTick(at: Date())
        }
      }
      drain.tolerance = Coordinator.drainInterval * 0.1
      drainTimer = drain
    }

    private func installSignalHandlers() {
      for (sig, name) in [(SIGINT, "SIGINT"), (SIGTERM, "SIGTERM")] {
        signal(sig, SIG_IGN)
        let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
        source.setEventHandler { [weak self] in
          MainActor.assumeIsolated {
            self?.shutdown(signalName: name)
          }
        }
        source.resume()
        signalSources.append(source)
      }
    }

    private func shutdown(signalName: String) {
      guard !stopped else { return }
      stopped = true
      observer.stop()
      pollTimer?.invalidate()
      pollTimer = nil
      drainTimer?.invalidate()
      drainTimer = nil
      for source in signalSources {
        source.cancel()
      }
      signalSources.removeAll()

      coordinator.stop(at: Date())
      log.info("Listensmith Spotify adapter stopped on \(signalName, privacy: .public)")
      exit(0)
    }
  }

  /// Retains the last successfully loaded `DeviceIdentity` across transient config read errors,
  /// resetting when `AdapterConfig.load` returns default empty identity on `ENOENT`.
  private final class DeviceIdentityCache: @unchecked Sendable {
    private let lock = NSLock()
    private var lastLoaded: DeviceIdentity

    init(initial: DeviceIdentity) {
      self.lastLoaded = initial
    }

    func resolve(loading: () throws -> DeviceIdentity) -> DeviceIdentity {
      lock.lock()
      defer { lock.unlock() }
      if let fresh = try? loading() {
        lastLoaded = fresh
      }
      return lastLoaded
    }
  }

  /// Builds the `Coordinator` wired to live macOS Automation, AppleScript, and loopback I/O.
  @MainActor
  private func makeCoordinator(paths: AdapterPaths) -> Coordinator {
    let queueStore = QueueStore(queueDir: paths.queueDir, refusedDir: paths.refusedDir)
    let httpClient = LoopbackHTTPClient()

    let drainer = QueueDrainer(
      store: queueStore,
      client: httpClient,
      submitURL: { try AdapterConfig.load(from: paths.configFile).storeSubmitURL },
      token: { try TokenLoader.load(from: paths.tokenFile) }
    )
    let initialIdentity =
      (try? AdapterConfig.load(from: paths.configFile).deviceIdentity) ?? DeviceIdentity()
    let deviceIdentityCache = DeviceIdentityCache(initial: initialIdentity)
    let loadDeviceIdentity: @Sendable () -> DeviceIdentity = {
      deviceIdentityCache.resolve { try AdapterConfig.load(from: paths.configFile).deviceIdentity }
    }
    let sink = NetworkNowPlayingSink(
      client: httpClient,
      relayURL: { try AdapterConfig.load(from: paths.configFile).relaySubmitURL },
      token: { try TokenLoader.load(from: paths.tokenFile) },
      version: AdapterConfig.adapterVersion,
      deviceIdentity: loadDeviceIdentity
    )
    let statusStore = StatusStore(statusFile: paths.statusFile)
    return Coordinator(
      queueStore: queueStore,
      queueDrainer: drainer,
      nowPlayingSink: sink,
      statusStore: statusStore,
      automationGate: SpotifyAutomationGate(),
      appleScriptReader: SpotifyAppleScriptReader(),
      version: AdapterConfig.adapterVersion,
      deviceIdentity: loadDeviceIdentity,
      onLog: { message in
        log.notice("\(message, privacy: .public)")
      }
    )
  }

  /// Entry point for the macOS Spotify adapter daemon (`Listensmith Spotify.app`).
  @MainActor
  private func runAdapter() -> Never {
    let paths = AdapterPaths()
    do {
      try paths.ensureDataDirectories()
    } catch {
      log.error(
        "failed to create adapter data directories: \(String(describing: error), privacy: .public)"
      )
      exit(0)
    }

    let instanceLock: InstanceLock
    switch InstanceLock.acquire(at: paths.lockFile) {
    case .acquired(let lock):
      instanceLock = lock
    case .held:
      log.notice("Listensmith Spotify adapter is already running; exiting")
      exit(0)
    case .unopenable:
      log.error("failed to acquire adapter instance lock safely")
      exit(0)
    }

    let coordinator = makeCoordinator(paths: paths)
    let observer = SpotifyWorkspaceObserver()
    let runner = DaemonRunner(coordinator: coordinator, observer: observer)
    runner.start()
    log.info(
      "Listensmith Spotify adapter \(AdapterConfig.adapterVersion, privacy: .public) started"
    )
    withExtendedLifetime((instanceLock, runner)) {
      RunLoop.main.run()
    }
    exit(1)
  }

  MainActor.assumeIsolated {
    runAdapter()
  }
#endif
