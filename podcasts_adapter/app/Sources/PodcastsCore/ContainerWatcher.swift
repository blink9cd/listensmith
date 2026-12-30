#if canImport(Darwin)
  import Darwin
  import Foundation

  /// Watches Apple Podcasts Group Container files and directories with `kqueue`
  /// (`DispatchSourceFileSystemObject`) so playback updates wake the adapter within ~100ms
  /// instead of waiting for the fallback poll interval.
  ///
  /// Missing or unreadable paths are skipped without throwing; call `refresh()` after Full Disk
  /// Access is granted or after a watched file such as `MTLibrary.sqlite-wal` is recreated.
  @MainActor
  public final class ContainerWatcher {
    /// Default debounce window (seconds) used to coalesce burst filesystem events.
    public static let defaultDebounceInterval: TimeInterval = 0.1

    private static let eventMask: DispatchSource.FileSystemEvent = [
      .write, .extend, .rename, .delete, .attrib,
    ]

    private struct WatchedEntry {
      let url: URL
      let device: dev_t
      let inode: UInt64
      let source: any DispatchSourceFileSystemObject
    }

    /// Filesystem URLs this watcher monitors when started.
    public let watchedURLs: [URL]
    /// Debounce interval (seconds) before invoking `onChange` after a filesystem event.
    public let debounceInterval: TimeInterval

    private let onChange: @MainActor () -> Void
    private nonisolated(unsafe) var watchedEntries: [WatchedEntry] = []
    private nonisolated(unsafe) var debounceTimer: (any DispatchSourceTimer)?

    /// Number of file descriptors currently attached to active `kqueue` sources.
    public var activeWatcherCount: Int {
      watchedEntries.count
    }

    /// Creates a watcher for `watchedURLs` that invokes `onChange` on the main actor after
    /// coalescing burst events over `debounceInterval`.
    public init(
      watchedURLs: [URL],
      debounceInterval: TimeInterval = ContainerWatcher.defaultDebounceInterval,
      onChange: @escaping @MainActor () -> Void
    ) {
      self.watchedURLs = watchedURLs
      self.debounceInterval = debounceInterval
      self.onChange = onChange
    }

    deinit {
      debounceTimer?.cancel()
      for entry in watchedEntries {
        entry.source.cancel()
      }
    }

    /// Returns the default set of Apple Podcasts paths to monitor:
    /// `Documents/`, `Documents/MTLibrary.sqlite-wal`, and `Library/Preferences/`.
    public static func defaultWatchedURLs(databaseURL: URL, containerURL: URL) -> [URL] {
      [
        databaseURL.deletingLastPathComponent(),
        URL(fileURLWithPath: databaseURL.path + "-wal"),
        containerURL.appendingPathComponent("Library/Preferences", isDirectory: true),
      ]
    }

    /// Starts watching all currently accessible `watchedURLs`.
    ///
    /// Safe to call repeatedly: stops any existing sources first so file descriptors never leak.
    public func start() {
      stop()
      for url in watchedURLs {
        let descriptor = open(url.path, O_EVTONLY | O_CLOEXEC)
        guard descriptor >= 0 else { continue }

        var fileStat = stat()
        guard fstat(descriptor, &fileStat) == 0 else {  // coverage: ignore: fstat on valid open fd
          close(descriptor)
          continue
        }

        let source = DispatchSource.makeFileSystemObjectSource(
          fileDescriptor: descriptor,
          eventMask: Self.eventMask,
          queue: .main
        )
        source.setEventHandler { [weak self] in
          MainActor.assumeIsolated {
            self?.handleFilesystemEvent()
          }
        }
        source.setCancelHandler {
          close(descriptor)
        }
        source.resume()
        watchedEntries.append(
          WatchedEntry(
            url: url,
            device: fileStat.st_dev,
            inode: fileStat.st_ino,
            source: source
          )
        )
      }
    }

    /// Re-attaches watchers if any configured path is not yet watched or if a watched file
    /// (such as `MTLibrary.sqlite-wal`) was deleted or replaced with a new inode.
    public func refresh() {
      if needsRefresh() {
        start()
      }
    }

    /// Cancels all active `kqueue` sources and any pending debounce timer.
    public func stop() {
      debounceTimer?.cancel()
      debounceTimer = nil
      for entry in watchedEntries {
        entry.source.cancel()
      }
      watchedEntries.removeAll()
    }

    private func needsRefresh() -> Bool {
      var watchedPaths: Set<String> = []
      for entry in watchedEntries {
        var fileStat = stat()
        if stat(entry.url.path, &fileStat) != 0
          || fileStat.st_ino != entry.inode
          || fileStat.st_dev != entry.device
        {
          return true
        }
        watchedPaths.insert(entry.url.path)
      }
      for url in watchedURLs where !watchedPaths.contains(url.path) {
        var fileStat = stat()
        if stat(url.path, &fileStat) == 0 {
          return true
        }
      }
      return false
    }

    private func handleFilesystemEvent() {
      guard debounceTimer == nil else { return }
      let timer = DispatchSource.makeTimerSource(queue: .main)
      timer.schedule(deadline: .now() + debounceInterval)
      timer.setEventHandler { [weak self] in
        MainActor.assumeIsolated {
          self?.fireDebounce()
        }
      }
      debounceTimer = timer
      timer.resume()
    }

    private func fireDebounce() {
      debounceTimer?.cancel()
      debounceTimer = nil
      onChange()
    }
  }
#endif
