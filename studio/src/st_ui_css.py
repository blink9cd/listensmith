"""Inline stylesheet for Listensmith Studio (Recap-unified dark theme).

Kept separate from `st_ui.py` so every Studio UI module stays well under the 500-line bar.

Entry point assumptions: imported only by `st_ui.py` with `src/` on `sys.path`.
"""

from __future__ import annotations

from typing import Final

STUDIO_CSS: Final = """
  :root {
    --bg: #0b0d14;
    --tile: #141826;
    --tile-alt: rgba(255, 255, 255, 0.04);
    --ink: #f8f5ee;
    --dim: #94a3b8;
    --accent: #fbbf24;
    --border: rgba(255, 255, 255, 0.1);
    --ok: #34d399;
    --err: #f87171;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", system-ui, sans-serif;
    background: radial-gradient(circle at 12% 0%, #1f1635 0%, var(--bg) 52%);
    background-attachment: fixed;
    color: var(--ink);
    line-height: 1.45;
  }
  main { max-width: 1080px; margin: 0 auto; padding: 20px 20px 64px; display: grid; gap: 18px; }
  .hero-banner {
    border-radius: 22px;
    padding: 20px 24px;
    background: linear-gradient(125deg, #ff5f6d 0%, #f59e0b 45%, #a78bfa 100%);
    color: #0f1117;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 14px;
    box-shadow: 0 18px 44px rgba(124, 58, 237, 0.25);
  }
  .hero-eyebrow { font-size: 0.74rem; font-weight: 800; letter-spacing: 0.12em; text-transform: uppercase; }
  .hero-banner h1 { margin: 2px 0 0; font-size: clamp(1.4rem, 3vw, 2rem); line-height: 1.1; }
  .hero-pill {
    background: rgba(11, 13, 20, 0.82);
    color: var(--ink);
    padding: 7px 14px;
    border-radius: 999px;
    font-weight: 700;
    font-size: 0.85rem;
  }
  nav { display: flex; gap: 8px; flex-wrap: wrap; }
  .btn {
    background: rgba(255, 255, 255, 0.07);
    color: var(--ink);
    border: 1px solid var(--border);
    padding: 8px 15px;
    border-radius: 999px;
    cursor: pointer;
    font-size: 0.84rem;
    font-weight: 600;
    text-decoration: none;
    transition: background 120ms ease, transform 120ms ease;
  }
  .btn:not(.active):not(.primary):hover:not(:disabled) { background: rgba(255, 255, 255, 0.14); }
  .btn:disabled { opacity: 0.55; cursor: wait; }
  .btn.active { background: var(--accent); color: #171107; border-color: var(--accent); font-weight: 700; }
  .btn.primary { background: linear-gradient(120deg, #ec4899, #f59e0b); color: #140d07; border-color: transparent; font-weight: 700; }
  .btn.active:hover:not(:disabled), .btn.primary:hover:not(:disabled) { filter: brightness(1.06); }
  .btn.sm { padding: 4px 10px; font-size: 0.76rem; }
  button:focus-visible, a:focus-visible, input:focus-visible, select:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  section.tab { display: none; }
  section.tab.active { display: grid; gap: 16px; }
  .panel { background: var(--tile); border: 1px solid var(--border); border-radius: 18px; padding: 18px 20px; }
  h2 { margin: 0 0 14px; font-size: 0.92rem; text-transform: uppercase; letter-spacing: 0.09em; color: var(--accent); }
  h3 { margin: 0 0 10px; font-size: 0.85rem; text-transform: uppercase; letter-spacing: 0.07em; color: var(--dim); }
  .form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; align-items: end; margin-bottom: 14px; }
  .actions-bar { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
  label { display: flex; flex-direction: column; gap: 5px; font-size: 0.78rem; color: var(--dim); font-weight: 600; }
  label.inline { flex-direction: row; align-items: center; gap: 7px; color: var(--ink); font-size: 0.84rem; cursor: pointer; }
  input:not([type="checkbox"]), select {
    height: 38px;
    width: 100%;
    background: rgba(11, 13, 20, 0.78);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 0 11px;
    font: inherit;
    font-size: 0.85rem;
  }
  input[type="file"] { padding: 0 10px 0 6px; line-height: 38px; }
  input[type="file"]::file-selector-button {
    height: 26px;
    margin: 6px 10px 6px 0;
    padding: 0 10px;
    border-radius: 7px;
    border: 1px solid var(--border);
    background: rgba(255, 255, 255, 0.1);
    color: var(--ink);
    font: inherit;
    font-size: 0.78rem;
    font-weight: 600;
    cursor: pointer;
    vertical-align: middle;
  }
  input[type="file"]::file-selector-button:hover { background: rgba(255, 255, 255, 0.18); }
  input[type="checkbox"] { width: 16px; height: 16px; accent-color: var(--accent); }
  .status { margin-top: 12px; font-size: 0.86rem; color: var(--dim); }
  .status.ok { color: var(--ok); }
  .status.err { color: var(--err); }
  .report-area { margin-top: 12px; color: var(--ink); font-size: 0.86rem; }
  .meta { margin: 0; font-size: 0.84rem; color: var(--dim); }
  .subtabs { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 14px; }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 12px 0; }
  .kpi { background: var(--tile-alt); border: 1px solid var(--border); border-radius: 14px; padding: 12px 14px; }
  .kpi .val { font-size: 1.25rem; font-weight: 800; color: var(--ink); }
  .kpi .lbl { font-size: 0.78rem; color: var(--dim); margin-top: 2px; }
  .grid2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(300px, 100%), 1fr)); gap: 14px; margin-top: 12px; }
  .subcard { background: var(--tile-alt); border: 1px solid var(--border); border-radius: 14px; padding: 14px 16px; margin-top: 12px; min-width: 0; }
  .subcard-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; font-size: 1rem; }
  .era-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 10px; }
  .era-chip { background: linear-gradient(145deg, rgba(99, 102, 241, 0.16), rgba(236, 72, 153, 0.12)); border: 1px solid var(--border); border-radius: 12px; padding: 9px 12px; }
  .era-artist { font-weight: 700; font-size: 0.88rem; }
  .era-sub { font-size: 0.76rem; color: var(--dim); }
  ol.ranked { margin: 0; padding: 0; list-style: none; display: grid; gap: 9px; }
  ol.ranked li { display: grid; grid-template-columns: 30px 1fr auto; gap: 10px; align-items: center; }
  .track-num { width: 28px; height: 28px; border-radius: 8px; background: rgba(251, 191, 36, 0.16); color: var(--accent); font-weight: 800; display: grid; place-items: center; font-size: 0.82rem; }
  .name { display: flex; flex-direction: column; min-width: 0; }
  .sub { font-size: 0.78rem; color: var(--dim); }
  .pill { background: rgba(255, 255, 255, 0.08); padding: 3px 9px; border-radius: 999px; font-size: 0.76rem; font-weight: 600; white-space: nowrap; }
  .bar-row { display: grid; grid-template-columns: minmax(110px, 180px) 1fr auto; align-items: center; gap: 10px; margin: 7px 0; font-size: 0.82rem; }
  .bar-label { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .bar-track { height: 9px; background: rgba(255, 255, 255, 0.08); border-radius: 999px; overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 999px; }
  .bar-val { font-size: 0.78rem; color: var(--dim); white-space: nowrap; }
  .table-wrap { overflow-x: auto; -webkit-overflow-scrolling: touch; }
  table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 0.84rem; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }
  th { color: var(--dim); font-weight: 600; }
  #vis-preview img { max-width: 100%; height: auto; display: block; margin: 0 auto; border-radius: 12px; }
  .hidden { display: none; }
"""
