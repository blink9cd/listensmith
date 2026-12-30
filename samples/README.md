# Samples

`listensmith.py` turns no input into output of its own: it hands its arguments to a
role. The roles and tools below ship hand checks -- some run through this dispatcher
(`store`, `monitor`, `import`, `insights`, `lastfm`, `compare`, and `studio`), and
others run standalone sample scripts or commands (`linernotes`, `relay`, `contract`,
`recap`, `apple_music_adapter`, `tray`, `ytm_adapter`, and `icons`):

- the store: [`../store/samples/README.md`](../store/samples/README.md), which imports
  the contract's invented sample records with a temporary `HOME` and compares the
  output with its expected file;
- linernotes: [`../linernotes/samples/README.md`](../linernotes/samples/README.md), which
  runs `bulk`, `review`, `show`, and `override` through its standalone `replay.py` script
  over an invented albums folder and invented responses, offline, with a temporary `HOME`,
  and compares each with its expected file;
- the relay: [`../relay/samples/README.md`](../relay/samples/README.md), which serves an
  invented library on loopback with a temporary `HOME` and posts invented `playing_now`
  records to it, so the live page can be watched through each state;
- the Monitor: [`../monitor/samples/README.md`](../monitor/samples/README.md), which runs
  `monitor status` on an empty temporary `HOME` and compares its text and JSON forms with
  their expected files;
- the contract: [`../contract/samples/README.md`](../contract/samples/README.md), which
  checks every sample record, the valid ones and the invalid ones;
- importers: [`../importers/samples/README.md`](../importers/samples/README.md), which
  imports invented-artist sample exports for Spotify, Last.fm, Apple Music, and YouTube
  Music into a temporary store and checks deduplication;
- insights: [`../insights/samples/README.md`](../insights/samples/README.md), which runs
  `cleanup`, `on-this-day`, `forgotten`, `albums`, and `skips` over an invented sample
  dataset with a temporary `HOME`;
- lastfm: [`../lastfm/samples/README.md`](../lastfm/samples/README.md), which tests
  offline `stats` and `bridge --dry-run` with a temporary `HOME` and no network calls;
- compare: [`../compare/samples/README.md`](../compare/samples/README.md), which runs
  offline Blend matching and renders 3×3 Album Collage and 9:16 Listening Receipt SVGs
  from an invented taste card;
- studio: [`../studio/samples/README.md`](../studio/samples/README.md), which starts
  Listensmith Studio on loopback against a temporary store to exercise Import, Cleanup,
  and Discover in a browser;
- recap: [`../recap/samples/README.md`](../recap/samples/README.md), which builds an
  invented sample store and renders Markdown, JSON, and offline HTML recaps;
- Apple Music adapter:
  [`../apple_music_adapter/samples/README.md`](../apple_music_adapter/samples/README.md),
  which replays an invented trace through the adapter core and checks its expected output;
- tray: [`../tray/samples/README.md`](../tray/samples/README.md), which ships invented
  `settings.json`, `tray.json`, and `page-app.json` contract samples and validates
  `settings.json` against `tray_kit`;
- YouTube Music adapter:
  [`../ytm_adapter/samples/README.md`](../ytm_adapter/samples/README.md), which emits
  contract-compliant sample records from the extension's JavaScript builders for
  comparison against `sample_records.json`;
- icons: [`../icons/samples/icon_gallery.md`](../icons/samples/icon_gallery.md), which
  renders the generated SVG icons and PNG touch icon into an offline HTML gallery for
  visual inspection.

Three platform adapters (`spotify_adapter/samples/`, `podcasts_adapter/samples/`, and
`windows_adapter/samples/`) hold sample config and status JSON fixtures rather than
runnable hand checks.

Every value in every sample is invented.
