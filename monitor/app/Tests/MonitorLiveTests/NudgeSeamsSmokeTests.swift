import Foundation
import MonitorCore
import Testing

import protocol MenubarKitCore.Cancellable

@testable import MonitorLive

// The lyrics nudge's two live seams at their boundaries: the POST over URLSession against a
// stub server on 127.0.0.1, and the token file read from a throwaway folder of the test's
// own. Neither reaches the relay or the real token file.

/// Every outcome one post delivered.
@MainActor
private final class Outcomes {
  var all: [FetchOutcome] = []
}

/// Poll every 20 ms, up to `seconds`, until `done` holds.
@MainActor
private func waitUntil(seconds: Double, _ done: () -> Bool) async -> Bool {
  let deadline = ProcessInfo.processInfo.systemUptime + seconds
  while !done(), ProcessInfo.processInfo.systemUptime < deadline {
    try? await Task.sleep(for: .milliseconds(20))
  }
  return done()
}

/// A reply with `status` and `body`, its length stated, closing the connection after it.
private func reply(_ status: String, body: String) -> Data {
  let head =
    "HTTP/1.1 \(status)\r\nContent-Type: application/json\r\n"
    + "Content-Length: \(body.utf8.count)\r\nConnection: close\r\n\r\n"
  return Data((head + body).utf8)
}

/// Post an invented step to `server`'s `/1/lyrics-offset`, recording each outcome.
@MainActor
private func post(to server: LoopbackServer, into outcomes: Outcomes) throws -> any Cancellable {
  let url = try #require(URL(string: "http://127.0.0.1:\(server.port)/1/lyrics-offset"))
  let request = PostRequest(
    url: url, headers: ["Authorization": "Token invented", "Content-Type": "application/json"],
    body: Data(#"{"key":"invented-key","step":"later"}"#.utf8), timeoutSeconds: 5,
    maxBytes: 1024)
  return URLSessionPoster().post(request) { outcomes.all.append($0) }
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aPostCarriesItsMethodHostHeadersAndBody() async throws {
  let answer = #"{"lyrics_offset_ms": -250}"#
  let server = try LoopbackServer(reply: reply("200 OK", body: answer))
  defer { server.stop() }
  let outcomes = Outcomes()
  let handle = try post(to: server, into: outcomes)
  defer { handle.cancel() }
  #expect(await waitUntil(seconds: 10) { !outcomes.all.isEmpty })
  #expect(outcomes.all == [.fetched(Data(answer.utf8))])
  let sent = try #require(String(bytes: server.received, encoding: .utf8))
  #expect(sent.hasPrefix("POST /1/lyrics-offset HTTP/1.1\r\n"))
  // The relay accepts exactly `127.0.0.1:<port>` as a write's Host.
  #expect(sent.contains("\r\nHost: 127.0.0.1:\(server.port)\r\n"))
  #expect(sent.contains("\r\nAuthorization: Token invented\r\n"))
  #expect(sent.hasSuffix("\r\n\r\n" + #"{"key":"invented-key","step":"later"}"#))
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aRefusedPostIsAFailure() async throws {
  let server = try LoopbackServer(reply: reply("409 Conflict", body: "{}"))
  defer { server.stop() }
  let outcomes = Outcomes()
  let handle = try post(to: server, into: outcomes)
  defer { handle.cancel() }
  #expect(await waitUntil(seconds: 10) { !outcomes.all.isEmpty })
  #expect(outcomes.all == [.failed("the relay answered HTTP 409")])
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func posterDisablesProxiesRefusesRedirectsAndSuppressesCanceledCallbacks() async throws {
  // M11: Configuration disables all system proxies and caches/cookies/credentials.
  let config = URLSessionPoster.makeConfiguration()
  let proxies = try #require(config.connectionProxyDictionary)
  #expect((proxies[kCFNetworkProxiesHTTPEnable as String] as? Bool) == false)
  #expect((proxies[kCFNetworkProxiesHTTPSEnable as String] as? Bool) == false)
  #expect((proxies[kCFNetworkProxiesSOCKSEnable as String] as? Bool) == false)
  #expect((proxies[kCFNetworkProxiesProxyAutoConfigEnable as String] as? Bool) == false)
  #expect((proxies[kCFNetworkProxiesProxyAutoDiscoveryEnable as String] as? Bool) == false)
  #expect(config.urlCache == nil)
  #expect(config.httpCookieStorage == nil)
  #expect(config.httpShouldSetCookies == false)
  #expect(config.urlCredentialStorage == nil)
  #expect(config.waitsForConnectivity == false)

  // M11: 302 redirect is refused without forwarding the Authorization header.
  let redirectHead =
    "HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:1/steal\r\n"
    + "Content-Length: 0\r\nConnection: close\r\n\r\n"
  let redirectServer = try LoopbackServer(reply: Data(redirectHead.utf8))
  defer { redirectServer.stop() }
  let redirectOutcomes = Outcomes()
  let redirectHandle = try post(to: redirectServer, into: redirectOutcomes)
  defer { redirectHandle.cancel() }
  #expect(await waitUntil(seconds: 10) { !redirectOutcomes.all.isEmpty })
  #expect(redirectOutcomes.all == [.failed("the relay answered HTTP 302")])

  // M12: Canceling an in-flight post suppresses the completion callback.
  let silentServer = try LoopbackServer(reply: Data(), holdOpen: true)
  defer { silentServer.stop() }
  let canceledOutcomes = Outcomes()
  let canceledHandle = try post(to: silentServer, into: canceledOutcomes)
  #expect(await waitUntil(seconds: 5) { !silentServer.received.isEmpty })
  canceledHandle.cancel()
  // Stop the server so any uncanceled reader would immediately finish and deliver an outcome.
  silentServer.stop()
  try? await Task.sleep(for: .milliseconds(100))
  #expect(canceledOutcomes.all.isEmpty)
}

// MARK: the token file

/// A throwaway folder for one test, removed after it.
private func withFolder(_ body: (URL) throws -> Void) throws {
  let folder = FileManager.default.temporaryDirectory
    .appendingPathComponent("nudge-token-\(UUID().uuidString)", isDirectory: true)
  try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
  defer { try? FileManager.default.removeItem(at: folder) }
  try body(folder)
}

/// Write `text` to `file` with `permissions`.
private func write(_ text: String, to file: URL, permissions: Int) throws {
  try Data(text.utf8).write(to: file)
  try FileManager.default.setAttributes([.posixPermissions: permissions], ofItemAtPath: file.path)
}

/// An invented token in the store's form.
private let inventedToken = String(repeating: "a1", count: 32)

@MainActor
@Test func aPrivateTokenFileIsRead() throws {
  try withFolder { folder in
    let file = folder.appendingPathComponent("token")
    try write(inventedToken + "\n", to: file, permissions: 0o600)
    #expect(TokenFileReader(file: file).readToken() == .token(inventedToken))
  }
}

@MainActor
@Test func aTokenFileOthersCanReadIsRefused() throws {
  try withFolder { folder in
    let file = folder.appendingPathComponent("token")
    try write(inventedToken, to: file, permissions: 0o644)
    #expect(
      TokenFileReader(file: file).readToken()
        == .refused("must be readable by its owner only (mode 600); its mode is 644"))
  }
}

@MainActor
@Test func aSymlinkMissingOrMalformedTokenFileIsRefused() throws {
  try withFolder { folder in
    let target = folder.appendingPathComponent("real")
    try write(inventedToken, to: target, permissions: 0o600)
    let link = folder.appendingPathComponent("token")
    try FileManager.default.createSymbolicLink(at: link, withDestinationURL: target)
    #expect(TokenFileReader(file: link).readToken() == .refused("must not be a symlink"))
    let missing = folder.appendingPathComponent("absent")
    #expect(TokenFileReader(file: missing).readToken() == .refused("cannot be opened"))
    let bad = folder.appendingPathComponent("bad")
    try write("not a token", to: bad, permissions: 0o600)
    #expect(TokenFileReader(file: bad).readToken() == .refused("does not hold a token"))
    #expect(TokenFileReader(file: folder).readToken() == .refused("must be a regular file"))
  }
}
