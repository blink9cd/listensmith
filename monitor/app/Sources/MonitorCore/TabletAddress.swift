import Foundation

/// The live page's address as a tablet on the same network can reach it.
///
/// `relay_url` names the relay as the Mac reaches it, usually on a loopback host, which a
/// tablet cannot reach; so a loopback host is swapped for the Mac's own name, and the
/// scheme, port, and path are kept.
public enum TabletAddress {
  /// The host names that mean "this machine", compared case-insensitively.
  public static let loopbackHosts: Set<String> = ["127.0.0.1", "::1", "[::1]", "localhost"]

  /// `relayURL` with a loopback host replaced by `hostName`; any other address, or an
  /// empty `hostName`, leaves it unchanged.
  public static func address(for relayURL: URL, hostName: String) -> String {
    guard !hostName.isEmpty,
      var components = URLComponents(url: relayURL, resolvingAgainstBaseURL: false),
      let host = components.host, loopbackHosts.contains(host.lowercased())
    else { return relayURL.absoluteString }
    components.host = hostName
    // The fallback is unreachable in practice: the `host` setter escapes what it is given,
    // so components parsed from a URL still form a string after it. It stays so a name the
    // system hands over can never crash the menu.
    return components.string ?? relayURL.absoluteString  // coverage: ignore: see above
  }

  /// Whether the page address `address` names this machine alone: a loopback host, or any
  /// IPv4 address in 127.0.0.0/8, which no tablet can reach. Unparsable text is not.
  public static func isLoopback(_ address: String) -> Bool {
    guard let host = URLComponents(string: address)?.host?.lowercased() else { return false }
    return loopbackHosts.contains(host) || isLoopbackIPv4(host)
  }

  /// Whether `host` is a dotted IPv4 address whose first part is 127.
  private static func isLoopbackIPv4(_ host: String) -> Bool {
    let parts = host.split(separator: ".", omittingEmptySubsequences: false)
    return parts.count == 4 && parts[0] == "127" && parts.allSatisfy { UInt8($0) != nil }
  }
}
