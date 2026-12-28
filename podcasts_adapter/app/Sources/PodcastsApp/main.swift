#if os(macOS)
  import Darwin
  import Foundation
  import PodcastsCore
  import os

  private let log = Logger(subsystem: AdapterConfig.bundleIdentifier, category: "app")

  /// Manages adaptive polling (2s normal, 15s when Full Disk Access is denied), sub-second
  /// `kqueue` container watching, periodic queue draining, and clean `SIGINT`/`SIGTERM` shutdown
  /// for `Listensmith Podcasts.app`.
  @MainActor
  private final class DaemonRunner {
    private let coordinator: PodcastsCoordinator
    private let statusStore: StatusStore
    private let watcher: ContainerWatcher
    private var pollTimer: Timer?
    private var drainTimer: Timer?
    private var signalSources: [DispatchSourceSignal] = []
    private var stopped = false

    init(
      coordinator: PodcastsCoordinator,
      statusStore: StatusStore,
      watcher: ContainerWatcher
    ) {
      self.coordinator = coordinator
      self.statusStore = statusStore
      self.watcher = watcher
    }

    func start() {
      installSignalHandlers()
      watcher.start()
      coordinator.tick(now: Date())
      Task { @MainActor [weak self] in
        guard let self, !self.stopped else { return }
        await self.coordinator.drainQueue(now: Date())
      }
      scheduleNextPoll()
      scheduleDrainTimer()
    }

    private func scheduleNextPoll() {
      guard !stopped else { return }
      pollTimer?.invalidate()
      let interval = coordinator.recommendedPollInterval
      let timer = Timer.scheduledTimer(
        withTimeInterval: interval,
        repeats: false
      ) { [weak self] _ in
        MainActor.assumeIsolated {
          self?.handlePollTick()
        }
      }
      timer.tolerance = interval * 0.1
      pollTimer = timer
    }

    func handlePollTick() {
      guard !stopped else { return }
      let now = Date()
      let enqueued = coordinator.tick(now: now)
      if coordinator.accessState == .accessible {
        watcher.refresh()
      }
      if enqueued {
        Task { @MainActor [weak self] in
          guard let self, !self.stopped else { return }
          await self.coordinator.drainQueue(now: Date())
        }
      }
      scheduleNextPoll()
    }

    private func scheduleDrainTimer() {
      let interval = PodcastsCoordinator.drainInterval
      let timer = Timer.scheduledTimer(withTimeInterval: interval, repeats: true) { [weak self] _ in
        Task { @MainActor [weak self] in
          guard let self, !self.stopped else { return }
          await self.coordinator.drainQueue(now: Date())
        }
      }
      timer.tolerance = interval * 0.1
      drainTimer = timer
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
      watcher.stop()
      pollTimer?.invalidate()
      pollTimer = nil
      drainTimer?.invalidate()
      drainTimer = nil
      for source in signalSources {
        source.cancel()
      }
      signalSources.removeAll()

      var status = coordinator.currentStatus(now: Date())
      status.running = false
      do {
        try statusStore.write(status)
      } catch {
        log.error(
          "failed to write stopped status.json: \(String(describing: error), privacy: .public)"
        )
      }
      log.info("Listensmith Podcasts adapter stopped on \(signalName, privacy: .public)")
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

  /// Retains the last successfully loaded `TranscriptMode` across transient config read errors.
  private final class TranscriptModeCache: @unchecked Sendable {
    private let lock = NSLock()
    private var lastLoaded: TranscriptMode

    init(initial: TranscriptMode) {
      self.lastLoaded = initial
    }

    func resolve(loading: () throws -> TranscriptMode) -> TranscriptMode {
      lock.lock()
      defer { lock.unlock() }
      if let fresh = try? loading() {
        lastLoaded = fresh
      }
      return lastLoaded
    }
  }

  private struct AdapterRuntime {
    let coordinator: PodcastsCoordinator
    let statusStore: StatusStore
    let watchedURLs: [URL]
  }

  private struct RelaySinks {
    let drainer: QueueDrainer
    let nowPlaying: NetworkNowPlayingSink
    let supplement: NetworkSupplementSink
  }

  @MainActor
  private func makeRelaySinks(
    paths: AdapterPaths,
    queueStore: QueueStore,
    httpClient: LoopbackHTTPClient,
    loadConfig: @escaping @Sendable () throws -> AdapterConfig,
    loadDeviceIdentity: @escaping @Sendable () -> DeviceIdentity
  ) -> RelaySinks {
    let loadToken: @Sendable () throws -> String = { try TokenLoader.load(from: paths.tokenFile) }
    return RelaySinks(
      drainer: QueueDrainer(
        store: queueStore,
        client: httpClient,
        submitURL: { try loadConfig().storeSubmitURL },
        token: loadToken
      ),
      nowPlaying: NetworkNowPlayingSink(
        client: httpClient,
        relayURL: { try loadConfig().relaySubmitURL },
        token: loadToken,
        version: AdapterConfig.adapterVersion,
        deviceIdentity: loadDeviceIdentity
      ),
      supplement: NetworkSupplementSink(
        client: httpClient,
        relayURL: { try loadConfig().relaySupplementURL },
        token: loadToken
      )
    )
  }

  /// Builds the `PodcastsCoordinator`, `StatusStore`, and default `ContainerWatcher` URLs
  /// wired to live SQLite and loopback I/O.
  @MainActor
  private func makeRuntime(paths: AdapterPaths, initialConfig: AdapterConfig) -> AdapterRuntime {
    let dbURL = initialConfig.resolvedDatabaseURL(defaultURL: paths.defaultDatabaseFile)
    let containerURL = dbURL.deletingLastPathComponent().deletingLastPathComponent()
    let httpClient = LoopbackHTTPClient()
    let loadConfig: @Sendable () throws -> AdapterConfig = {
      try AdapterConfig.load(from: paths.configFile)
    }
    let deviceIdentityCache = DeviceIdentityCache(initial: initialConfig.deviceIdentity)
    let loadDeviceIdentity: @Sendable () -> DeviceIdentity = {
      deviceIdentityCache.resolve { try loadConfig().deviceIdentity }
    }
    let transcriptModeCache = TranscriptModeCache(initial: initialConfig.transcriptMode)
    let loadTranscriptMode: @Sendable () -> TranscriptMode = {
      transcriptModeCache.resolve { try loadConfig().transcriptMode }
    }
    let queueStore = QueueStore(queueDir: paths.queueDir, refusedDir: paths.refusedDir)
    let statusStore = StatusStore(statusFile: paths.statusFile)
    let sinks = makeRelaySinks(
      paths: paths,
      queueStore: queueStore,
      httpClient: httpClient,
      loadConfig: loadConfig,
      loadDeviceIdentity: loadDeviceIdentity
    )
    let coordinator = PodcastsCoordinator(
      reader: SQLitePodcastsReader(databaseURL: dbURL),
      watermarkStore: WatermarkStore(watermarkFile: paths.watermarkFile),
      queueStore: queueStore,
      queueDrainer: sinks.drainer,
      nowPlayingSink: sinks.nowPlaying,
      statusStore: statusStore,
      supplementSink: sinks.supplement,
      transcriptContainerURL: containerURL,
      transcriptAligner: ShazamTranscriptAligner(containerURL: containerURL),
      transcriptModeProvider: loadTranscriptMode,
      widgetReader: PlistWidgetNowPlayingReader(containerURL: containerURL),
      version: AdapterConfig.adapterVersion,
      deviceIdentity: loadDeviceIdentity,
      onLog: { message in log.notice("\(message, privacy: .public)") }
    )
    let watchedURLs =
      ContainerWatcher.defaultWatchedURLs(databaseURL: dbURL, containerURL: containerURL)
      + [paths.configFile.deletingLastPathComponent()]
    return AdapterRuntime(
      coordinator: coordinator,
      statusStore: statusStore,
      watchedURLs: watchedURLs
    )
  }

  /// Entry point for the macOS Apple Podcasts adapter daemon (`Listensmith Podcasts.app`).
  @MainActor
  private func runAdapter() -> Never {
    let paths = AdapterPaths()
    do {
      try paths.ensureDataDirectories()
    } catch {
      log.error(
        "failed to create adapter data directories: \(String(describing: error), privacy: .public)"
      )
      exit(1)
    }

    let initialConfig: AdapterConfig
    do {
      initialConfig = try AdapterConfig.load(from: paths.configFile)
    } catch {
      log.error(
        "failed to load podcasts.json: \(String(describing: error), privacy: .public)"
      )
      exit(1)
    }

    let runtime = makeRuntime(paths: paths, initialConfig: initialConfig)
    var triggerPoll: (@MainActor () -> Void)?
    let watcher = ContainerWatcher(watchedURLs: runtime.watchedURLs) {
      triggerPoll?()
    }
    let runner = DaemonRunner(
      coordinator: runtime.coordinator,
      statusStore: runtime.statusStore,
      watcher: watcher
    )
    triggerPoll = { [weak runner] in
      runner?.handlePollTick()
    }
    runner.start()
    log.info(
      "Listensmith Podcasts adapter \(AdapterConfig.adapterVersion, privacy: .public) started"
    )
    withExtendedLifetime(runner) {
      RunLoop.main.run()
    }
    exit(1)
  }

  MainActor.assumeIsolated {
    runAdapter()
  }
#endif
