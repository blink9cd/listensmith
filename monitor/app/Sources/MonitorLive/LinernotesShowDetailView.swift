import AppKit
import MonitorCore
import SwiftUI

/// Detail panel rendering one `LinernotesShowSnapshot`.
struct LinernotesShowDetailView: View {
  let detail: LinernotesShowSnapshot

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      HStack(alignment: .firstTextBaseline) {
        Text(heading).font(.headline)
        Spacer()
        Text("\(detail.kind) · \(detail.state)").font(.caption).foregroundStyle(.secondary)
      }
      if detail.kind != "artist" { labeledRow("Artist", value: detail.artist) }
      if detail.kind == "song", let album = detail.album, !album.isEmpty {
        labeledRow("Album", value: album)
      }
      if let year = detail.year { labeledRow("Year", value: String(year)) }
      if let mbid = detail.mbid, !mbid.isEmpty { labeledRow("MBID", value: mbid, monospaced: true) }
      if let url = detail.safePageURL {
        Button("Open Reference Page") { NSWorkspace.shared.open(url) }.controlSize(.small)
      }
      if let summary = detail.summary, !summary.isEmpty {
        Divider()
        Text("Summary").font(.caption.bold()).foregroundStyle(.secondary)
        Text(summary).textSelection(.enabled)
      }
      if let photo = detail.photo, !photo.isEmpty {
        Divider()
        labeledRow("Photo", value: photo, monospaced: true)
      }
      if let credit = detail.credit { creditSection(credit) }
      listSection("Tracks", items: detail.tracks)
      listSection("Writers", items: detail.writers)
      listSection("Producers", items: detail.producers)
      listSection("Featuring", items: detail.featuring)
    }
  }

  private var heading: String {
    if let title = detail.title, !title.isEmpty { return title }
    if let album = detail.album, !album.isEmpty { return album }
    return detail.artist
  }

  private func labeledRow(_ label: String, value: String, monospaced: Bool = false) -> some View {
    HStack(alignment: .top, spacing: 6) {
      Text("\(label):").font(.caption.bold()).foregroundStyle(.secondary)
      Text(value).font(monospaced ? .system(.caption, design: .monospaced) : .callout)
        .textSelection(.enabled)
    }
  }

  private func creditSection(_ credit: LinernotesShowCredit) -> some View {
    VStack(alignment: .leading, spacing: 2) {
      Text("Photo Credit").font(.caption.bold()).foregroundStyle(.secondary)
      let licenseText =
        credit.nonfree && credit.license != "non-free"
        ? "\(credit.license) (non-free)" : credit.license
      Text("\(licenseText) · \(credit.author)").font(.caption).textSelection(.enabled)
      if !credit.sourceURL.isEmpty {
        Text(credit.sourceURL).font(.caption2).foregroundStyle(.secondary).textSelection(.enabled)
      }
    }
  }

  @ViewBuilder
  private func listSection(_ title: String, items: [String]?) -> some View {
    if let items, !items.isEmpty {
      Divider()
      Text("\(title) (\(items.count))").font(.caption.bold()).foregroundStyle(.secondary)
      Text(items.joined(separator: ", ")).font(.callout).textSelection(.enabled)
    }
  }
}
