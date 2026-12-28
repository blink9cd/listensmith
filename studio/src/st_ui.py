"""Self-contained Recap-unified HTML/CSS/JS application for Listensmith Studio.

Shares Recap's exact Listensmith visual tokens (radial indigo/obsidian backdrop, warm
cream ink, gold accents, sunset gradient hero & CTAs, 18px glass panels, pill tabs,
`.era-chip` grids, `.track-num` ranked lists, and `.bar-row` meters). Zero external
network requests, loopback-only API calls.

Entry point assumptions: imported only, with `src/` on `sys.path`.
"""

from __future__ import annotations

import html
from typing import Final

import st_ui_compare
import st_ui_css
import st_ui_render
import st_ui_script
import st_ui_setup

_STUDIO_TEMPLATE: Final = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Listensmith Studio</title>
<style>__STUDIO_CSS__</style>
</head>
<body>
<main>
  <header class="hero-banner">
    <div>
      <div class="hero-eyebrow">Local Listening Hub</div>
      <h1>Listensmith Studio</h1>
    </div>
    <div class="hero-pill" id="health-pill">Loading store… · v__VERSION__</div>
  </header>

  <nav role="tablist" aria-label="Studio sections">
    <button id="tab-btn-import" class="btn active" data-tab="import" role="tab" aria-controls="tab-import" aria-selected="true" tabindex="0">Import History</button>
    <button id="tab-btn-cleanup" class="btn" data-tab="cleanup" role="tab" aria-controls="tab-cleanup" aria-selected="false" tabindex="-1">Metadata Cleanup</button>
    <button id="tab-btn-discover" class="btn" data-tab="discover" role="tab" aria-controls="tab-discover" aria-selected="false" tabindex="-1">Discover &amp; Deep Cuts</button>
    <button id="tab-btn-lastfm" class="btn" data-tab="lastfm" role="tab" aria-controls="tab-lastfm" aria-selected="false" tabindex="-1">Last.fm &amp; Enrich</button>
    __COMPARE_BTN__
    __SETUP_BTN__
  </nav>

  <section id="tab-import" class="tab active" role="tabpanel" aria-labelledby="tab-btn-import">
    <div class="panel">
      <h2>Import Export File or Archive</h2>
      <div class="form-grid">
        <label>Source
          <select id="imp-source">
            <option value="spotify">Spotify Extended History (.zip / .json)</option>
            <option value="apple-music">Apple Music Privacy Export (.zip / .csv)</option>
            <option value="ytm">Google Takeout YouTube Music (.zip / .json)</option>
            <option value="lastfm">Last.fm Offline JSON (.json)</option>
          </select>
        </label>
        <label>File <input type="file" id="imp-file" accept=".zip,.json"></label>
        <label id="ctrl-imp-minsec">Min seconds (Spotify) <input type="number" id="imp-min-sec" value="30" min="0"></label>
      </div>
      <div class="actions-bar">
        <button class="btn primary" id="imp-upload-btn">Import File</button>
        <label id="ctrl-imp-podcasts" class="inline"><input type="checkbox" id="imp-podcasts"> Include podcasts</label>
        <label class="inline"><input type="checkbox" id="imp-dry"> Dry run</label>
      </div>
      <div id="imp-upload-status" class="status" role="status" aria-live="polite"></div>
    </div>

    <div class="panel">
      <h2>Fetch Public Last.fm Archive</h2>
      <div class="form-grid">
        <label>Username <input type="text" id="lfm-user" placeholder="public username"></label>
        <label>API Key <input type="password" id="lfm-key" placeholder="optional if env set"></label>
        <label>From (ISO UTC, optional) <input type="text" id="lfm-from" placeholder="2024-01-01T00:00:00Z"></label>
        <label>To (ISO UTC, optional) <input type="text" id="lfm-to" placeholder="2025-12-31T23:59:59Z"></label>
      </div>
      <div class="actions-bar">
        <button class="btn primary" id="lfm-fetch-btn">Fetch Last.fm</button>
        <label class="inline"><input type="checkbox" id="lfm-dry"> Dry run</label>
      </div>
      <div id="lfm-status" class="status" role="status" aria-live="polite"></div>
    </div>
  </section>

  <section id="tab-cleanup" class="tab" role="tabpanel" aria-labelledby="tab-btn-cleanup">
    <div class="panel">
      <h2>Smart Metadata Cleanup</h2>
      <div class="form-grid">
        <label>Duplicate window (seconds) <input type="number" id="cln-window" value="120" min="0"></label>
      </div>
      <div class="actions-bar">
        <button class="btn primary" id="cln-scan-btn">Scan Store</button>
        <button class="btn" id="cln-apply-btn">Apply Selected</button>
      </div>
      <div id="cln-status" class="status" role="status" aria-live="polite"></div>
      <div class="table-wrap">
        <table id="cln-table" class="hidden">
          <thead>
            <tr><th><input type="checkbox" id="cln-all" aria-label="Select all suggestions" checked></th><th>Rule</th><th>Artist</th><th>Track</th><th>Action</th><th>Reason</th></tr>
          </thead>
          <tbody id="cln-body"></tbody>
        </table>
      </div>
    </div>

    <div class="panel">
      <h2>Applied Corrections &amp; Undo</h2>
      <div class="actions-bar">
        <button class="btn" id="cor-load-btn">Load Applied Corrections</button>
      </div>
      <div id="cor-status" class="status" role="status" aria-live="polite"></div>
      <div class="table-wrap">
        <table id="cor-table" class="hidden">
          <thead>
            <tr><th>Status</th><th>Kind</th><th>Target</th><th>Changes</th><th>Action</th></tr>
          </thead>
          <tbody id="cor-body"></tbody>
        </table>
      </div>
    </div>
  </section>

  <section id="tab-discover" class="tab" role="tabpanel" aria-labelledby="tab-btn-discover">
    <div class="panel">
      <h2>Discover &amp; Deep Cuts</h2>
      <div class="subtabs" role="tablist" aria-label="Discover views">
        <button class="btn active" data-sub="on-this-day" role="tab" aria-controls="disc-output" aria-selected="true" tabindex="0">On This Day</button>
        <button class="btn" data-sub="forgotten" role="tab" aria-controls="disc-output" aria-selected="false" tabindex="-1">Forgotten Favorites</button>
        <button class="btn" data-sub="albums" role="tab" aria-controls="disc-output" aria-selected="false" tabindex="-1">Album Sessions</button>
        <button class="btn" data-sub="skips" role="tab" aria-controls="disc-output" aria-selected="false" tabindex="-1">Skip Rate</button>
      </div>
      <div class="form-grid" id="disc-controls">
        <label id="ctrl-date">Date <input type="date" id="disc-date"></label>
        <label id="ctrl-top">Top <input type="number" id="disc-top" value="5" min="1"></label>
        <label id="ctrl-quiet" class="hidden">Quiet days <input type="number" id="disc-quiet" value="365" min="1"></label>
        <label id="ctrl-minplays" class="hidden">Min plays <input type="number" id="disc-minplays" value="10" min="1"></label>
        <label id="ctrl-mintracks" class="hidden">Min tracks <input type="number" id="disc-mintracks" value="4" min="2"></label>
        <label id="ctrl-maxgap" class="hidden">Max gap (min) <input type="number" id="disc-maxgap" value="15" min="1"></label>
        <label id="ctrl-minatt" class="hidden">Min attempts <input type="number" id="disc-minatt" value="3" min="1"></label>
      </div>
      <div class="actions-bar">
        <button class="btn primary" id="disc-run-btn">Load View</button>
        <label id="ctrl-incyear" class="inline"><input type="checkbox" id="disc-incyear"> Include target year</label>
      </div>
      <div id="disc-output" class="status" role="status" aria-live="polite">Select a view and click Load View.</div>
    </div>
  </section>

  <section id="tab-lastfm" class="tab" role="tabpanel" aria-labelledby="tab-btn-lastfm">
    <div class="panel">
      <h2>Read-Only Enrichment &amp; Obscurity Stats</h2>
      <div class="form-grid">
        <label>Last.fm API Key <input type="password" id="enr-key" placeholder="optional if env set"></label>
        <label>Max artists <input type="number" id="enr-max" value="100" min="1"></label>
        <label>Cache TTL (days) <input type="number" id="enr-ttl" value="30" min="1"></label>
        <label>Top items (stats) <input type="number" id="enr-top" value="10" min="1"></label>
      </div>
      <div class="actions-bar">
        <button class="btn primary" id="enr-run-btn">Sync Enrichment Cache</button>
        <button class="btn" id="enr-stats-btn">Load Offline Stats</button>
      </div>
      <div id="enr-status" class="status" role="status" aria-live="polite"></div>
      <div id="enr-output" class="status" role="status" aria-live="polite"></div>
    </div>

    <div class="panel">
      <h2>Optional Outbound Scrobbler Bridge</h2>
      <div class="form-grid">
        <label>Last.fm API Key <input type="password" id="brg-key" placeholder="optional"></label>
        <label>Last.fm Secret <input type="password" id="brg-sec" placeholder="optional"></label>
        <label>Last.fm Session Key <input type="password" id="brg-sk" placeholder="optional"></label>
        <label>ListenBrainz Token <input type="password" id="brg-lb" placeholder="optional"></label>
        <label>Since (ISO UTC, optional) <input type="text" id="brg-since" placeholder="2025-01-01T00:00:00Z"></label>
      </div>
      <div class="actions-bar">
        <button class="btn primary" id="brg-run-btn">Run Bridge Sync</button>
        <label class="inline"><input type="checkbox" id="brg-dry" checked> Dry run</label>
      </div>
      <div id="brg-status" class="status" role="status" aria-live="polite"></div>
    </div>
  </section>
__COMPARE_SECTION__
__SETUP_SECTION__
</main>
<script src="/studio.js" defer></script>
</body>
</html>
"""


def render_studio_html(version: str) -> str:
    """Return the self-contained Recap-unified Studio HTML page stamped with `version`."""
    return (
        _STUDIO_TEMPLATE.replace("__VERSION__", html.escape(version, quote=True))
        .replace("__STUDIO_CSS__", st_ui_css.STUDIO_CSS)
        .replace("__COMPARE_BTN__", st_ui_compare.COMPARE_TAB_BUTTON)
        .replace("__COMPARE_SECTION__", st_ui_compare.COMPARE_TAB_SECTION)
        .replace("__SETUP_BTN__", st_ui_setup.SETUP_TAB_BUTTON)
        .replace("__SETUP_SECTION__", st_ui_setup.SETUP_TAB_SECTION)
    )


def render_studio_js() -> str:
    """Return the combined same-origin Studio JavaScript bundle served at `/studio.js`."""
    return (
        st_ui_script.STUDIO_CORE_SCRIPT.replace(
            "__HUMAN_RENDERERS__", st_ui_render.HUMAN_RENDERERS_SCRIPT
        )
        .replace("__COMPARE_SCRIPT__", st_ui_compare.COMPARE_TAB_SCRIPT)
        .replace("__SETUP_SCRIPT__", st_ui_setup.SETUP_TAB_SCRIPT)
    )
