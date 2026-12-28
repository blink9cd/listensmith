"""Studio API handlers for taste-card export, Blend matching, and SVG share cards.

Entry point assumptions: imported by `st_server.py` and tests with `src/` on `sys.path`.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Mapping
from pathlib import Path

import st_libs  # noqa: F401 - bootstraps sibling roles and shared libraries
import cmp_card
import cmp_types
import cmp_visuals
import st_api
import store_db


def _int_param(params: Mapping[str, str], key: str, default: int) -> int:
    raw = params.get(key)
    if raw is None or not raw.strip():
        return default
    return int(raw)


def _str_field(payload: Mapping[str, object], key: str) -> str:
    val = payload.get(key)
    return val.strip() if isinstance(val, str) else ""


def handle_taste_card(db_path: Path, params: Mapping[str, str]) -> st_api.ApiResponse:
    """Build and return a privacy-safe taste-card JSON for `db_path`."""
    try:
        top = _int_param(params, "top", cmp_card.DEFAULT_TOP)
        label = params.get("label", "").strip() or "My Library"
        card = cmp_card.build_taste_card_from_store(db_path, label=label, top=top)
    except (ValueError, store_db.StoreError, sqlite3.Error, OSError) as error:
        return st_api.ApiResponse(400, {"error": str(error)})
    return st_api.ApiResponse(200, card.to_dict())


def _resolve_right_card(payload: Mapping[str, object]) -> cmp_types.TasteCard:
    """Resolve the comparison target from `card_json`, `lastfm_username`, or `listenbrainz_username`."""
    raw_card = payload.get("card_json")
    if raw_card is not None:
        if isinstance(raw_card, str):
            return cmp_card.parse_taste_card_bytes(raw_card.encode("utf-8"))
        if isinstance(raw_card, dict):
            return cmp_card.parse_taste_card_bytes(
                json.dumps(raw_card, ensure_ascii=False).encode("utf-8")
            )
        raise ValueError("card_json must be a JSON string or object")

    lfm_user = _str_field(payload, "lastfm_username")
    if lfm_user:
        api_key = (
            _str_field(payload, "api_key")
            or os.environ.get("LASTFM_API_KEY", "").strip()
        )
        if not api_key:
            raise ValueError("api_key is required when comparing against Last.fm")
        return cmp_card.fetch_lastfm_taste_card(lfm_user, api_key=api_key)

    lb_user = _str_field(payload, "listenbrainz_username")
    if lb_user:
        return cmp_card.fetch_listenbrainz_taste_card(lb_user)

    raise ValueError(
        "provide card_json, lastfm_username (+ api_key), or listenbrainz_username"
    )


def handle_compare_match(
    db_path: Path, payload: Mapping[str, object]
) -> st_api.ApiResponse:
    """Compare `db_path` against a friend's taste card or public Last.fm/ListenBrainz profile."""
    raw_top = payload.get("top", 10)
    if isinstance(raw_top, bool) or not isinstance(raw_top, int):
        return st_api.ApiResponse(400, {"error": "top must be an integer"})
    label = _str_field(payload, "label") or "My Library"
    try:
        left = cmp_card.build_taste_card_from_store(db_path, label=label)
        right = _resolve_right_card(payload)
        report = cmp_card.compare_cards(left, right, top=raw_top)
    except (ValueError, store_db.StoreError, sqlite3.Error, OSError) as error:
        return st_api.ApiResponse(400, {"error": str(error)})
    return st_api.ApiResponse(200, report.to_dict())


def handle_visual_svg(
    db_path: Path, kind: str, params: Mapping[str, str]
) -> tuple[int, str, bytes]:
    """Render a 3x3/5x5 collage or 9:16 Listening Receipt SVG for `db_path`."""
    try:
        label = params.get("label", "").strip() or "My Library"
        card = cmp_card.build_taste_card_from_store(db_path, label=label)
        if kind == "collage":
            grid = _int_param(params, "grid", 3)
            title = params.get("title", "").strip() or None
            svg = cmp_visuals.render_album_collage_svg(card, grid=grid, title=title)
        elif kind == "receipt":
            top = _int_param(params, "top", 10)
            title = params.get("title", "").strip() or "LISTENSMITH RECEIPT"
            svg = cmp_visuals.render_listening_receipt_svg(card, title=title, top=top)
        else:
            err = json.dumps({"error": f"unknown visual: {kind}"}).encode("utf-8")
            return 404, "application/json; charset=utf-8", err
        encoded = svg.encode("utf-8")
    except (ValueError, store_db.StoreError, sqlite3.Error, OSError) as error:
        err = json.dumps({"error": str(error)}).encode("utf-8")
        return 400, "application/json; charset=utf-8", err
    return 200, "image/svg+xml; charset=utf-8", encoded
