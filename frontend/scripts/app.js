// frontend/js/app.js
(() => {
  const $ = (id) => document.getElementById(id);
  const isExternalHost =
    location.hostname.endsWith("vercel.app") || location.protocol === "file:";
  const savedBase = localStorage.getItem("gt_api_base");

  const state = {
    apiBase: savedBase ? savedBase : isExternalHost ? "http://localhost:8000" : "",
    selectedFile: null,
    currentSlug: null,
    currentTab: "",
    currentAlphatex: "",
    transpose: 0,
    capo: 0,
    pollTimer: null,
    structured: null,
    sel: { sec: 0, bar: 0, col: 0, row: 0 },
    undoStack: [],
    clipboardCol: null,
    lastDigitTime: 0,
    isPlaying: false,
    loopAll: false,
    loopSectionIdx: null,
    playBpm: 94,
    playTimer: null,
    playCursor: null,
  };

  $("apiUrlInput").value = state.apiBase || location.origin;

  function api(path) {
    return `${state.apiBase.replace(/\/$/, "")}${path}`;
  }

  function fmtSec(s) {
    s = Math.max(0, Math.round(s || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return m > 0 ? `${m}m ${r}s` : `${r}s`;
  }

  async function checkHealth() {
    try {
      const res = await fetch(api("/api/health"));
      if (!res.ok) throw new Error();
      $("connDot").className = "w-2.5 h-2.5 rounded-full bg-emerald-400";
      loadSongs();
    } catch {
      $("connDot").className = "w-2.5 h-2.5 rounded-full bg-rose-500";
      $("songsList").innerHTML = `<p class="text-xs text-rose-400">Sin conexión con el backend. Verifica que <code>server.py</code> esté corriendo y la URL arriba.</p>`;
    }
  }

  async function loadSongs() {
    try {
      const res = await fetch(api("/api/songs"));
      const { songs } = await res.json();
      if (!songs.length) {
        $("songsList").innerHTML = `<p class="text-xs text-slate-500">Todavía no hay canciones procesadas.</p>`;
        return;
      }
      $("songsList").innerHTML = songs
        .map(
          (s) => `
        <button
          onclick="openSong('${s.slug}')"
          class="w-full text-left p-3 rounded-xl border transition ${
            state.currentSlug === s.slug
              ? "bg-sky-500/15 border-sky-500/50"
              : "bg-slate-950/70 border-slate-800 hover:border-slate-700"
          }"
        >
          <div class="font-medium text-slate-100 truncate">${s.title}</div>
          <div class="text-xs text-slate-400 mt-0.5">${s.bpm} BPM · ${s.notes_count} notas · ${s.chords_count} acordes</div>
        </button>`
        )
        .join("");
    } catch (e) {
      console.error(e);
    }
  }

  async function openSong(slug) {
    state.currentSlug = slug;
    state.transpose = 0;
    state.capo = 0;
    $("trValue").textContent = "0";
    $("capoValue").textContent = "0";
    $("tuningSelect").value = "standard";
    $("modeSelect").value = "redesign";
    $("voicingSelect").value = "open";
    loadSongs();
    await fetchRetab();
  }
  window.openSong = openSong;

  async function fetchRetab() {
    if (!state.currentSlug) return;
    window.TabEditor.stopPlayback(state);
    const body = {
      transpose: state.transpose,
      tuning: $("tuningSelect").value,
      capo: state.capo,
      mode: $("modeSelect").value,
      voicing: $("voicingSelect").value,
      min_velocity: parseFloat($("cleanSelect").value),
    };
    const res = await fetch(api(`/api/songs/${state.currentSlug}/retab`), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) return alert(data.detail || "Error al calcular tablatura");

    state.currentTab = data.ascii_tab;
    state.currentAlphatex = data.alphatex;
    state.structured = data.structured;
    state.playBpm = data.bpm || 94;
    state.sel = { sec: 0, bar: 0, col: 0, row: 0 };
    state.undoStack = [];
    state.loopSectionIdx = null;

    $("bpmDisplay").textContent = state.playBpm;
    $("songTitle").textContent = data.title;
    $("songMeta").textContent = `${data.bpm} BPM · Afinación: ${data.tuning_labels.join(" ")} · Transposición: ${
      body.transpose >= 0 ? "+" : ""
    }${body.transpose} st · Capo: ${body.capo}`;

    window.TabEditor.render(state);

    if (data.meta && data.meta.note) {
      $("strategyBanner").textContent = data.meta.note;
      $("strategyBanner").classList.remove("hidden");
    }
    $("copyTabBtn").disabled = false;
    $("dlTxtBtn").disabled = false;
    $("dlAtexBtn").disabled = false;
  }

  function updateStepList(stageIndex) {
    document.querySelectorAll("#stepList li").forEach((li) => {
      const n = Number(li.dataset.step);
      if (n < stageIndex) li.className = "text-emerald-400";
      else if (n === stageIndex) li.className = "text-sky-400 font-semibold";
      else li.className = "text-slate-500";
    });
  }

  async function pollJob(jobId) {
    const res = await fetch(api(`/api/jobs/${jobId}`));
    const job = await res.json();
    $("stageText").textContent = job.stage || "Procesando...";
    $("pctText").textContent = `${job.progress}%`;
    $("progressBar").style.width = `${Math.max(2, job.progress)}%`;
    $("elapsedText").textContent = fmtSec(job.elapsed_s);
    $("etaText").textContent = job.status === "completed" ? "0s" : fmtSec(job.eta_s);
    updateStepList(job.status === "completed" ? 6 : job.stage_index || 0);
    $("liveLogBox").textContent = (job.recent_logs || []).slice(-6).join("\n");
    $("liveLogBox").scrollTop = $("liveLogBox").scrollHeight;

    if (job.status === "completed") {
      clearInterval(state.pollTimer);
      $("analyzeBtn").disabled = false;
      await loadSongs();
      if (job.slug) await openSong(job.slug);
    } else if (job.status === "error") {
      clearInterval(state.pollTimer);
      $("analyzeBtn").disabled = false;
      $("stageText").textContent = `Error: ${job.error}`;
      $("stageText").className = "font-medium text-rose-400";
    }
  }

  function downloadText(content, filename) {
    const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    a.click();
  }

  // Eventos UI
  $("saveApiBtn").onclick = () => {
    state.apiBase = $("apiUrlInput").value.trim().replace(/\/$/, "");
    localStorage.setItem("gt_api_base", state.apiBase);
    checkHealth();
  };

  $("audioInput").onchange = (e) => {
    state.selectedFile = e.target.files[0] || null;
    if (state.selectedFile) {
      $("fileLabel").textContent = state.selectedFile.name;
      $("analyzeBtn").disabled = false;
    }
  };

  const dz = $("dropZone");
  dz.ondragover = (e) => {
    e.preventDefault();
    dz.classList.add("border-sky-500");
  };
  dz.ondragleave = () => dz.classList.remove("border-sky-500");
  dz.ondrop = (e) => {
    e.preventDefault();
    dz.classList.remove("border-sky-500");
    if (e.dataTransfer.files[0]) {
      state.selectedFile = e.dataTransfer.files[0];
      $("fileLabel").textContent = state.selectedFile.name;
      $("analyzeBtn").disabled = false;
    }
  };

  $("analyzeBtn").onclick = async () => {
    if (!state.selectedFile) return;
    $("analyzeBtn").disabled = true;
    $("progressCard").classList.remove("hidden");
    $("stageText").className = "font-medium text-sky-400";
    $("stageText").textContent = "Subiendo audio...";
    $("progressBar").style.width = "2%";

    const fd = new FormData();
    fd.append("file", state.selectedFile);
    fd.append("separator", $("separatorSelect").value);
    fd.append("keep_stems", $("keepStemsCheck").checked ? "true" : "false");

    try {
      const res = await fetch(api("/api/analyze"), { method: "POST", body: fd });
      const { job_id } = await res.json();
      clearInterval(state.pollTimer);
      state.pollTimer = setInterval(() => pollJob(job_id), 1200);
      pollJob(job_id);
    } catch {
      $("stageText").textContent = "Error al conectar con el backend";
      $("analyzeBtn").disabled = false;
    }
  };

  $("trMinus").onclick = () => {
    state.transpose = Math.max(-12, state.transpose - 1);
    $("trValue").textContent = state.transpose > 0 ? `+${state.transpose}` : state.transpose;
    fetchRetab();
  };
  $("trPlus").onclick = () => {
    state.transpose = Math.min(12, state.transpose + 1);
    $("trValue").textContent = state.transpose > 0 ? `+${state.transpose}` : state.transpose;
    fetchRetab();
  };
  $("capoMinus").onclick = () => {
    state.capo = Math.max(0, state.capo - 1);
    $("capoValue").textContent = state.capo;
    fetchRetab();
  };
  $("capoPlus").onclick = () => {
    state.capo = Math.min(12, state.capo + 1);
    $("capoValue").textContent = state.capo;
    fetchRetab();
  };

  $("tuningSelect").onchange = fetchRetab;
  $("modeSelect").onchange = fetchRetab;
  $("voicingSelect").onchange = fetchRetab;
  $("cleanSelect").onchange = fetchRetab;
  $("refreshSongsBtn").onclick = loadSongs;

  // Controles de audio y reproducción
  $("playBtn").onclick = () => window.TabEditor.togglePlayback(state);
  $("stopBtn").onclick = () => window.TabEditor.stopPlayback(state);
  $("undoBtn").onclick = () => window.TabEditor.undo(state);
  $("toggleFretboardBtn").onclick = () => $("fretboardPanel").classList.toggle("hidden");

  $("instrumentSelect").onchange = (e) => window.GuitarAudio.init(e.target.value);
  $("volumeSlider").oninput = (e) => window.GuitarAudio.setVolume(e.target.value);

  $("loopBtn").onclick = () => {
    state.loopAll = !state.loopAll;
    $("loopBtn").textContent = `∞ Loop: ${state.loopAll ? "ON" : "OFF"} (L)`;
    $("loopBtn").className = state.loopAll
      ? "px-3 py-1.5 rounded-lg bg-blue-600 text-white text-sm font-semibold shadow-sm transition"
      : "px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-sm font-medium transition";
  };

  $("bpmMinus").onclick = () => {
    state.playBpm = Math.max(40, state.playBpm - 5);
    $("bpmDisplay").textContent = state.playBpm;
    if (state.isPlaying) {
      window.TabEditor.togglePlayback(state);
      window.TabEditor.togglePlayback(state);
    }
  };
  $("bpmPlus").onclick = () => {
    state.playBpm = Math.min(220, state.playBpm + 5);
    $("bpmDisplay").textContent = state.playBpm;
    if (state.isPlaying) {
      window.TabEditor.togglePlayback(state);
      window.TabEditor.togglePlayback(state);
    }
  };

  $("copyTabBtn").onclick = async () => {
    await navigator.clipboard.writeText(window.TabEditor.exportAscii(state));
    $("copyTabBtn").textContent = "¡Copiado!";
    setTimeout(() => ($("copyTabBtn").textContent = "Copiar Tab"), 1500);
  };
  $("dlTxtBtn").onclick = () =>
    downloadText(window.TabEditor.exportAscii(state), `${state.currentSlug}_tab.txt`);
  $("dlAtexBtn").onclick = () =>
    downloadText(state.currentAlphatex, `${state.currentSlug}.alphatex`);

  // Modal de Logs
  async function loadLogs() {
    $("downloadLogsLink").href = api("/api/logs/download");
    const res = await fetch(api("/api/logs/tail?lines=120"));
    $("logsContent").textContent = await res.text();
    $("logsContent").scrollTop = $("logsContent").scrollHeight;
  }
  $("openLogsBtn").onclick = () => {
    $("logsModal").classList.remove("hidden");
    loadLogs();
  };
  $("closeLogsBtn").onclick = () => $("logsModal").classList.add("hidden");
  $("refreshLogsBtn").onclick = loadLogs;

  // Inicialización (el audio se precarga en el primer clic o tecla para cumplir autoplay de Chrome)
  window.TabEditor.bindEvents(state);
  const bootAudioOnce = () => {
    window.GuitarAudio.init($("instrumentSelect")?.value || "guitar-acoustic");
    window.removeEventListener("pointerdown", bootAudioOnce);
    window.removeEventListener("keydown", bootAudioOnce);
  };
  window.addEventListener("pointerdown", bootAudioOnce, { once: true });
  window.addEventListener("keydown", bootAudioOnce, { once: true });
  checkHealth();
})();