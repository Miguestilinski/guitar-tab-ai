// frontend/js/audio.js
(() => {
  const SAMPLES_BASE =
    "https://cdn.jsdelivr.net/gh/nbrosowsky/tonejs-instruments@master/samples/";
  const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
  const LABELS = {
    "guitar-acoustic": "Acústica",
    "guitar-electric": "Eléctrica",
    "guitar-nylon": "Nylon",
  };

  const cache = {};
  let activeKey = "guitar-acoustic";
  let activeSampler = null;
  let masterVol = null;
  let fallbackCtx = null;

  function setStatus(text) {
    const el = document.getElementById("soundStatus");
    if (el) el.textContent = text;
  }

  function midiToName(midi) {
    const octave = Math.floor(midi / 12) - 1;
    return `${NOTE_NAMES[((midi % 12) + 12) % 12]}${octave}`;
  }

  function buildSampleUrls(instKey) {
    const rawMap = window.SampleLibrary && window.SampleLibrary[instKey];
    if (!rawMap) return null;
    const entries = Object.entries(rawMap).filter(([, v]) => typeof v === "string");
    // Cargar ~1 de cada 2 muestras si hay muchas: carga rápido y Tone.Sampler interpola limpio
    const step = entries.length > 20 ? 2 : 1;
    const urls = {};
    entries.forEach(([note, file], idx) => {
      if (idx % step !== 0 && idx !== entries.length - 1) return;
      let clean = file
        .replace(/\.\[ext\]$/i, ".mp3")
        .replace(/\.\[mp3\|ogg\]$/i, ".mp3");
      if (!clean.endsWith(".mp3")) clean += ".mp3";
      urls[note] = clean;
    });
    return urls;
  }

  async function init(instKey = activeKey) {
    activeKey = instKey;
    const label = LABELS[instKey] || instKey;

    if (cache[instKey]) {
      activeSampler = cache[instKey];
      setStatus(`${label} lista`);
      return activeSampler;
    }

    if (typeof Tone === "undefined") {
      setStatus("Modo synth (offline)");
      return null;
    }

    if (!masterVol) {
      const slider = document.getElementById("volumeSlider");
      const initDb = slider ? parseFloat(slider.value) : -2;
      masterVol = new Tone.Volume(initDb).toDestination();
    }

    const urls = buildSampleUrls(instKey);
    if (!urls || !Object.keys(urls).length) {
      setStatus("Modo synth (fallback)");
      return null;
    }

    setStatus(`Cargando ${label}...`);

    return new Promise((resolve) => {
      const sampler = new Tone.Sampler({
        urls,
        baseUrl: `${SAMPLES_BASE}${instKey}/`,
        release: instKey === "guitar-electric" ? 1.2 : 2.0,
        onload: () => {
          cache[instKey] = sampler;
          if (activeKey === instKey) activeSampler = sampler;
          setStatus(`${label} lista`);
          resolve(sampler);
        },
        onerror: () => {
          setStatus("Modo synth (fallback)");
          resolve(null);
        },
      }).connect(masterVol);
    });
  }

  function setVolume(db) {
    if (masterVol) masterVol.volume.value = parseFloat(db);
  }

  async function pluck(midiNote, offsetSec = 0) {
    if (typeof Tone !== "undefined") {
      if (Tone.context.state !== "running") {
        try {
          await Tone.start();
        } catch {}
      }
      if (activeSampler && activeSampler.loaded) {
        const noteName = midiToName(midiNote);
        const t = Tone.now() + Math.max(0, offsetSec);
        const dur = activeKey === "guitar-electric" ? 1.1 : 1.6;
        activeSampler.triggerAttackRelease(noteName, dur, t, 0.85);
        return;
      }
    }

    // Fallback WebAudio suave si todavía está cargando o sin conexión
    if (!fallbackCtx) {
      fallbackCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    if (fallbackCtx.state === "suspended") fallbackCtx.resume();
    const now = fallbackCtx.currentTime + Math.max(0, offsetSec);
    const freq = 440 * Math.pow(2, (midiNote - 69) / 12);
    const osc = fallbackCtx.createOscillator();
    const filter = fallbackCtx.createBiquadFilter();
    const gain = fallbackCtx.createGain();

    osc.type = "triangle";
    osc.frequency.setValueAtTime(freq, now);
    filter.type = "lowpass";
    filter.frequency.setValueAtTime(2200, now);
    filter.frequency.exponentialRampToValueAtTime(420, now + 0.9);
    gain.gain.setValueAtTime(0.001, now);
    gain.gain.linearRampToValueAtTime(0.22, now + 0.01);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 1.0);

    osc.connect(filter);
    filter.connect(gain);
    gain.connect(fallbackCtx.destination);
    osc.start(now);
    osc.stop(now + 1.05);
  }

  function playColumn(colVals, openMidis) {
    if (!colVals || !openMidis) return;
    let strumIdx = 0;
    // Pequeño arpegiado de 8ms cuando suenan varias cuerdas a la vez (más natural)
    for (let row = 5; row >= 0; row--) {
      const m = String(colVals[row] || "").match(/^(\d+)/);
      if (m) {
        pluck(openMidis[row] + parseInt(m[1], 10), strumIdx * 0.008);
        strumIdx++;
      }
    }
  }

  window.GuitarAudio = { init, setVolume, pluck, playColumn, midiToName };
})();