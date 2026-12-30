import Foundation
import MenubarKitCore
import Testing

@testable import MonitorCore

private let sampleSettings = MonitorSettings(
  format: 1,
  python: "/usr/bin/python3",
  listensmith: "/opt/listensmith/listensmith.py",
  scrobbler: nil,
  relayURL: URL(string: "http://127.0.0.1:47832/")!
)

@Test func serviceRolesAndBindModesHaveStableIdentifiersAndLabels() {
  #expect(
    ServiceRole.allCases.map(\.id) == [
      "store", "linernotes", "relay", "monitor", "appleMusic", "spotify", "podcasts",
      "youtubeMusic",
    ])
  #expect(ServiceRole.allCases.allSatisfy { !$0.displayName.isEmpty })
  #expect(ServiceRole.youtubeMusic.displayName == "YouTube Music")
  #expect(!ServiceRole.youtubeMusic.isManagedService)
  #expect(
    ServiceRole.allCases.filter { $0 != .youtubeMusic }.allSatisfy { $0.isManagedService })
  #expect(
    ServiceCommands.youtubeMusicExtensionURL(settings: sampleSettings).path
      == "/opt/listensmith/ytm_adapter/extension")
  #expect(
    RelayBindMode.allCases.map(\.id) == ["keepCurrent", "allInterfaces", "loopbackOnly"])
  #expect(RelayBindMode.allCases.allSatisfy { !$0.displayName.isEmpty })
}

@Test func buildsStoreInstallAndUninstallCommands() throws {
  let empty = try ServiceCommands.storeInstall(
    settings: sampleSettings, draft: StoreServiceDraft()
  ).get()
  #expect(empty.executable == "/usr/bin/python3")
  #expect(empty.arguments == ["/opt/listensmith/listensmith.py", "store", "install"])
  #expect(empty.timeoutSeconds == ServiceCommands.defaultTimeoutSeconds)

  let full = try ServiceCommands.storeInstall(
    settings: sampleSettings,
    draft: StoreServiceDraft(
      exportDestination: " /Volumes/Backup/listens ",
      dataDir: " /opt/store/data ",
      portText: " 47831 ",
      exportTime: " 03:15 "
    )
  ).get()
  #expect(
    full.arguments == [
      "/opt/listensmith/listensmith.py", "store", "install",
      "--export-destination=/Volumes/Backup/listens",
      "--data-dir=/opt/store/data",
      "--port=47831",
      "--export-time=03:15",
    ])

  let leadingDash = try ServiceCommands.storeInstall(
    settings: sampleSettings,
    draft: StoreServiceDraft(exportDestination: "-dash-export", dataDir: "-dash-data")
  ).get()
  #expect(
    leadingDash.arguments == [
      "/opt/listensmith/listensmith.py", "store", "install",
      "--export-destination=-dash-export",
      "--data-dir=-dash-data",
    ])

  let uninstall = ServiceCommands.storeUninstall(settings: sampleSettings)
  #expect(uninstall.executable == "/usr/bin/python3")
  #expect(uninstall.arguments == ["/opt/listensmith/listensmith.py", "store", "uninstall"])
  #expect(uninstall.timeoutSeconds == ServiceCommands.defaultTimeoutSeconds)
}

@Test func rejectsInvalidStoreServiceDrafts() {
  let cases: [(StoreServiceDraft, ServiceCommandError)] = [
    (StoreServiceDraft(portText: "0"), .invalidPort),
    (StoreServiceDraft(portText: "65536"), .invalidPort),
    (StoreServiceDraft(portText: "+47831"), .invalidPort),
    (StoreServiceDraft(portText: "４７８３１"), .invalidPort),
    (StoreServiceDraft(portText: "abc"), .invalidPort),
    (StoreServiceDraft(exportTime: "24:00"), .invalidExportTime),
    (StoreServiceDraft(exportTime: "12:60"), .invalidExportTime),
    (StoreServiceDraft(exportTime: "+3:15"), .invalidExportTime),
    (StoreServiceDraft(exportTime: "０３:１５"), .invalidExportTime),
    (StoreServiceDraft(exportTime: "3:15"), .invalidExportTime),
    (StoreServiceDraft(exportTime: "12-30"), .invalidExportTime),
    (StoreServiceDraft(exportTime: "ab:cd"), .invalidExportTime),
    (StoreServiceDraft(exportDestination: "/tmp/a\0b"), .nulByte),
  ]
  for (draft, expected) in cases {
    let result = ServiceCommands.storeInstall(settings: sampleSettings, draft: draft)
    #expect(result == .failure(expected))
    #expect(!expected.message.isEmpty)
  }
}

@Test func buildsLinernotesInstallAndUninstallCommands() throws {
  let bare = try ServiceCommands.linernotesInstall(
    settings: sampleSettings, draft: LinernotesServiceDraft()
  ).get()
  #expect(bare.arguments == ["/opt/listensmith/listensmith.py", "linernotes", "install"])

  let full = try ServiceCommands.linernotesInstall(
    settings: sampleSettings,
    draft: LinernotesServiceDraft(albumsDir: " /Music/Albums ", daily: true)
  ).get()
  #expect(
    full.arguments == [
      "/opt/listensmith/listensmith.py", "linernotes", "install",
      "--albums=/Music/Albums",
      "--daily",
    ])

  let bad = ServiceCommands.linernotesInstall(
    settings: sampleSettings,
    draft: LinernotesServiceDraft(albumsDir: "/Music/\0Albums", daily: false))
  #expect(bad == .failure(.nulByte))

  let uninstall = ServiceCommands.linernotesUninstall(settings: sampleSettings)
  #expect(uninstall.arguments == ["/opt/listensmith/listensmith.py", "linernotes", "uninstall"])
}

@Test func buildsRelayInstallAndUninstallCommands() throws {
  let keep = try ServiceCommands.relayInstall(
    settings: sampleSettings, draft: RelayServiceDraft()
  ).get()
  #expect(keep.arguments == ["/opt/listensmith/listensmith.py", "relay", "install"])

  let allIf = try ServiceCommands.relayInstall(
    settings: sampleSettings,
    draft: RelayServiceDraft(
      musicRootsText: " /Music/One \n\n /Music/Two \n",
      localName: " living-room ",
      bindMode: .allInterfaces,
      scrobblerPath: " /opt/scrobbler.py "
    )
  ).get()
  #expect(
    allIf.arguments == [
      "/opt/listensmith/listensmith.py", "relay", "install",
      "--music-root=/Music/One",
      "--music-root=/Music/Two",
      "--local-name=living-room",
      "--bind=",
      "--scrobbler=/opt/scrobbler.py",
    ])

  let loopback = try ServiceCommands.relayInstall(
    settings: sampleSettings,
    draft: RelayServiceDraft(bindMode: .loopbackOnly)
  ).get()
  #expect(
    loopback.arguments == [
      "/opt/listensmith/listensmith.py", "relay", "install",
      "--bind=127.0.0.1",
    ])

  let bad = ServiceCommands.relayInstall(
    settings: sampleSettings,
    draft: RelayServiceDraft(localName: "bad\0name"))
  #expect(bad == .failure(.nulByte))

  let uninstall = ServiceCommands.relayUninstall(settings: sampleSettings)
  #expect(uninstall.arguments == ["/opt/listensmith/listensmith.py", "relay", "uninstall"])
}

@Test func buildsMonitorInstallAndUninstallCommands() throws {
  let bare = try ServiceCommands.monitorInstall(
    settings: sampleSettings, draft: MonitorServiceDraft()
  ).get()
  #expect(bare.arguments == ["/opt/listensmith/listensmith.py", "monitor", "install"])
  #expect(bare.timeoutSeconds == ServiceCommands.monitorInstallTimeoutSeconds)
  #expect(bare.timeoutSeconds == 300.0)

  let withScrobbler = try ServiceCommands.monitorInstall(
    settings: sampleSettings,
    draft: MonitorServiceDraft(scrobblerPath: " /opt/scrobbler.py ")
  ).get()
  #expect(
    withScrobbler.arguments == [
      "/opt/listensmith/listensmith.py", "monitor", "install",
      "--scrobbler=/opt/scrobbler.py",
    ])

  let bad = ServiceCommands.monitorInstall(
    settings: sampleSettings,
    draft: MonitorServiceDraft(scrobblerPath: "/opt/\0scrobbler.py"))
  #expect(bad == .failure(.nulByte))

  let uninstall = ServiceCommands.monitorUninstall(settings: sampleSettings)
  #expect(uninstall.arguments == ["/opt/listensmith/listensmith.py", "monitor", "uninstall"])
  #expect(uninstall.timeoutSeconds == ServiceCommands.defaultTimeoutSeconds)
}

@Test func formatsServiceOutcomesCleanly() {
  let success = ServiceCommands.outcomeMessage(
    label: "Store install",
    outcome: .exited(code: 0, output: Data("installed ok\n".utf8), errorTail: ""))
  #expect(
    success
      == ServiceOutcomeSummary(
        succeeded: true, message: "Store install succeeded.", output: "installed ok"))

  let failWithTail = ServiceCommands.outcomeMessage(
    label: "Relay install",
    outcome: .exited(code: 2, output: Data("stdout line\n".utf8), errorTail: "bad config"))
  #expect(
    failWithTail
      == ServiceOutcomeSummary(
        succeeded: false,
        message: "Relay install failed (exit 2): bad config",
        output: "stdout line"))

  let failNoStdout = ServiceCommands.outcomeMessage(
    label: "Relay install",
    outcome: .exited(code: 1, output: Data(), errorTail: "  stderr detail  "))
  #expect(
    failNoStdout
      == ServiceOutcomeSummary(
        succeeded: false,
        message: "Relay install failed (exit 1): stderr detail",
        output: "stderr detail"))

  let failSilent = ServiceCommands.outcomeMessage(
    label: "Store uninstall",
    outcome: .exited(code: 3, output: Data(), errorTail: ""))
  #expect(
    failSilent
      == ServiceOutcomeSummary(
        succeeded: false,
        message: "Store uninstall failed with exit code 3.",
        output: ""))

  let timedOut = ServiceCommands.outcomeMessage(label: "Monitor install", outcome: .timedOut)
  #expect(
    timedOut
      == ServiceOutcomeSummary(
        succeeded: false, message: "Monitor install timed out.", output: ""))

  let noStart = ServiceCommands.outcomeMessage(
    label: "Store install", outcome: .couldNotStart("missing python"))
  #expect(
    noStart
      == ServiceOutcomeSummary(
        succeeded: false,
        message: "Could not start Store install: missing python",
        output: ""))
}
