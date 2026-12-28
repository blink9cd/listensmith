"""Inline CSS and interactive JavaScript assets for `listensmith recap` HTML.

Kept separate from `rc_html.py` so both modules stay compact and easy to review.
Zero external network requests: all animations, Story Mode controls, Guess-Your-#1
trivia, Plays/Time live sorting, and offline Canvas PNG Share Card export run locally.

Entry point assumptions: imported only by `rc_html.py`.
"""

from __future__ import annotations

from typing import Final

#: Complete inline stylesheet for the offline graphical recap HTML.
HTML_CSS: Final = """
    :root { --bg:#0b0d14; --tile:#141826; --ink:#f8f5ee; --dim:#94a3b8; --accent:#fbbf24; --border:rgba(255,255,255,0.1); }
    * { box-sizing:border-box; }
    body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"SF Pro Display",system-ui,sans-serif; background:radial-gradient(circle at 12% 0%,#1f1635 0%,var(--bg) 52%); color:var(--ink); line-height:1.45; }
    main { max-width:1080px; margin:0 auto; padding:24px 20px 64px; display:grid; gap:20px; }
    .toolbar { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:10px; }
    .toolbar-btns { display:flex; gap:8px; flex-wrap:wrap; }
    .btn { background:rgba(255,255,255,0.07); color:var(--ink); border:1px solid var(--border); padding:7px 14px; border-radius:999px; cursor:pointer; font-size:0.82rem; font-weight:600; transition:transform 120ms ease,background 120ms ease; }
    .btn:hover { background:rgba(255,255,255,0.13); }
    .btn.active { background:var(--accent); color:#171107; border-color:var(--accent); }
    .btn.share-btn { background:linear-gradient(120deg,#ec4899,#f59e0b); color:#140d07; border-color:transparent; font-weight:700; }
    button:focus-visible, summary:focus-visible, [tabindex]:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
    .hero-banner { border-radius:22px; padding:26px 28px; background:linear-gradient(125deg,#ff5f6d 0%,#f59e0b 45%,#a78bfa 100%); color:#0f1117; display:grid; grid-template-columns:1fr auto; gap:18px; align-items:center; box-shadow:0 18px 50px rgba(124,58,237,0.28); }
    .hero-eyebrow { font-size:0.78rem; font-weight:800; letter-spacing:0.12em; text-transform:uppercase; }
    .hero-banner h1 { margin:4px 0 10px; font-size:clamp(1.8rem,4vw,2.6rem); line-height:1.05; }
    .hero-stats { display:flex; flex-wrap:wrap; gap:10px; }
    .hero-pill { background:rgba(11,13,20,0.72); color:#f8f5ee; padding:8px 14px; border-radius:12px; font-weight:700; font-size:0.95rem; }
    .persona-badge { background:rgba(11,13,20,0.84); color:var(--ink); border-radius:18px; padding:14px 18px; display:flex; align-items:center; gap:12px; max-width:300px; }
    .persona-badge svg { width:52px; height:52px; flex-shrink:0; }
    .persona-name { font-weight:800; font-size:1.05rem; color:var(--accent); }
    .persona-why { font-size:0.8rem; color:var(--dim); }
    h2 { margin:0 0 12px; font-size:0.95rem; text-transform:uppercase; letter-spacing:0.09em; color:var(--accent); }
    .panel { background:var(--tile); border:1px solid var(--border); border-radius:18px; padding:18px 20px; }
    .cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:14px; }
    .trading { background:var(--tile); border:1px solid var(--border); border-radius:18px; overflow:hidden; display:flex; flex-direction:column; }
    .card-banner { position:relative; min-height:56px; padding:10px 14px; display:flex; justify-content:space-between; align-items:flex-end; color:#0b0d14; font-weight:800; overflow:hidden; }
    .card-banner.has-photo { min-height:132px; color:#f8fafc; }
    .card-photo { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; object-position:center 22%; }
    .card-scrim { position:absolute; inset:0; background:linear-gradient(180deg,rgba(11,13,20,0.12) 0%,rgba(11,13,20,0.78) 100%); }
    .card-banner .rank,.card-banner .days-pill { position:relative; z-index:1; }
    .rank { font-size:1.25rem; }
    .days-pill { background:rgba(11,13,20,0.72); color:#f8f5ee; padding:2px 8px; border-radius:999px; font-size:0.74rem; }
    .card-banner.has-photo .days-pill { background:rgba(11,13,20,0.72); }
    .card-body { padding:14px; display:grid; gap:6px; }
    .card-body h3 { margin:0; font-size:1.15rem; }
    .pills { display:flex; gap:6px; flex-wrap:wrap; }
    .pill { background:rgba(255,255,255,0.08); padding:3px 9px; border-radius:999px; font-size:0.78rem; font-weight:600; }
    .meta,.receipt { margin:0; font-size:0.82rem; color:var(--dim); }
    .spark { width:100%; height:30px; margin-top:4px; }
    details summary { cursor:pointer; font-size:0.78rem; color:var(--accent); font-weight:600; }
    .grid2 { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(310px,100%),1fr)); gap:16px; }
    .moments { display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:12px; }
    .moment { background:rgba(255,255,255,0.04); border:1px solid var(--border); border-radius:14px; padding:12px 14px; display:flex; gap:12px; align-items:center; }
    .moment-art,.album-thumb { width:46px; height:46px; border-radius:10px; object-fit:cover; flex-shrink:0; border:1px solid rgba(255,255,255,0.14); }
    .moment-lbl { font-size:0.72rem; text-transform:uppercase; letter-spacing:0.08em; color:#38bdf8; font-weight:700; }
    .moment-title { font-weight:700; font-size:1rem; margin-top:2px; }
    ol.ranked,ul.albums { margin:0; padding:0; list-style:none; display:grid; gap:10px; }
    ol.ranked li { display:grid; grid-template-columns:36px 1fr auto; gap:10px; align-items:center; }
    .album-row { display:grid; grid-template-columns:auto 1fr auto; gap:10px; align-items:center; }
    .album-lead { display:flex; align-items:center; gap:8px; }
    .track-num { width:28px; height:28px; border-radius:8px; background:rgba(251,191,36,0.16); color:var(--accent); font-weight:800; display:grid; place-items:center; font-size:0.84rem; }
    .ring { width:36px; height:36px; flex-shrink:0; }
    .name { display:flex; flex-direction:column; min-width:0; }
    .sub,.metric { font-size:0.8rem; color:var(--dim); }
    .clock-svg { width:100%; height:auto; display:block; }
    .legend { display:flex; gap:12px; flex-wrap:wrap; font-size:0.76rem; color:var(--dim); margin-top:6px; }
    .dot { display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:4px; }
    .bar-row { display:grid; grid-template-columns:40px 1fr 34px; align-items:center; gap:8px; margin:5px 0; font-size:0.8rem; }
    .bar-track { height:9px; background:rgba(255,255,255,0.08); border-radius:999px; overflow:hidden; }
    .bar-fill { height:100%; border-radius:999px; }
    .era-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:10px; }
    .era-chip { background:linear-gradient(145deg,rgba(99,102,241,0.16),rgba(236,72,153,0.12)); border:1px solid var(--border); border-radius:14px; padding:10px 12px; }
    .era-month { font-size:0.74rem; color:var(--accent); font-weight:800; letter-spacing:0.06em; }
    .era-artist { font-weight:700; margin:2px 0; }
    .era-sub { font-size:0.78rem; color:var(--dim); }
    .trivia-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:10px; margin-top:10px; }
    .trivia-choice { background:rgba(255,255,255,0.06); color:var(--ink); border:1px solid var(--border); border-radius:14px; padding:12px 14px; text-align:left; font-size:0.95rem; font-weight:700; cursor:pointer; }
    .trivia-choice:hover { border-color:var(--accent); }
    .trivia-choice.is-correct { background:rgba(16,185,129,0.25); border-color:#34d399; color:#ecfdf5; }
    .trivia-choice.is-wrong { background:rgba(239,68,68,0.22); border-color:#f87171; }
    .trivia-result { margin:12px 0 0; font-size:0.9rem; font-weight:600; color:var(--accent); min-height:1.4em; }
    body.reveal-mode .reveal-card:not(.revealed) .card-body { filter:blur(10px); user-select:none; }
    body.reveal-mode .reveal-card:not(.revealed) { cursor:pointer; }
    .story-bar { display:none; gap:6px; margin-bottom:4px; }
    .story-seg { flex:1; height:4px; border-radius:999px; background:rgba(255,255,255,0.16); overflow:hidden; }
    .story-seg i { display:block; height:100%; width:0; background:var(--accent); border-radius:999px; }
    .story-seg.is-done i { width:100%; }
    .story-seg.is-now i { width:100%; }
    .story-nav { display:none; justify-content:center; gap:10px; align-items:center; flex-wrap:wrap; }
    body.story-mode .story-bar,body.story-mode .story-nav { display:flex; }
    body.story-mode .slide { display:none; }
    body.story-mode .slide.is-active-slide { display:block; }
    .modal-backdrop { position:fixed; inset:0; background:rgba(6,8,14,0.78); backdrop-filter:blur(8px); display:none; place-items:center; padding:20px; z-index:40; }
    .modal-backdrop.is-open { display:grid; }
    .share-dialog { width:min(460px,100%); background:#121625; border:1px solid rgba(255,255,255,0.15); border-radius:24px; padding:18px; display:grid; gap:14px; box-shadow:0 24px 70px rgba(0,0,0,0.55); }
    .share-card { border-radius:18px; padding:20px; background:linear-gradient(145deg,#ff5f6d 0%,#f59e0b 48%,#a78bfa 100%); color:#0f1117; display:grid; gap:12px; }
    .share-head { display:flex; justify-content:space-between; align-items:center; gap:12px; }
    .share-art { width:62px; height:62px; border-radius:14px; object-fit:cover; border:2px solid rgba(15,17,23,0.28); flex-shrink:0; }
    .share-cols { display:grid; grid-template-columns:1fr 1fr; gap:12px; background:rgba(11,13,20,0.82); color:var(--ink); border-radius:14px; padding:12px 14px; }
    .share-cols > div { min-width: 0; overflow-wrap: anywhere; }
    .share-cols h4 { margin:0 0 6px; font-size:0.72rem; text-transform:uppercase; letter-spacing:0.08em; color:var(--accent); }
    .share-cols ol { margin:0; padding-left:16px; font-size:0.8rem; display:grid; gap:3px; }
    .share-foot { display:flex; justify-content:space-between; gap:8px; flex-wrap:wrap; overflow-wrap:anywhere; background:rgba(11,13,20,0.72); color:#f8f5ee; padding:6px 12px; border-radius:10px; font-size:0.78rem; font-weight:700; }
    .share-actions { display:flex; flex-wrap:wrap; gap:8px; justify-content:flex-end; }
    .share-status { font-size:0.8rem; color:#34d399; margin-right:auto; align-self:center; }
    .share-status.is-err { color:#f87171; }
    @media (max-width: 680px) { .hero-banner { grid-template-columns: 1fr; } }
    @media (max-width: 480px) { .share-cols { grid-template-columns: 1fr; } }
"""

#: Complete inline JavaScript for interactive Story Mode, Trivia, Sorting, and Share Modal.
HTML_SCRIPT: Final = """
    const summaryData = JSON.parse(document.getElementById("recap-summary").textContent);

    const revealCards = [...document.querySelectorAll(".reveal-card")];
    const syncRevealCard = (card, active) => {
      const hidden = active && !card.classList.contains("revealed");
      const body = card.querySelector(".card-body");
      if (hidden) {
        card.setAttribute("tabindex", "0");
        card.setAttribute("role", "button");
        card.setAttribute("aria-expanded", "false");
        if (body) body.setAttribute("aria-hidden", "true");
      } else {
        card.removeAttribute("tabindex");
        card.removeAttribute("role");
        card.removeAttribute("aria-expanded");
        if (body) body.removeAttribute("aria-hidden");
      }
    };
    const revealBtn = document.getElementById("reveal-toggle");
    revealBtn.addEventListener("click", () => {
      const on = document.body.classList.toggle("reveal-mode");
      revealBtn.classList.toggle("active", on);
      revealBtn.textContent = on ? "Reveal Mode: ON (click cards)" : "Reveal Mode: OFF";
      revealCards.forEach((c) => {
        if (!on) c.classList.remove("revealed");
        syncRevealCard(c, on);
      });
    });
    revealCards.forEach((c) => {
      c.addEventListener("click", () => {
        if (!document.body.classList.contains("reveal-mode")) return;
        c.classList.add("revealed");
        syncRevealCard(c, true);
      });
      c.addEventListener("keydown", (ev) => {
        if (!document.body.classList.contains("reveal-mode")) return;
        if (ev.target !== c) return;
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          c.classList.add("revealed");
          syncRevealCard(c, true);
        }
      });
    });

    const metricBtn = document.getElementById("metric-toggle");
    let sortMode = summaryData.rankBy;
    const sortContainer = (selector) => {
      const el = document.querySelector(selector);
      if (!el) return;
      const items = [...el.children];
      items.sort((a, b) => Number(b.dataset[sortMode] || 0) - Number(a.dataset[sortMode] || 0));
      items.forEach((node, idx) => {
        const badge = node.querySelector(".rank, .track-num");
        if (badge) badge.textContent = badge.classList.contains("rank") ? `#${idx + 1}` : `${idx + 1}`;
        el.appendChild(node);
      });
    };
    metricBtn.addEventListener("click", () => {
      sortMode = sortMode === "count" ? "time" : "count";
      metricBtn.classList.toggle("active", sortMode !== summaryData.rankBy);
      metricBtn.textContent = sortMode === "count" ? "Metric: Plays" : "Metric: Time";
      sortContainer(".cards");
      sortContainer("ul.albums");
      sortContainer("ol.ranked");
    });

    const slides = [...document.querySelectorAll(".slide")];
    const bar = document.getElementById("story-bar");
    bar.innerHTML = slides.map(() => '<span class="story-seg"><i></i></span>').join("");
    const segs = [...bar.querySelectorAll(".story-seg")];
    let slideIdx = 0;
    let playTimer = null;
    const counter = document.getElementById("slide-counter");
    const autoBtn = document.getElementById("auto-play");
    const stopAuto = () => {
      if (playTimer) { clearInterval(playTimer); playTimer = null; }
      autoBtn.classList.remove("active");
      autoBtn.textContent = "Auto-Play";
    };
    const showSlide = (i) => {
      if (!slides.length) return;
      slideIdx = (i + slides.length) % slides.length;
      slides.forEach((s, idx) => s.classList.toggle("is-active-slide", idx === slideIdx));
      segs.forEach((seg, idx) => {
        seg.classList.toggle("is-done", idx < slideIdx);
        seg.classList.toggle("is-now", idx === slideIdx);
      });
      counter.textContent = `${slideIdx + 1} / ${slides.length}`;
    };
    const storyBtn = document.getElementById("story-toggle");
    storyBtn.addEventListener("click", () => {
      const on = document.body.classList.toggle("story-mode");
      storyBtn.classList.toggle("active", on);
      storyBtn.textContent = on ? "Story Mode: ON" : "Story Mode: OFF";
      if (on) { showSlide(0); } else { stopAuto(); }
    });
    autoBtn.addEventListener("click", () => {
      if (playTimer) { stopAuto(); return; }
      autoBtn.classList.add("active");
      autoBtn.textContent = "Pause";
      playTimer = setInterval(() => showSlide(slideIdx + 1), 5000);
    });
    document.getElementById("prev-slide").addEventListener("click", () => showSlide(slideIdx - 1));
    document.getElementById("next-slide").addEventListener("click", () => showSlide(slideIdx + 1));
    const modal = document.getElementById("share-modal");
    const shareStatus = document.getElementById("share-status");
    const shareOpenBtn = document.getElementById("share-open");
    const shareCloseBtn = document.getElementById("share-close");
    const closeShareModal = () => {
      if (!modal.classList.contains("is-open")) return;
      modal.classList.remove("is-open");
      shareOpenBtn.focus();
    };
    shareOpenBtn.addEventListener("click", () => {
      shareStatus.classList.remove("is-err");
      shareStatus.textContent = "";
      modal.classList.add("is-open");
      shareCloseBtn.focus();
    });
    shareCloseBtn.addEventListener("click", closeShareModal);
    modal.addEventListener("click", (ev) => { if (ev.target === modal) closeShareModal(); });

    document.addEventListener("keydown", (ev) => {
      if (modal.classList.contains("is-open")) {
        if (ev.key === "Escape") {
          ev.preventDefault();
          closeShareModal();
          return;
        }
        if (ev.key === "Tab") {
          const focusables = [...modal.querySelectorAll('button:not([disabled]), [href], [tabindex]:not([tabindex="-1"])')];
          if (focusables.length) {
            const first = focusables[0];
            const last = focusables[focusables.length - 1];
            if (!modal.contains(document.activeElement)) {
              ev.preventDefault();
              (ev.shiftKey ? last : first).focus();
            } else if (ev.shiftKey && document.activeElement === first) {
              ev.preventDefault();
              last.focus();
            } else if (!ev.shiftKey && document.activeElement === last) {
              ev.preventDefault();
              first.focus();
            }
          }
        }
        return;
      }
      if (!document.body.classList.contains("story-mode")) return;
      if (ev.key === "ArrowRight") showSlide(slideIdx + 1);
      else if (ev.key === "ArrowLeft") showSlide(slideIdx - 1);
      else if (ev.key === "Escape") storyBtn.click();
    });

    const triviaChoices = [...document.querySelectorAll(".trivia-choice")];
    const triviaResult = document.getElementById("trivia-result");
    triviaChoices.forEach((btn) => {
      btn.addEventListener("click", () => {
        const right = btn.dataset.answer === "true";
        triviaChoices.forEach((b) => {
          b.disabled = true;
          if (b.dataset.answer === "true") b.classList.add("is-correct");
        });
        if (!right) btn.classList.add("is-wrong");
        const top = summaryData.topArtists[0];
        triviaResult.textContent = right
          ? `Nailed it! ${top.artist} led with ${top.plays} plays (${top.duration}).`
          : `Close! Your #1 was ${top.artist} with ${top.plays} plays (${top.duration}).`;
      });
    });

    const buildSummaryText = () => {
      const lines = [
        `Listensmith Recap — ${summaryData.period}`,
        `${summaryData.totalListens} listens · ${summaryData.duration} · ${summaryData.persona}`,
        "",
        "Top Artists:",
        ...summaryData.topArtists.map((a, i) => `${i + 1}. ${a.artist} (${a.plays} plays)`),
        "",
        "Top Tracks:",
        ...summaryData.topTracks.map((t, i) => `${i + 1}. ${t.track} — ${t.artist}`),
      ];
      if (summaryData.topAlbum) lines.push("", `Top Album: ${summaryData.topAlbum}`);
      return lines.join("\\n");
    };

    const nativeShare = () =>
      window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.recapShare;

    document.getElementById("share-copy").addEventListener("click", async () => {
      const text = buildSummaryText();
      const bridge = nativeShare();
      if (bridge) {
        bridge.postMessage({ action: "copy", text });
        shareStatus.classList.remove("is-err");
        shareStatus.textContent = "Summary copied!";
        return;
      }
      try {
        await navigator.clipboard.writeText(text);
        shareStatus.classList.remove("is-err");
        shareStatus.textContent = "Summary copied!";
      } catch {
        const prevFocus = document.activeElement;
        const area = document.createElement("textarea");
        area.value = text;
        area.style.cssText = "position:fixed;opacity:0;pointer-events:none;";
        document.body.appendChild(area);
        area.select();
        let ok = false;
        try {
          ok = document.execCommand("copy");
        } catch {
          ok = false;
        }
        area.remove();
        if (prevFocus && typeof prevFocus.focus === "function" && prevFocus.isConnected) {
          prevFocus.focus();
        } else {
          document.getElementById("share-copy").focus();
        }
        shareStatus.classList.toggle("is-err", !ok);
        shareStatus.textContent = ok
          ? "Summary copied!"
          : "Copy failed — select text manually.";
      }
    });

    const drawShareCard = async () => {
      const canvas = document.createElement("canvas");
      canvas.width = 1080;
      canvas.height = 1350;
      const ctx = canvas.getContext("2d");
      const grad = ctx.createLinearGradient(0, 0, 1080, 1350);
      grad.addColorStop(0, "#ff5f6d");
      grad.addColorStop(0.48, "#f59e0b");
      grad.addColorStop(1, "#7c3aed");
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, 1080, 1350);

      ctx.fillStyle = "rgba(11,13,20,0.84)";
      ctx.beginPath();
      ctx.roundRect(64, 64, 952, 1222, 42);
      ctx.fill();

      const headMax = summaryData.heroArt ? 668 : 856;
      ctx.fillStyle = "#fbbf24";
      ctx.font = "700 28px -apple-system, BlinkMacSystemFont, sans-serif";
      ctx.fillText("LISTENSMITH RECAP", 112, 146, headMax);

      ctx.fillStyle = "#f8f5ee";
      ctx.font = "800 68px -apple-system, BlinkMacSystemFont, sans-serif";
      ctx.fillText(`${summaryData.period} in Sound`, 112, 224, headMax);

      ctx.fillStyle = "#94a3b8";
      ctx.font = "600 32px -apple-system, BlinkMacSystemFont, sans-serif";
      ctx.fillText(`${summaryData.totalListens} listens · ${summaryData.duration} · ${summaryData.persona}`, 112, 282, 856);

      if (summaryData.heroArt) {
        await new Promise((resolve) => {
          const img = new Image();
          img.onload = () => {
            ctx.save();
            ctx.beginPath();
            ctx.roundRect(804, 112, 160, 160, 26);
            ctx.clip();
            const iw = img.naturalWidth || img.width;
            const ih = img.naturalHeight || img.height;
            const side = Math.min(iw, ih);
            if (side > 0) ctx.drawImage(img, (iw - side) / 2, (ih - side) / 2, side, side, 804, 112, 160, 160);
            ctx.restore();
            resolve();
          };
          img.onerror = resolve;
          img.src = summaryData.heroArt;
        });
      }

      const drawList = (title, items, yStart) => {
        ctx.fillStyle = "#fbbf24";
        ctx.font = "700 26px -apple-system, BlinkMacSystemFont, sans-serif";
        ctx.fillText(title, 112, yStart, 856);
        ctx.fillStyle = "#f8f5ee";
        ctx.font = "600 34px -apple-system, BlinkMacSystemFont, sans-serif";
        items.forEach((line, idx) => ctx.fillText(line.slice(0, 42), 112, yStart + 56 + idx * 58, 856));
      };

      drawList("TOP ARTISTS", summaryData.topArtists.map((a, i) => `${i + 1}. ${a.artist} (${a.plays})`), 380);
      drawList("TOP TRACKS", summaryData.topTracks.map((t, i) => `${i + 1}. ${t.track} — ${t.artist}`), 760);

      ctx.fillStyle = "#94a3b8";
      ctx.font = "600 26px -apple-system, BlinkMacSystemFont, sans-serif";
      ctx.fillText(summaryData.topAlbum ? `Top Album: ${summaryData.topAlbum}` : "Generated 100% offline with Listensmith", 112, 1220, 856);

      const filename = `listensmith-recap-${summaryData.period.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}.png`;
      const dataUrl = canvas.toDataURL("image/png");
      const bridge = nativeShare();
      if (bridge) {
        bridge.postMessage({ action: "savePng", filename, dataUrl });
        shareStatus.classList.remove("is-err");
        shareStatus.textContent = "Save dialog opened!";
        return;
      }
      const link = document.createElement("a");
      link.download = filename;
      link.href = dataUrl;
      link.click();
      shareStatus.classList.remove("is-err");
      shareStatus.textContent = "PNG downloaded!";
    };
    document.getElementById("share-png").addEventListener("click", drawShareCard);
"""

#: Five distinct trading-card gradient themes for Top 5 Artists.
CARD_THEMES: Final = (
    ("linear-gradient(135deg,#f59e0b,#ef4444)", "#fbbf24"),
    ("linear-gradient(135deg,#06b6d4,#818cf8)", "#38bdf8"),
    ("linear-gradient(135deg,#10b981,#0d9488)", "#34d399"),
    ("linear-gradient(135deg,#ec4899,#a78bfa)", "#f472b6"),
    ("linear-gradient(135deg,#f97316,#fb7185)", "#fb923c"),
)

#: Inline SVG emblems per deterministic Listening Persona.
PERSONA_SVGS: Final[dict[str, str]] = {
    "Night Owl": (
        '<svg viewBox="0 0 64 64" aria-hidden="true">'
        '<path d="M40 12a20 20 0 1 0 12 36 16 16 0 1 1-12-36z" fill="#fbbf24"/>'
        '<circle cx="46" cy="18" r="2.5" fill="#f472b6"/>'
        '<circle cx="53" cy="28" r="1.8" fill="#38bdf8"/></svg>'
    ),
    "Repeat Devotee": (
        '<svg viewBox="0 0 64 64" aria-hidden="true">'
        '<circle cx="32" cy="32" r="22" fill="none" stroke="#f472b6" stroke-width="5"/>'
        '<circle cx="32" cy="32" r="12" fill="none" stroke="#fbbf24" stroke-width="4"/>'
        '<circle cx="32" cy="32" r="4" fill="#38bdf8"/></svg>'
    ),
    "Album Listener": (
        '<svg viewBox="0 0 64 64" aria-hidden="true">'
        '<rect x="10" y="14" width="32" height="36" rx="4" fill="#8b5cf6"/>'
        '<circle cx="44" cy="32" r="14" fill="#0f172a" stroke="#34d399" stroke-width="4"/>'
        '<circle cx="44" cy="32" r="4" fill="#fbbf24"/></svg>'
    ),
    "Explorer": (
        '<svg viewBox="0 0 64 64" aria-hidden="true">'
        '<circle cx="32" cy="32" r="22" fill="none" stroke="#38bdf8" stroke-width="4"/>'
        '<polygon points="32,14 38,32 32,50 26,32" fill="#fbbf24"/>'
        '<circle cx="32" cy="32" r="3" fill="#0f172a"/></svg>'
    ),
}
