// frontend/js/chords_ui.js
(() => {
  // Posiciones de respaldo [6ta, 5ta, 4ta, 3ra, 2da, 1ra] (null = x, 0 = al aire)
  const PRESETS = {
    dadgad: {
      D: [0, 0, 0, 11, 0, 0],
      D5: [0, 0, 0, 2, 0, 0],
      A: [7, null, 0, 6, 0, 0],
      A7: [7, null, 0, 6, 0, 0],
      Aadd11: [7, null, 0, 6, 0, 0],
      Asus2: [7, null, 0, 6, 0, 0],
      Bm: [9, null, 0, 7, 0, 0],
      Bm7: [9, null, 0, 7, 0, 0],
      G: [5, null, 0, 4, 0, 0],
      Gadd9: [5, null, 0, 4, 0, 0],
      Em: [2, null, 2, 0, 0, 0],
      E: [2, null, 2, 0, 0, 0],
      Em7add11: [2, null, 2, 0, 0, 0],
      "D/C#": [11, null, 0, 11, 0, 0],
      "C#": [11, null, 0, 11, 0, 0],
      "C#m": [11, null, 0, 11, 0, 0],
    },
    standard: {
      C: [null, 3, 2, 0, 1, 0],
      D: [null, null, 0, 2, 3, 2],
      Dm: [null, null, 0, 2, 3, 1],
      E: [0, 2, 2, 1, 0, 0],
      Em: [0, 2, 2, 0, 0, 0],
      F: [1, 3, 3, 2, 1, 1],
      G: [3, 2, 0, 0, 0, 3],
      A: [null, 0, 2, 2, 2, 0],
      Am: [null, 0, 2, 2, 1, 0],
      Am7: [null, 0, 2, 0, 1, 0],
      Bm: [null, 2, 4, 4, 3, 2],
      Bm7: [null, 2, 0, 2, 0, 2],
    },
    drop_d: {
      D: [0, 0, 0, 2, 3, 2],
      G: [5, 5, 0, 0, 3, 3],
      A: [null, 0, 2, 2, 2, 0],
      Bm: [9, 9, 9, 7, 7, 7],
      Em: [2, 2, 2, 0, 0, 0],
    },
  };

  function inferVoicingsFromTab(state) {
    const s = state.structured;
    if (!s || !s.sections) return [];

    const tuningKey = document.getElementById("tuningSelect")?.value || "standard";
    const tuningPresets = PRESETS[tuningKey] || PRESETS.standard;
    const seenOrder = [];
    // counts[chord][stringIdx_6_to_1][fret] = freq
    const counts = {};

    let currentChord = null;
    s.sections.forEach((sec) => {
      sec.bars.forEach((bar) => {
        bar.cols.forEach((col, ci) => {
          if (bar.chords[ci]) {
            currentChord = bar.chords[ci].trim();
            if (currentChord && !counts[currentChord]) {
              counts[currentChord] = Array.from({ length: 6 }, () => ({}));
              seenOrder.push(currentChord);
            }
          }
          if (!currentChord) return;
          for (let row = 0; row < 6; row++) {
            const m = String(col[row] || "").match(/^(\d+)/);
            if (m) {
              const fret = parseInt(m[1], 10);
              const sIdx = 5 - row; // 0 = 6ta (izquierda), 5 = 1ra (derecha)
              counts[currentChord][sIdx][fret] =
                (counts[currentChord][sIdx][fret] || 0) + 1;
            }
          }
        });
      });
    });

    return seenOrder.slice(0, 10).map((name) => {
      if (tuningPresets[name]) {
        return { name, frets: tuningPresets[name] };
      }
      const frets = counts[name].map((freqMap) => {
        const entries = Object.entries(freqMap);
        if (!entries.length) return null;
        entries.sort((a, b) => b[1] - a[1]);
        return parseInt(entries[0][0], 10);
      });
      return { name, frets };
    });
  }

  function buildChordSvg(name, frets) {
    const nonZero = frets.filter((f) => typeof f === "number" && f > 0);
    const minFret = nonZero.length ? Math.min(...nonZero) : 1;
    const maxFret = nonZero.length ? Math.max(...nonZero) : 4;
    const baseFret = maxFret <= 4 ? 1 : minFret;
    const numFrets = 4;

    const x0 = 18;
    const y0 = 18;
    const dx = 10;
    const dy = 13;
    const w = dx * 5;
    const h = dy * numFrets;

    let svg = `<svg width="78" height="78" viewBox="0 0 78 78" class="mx-auto">`;

    // Cejuela o número de traste base
    if (baseFret === 1) {
      svg += `<line x1="${x0}" y1="${y0}" x2="${x0 + w}" y2="${y0}" stroke="#0f172a" stroke-width="3"/>`;
    } else {
      svg += `<line x1="${x0}" y1="${y0}" x2="${x0 + w}" y2="${y0}" stroke="#64748b" stroke-width="1.2"/>`;
      svg += `<text x="${x0 - 4}" y="${y0 + dy * 0.72}" text-anchor="end" font-size="9" font-weight="700" fill="#334155">${baseFret}</text>`;
    }

    // Trastes horizontales
    for (let f = 1; f <= numFrets; f++) {
      const y = y0 + f * dy;
      svg += `<line x1="${x0}" y1="${y}" x2="${x0 + w}" y2="${y}" stroke="#cbd5e1" stroke-width="1"/>`;
    }

    // Cuerdas verticales + marcas o / x + puntos
    for (let i = 0; i < 6; i++) {
      const x = x0 + i * dx;
      svg += `<line x1="${x}" y1="${y0}" x2="${x}" y2="${y0 + h}" stroke="#64748b" stroke-width="${
        i === 0 ? 1.4 : 1
      }"/>`;
      const f = frets[i];
      if (f === null || f === undefined) {
        svg += `<text x="${x}" y="${y0 - 5}" text-anchor="middle" font-size="9" fill="#94a3b8" font-weight="700">×</text>`;
      } else if (f === 0) {
        svg += `<circle cx="${x}" cy="${y0 - 8}" r="2.6" fill="none" stroke="#334155" stroke-width="1.2"/>`;
      } else {
        const rel = f - baseFret + 1;
        if (rel >= 1 && rel <= numFrets) {
          const cy = y0 + (rel - 0.5) * dy;
          svg += `<circle cx="${x}" cy="${cy}" r="3.4" fill="#0f172a"/>`;
        }
      }
    }

    svg += `</svg>`;
    return svg;
  }

  function strumChord(frets, openMidis) {
    if (!openMidis || !window.GuitarAudio) return;
    let idx = 0;
    frets.forEach((f, sIdx) => {
      if (typeof f === "number") {
        const row = 5 - sIdx; // convertir 6ta..1ra -> índice open_midis
        window.GuitarAudio.pluck(openMidis[row] + f, idx * 0.032);
        idx++;
      }
    });
  }

  function render(state) {
    const bar = document.getElementById("chordDiagramsBar");
    const list = document.getElementById("chordDiagramsList");
    if (!bar || !list) return;

    const chords = inferVoicingsFromTab(state);
    if (!chords.length) {
      bar.classList.add("hidden");
      return;
    }

    bar.classList.remove("hidden");
    list.innerHTML = "";
    chords.forEach((ch) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className =
        "flex flex-col items-center px-2 py-1.5 rounded-xl border border-slate-200 bg-slate-50/70 hover:bg-blue-50 hover:border-blue-400 transition cursor-pointer";
      btn.title = `Escuchar ${ch.name}`;
      btn.innerHTML = `<span class="text-xs font-bold text-slate-800 mb-0.5">${ch.name}</span>${buildChordSvg(
        ch.name,
        ch.frets
      )}`;
      btn.onclick = () => strumChord(ch.frets, state.structured.open_midis);
      list.appendChild(btn);
    });
  }

  window.ChordDiagrams = { render };
})();