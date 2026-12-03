// frontend/js/editor.js
(() => {
  const $ = (id) => document.getElementById(id);
  const BARS_PER_ROW = 2;
  const MAX_FRET = 15;
  const INLAYS = new Set([3, 5, 7, 9, 12, 15]);

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function pushUndo(state) {
    if (!state.structured) return;
    state.undoStack.push(JSON.stringify(state.structured.sections));
    if (state.undoStack.length > 40) state.undoStack.shift();
  }

  function undo(state) {
    if (!state.undoStack.length || !state.structured) return;
    state.structured.sections = JSON.parse(state.undoStack.pop());
    render(state);
  }

  function exportAscii(state) {
    if (!state.structured) return state.currentTab;
    const s = state.structured;
    const out = [`=== ${$("songTitle").textContent} ===`, $("songMeta").textContent, ""];
    s.sections.forEach((sec) => {
      out.push(`[${sec.label}] (${sec.start}s - ${sec.end}s)`);
      for (let b0 = 0; b0 < sec.bars.length; b0 += 4) {
        const chunk = sec.bars.slice(b0, b0 + 4);
        const rows = s.string_labels.map((l) => `${l.padEnd(2)}|`);
        let chordLine = "   ";
        chunk.forEach((bar) => {
          const slotW = 3;
          const cArr = Array(bar.cols.length * slotW).fill(" ");
          bar.chords.forEach((ch, ci) => {
            if (ch) {
              [...ch].forEach((c, k) => {
                if (ci * slotW + k < cArr.length) cArr[ci * slotW + k] = c;
              });
            }
          });
          chordLine += cArr.join("") + " ";
          for (let r = 0; r < 6; r++) {
            rows[r] +=
              bar.cols
                .map((col) => {
                  const v = col[r] || "";
                  if (!v) return "---";
                  return v.length >= 2 ? `${v.slice(0, 2)}-` : `${v}--`;
                })
                .join("") + "|";
          }
        });
        if (chordLine.trim()) out.push(chordLine.trimEnd());
        out.push(...rows, "");
      }
    });
    return out.join("\n");
  }

  function render(state) {
    const mount = $("tabEditor");
    const s = state.structured;
    if (!mount) return;
    if (!s || !s.sections.length) {
      mount.innerHTML = `<p class="text-slate-400 text-sm font-sans">Sin datos de tablatura.</p>`;
      return;
    }

    const labelsHtml =
      `<div class="tab-string-labels"><div class="h-5"></div>` +
      s.string_labels
        .map((l) => `<div class="tab-string-label">${escapeHtml(l)}</div>`)
        .join("") +
      `</div>`;

    const html = s.sections
      .map((sec, si) => {
        const isLoopingSec = state.loopSectionIdx === si;
        const rowsHtml = [];

        for (let b0 = 0; b0 < sec.bars.length; b0 += BARS_PER_ROW) {
          const chunk = sec.bars.slice(b0, b0 + BARS_PER_ROW);
          const barsHtml = chunk
            .map((bar, offset) => {
              const bi = b0 + offset;
              const colsHtml = bar.cols
                .map((col, ci) => {
                  const isSelCol =
                    state.sel.sec === si && state.sel.bar === bi && state.sel.col === ci;
                  const isPlayCol =
                    state.playCursor &&
                    state.playCursor.sec === si &&
                    state.playCursor.bar === bi &&
                    state.playCursor.col === ci;
                  const chord = bar.chords[ci] || "";
                  const cellsHtml = col
                    .map((val, ri) => {
                      const isActive = isSelCol && state.sel.row === ri;
                      return `<div class="tab-cell ${val ? "has-val" : ""} ${
                        isActive ? "tab-cell-active" : ""
                      }" data-s="${si}" data-b="${bi}" data-c="${ci}" data-r="${ri}"><span>${
                        val ? escapeHtml(val) : ""
                      }</span></div>`;
                    })
                    .join("");

                  return `<div class="flex flex-col ${
                    isSelCol ? "tab-col-selected" : ""
                  } ${isPlayCol ? "tab-col-playing" : ""}" data-col="${si}-${bi}-${ci}">
                    <div class="h-5 text-[11px] font-bold text-blue-600 text-center leading-5 overflow-visible whitespace-nowrap">${escapeHtml(
                      chord
                    )}</div>
                    ${cellsHtml}
                  </div>`;
                })
                .join("");

              return `<div class="tab-bar-block"><div class="flex">${colsHtml}</div></div>`;
            })
            .join("");

          rowsHtml.push(`<div class="tab-row-wrap">${labelsHtml}${barsHtml}</div>`);
        }

        return `<div class="space-y-1.5">
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-2.5">
              <span class="text-blue-600 font-bold text-sm font-sans">${escapeHtml(sec.label)}</span>
              <span class="text-xs text-slate-400">${sec.start}s – ${sec.end}s</span>
            </div>
            <button onclick="toggleSectionLoop(${si})" class="px-2.5 py-0.5 rounded-full text-xs font-sans font-semibold transition ${
              isLoopingSec
                ? "bg-blue-600 text-white shadow-sm"
                : "bg-slate-100 hover:bg-blue-50 text-slate-600 hover:text-blue-600"
            }">
              ∞ ${isLoopingSec ? "Loop activo" : "Loop sección"}
            </button>
          </div>
          ${rowsHtml.join("")}
        </div>`;
      })
      .join("");

    mount.innerHTML = html;
    if (window.ChordDiagrams) window.ChordDiagrams.render(state);
    renderFretboard(state);
  }

  function renderFretboard(state) {
    const grid = $("fretboardGrid");
    const s = state.structured;
    if (!grid || !s) return;

    const capo = Number(state.capo || 0);
    const usedPairs = new Set();
    s.sections.forEach((sec) =>
      sec.bars.forEach((bar) =>
        bar.cols.forEach((col) =>
          col.forEach((val, row) => {
            const m = String(val || "").match(/^(\d+)/);
            if (m) usedPairs.add(`${row}:${parseInt(m[1], 10)}`);
          })
        )
      )
    );

    let html = `<div class="min-w-[720px] select-none">`;
    // Cabecera de trastes
    html += `<div class="grid" style="grid-template-columns: 34px repeat(${
      MAX_FRET + 1
    }, minmax(40px, 1fr));"><div></div>`;
    for (let f = 0; f <= MAX_FRET; f++) {
      const isCapo = capo > 0 && f === capo;
      html += `<div class="text-center text-[11px] pb-1 font-bold ${
        isCapo ? "text-blue-700" : INLAYS.has(f) ? "text-slate-700" : "text-slate-400"
      }">${f}${isCapo ? " (C)" : ""}</div>`;
    }
    html += `</div>`;

    // 6 cuerdas
    s.open_midis.forEach((openM, r) => {
      html += `<div class="grid items-center relative" style="grid-template-columns: 34px repeat(${
        MAX_FRET + 1
      }, minmax(40px, 1fr));">`;
      html += `<div class="text-xs font-bold text-slate-700 text-center tab-grid-font">${escapeHtml(
        s.string_labels[r]
      )}</div>`;
      for (let f = 0; f <= MAX_FRET; f++) {
        const midi = openM + f;
        const noteName = window.GuitarAudio.midiToName(midi);
        const isUsed = usedPairs.has(`${r}:${f}`);
        const wireCls = f === 0 ? "fret-nut" : "fret-wire";
        const capoCls = capo > 0 && f === capo ? "fret-capo" : "";
        html += `<button onclick="clickFret(${r}, ${f})" class="h-7 flex items-center justify-center relative ${wireCls} ${capoCls} hover:bg-blue-200/60 transition" title="Cuerda ${
          r + 1
        } · Traste ${f} (${noteName})">
          <span class="absolute left-0 right-0 top-1/2 h-[1px] bg-blue-300/80 pointer-events-none"></span>
          <span class="relative z-10 text-[10px] font-semibold px-1.5 py-0.5 rounded-full transition ${
            isUsed
              ? "bg-blue-600 text-white shadow-sm"
              : "text-slate-600 hover:bg-white/90"
          }">${noteName}</span>
        </button>`;
      }
      html += `</div>`;
    });

    // Inlays guía (3, 5, 7, 9, 12, 15)
    html += `<div class="grid pt-1" style="grid-template-columns: 34px repeat(${
      MAX_FRET + 1
    }, minmax(40px, 1fr));"><div></div>`;
    for (let f = 0; f <= MAX_FRET; f++) {
      const dots = f === 12 ? "••" : INLAYS.has(f) ? "•" : "";
      html += `<div class="text-center text-xs leading-none text-blue-400 font-bold">${dots}</div>`;
    }
    html += `</div></div>`;

    grid.innerHTML = html;
  }

  function stopPlayback(state) {
    state.isPlaying = false;
    clearInterval(state.playTimer);
    state.playCursor = null;
    if ($("playBtn")) $("playBtn").textContent = "▶ Play (Space)";
    render(state);
  }

  function stepPlayback(state) {
    const s = state.structured;
    if (!s || !s.sections.length) return stopPlayback(state);

    let { sec, bar, col } = state.playCursor;
    const curCol = s.sections[sec].bars[bar].cols[col];
    window.GuitarAudio.playColumn(curCol, s.open_midis);

    col += 1;
    if (col >= s.sections[sec].bars[bar].cols.length) {
      col = 0;
      bar += 1;
      if (bar >= s.sections[sec].bars.length) {
        bar = 0;
        if (state.loopSectionIdx !== sec) {
          sec += 1;
          if (sec >= s.sections.length) {
            if (state.loopAll) sec = 0;
            else return stopPlayback(state);
          }
        }
      }
    }
    state.playCursor = { sec, bar, col };
    render(state);
  }

  function togglePlayback(state) {
    if (state.isPlaying) return stopPlayback(state);
    if (!state.structured || !state.structured.sections.length) return;
    state.isPlaying = true;
    const startSec = state.loopSectionIdx !== null ? state.loopSectionIdx : state.sel.sec;
    const startBar = state.loopSectionIdx !== null ? 0 : state.sel.bar;
    const startCol = state.loopSectionIdx !== null ? 0 : state.sel.col;
    state.playCursor = { sec: startSec, bar: startBar, col: startCol };
    if ($("playBtn")) $("playBtn").textContent = "❚❚ Pausa (Space)";
    const msPerSlot = 60000 / Math.max(40, state.playBpm) / 4;
    stepPlayback(state);
    state.playTimer = setInterval(() => stepPlayback(state), msPerSlot);
  }

  function moveSelection(state, dCol, dRow) {
    const s = state.structured;
    if (!s || !s.sections.length) return;
    let { sec, bar, col, row } = state.sel;
    row = Math.max(0, Math.min(5, row + dRow));
    col += dCol;
    if (col < 0) {
      if (bar > 0) {
        bar -= 1;
        col = s.sections[sec].bars[bar].cols.length - 1;
      } else if (sec > 0) {
        sec -= 1;
        bar = s.sections[sec].bars.length - 1;
        col = s.sections[sec].bars[bar].cols.length - 1;
      } else {
        col = 0;
      }
    } else if (col >= s.sections[sec].bars[bar].cols.length) {
      if (bar + 1 < s.sections[sec].bars.length) {
        bar += 1;
        col = 0;
      } else if (sec + 1 < s.sections.length) {
        sec += 1;
        bar = 0;
        col = 0;
      } else {
        col = s.sections[sec].bars[bar].cols.length - 1;
      }
    }
    state.sel = { sec, bar, col, row };
    render(state);
  }

  function bindEvents(state) {
    window.clickFret = (row, fret) => {
      if (!state.structured) return;
      pushUndo(state);
      const { sec, bar, col } = state.sel;
      state.sel.row = row;
      state.structured.sections[sec].bars[bar].cols[col][row] = String(fret);
      window.GuitarAudio.pluck(state.structured.open_midis[row] + fret);
      render(state);
    };

    window.insertSymbol = (sym) => {
      if (!state.structured) return;
      pushUndo(state);
      const { sec, bar, col, row } = state.sel;
      state.structured.sections[sec].bars[bar].cols[col][row] = sym;
      render(state);
    };

    window.clearCurrentCell = () => {
      if (!state.structured) return;
      pushUndo(state);
      const { sec, bar, col, row } = state.sel;
      state.structured.sections[sec].bars[bar].cols[col][row] = "";
      render(state);
    };

    window.moveSelection = (dCol, dRow) => moveSelection(state, dCol, dRow);

    window.toggleSectionLoop = (si) => {
      state.loopSectionIdx = state.loopSectionIdx === si ? null : si;
      render(state);
      if (state.loopSectionIdx !== null && !state.isPlaying) togglePlayback(state);
    };

    $("tabEditor").onclick = (e) => {
      const cell = e.target.closest(".tab-cell");
      if (!cell || !state.structured) return;
      state.sel = {
        sec: Number(cell.dataset.s),
        bar: Number(cell.dataset.b),
        col: Number(cell.dataset.c),
        row: Number(cell.dataset.r),
      };
      $("tabEditor").focus();
      render(state);
      const val =
        state.structured.sections[state.sel.sec].bars[state.sel.bar].cols[state.sel.col][
          state.sel.row
        ];
      if (val && /^\d+/.test(val)) {
        window.GuitarAudio.pluck(
          state.structured.open_midis[state.sel.row] + parseInt(val, 10)
        );
      }
    };

    document.addEventListener("keydown", (e) => {
      if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)) return;
      if (!state.structured || !state.structured.sections.length) return;

      if (e.code === "Space") {
        e.preventDefault();
        togglePlayback(state);
        return;
      }
      if (e.key.toLowerCase() === "l" && !e.metaKey && !e.ctrlKey) {
        e.preventDefault();
        $("loopBtn").click();
        return;
      }
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        undo(state);
        return;
      }

      const { sec, bar, col, row } = state.sel;
      const curCol = state.structured.sections[sec].bars[bar].cols[col];

      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "c") {
        e.preventDefault();
        state.clipboardCol = [...curCol];
        return;
      }
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "v" && state.clipboardCol) {
        e.preventDefault();
        pushUndo(state);
        state.structured.sections[sec].bars[bar].cols[col] = [...state.clipboardCol];
        render(state);
        return;
      }

      if (e.key === "ArrowLeft") return e.preventDefault(), moveSelection(state, -1, 0);
      if (e.key === "ArrowRight") return e.preventDefault(), moveSelection(state, 1, 0);
      if (e.key === "ArrowUp") return e.preventDefault(), moveSelection(state, 0, -1);
      if (e.key === "ArrowDown") return e.preventDefault(), moveSelection(state, 0, 1);

      if (e.key === "Backspace" || e.key === "Delete") {
        e.preventDefault();
        pushUndo(state);
        if (e.shiftKey) state.structured.sections[sec].bars[bar].cols[col] = ["", "", "", "", "", ""];
        else curCol[row] = "";
        render(state);
        return;
      }

      if (/^[0-9]$/.test(e.key)) {
        e.preventDefault();
        pushUndo(state);
        const now = Date.now();
        const prev = curCol[row];
        if (
          now - state.lastDigitTime < 700 &&
          /^[12]$/.test(prev) &&
          parseInt(prev + e.key, 10) <= 24
        ) {
          curCol[row] = prev + e.key;
        } else {
          curCol[row] = e.key;
        }
        state.lastDigitTime = now;
        window.GuitarAudio.pluck(
          state.structured.open_midis[row] + parseInt(curCol[row], 10)
        );
        render(state);
        return;
      }

      if (["x", "h", "p", "/", "\\", "~", "b"].includes(e.key.toLowerCase())) {
        e.preventDefault();
        pushUndo(state);
        curCol[row] = e.key.toLowerCase();
        render(state);
      }
    });
  }

  window.TabEditor = {
    render,
    exportAscii,
    togglePlayback,
    stopPlayback,
    undo,
    bindEvents,
  };
})();