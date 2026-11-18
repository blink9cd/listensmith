import AppKit
import Foundation
import Testing

@testable import MonitorLive

/// A real PNG of a small invented tile, so a cover that arrives whole decodes to an image
/// and only the byte cap can be why one does not.
private func tilePNG() throws -> Data {
  let side = 8
  let rep = try #require(
    NSBitmapImageRep(
      bitmapDataPlanes: nil, pixelsWide: side, pixelsHigh: side, bitsPerSample: 8,
      samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
      bytesPerRow: 0, bitsPerPixel: 0))
  return try #require(rep.representation(using: .png, properties: [:]))
}

/// A 200 carrying `body` as an image, its length stated only when `statesLength`.
private func coverReply(_ body: Data, statesLength: Bool) -> Data {
  let length = statesLength ? "Content-Length: \(body.count)\r\n" : ""
  let head = "HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n\(length)Connection: close\r\n\r\n"
  return Data(head.utf8) + body
}

/// Load a cover from a stub server answering `reply`, capped at `maxBytes`; the image the
/// loader then holds.
@MainActor
private func loadCover(reply: Data, maxBytes: Int) async throws -> NSImage? {
  let server = try LoopbackServer(reply: reply)
  defer { server.stop() }
  let url = try #require(URL(string: "http://127.0.0.1:\(server.port)/art/invented-key"))
  let loader = CoverLoader()
  await loader.load(url, maxBytes: maxBytes)
  return loader.image
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aCoverWithinTheCapIsShown() async throws {
  let png = try tilePNG()
  let reply = coverReply(png, statesLength: true)
  #expect(try await loadCover(reply: reply, maxBytes: png.count) != nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aCoverStatingALengthOverTheCapIsNotShown() async throws {
  let png = try tilePNG()
  let reply = coverReply(png, statesLength: true)
  #expect(try await loadCover(reply: reply, maxBytes: png.count - 1) == nil)
}

@MainActor
@Test(.timeLimit(.minutes(1)))
func aCoverOfUnstatedLengthOverTheCapIsNotShown() async throws {
  // No Content-Length, so only the running count can stop the body at the cap.
  let png = try tilePNG()
  let reply = coverReply(png, statesLength: false)
  #expect(try await loadCover(reply: reply, maxBytes: png.count - 1) == nil)
}
