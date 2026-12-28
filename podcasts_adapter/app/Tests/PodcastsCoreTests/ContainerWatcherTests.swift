#if canImport(Darwin)
  import Foundation
  import XCTest

  @testable import PodcastsCore

  /// Tests for `ContainerWatcher`, covering default watched paths, sub-second `kqueue` file and
  /// directory wakeups, debounce coalescing, missing/recreated files, idempotent restarts, and
  /// clean teardown.
  @MainActor
  final class ContainerWatcherTests: XCTestCase {
    private func makeTempDir() throws -> URL {
      let dir = FileManager.default.temporaryDirectory.appendingPathComponent(
        "ContainerWatcherTests-\(UUID().uuidString)",
        isDirectory: true
      )
      try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
      return dir
    }

    /// Spins the main run loop briefly so queued `DispatchSource` cancel handlers execute.
    private func drainMainRunLoop(seconds: TimeInterval = 0.05) {
      RunLoop.main.run(until: Date().addingTimeInterval(seconds))
    }

    func testDefaultWatchedURLsReturnsExpectedThreePaths() throws {
      let tempDir = try makeTempDir()
      defer { try? FileManager.default.removeItem(at: tempDir) }
      let containerURL = tempDir.appendingPathComponent("group-container", isDirectory: true)
      let documentsURL = containerURL.appendingPathComponent("Documents", isDirectory: true)
      let dbURL = documentsURL.appendingPathComponent("MTLibrary.sqlite")

      let urls = ContainerWatcher.defaultWatchedURLs(
        databaseURL: dbURL,
        containerURL: containerURL
      )

      XCTAssertEqual(urls.count, 3)
      XCTAssertEqual(urls[0].standardizedFileURL, documentsURL.standardizedFileURL)
      XCTAssertEqual(
        urls[1].standardizedFileURL,
        documentsURL.appendingPathComponent("MTLibrary.sqlite-wal").standardizedFileURL
      )
      XCTAssertEqual(
        urls[2].standardizedFileURL,
        containerURL.appendingPathComponent("Library/Preferences", isDirectory: true)
          .standardizedFileURL
      )
    }

    func testFileWriteTriggersDebouncedCallbackUnderHalfSecond() throws {
      let tempDir = try makeTempDir()
      defer { try? FileManager.default.removeItem(at: tempDir) }
      let walURL = tempDir.appendingPathComponent("MTLibrary.sqlite-wal")
      try Data("initial".utf8).write(to: walURL)

      let expectation = expectation(description: "debounced callback fires on file write")
      var callbackCount = 0
      let watcher = ContainerWatcher(watchedURLs: [walURL], debounceInterval: 0.08) {
        callbackCount += 1
        expectation.fulfill()
      }
      defer {
        watcher.stop()
        drainMainRunLoop()
      }

      watcher.start()
      XCTAssertEqual(watcher.activeWatcherCount, 1)

      let startTime = Date()
      let handle = try FileHandle(forWritingTo: walURL)
      defer { try? handle.close() }
      try handle.seekToEnd()
      try handle.write(contentsOf: Data("burst-1".utf8))
      try handle.write(contentsOf: Data("burst-2".utf8))
      try handle.write(contentsOf: Data("burst-3".utf8))

      wait(for: [expectation], timeout: 0.5)
      let elapsed = Date().timeIntervalSince(startTime)
      XCTAssertLessThan(elapsed, 0.5)

      // Allow any stray duplicate timer to surface; rapid writes must coalesce into 1 callback.
      drainMainRunLoop(seconds: 0.15)
      XCTAssertEqual(callbackCount, 1)
    }

    func testAtomicRenameInWatchedDirectoryTriggersCallback() throws {
      let tempDir = try makeTempDir()
      defer { try? FileManager.default.removeItem(at: tempDir) }
      let prefsDir = tempDir.appendingPathComponent("Preferences", isDirectory: true)
      try FileManager.default.createDirectory(at: prefsDir, withIntermediateDirectories: true)
      let plistURL = prefsDir.appendingPathComponent("prefs.plist")
      try Data("v1".utf8).write(to: plistURL)

      let expectation = expectation(description: "directory rename triggers callback")
      let watcher = ContainerWatcher(watchedURLs: [prefsDir], debounceInterval: 0.05) {
        expectation.fulfill()
      }
      defer {
        watcher.stop()
        drainMainRunLoop()
      }

      watcher.start()
      XCTAssertEqual(watcher.activeWatcherCount, 1)

      let stagingURL = prefsDir.appendingPathComponent("prefs.plist.tmp")
      try Data("v2".utf8).write(to: stagingURL)
      _ = try FileManager.default.replaceItemAt(plistURL, withItemAt: stagingURL)

      wait(for: [expectation], timeout: 0.5)
    }

    func testMissingPathIsSkippedAndRefreshAttachesWhenFileAppears() throws {
      let tempDir = try makeTempDir()
      defer { try? FileManager.default.removeItem(at: tempDir) }
      let walURL = tempDir.appendingPathComponent("MTLibrary.sqlite-wal")

      let expectation = expectation(description: "callback fires after refresh attaches")
      let watcher = ContainerWatcher(watchedURLs: [walURL], debounceInterval: 0.05) {
        expectation.fulfill()
      }
      defer {
        watcher.stop()
        drainMainRunLoop()
      }

      watcher.start()
      XCTAssertEqual(watcher.activeWatcherCount, 0)

      try Data("created".utf8).write(to: walURL)
      watcher.refresh()
      XCTAssertEqual(watcher.activeWatcherCount, 1)

      // Calling refresh() when everything is intact is a no-op.
      watcher.refresh()
      XCTAssertEqual(watcher.activeWatcherCount, 1)

      let handle = try FileHandle(forWritingTo: walURL)
      defer { try? handle.close() }
      try handle.seekToEnd()
      try handle.write(contentsOf: Data("update".utf8))

      wait(for: [expectation], timeout: 0.5)
    }

    func testRefreshDoesNotChurnWhenOptionalPathStaysMissing() throws {
      let tempDir = try makeTempDir()
      defer { try? FileManager.default.removeItem(at: tempDir) }
      let docsDir = tempDir.appendingPathComponent("Documents", isDirectory: true)
      try FileManager.default.createDirectory(at: docsDir, withIntermediateDirectories: true)
      let missingWal = docsDir.appendingPathComponent("MTLibrary.sqlite-wal")

      let expectation = expectation(description: "debounce survives no-op refresh")
      let watcher = ContainerWatcher(
        watchedURLs: [docsDir, missingWal],
        debounceInterval: 0.12
      ) {
        expectation.fulfill()
      }
      defer {
        watcher.stop()
        drainMainRunLoop()
      }

      watcher.start()
      XCTAssertEqual(watcher.activeWatcherCount, 1)

      // Trigger a directory event so debounceTimer is armed, then refresh() while WAL is missing.
      // If refresh() needlessly restarted watchers, stop() would cancel the pending debounce timer.
      try Data("touch".utf8).write(to: docsDir.appendingPathComponent("probe.tmp"))
      drainMainRunLoop(seconds: 0.03)
      watcher.refresh()
      XCTAssertEqual(watcher.activeWatcherCount, 1)

      wait(for: [expectation], timeout: 0.5)
    }

    func testRefreshReattachesAfterFileDeletionAndRecreation() throws {
      let tempDir = try makeTempDir()
      defer { try? FileManager.default.removeItem(at: tempDir) }
      let walURL = tempDir.appendingPathComponent("MTLibrary.sqlite-wal")
      try Data("v1".utf8).write(to: walURL)

      let expectation = expectation(description: "callback fires on recreated file")
      let watcher = ContainerWatcher(watchedURLs: [walURL], debounceInterval: 0.05) {
        expectation.fulfill()
      }
      defer {
        watcher.stop()
        drainMainRunLoop()
      }

      watcher.start()
      XCTAssertEqual(watcher.activeWatcherCount, 1)

      // Delete the file and verify refresh() handles missing path (stat != 0).
      try FileManager.default.removeItem(at: walURL)
      watcher.refresh()
      XCTAssertEqual(watcher.activeWatcherCount, 0)

      // Recreate at a new inode and re-attach.
      try Data("v2".utf8).write(to: walURL)
      watcher.refresh()
      XCTAssertEqual(watcher.activeWatcherCount, 1)

      // Replace the file atomically (different inode while file still exists) and refresh().
      let replacementURL = tempDir.appendingPathComponent("MTLibrary.sqlite-wal.new")
      try Data("v3".utf8).write(to: replacementURL)
      _ = try FileManager.default.replaceItemAt(walURL, withItemAt: replacementURL)
      watcher.refresh()
      XCTAssertEqual(watcher.activeWatcherCount, 1)

      let handle = try FileHandle(forWritingTo: walURL)
      defer { try? handle.close() }
      try handle.seekToEnd()
      try handle.write(contentsOf: Data("v4".utf8))

      wait(for: [expectation], timeout: 0.5)
    }

    func testStopPreventsCallbacksAndStartIsIdempotent() throws {
      let tempDir = try makeTempDir()
      defer { try? FileManager.default.removeItem(at: tempDir) }
      let walURL = tempDir.appendingPathComponent("MTLibrary.sqlite-wal")
      try Data("v1".utf8).write(to: walURL)

      var callbackCount = 0
      let watcher = ContainerWatcher(watchedURLs: [walURL], debounceInterval: 0.05) {
        callbackCount += 1
      }

      // Calling start() twice must cancel previous sources cleanly without duplicating watchers.
      watcher.start()
      XCTAssertEqual(watcher.activeWatcherCount, 1)
      watcher.start()
      XCTAssertEqual(watcher.activeWatcherCount, 1)

      watcher.stop()
      XCTAssertEqual(watcher.activeWatcherCount, 0)
      drainMainRunLoop()

      let handle = try FileHandle(forWritingTo: walURL)
      defer { try? handle.close() }
      try handle.seekToEnd()
      try handle.write(contentsOf: Data("after-stop".utf8))

      drainMainRunLoop(seconds: 0.15)
      XCTAssertEqual(callbackCount, 0)
    }

    func testDeinitCancelsActiveSourcesWithoutExplicitStop() throws {
      let tempDir = try makeTempDir()
      defer { try? FileManager.default.removeItem(at: tempDir) }
      let walURL = tempDir.appendingPathComponent("MTLibrary.sqlite-wal")
      try Data("v1".utf8).write(to: walURL)

      var watcher: ContainerWatcher? = ContainerWatcher(
        watchedURLs: [walURL],
        debounceInterval: 0.2
      ) {}
      watcher?.start()
      XCTAssertEqual(watcher?.activeWatcherCount, 1)
      watcher = nil

      drainMainRunLoop()
    }
  }
#endif
