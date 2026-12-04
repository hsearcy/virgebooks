// VirgeBooks front-end: a library of stories + a one-page-at-a-time book reader.

const $ = (sel) => document.querySelector(sel);

const views = { library: $("#library"), reader: $("#reader") };
function show(name) {
  for (const [key, el] of Object.entries(views)) el.classList.toggle("hidden", key !== name);
}

// ---------- Library ----------

async function loadShelf() {
  const shelf = $("#shelf");
  let stories = [];
  try {
    stories = await (await fetch("/api/stories")).json();
  } catch (e) {
    stories = [];
  }
  shelf.innerHTML = "";
  if (!stories.length) {
    shelf.innerHTML = '<p class="empty">No stories yet. Make your first one above!</p>';
    return;
  }
  for (const s of stories) {
    const card = document.createElement("button");
    card.className = "book-card";
    const cover = s.cover
      ? `<img class="cover" src="/stories/${s.id}/${s.cover}" alt="">`
      : `<div class="cover placeholder">📖</div>`;
    card.innerHTML = `${cover}<div class="name">${escapeHtml(s.title)}</div>`;
    card.addEventListener("click", () => openBook(s.id));
    shelf.appendChild(card);
  }
}

function escapeHtml(str) {
  const d = document.createElement("div");
  d.textContent = str || "";
  return d.innerHTML;
}

// ---------- Generate a new story ----------

const overlay = $("#overlay");
const overlayMsg = $("#overlay-msg");
const progressWrap = $("#progress-wrap");
const progressBar = $("#progress-bar");

const LEVEL_STORAGE_KEY = "virgebooks.readingLevel";

function readSavedLevel() {
  try {
    return window.localStorage.getItem(LEVEL_STORAGE_KEY) || "";
  } catch (e) {
    return "";
  }
}

function saveSelectedLevel(levelId) {
  if (!levelId) return;
  try {
    window.localStorage.setItem(LEVEL_STORAGE_KEY, levelId);
  } catch (e) {
    // Ignore storage errors (e.g. private browsing restrictions).
  }
}

$("#generate-btn").addEventListener("click", generate);
$("#level").addEventListener("change", (e) => saveSelectedLevel(e.target.value));

// Populate the reading-level dropdown from the server (single source of truth),
// defaulting to the last level chosen on this browser if still valid.
async function loadLevels() {
  const sel = $("#level");
  try {
    const { default: def, levels } = await (await fetch("/api/levels")).json();
    const saved = readSavedLevel();
    const initial = levels.some((lvl) => lvl.id === saved) ? saved : def;
    sel.innerHTML = "";
    for (const lvl of levels) {
      const opt = document.createElement("option");
      opt.value = lvl.id;
      opt.textContent = lvl.label;
      if (lvl.id === initial) opt.selected = true;
      sel.appendChild(opt);
    }
  } catch (e) {
    // Leave the dropdown empty; the server defaults the level when none is sent.
  }
}

async function generate() {
  const instructions = $("#instructions").value;
  const pages = parseInt($("#page-count").value, 10);
  const level = $("#level").value;
  saveSelectedLevel(level);
  $("#generate-btn").disabled = true;
  overlay.classList.remove("hidden");
  overlayMsg.textContent = "Getting ready...";
  progressWrap.classList.add("hidden");
  progressBar.style.width = "0%";

  try {
    const res = await fetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instructions, pages, level }),
    });
    const { job_id } = await res.json();
    await pollJob(job_id);
  } catch (e) {
    overlayMsg.textContent = "Something went wrong. Please try again.";
    await wait(2500);
  } finally {
    overlay.classList.add("hidden");
    $("#generate-btn").disabled = false;
  }
}

async function pollJob(jobId) {
  while (true) {
    await wait(1200);
    let job;
    try {
      job = await (await fetch(`/api/jobs/${jobId}`)).json();
    } catch (e) {
      continue;
    }
    overlayMsg.textContent = job.message || "Working...";
    if (job.stage === "drawing" && job.total) {
      progressWrap.classList.remove("hidden");
      const pct = Math.round((100 * (job.done || 0)) / job.total);
      progressBar.style.width = pct + "%";
    }
    if (job.stage === "done") {
      $("#instructions").value = "";
      await loadShelf();
      openBook(job.story_id);
      return;
    }
    if (job.stage === "error") {
      overlayMsg.textContent = job.message || "Something went wrong.";
      await wait(3500);
      return;
    }
  }
}

// ---------- Book reader ----------

let currentStory = null;
let pageIndex = 0;

async function openBook(storyId) {
  try {
    currentStory = await (await fetch(`/api/stories/${storyId}`)).json();
  } catch (e) {
    return;
  }
  const origPages = currentStory.pages || [];
  const coverImage =
    currentStory.cover ||
    (origPages.find((p) => p.image) || {}).image ||
    null;
  currentStory.pages = [
    {
      sentence: currentStory.title || "A Story",
      image: coverImage,
      isCover: true,
    },
    ...origPages,
  ];
  pageIndex = 0;
  buildDots();
  show("reader");
  renderPage();
}

function renderPage() {
  if (!currentStory) return;
  const page = currentStory.pages[pageIndex];
  const pageEl = $("#reader .page");
  if (pageEl) pageEl.classList.toggle("cover-page", Boolean(page.isCover));
  const img = $("#page-image");
  if (page.image) {
    img.src = `/stories/${currentStory.id}/${page.image}`;
    img.style.visibility = "visible";
  } else {
    img.removeAttribute("src");
    img.style.visibility = "hidden";
  }
  $("#next").classList.remove("pulse-ready");
  clearBookCelebration();
  if (companion.active) {
    loadCompanionPage(page.sentence);
  } else {
    $("#page-sentence").classList.remove("companion-active");
    renderSentence($("#page-sentence"), page.sentence);
  }
  $("#prev").disabled = pageIndex === 0;
  $("#next").disabled = pageIndex === currentStory.pages.length - 1;
  document.querySelectorAll(".dot").forEach((d, i) =>
    d.classList.toggle("active", i === pageIndex)
  );
}

// Render a sentence as words of individual letter spans, so each letter can
// grow on hover and selection uses our friendly highlight color.
function renderSentence(el, text) {
  el.textContent = "";
  const words = (text || "").split(" ");
  words.forEach((word, i) => {
    if (i > 0) el.appendChild(document.createTextNode(" "));
    const wordSpan = document.createElement("span");
    wordSpan.className = "word";
    for (const ch of word) {
      const letter = document.createElement("span");
      letter.className = "letter";
      letter.textContent = ch;
      wordSpan.appendChild(letter);
    }
    el.appendChild(wordSpan);
  });
}

function buildDots() {
  const dots = $("#page-dots");
  dots.innerHTML = "";
  currentStory.pages.forEach(() => {
    const d = document.createElement("span");
    d.className = "dot";
    dots.appendChild(d);
  });
}

function turn(delta) {
  const next = pageIndex + delta;
  if (next < 0 || next >= currentStory.pages.length) return;
  pageIndex = next;
  renderPage();
}

$("#next").addEventListener("click", () => turn(1));
$("#prev").addEventListener("click", () => turn(-1));
$("#close-book").addEventListener("click", () => {
  stopCompanion();
  currentStory = null;
  show("library");
});

// Tap left/right half of the picture to turn pages (toddler-friendly).
$("#page-image").parentElement.addEventListener("click", (e) => {
  const rect = e.currentTarget.getBoundingClientRect();
  turn(e.clientX - rect.left < rect.width / 2 ? -1 : 1);
});

document.addEventListener("keydown", (e) => {
  if (views.reader.classList.contains("hidden")) return;
  const tag = (document.activeElement && document.activeElement.tagName) || "";
  if (tag === "INPUT" || tag === "TEXTAREA") return;
  if (e.key === "ArrowRight") turn(1);
  if (e.key === "ArrowLeft") turn(-1);
  if (e.key === "Escape") $("#close-book").click();
  if (companion.active && (e.key === " " || e.key === "Enter")) {
    e.preventDefault();
    parentCompleteActiveWord();
  }
});

// Tap a letter to "stick" it enlarged (handy on touch screens with no hover);
// re-tapping it, or tapping anywhere else, unsticks it.
document.addEventListener("click", (e) => {
  if (companion.active) return;
  const sentence = $("#page-sentence");
  const letter = e.target.closest(".letter");
  const stickThis = letter && sentence.contains(letter) && !letter.classList.contains("stuck");
  sentence.querySelectorAll(".letter.stuck").forEach((l) => l.classList.remove("stuck"));
  if (stickThis) letter.classList.add("stuck");
});

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

// ---------- Local Phonics Reading Companion ----------

const companion = {
  active: false,
  listening: false,
  micPaused: false,
  modelReady: false,
  pageGen: 0,
  words: [],
  activeWordIndex: 0,
  litByWord: {},
  completedWords: new Set(),
  uncertainCount: 0,
  hintedChunkIndex: null,
  autoHintedChunks: new Set(),
  inFlight: false,
  pendingSegments: [],
  // Spoken hint TTS state (ElevenLabs cached on server, with browser fallback)
  voiceEnabled: true,
  explainedBlendOnce: false,
  speakingHint: false,
  hintAudio: null,
  hintStartedAt: 0,
  hintCooldownUntil: 0,
  lastAutoSpokenAt: 0,
  lastProgressAt: 0,
  ttsCache: new Map(),
  // Audio capture state (100% transient in memory; never saved)
  stream: null,
  audioCtx: null,
  processor: null,
  source: null,
  chimeCtx: null,
  noiseFloor: 0.008,
  bargeFrames: 0,
  bargeBuffer: [],
  preRoll: [],
  speechChunks: [],
  speaking: false,
  silenceMs: 0,
  speechMs: 0,
  activeSpeechMs: 0,
  peakZcrHz: 0,
  lastInterimMs: 0,
};

function playGentleChime(kind) {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    if (!companion.chimeCtx) companion.chimeCtx = new Ctx();
    const ctx = companion.chimeCtx;
    if (ctx.state === "suspended") ctx.resume();
    const notes =
      kind === "book"
        ? [523.25, 659.25, 783.99, 987.77, 1046.5]
        : kind === "word"
          ? [523.25, 659.25, 783.99]
          : kind === "ready"
            ? [587.33, 739.99]
            : [587.33];
    const step = kind === "book" ? 0.11 : 0.08;
    const dur = kind === "book" ? 0.42 : 0.22;
    notes.forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "triangle";
      osc.frequency.value = freq;
      const start = ctx.currentTime + idx * step;
      gain.gain.setValueAtTime(0.0001, start);
      gain.gain.exponentialRampToValueAtTime(0.07, start + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, start + dur);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(start);
      osc.stop(start + dur + 0.03);
    });
  } catch (e) {
    // Audio feedback is purely optional.
  }
}

function setCompanionMessage(text, celebrate = false) {
  const el = $("#companion-msg");
  el.textContent = text || "";
  el.classList.toggle("celebrate", celebrate);
}

function renderCompanionSentence() {
  const el = $("#page-sentence");
  el.classList.add("companion-active");
  el.textContent = "";

  companion.words.forEach((wp, wIdx) => {
    if (wIdx > 0) el.appendChild(document.createTextNode(" "));
    const wordSpan = document.createElement("span");
    wordSpan.className = "word";
    const isDone = companion.completedWords.has(wIdx);
    const isActive = wIdx === companion.activeWordIndex && !isDone;
    if (isDone) wordSpan.classList.add("word-done");
    if (isActive) wordSpan.classList.add("word-active");

    if (wp.leading_punct) {
      const p = document.createElement("span");
      p.className = "punct";
      p.textContent = wp.leading_punct;
      wordSpan.appendChild(p);
    }

    const litSet = companion.litByWord[wIdx] || new Set();
    let nextChunkIdx = null;
    if (isActive) {
      for (const sIdx of wp.sound_indices || []) {
        if (!litSet.has(sIdx)) {
          nextChunkIdx = sIdx;
          break;
        }
      }
      if (nextChunkIdx === null && (wp.sound_indices || []).length > 1) {
        wordSpan.classList.add("word-ready-blend");
      }
    }

    (wp.chunks || []).forEach((chunk) => {
      const chunkSpan = document.createElement("span");
      chunkSpan.className = "chunk";
      if (chunk.is_silent) chunkSpan.classList.add("chunk-silent");
      if (isDone || litSet.has(chunk.index)) chunkSpan.classList.add("chunk-lit");
      else if (isActive && chunk.index === nextChunkIdx) chunkSpan.classList.add("chunk-next");
      if (isActive && companion.hintedChunkIndex === chunk.index) {
        chunkSpan.classList.add("chunk-hinted");
      }

      for (const ch of chunk.text) {
        const letter = document.createElement("span");
        letter.className = "letter";
        letter.textContent = ch;
        chunkSpan.appendChild(letter);
      }
      wordSpan.appendChild(chunkSpan);
    });

    if (wp.trailing_punct) {
      const p = document.createElement("span");
      p.className = "punct";
      p.textContent = wp.trailing_punct;
      wordSpan.appendChild(p);
    }

    // Parent / child can tap any word to jump right to it.
    wordSpan.addEventListener("click", (e) => {
      e.stopPropagation();
      selectCompanionWord(wIdx);
    });
    el.appendChild(wordSpan);
  });
}

function selectCompanionWord(wIdx) {
  if (wIdx < 0 || wIdx >= companion.words.length) return;
  stopHintSpeech();
  companion.activeWordIndex = wIdx;
  companion.uncertainCount = 0;
  companion.hintedChunkIndex = null;
  companion.lastProgressAt = Date.now();
  companion.pendingSegments = [];
  for (const key of Array.from(companion.autoHintedChunks)) {
    if (key.startsWith(`${wIdx}:`)) companion.autoHintedChunks.delete(key);
  }
  companion.completedWords.delete(wIdx);
  companion.litByWord[wIdx] = new Set();
  const wp = companion.words[wIdx];
  setCompanionMessage(`Try "${wp.word}" — sound it out or read the whole word.`);
  renderCompanionSentence();
}

function advanceToNextIncompleteWord() {
  for (let i = companion.activeWordIndex + 1; i < companion.words.length; i++) {
    if (!companion.completedWords.has(i)) {
      companion.activeWordIndex = i;
      companion.uncertainCount = 0;
      companion.hintedChunkIndex = null;
      return true;
    }
  }
  for (let i = 0; i < companion.words.length; i++) {
    if (!companion.completedWords.has(i)) {
      companion.activeWordIndex = i;
      companion.uncertainCount = 0;
      companion.hintedChunkIndex = null;
      return true;
    }
  }
  return false;
}

function clearBookCelebration() {
  $("#book-finish-bar").classList.add("hidden");
  const existing = document.querySelector(".confetti-layer");
  if (existing) existing.remove();
}

function launchBookCelebration() {
  clearBookCelebration();
  const wrap = $("#page-image").parentElement;
  if (wrap) {
    const layer = document.createElement("div");
    layer.className = "confetti-layer";
    const colors = ["#ff8a5c", "#6cc4a1", "#ffd76a", "#8ecae6", "#cdb4db", "#f4a261"];
    const shapes = ["✦", "●", "★", "✿", "◆"];
    for (let i = 0; i < 28; i++) {
      const bit = document.createElement("span");
      bit.className = "confetti-bit";
      bit.textContent = shapes[i % shapes.length];
      bit.style.left = `${4 + Math.random() * 92}%`;
      bit.style.color = colors[i % colors.length];
      bit.style.fontSize = `${14 + Math.round(Math.random() * 14)}px`;
      bit.style.setProperty("--dur", `${1.9 + Math.random() * 1.1}s`);
      bit.style.setProperty("--delay", `${Math.random() * 0.45}s`);
      bit.style.setProperty("--drift", `${Math.round((Math.random() - 0.5) * 90)}px`);
      bit.style.setProperty("--rot", `${Math.round((Math.random() - 0.5) * 320)}deg`);
      layer.appendChild(bit);
    }
    wrap.appendChild(layer);
    setTimeout(() => layer.remove(), 3600);
  }
  $("#book-finish-bar").classList.remove("hidden");
}

function finishWord(wIdx, message) {
  const wp = companion.words[wIdx];
  if (!wp) return;
  stopHintSpeech();
  companion.completedWords.add(wIdx);
  companion.litByWord[wIdx] = new Set((wp.chunks || []).map((c) => c.index));
  companion.uncertainCount = 0;
  companion.hintedChunkIndex = null;
  companion.lastProgressAt = Date.now();
  companion.pendingSegments = [];
  renderCompanionSentence();

  const gen = companion.pageGen;
  const allDone = companion.completedWords.size >= companion.words.length;
  if (allDone) {
    const isLastPage = pageIndex >= currentStory.pages.length - 1;
    if (isLastPage) {
      playGentleChime("book");
      launchBookCelebration();
      setCompanionMessage("📖 You read the whole story! What was your favorite part?", true);
      if (companion.voiceEnabled) {
        speakHint("You read the whole story! What was your favorite part?");
      }
    } else {
      playGentleChime("word");
      const isCover = Boolean(currentStory.pages[pageIndex]?.isCover);
      setCompanionMessage(
        isCover
          ? "📖 Ready to open the book! Tap the arrow for page 1."
          : "📖 Page finished! Tap the arrow for the next page.",
        true
      );
      $("#next").classList.add("pulse-ready");
    }
    return;
  }

  playGentleChime("word");
  setCompanionMessage(message || `You read "${wp.word}"!`, true);
  setTimeout(() => {
    if (!companion.active || companion.pageGen !== gen) return;
    if (advanceToNextIncompleteWord()) {
      const nextWp = companion.words[companion.activeWordIndex];
      companion.lastProgressAt = Date.now();
      setCompanionMessage(`Next word: "${nextWp.word}"`);
      renderCompanionSentence();
    }
  }, 420);
}

function parentCompleteActiveWord() {
  if (!companion.active || !companion.words.length) return;
  const wp = companion.words[companion.activeWordIndex];
  if (!wp) return;
  finishWord(companion.activeWordIndex, `Nice! Moving on from "${wp.word}".`);
}

function stopHintSpeech() {
  if (companion.hintAudio) {
    try {
      companion.hintAudio.pause();
      companion.hintAudio.currentTime = 0;
    } catch (e) {}
    companion.hintAudio = null;
  }
  if (window.speechSynthesis) {
    try { window.speechSynthesis.cancel(); } catch (e) {}
  }
  companion.speakingHint = false;
  companion.bargeFrames = 0;
  companion.bargeBuffer = [];
}

function _finishHintSpeech() {
  companion.speakingHint = false;
  companion.bargeFrames = 0;
  companion.bargeBuffer = [];
  // Short cooldown after natural playback end so trailing room echo decays.
  companion.hintCooldownUntil = Date.now() + 180;
  companion.preRoll = [];
  companion.speechChunks = [];
  companion.speaking = false;
  companion.silenceMs = 0;
  companion.speechMs = 0;
  companion.activeSpeechMs = 0;
}

function speakWithBrowserFallback(text) {
  if (!window.speechSynthesis) {
    _finishHintSpeech();
    return;
  }
  try {
    window.speechSynthesis.cancel();
    // Strip ElevenLabs v4 inline /IPA/ markers so browser TTS reads cleanly.
    const plain = (text || "").replace(/,?\s*\/[^/]+\/,?/g, "").replace(/\s+/g, " ").trim();
    const utter = new SpeechSynthesisUtterance(plain || text);
    utter.rate = 0.92;
    utter.pitch = 1.05;
    utter.onend = _finishHintSpeech;
    utter.onerror = _finishHintSpeech;
    window.speechSynthesis.speak(utter);
  } catch (e) {
    _finishHintSpeech();
  }
}

async function speakHint(text, { force = false } = {}) {
  const cleaned = (text || "").trim();
  if (!cleaned) return;
  if (!force && !companion.voiceEnabled) return;

  stopHintSpeech();
  // Guard against hint audio self-triggering while still allowing the reader to
  // barge in over the hint if they start speaking clearly.
  companion.speakingHint = true;
  companion.hintStartedAt = Date.now();
  companion.bargeFrames = 0;
  companion.bargeBuffer = [];
  companion.pendingSegments = [];
  companion.preRoll = [];
  companion.speechChunks = [];
  companion.speaking = false;
  companion.silenceMs = 0;
  companion.speechMs = 0;
  companion.activeSpeechMs = 0;

  try {
    let url = companion.ttsCache.get(cleaned);
    if (!url) {
      const res = await fetch("/api/companion/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: cleaned }),
      });
      if (!res.ok) {
        // ElevenLabs key not set (or transient error) -> fall back to browser voice.
        if (!companion.active) {
          _finishHintSpeech();
          return;
        }
        speakWithBrowserFallback(cleaned);
        return;
      }
      const blob = await res.blob();
      url = URL.createObjectURL(blob);
      companion.ttsCache.set(cleaned, url);
    }

    if (!companion.active) {
      _finishHintSpeech();
      return;
    }

    const audio = new Audio(url);
    companion.hintAudio = audio;
    audio.onended = () => {
      if (companion.hintAudio === audio) companion.hintAudio = null;
      _finishHintSpeech();
    };
    audio.onerror = () => {
      if (companion.hintAudio === audio) companion.hintAudio = null;
      speakWithBrowserFallback(cleaned);
    };
    await audio.play();
  } catch (e) {
    speakWithBrowserFallback(cleaned);
  }
}

function showGentleHint() {
  if (!companion.active || !companion.words.length) return;
  const wp = companion.words[companion.activeWordIndex];
  if (!wp) return;
  const litSet = companion.litByWord[companion.activeWordIndex] || new Set();
  const nextIdx = (wp.sound_indices || []).find((idx) => !litSet.has(idx));
  if (nextIdx === undefined) {
    const sounds = (wp.sound_indices || []).map((i) => wp.chunks[i].text).join(" · ");
    setCompanionMessage(`Put the sounds together: ${sounds} — now say "${wp.word}"!`);
    speakHint(
      wp.blend_spoken_hint ||
        "You got every sound! Now put them together and say the whole word!",
      { force: true }
    );
    return;
  }
  const chunk = wp.chunks[nextIdx];
  companion.hintedChunkIndex = nextIdx;
  setCompanionMessage(`Hint: "${chunk.text}" — ${chunk.hint}.`);
  renderCompanionSentence();
  speakHint(chunk.spoken_hint || `Try the sound for ${chunk.text}.`, { force: true });
}

function sayActiveWordAloud() {
  if (!companion.active || !companion.words.length) return;
  const wp = companion.words[companion.activeWordIndex];
  if (!wp) return;
  setCompanionMessage(`Listen: "${wp.word}" — now you try!`);
  speakHint(
    wp.reveal_spoken_hint || `This word is ${wp.word}. Try saying ${wp.word}!`,
    { force: true }
  );
}

function resetActiveWord() {
  if (!companion.active || !companion.words.length) return;
  selectCompanionWord(companion.activeWordIndex);
}

async function loadCompanionPage(sentence) {
  companion.pageGen += 1;
  stopHintSpeech();
  const gen = companion.pageGen;
  companion.words = [];
  companion.activeWordIndex = 0;
  companion.litByWord = {};
  companion.completedWords = new Set();
  companion.uncertainCount = 0;
  companion.hintedChunkIndex = null;
  companion.autoHintedChunks = new Set();
  companion.lastProgressAt = Date.now();
  companion.pendingSegments = [];
  companion.speechChunks = [];
  companion.speaking = false;
  companion.silenceMs = 0;
  companion.speechMs = 0;

  try {
    const res = await fetch("/api/companion/plan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sentence }),
    });
    const data = await res.json();
    if (!companion.active || companion.pageGen !== gen) return;
    companion.words = (data.words || []).filter((w) => (w.sound_indices || []).length > 0);
  } catch (e) {
    renderSentence($("#page-sentence"), sentence);
    return;
  }

  if (!companion.words.length) {
    renderSentence($("#page-sentence"), sentence);
    return;
  }
  renderCompanionSentence();
  const first = companion.words[0];
  if (companion.modelReady) {
    setCompanionMessage(`Ready! Sound out "${first.word}" or read it aloud.`);
  }
}

function updateLabPanel(rec, match) {
  if (rec) {
    $("#lab-model").textContent = rec.model_id || "—";
    $("#lab-device").textContent = rec.device || "—";
    $("#lab-ipa").textContent = rec.ipa || "(silent)";
    $("#lab-latency").textContent = rec.inference_ms
      ? `${rec.inference_ms} ms (${rec.audio_duration_ms} ms clip)`
      : "—";
    const probs = rec.frame_probs || {};
    const top = Object.entries(probs)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 6)
      .map(([k, v]) => `${k}:${v.toFixed(2)}`)
      .join(" ");
    $("#lab-probs").textContent = top || "—";
  }
  if (match) {
    $("#lab-match").textContent = `${match.status} (${match.match_type}, conf ${match.confidence})`;
  }
}

function applyMatchResponse(data, expectedGen, expectedWordIdx, { isInterim = false } = {}) {
  if (!companion.active || companion.pageGen !== expectedGen) return;
  if (companion.activeWordIndex !== expectedWordIdx) return;
  if (!data || !data.match) return;

  const m = data.match;
  updateLabPanel(data.recognition, m);

  if (m.status === "silence") return;

  if (m.word_complete) {
    finishWord(expectedWordIdx, m.message);
    return;
  }

  if (m.status === "chunk_progress" || m.status === "ready_to_blend") {
    companion.litByWord[expectedWordIdx] = new Set(m.lit_chunk_indices || []);
    const newlyLit = (m.newly_lit_indices || []).length > 0;
    if (newlyLit) {
      companion.uncertainCount = 0;
      companion.hintedChunkIndex = null;
      companion.lastProgressAt = Date.now();
      playGentleChime(m.status === "ready_to_blend" ? "ready" : "chunk");
      if (
        m.status === "ready_to_blend" &&
        !companion.explainedBlendOnce &&
        m.spoken_hint &&
        companion.voiceEnabled
      ) {
        companion.explainedBlendOnce = true;
        companion.lastAutoSpokenAt = Date.now();
        speakHint(m.spoken_hint);
      }
    } else if (!isInterim) {
      companion.uncertainCount += 1;
    }
    setCompanionMessage(m.message, m.status === "ready_to_blend" && newlyLit);
    renderCompanionSentence();
    return;
  }

  // Interim snapshots while still speaking should only advance progress, never
  // count as missed attempts or trigger hints.
  if (isInterim) return;

  if (m.status === "repeated_chunk") {
    setCompanionMessage(m.message);
    return;
  }

  // Ignore quiet background breaths / tiny noise blips so they never count
  // as missed reading attempts or trigger unwanted spoken hints.
  const phones = m.recognized_phones || [];
  const clipRms = (data.recognition && data.recognition.rms) || 0;
  const isFaintNoiseBlip =
    clipRms < 0.024 &&
    (phones.length === 0 ||
      (phones.length === 1 && (phones[0] === "h" || phones[0] === "ʔ" || phones[0] === "ə")));
  if (isFaintNoiseBlip) return;

  // Uncertain / listening: stay calm & encouraging, never mark wrong.
  // Speak an automatic phonics hint at most ONCE per chunk on this word, and
  // only after genuine struggle (3+ real speech attempts and >=4.5s without
  // progress). Tapping 💡 Hint still speaks immediately anytime.
  companion.uncertainCount += 1;
  if (m.hint && m.next_chunk_index !== null && m.next_chunk_index !== undefined) {
    companion.hintedChunkIndex = m.next_chunk_index;
    setCompanionMessage(m.hint);
    renderCompanionSentence();
    const chunkKey = `${expectedWordIdx}:${m.next_chunk_index}`;
    const stuckLongEnough = Date.now() - companion.lastProgressAt >= 4500;
    if (
      m.spoken_hint &&
      companion.voiceEnabled &&
      companion.uncertainCount >= 3 &&
      stuckLongEnough &&
      !companion.autoHintedChunks.has(chunkKey)
    ) {
      companion.autoHintedChunks.add(chunkKey);
      companion.lastAutoSpokenAt = Date.now();
      speakHint(m.spoken_hint);
    }
  } else {
    setCompanionMessage(m.message || "Take your time — try sounding it out!");
  }
}

async function runRecognizeClip(wavBlob, gen, wIdx, isInterim) {
  if (!companion.active || companion.pageGen !== gen) return;
  if (companion.activeWordIndex !== wIdx) return;
  const wp = companion.words[wIdx];
  if (!wp || companion.completedWords.has(wIdx)) return;

  const lit = Array.from(companion.litByWord[wIdx] || []);
  const form = new FormData();
  form.append("audio", wavBlob, "clip.wav");
  form.append("word", wp.word);
  form.append("lit_chunks", JSON.stringify(lit));
  form.append("uncertain_count", String(isInterim ? 0 : companion.uncertainCount));

  try {
    const res = await fetch("/api/companion/recognize", {
      method: "POST",
      body: form,
    });
    if (!res.ok) return;
    const data = await res.json();
    applyMatchResponse(data, gen, wIdx, { isInterim });
  } catch (e) {
    // Keep going quietly on transient errors.
  }
}

async function drainAudioQueue() {
  if (companion.inFlight) return;
  while (companion.pendingSegments.length > 0 && companion.active) {
    const next = companion.pendingSegments.shift();
    if (!next || next.gen !== companion.pageGen || next.wIdx !== companion.activeWordIndex) {
      continue;
    }
    companion.inFlight = true;
    try {
      await runRecognizeClip(next.wavBlob, next.gen, next.wIdx, next.isInterim);
    } finally {
      companion.inFlight = false;
    }
  }
}

function sendAudioSegment(wavBlob, { isInterim = false } = {}) {
  if (!companion.active || !companion.words.length) return;
  const wIdx = companion.activeWordIndex;
  const wp = companion.words[wIdx];
  if (!wp || companion.completedWords.has(wIdx)) return;

  // Skip interim snapshots when busy so we never build up stale backlog.
  if (isInterim && (companion.inFlight || companion.pendingSegments.length > 0)) {
    return;
  }

  // Queue finalized clips (up to 3) so quick sounding-out like "c ... a ... t"
  // never drops a sound while the previous clip is still in flight.
  if (!isInterim) {
    // Drop any queued interim ahead of a finalized utterance.
    companion.pendingSegments = companion.pendingSegments.filter((s) => !s.isInterim);
    if (companion.pendingSegments.length >= 3) {
      companion.pendingSegments.shift();
    }
  }
  companion.pendingSegments.push({
    wavBlob,
    gen: companion.pageGen,
    wIdx,
    isInterim,
  });
  drainAudioQueue();
}

async function sendSimulatedIpa(ipaText) {
  if (!companion.active || !companion.words.length) return;
  const wIdx = companion.activeWordIndex;
  const wp = companion.words[wIdx];
  if (!wp || companion.completedWords.has(wIdx)) return;
  const gen = companion.pageGen;
  const lit = Array.from(companion.litByWord[wIdx] || []);
  try {
    const res = await fetch("/api/companion/recognize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        word: wp.word,
        ipa: ipaText,
        lit_chunks: lit,
        uncertain_count: companion.uncertainCount,
      }),
    });
    if (!res.ok) return;
    const data = await res.json();
    applyMatchResponse(data, gen, wIdx);
  } catch (e) {
    // Ignore
  }
}

// Downsample Float32 PCM chunks to 16 kHz mono 16-bit WAV Blob in memory.
function encodeWav16k(chunks, inputSampleRate) {
  let totalLen = 0;
  for (const c of chunks) totalLen += c.length;
  const merged = new Float32Array(totalLen);
  let offset = 0;
  for (const c of chunks) {
    merged.set(c, offset);
    offset += c.length;
  }

  const targetRate = 16000;
  let samples;
  if (inputSampleRate === targetRate) {
    samples = merged;
  } else {
    const ratio = inputSampleRate / targetRate;
    const outLen = Math.max(1, Math.round(merged.length / ratio));
    samples = new Float32Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const srcIdx = i * ratio;
      const i0 = Math.floor(srcIdx);
      const i1 = Math.min(merged.length - 1, i0 + 1);
      const frac = srcIdx - i0;
      samples[i] = merged[i0] * (1 - frac) + merged[i1] * frac;
    }
  }

  const buf = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buf);
  const writeStr = (off, s) => {
    for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i));
  };
  writeStr(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, targetRate, true);
  view.setUint32(28, targetRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, samples.length * 2, true);

  let pos = 44;
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(pos, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    pos += 2;
  }
  return new Blob([buf], { type: "audio/wav" });
}

async function startMicCapture() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    setCompanionMessage(
      "Mic unavailable here (browsers require localhost or HTTPS). Use Lab or Parent controls."
    );
    return false;
  }
  try {
    // Keep echoCancellation ON (for barge-in over hints), but turn
    // noiseSuppression OFF: WebRTC noise suppression actively suppresses
    // unvoiced phonics sounds like pure "sss", "fff", "shhh", and crisp
    // "t"/"p"/"k" air puffs as background hiss/clicks.
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: false,
        autoGainControl: true,
      },
    });
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx();
    const source = ctx.createMediaStreamSource(stream);
    const processor = ctx.createScriptProcessor(1024, 1, 1);

    companion.stream = stream;
    companion.audioCtx = ctx;
    companion.source = source;
    companion.processor = processor;
    companion.preRoll = [];
    companion.speechChunks = [];
    companion.bargeFrames = 0;
    companion.bargeBuffer = [];
    companion.noiseFloor = 0.008;
    companion.speaking = false;
    companion.silenceMs = 0;
    companion.speechMs = 0;
    companion.activeSpeechMs = 0;
    companion.peakZcrHz = 0;
    companion.lastInterimMs = 0;

    const frameMs = (1024 / ctx.sampleRate) * 1000;
    // Dual-band VAD:
    //  - Voiced sounds trigger on RMS above the adaptive room noise floor.
    //  - Pure unvoiced phonics ("sss", "fff", "shhh", "t", "p", "k") have low
    //    RMS (~0.008-0.016) but high zero-crossing frequency (>= 2200 Hz),
    //    separating them cleanly from low-frequency room hum and table bumps.
    const END_SILENCE_MS = 220;
    const MAX_SPEECH_MS = 2600;
    const INTERIM_MS = 420;
    const MIN_VOICED_SPEECH_MS = 95;
    const MIN_UNVOICED_SPEECH_MS = 38;
    const UNVOICED_ZCR_START_HZ = 2200;
    const UNVOICED_ZCR_CONT_HZ = 1900;

    processor.onaudioprocess = (ev) => {
      if (!companion.active || companion.micPaused || !companion.modelReady) {
        $("#mic-dot").classList.remove("hearing");
        return;
      }
      const input = ev.inputBuffer.getChannelData(0);
      const copy = new Float32Array(input.length);
      copy.set(input);

      let sumSq = 0;
      let crossings = 0;
      let prevSign = copy[0] >= 0;
      for (let i = 0; i < copy.length; i++) {
        const v = copy[i];
        sumSq += v * v;
        const sign = v >= 0;
        if (sign !== prevSign) {
          crossings += 1;
          prevSign = sign;
        }
      }
      const rms = Math.sqrt(sumSq / copy.length);
      const zcrHz = (crossings / (2 * copy.length)) * ctx.sampleRate;

      // While a spoken hint is playing: never send speaker bleed to recognition,
      // but allow the reader to barge in by speaking clearly (~85ms above
      // bargeRms), immediately cutting off the hint and capturing their speech.
      if (companion.speakingHint) {
        const bargeRms = Math.max(0.036, companion.noiseFloor * 4.2);
        const unvoicedBarge =
          rms >= Math.max(0.012, companion.noiseFloor * 2.2) && zcrHz >= 2800;
        const pastStartup = Date.now() - companion.hintStartedAt >= 150;
        if (pastStartup && (rms >= bargeRms || unvoicedBarge)) {
          companion.bargeFrames += 1;
          companion.bargeBuffer.push(copy);
          while (companion.bargeBuffer.length > 5) companion.bargeBuffer.shift();
          $("#mic-dot").classList.add("hearing");
          if (companion.bargeFrames >= 4) {
            const onsetChunks = companion.bargeBuffer.slice();
            stopHintSpeech();
            companion.speaking = true;
            companion.speechChunks = onsetChunks;
            companion.preRoll = [];
            companion.silenceMs = 0;
            companion.speechMs = onsetChunks.length * frameMs;
            companion.activeSpeechMs = companion.speechMs;
            companion.peakZcrHz = zcrHz;
            companion.lastInterimMs = 0;
          }
        } else {
          companion.bargeFrames = 0;
          companion.bargeBuffer = [];
          $("#mic-dot").classList.remove("hearing");
        }
        return;
      }

      if (Date.now() < companion.hintCooldownUntil) {
        $("#mic-dot").classList.remove("hearing");
        return;
      }

      const startRms = Math.max(0.020, companion.noiseFloor * 2.6);
      const contRms = Math.max(0.013, companion.noiseFloor * 1.8);
      const unvoicedStart =
        rms >= Math.max(0.0055, companion.noiseFloor * 1.35) && zcrHz >= UNVOICED_ZCR_START_HZ;
      const unvoicedCont =
        rms >= Math.max(0.0045, companion.noiseFloor * 1.2) && zcrHz >= UNVOICED_ZCR_CONT_HZ;
      const isStart = rms >= startRms || unvoicedStart;
      const isCont = rms >= contRms || unvoicedCont;

      $("#mic-dot").classList.toggle("hearing", isStart);

      if (!companion.speaking) {
        if (!isStart) {
          // Track ambient room noise slowly so background noise doesn't trigger VAD.
          companion.noiseFloor = Math.min(
            0.035,
            Math.max(0.0035, companion.noiseFloor * 0.96 + rms * 0.04)
          );
        }
        companion.preRoll.push(copy);
        // Keep ~170ms of pre-roll (8 frames of 1024 at 48kHz) so initial stops aren't clipped.
        while (companion.preRoll.length > 8) companion.preRoll.shift();
        if (isStart) {
          companion.speaking = true;
          companion.speechChunks = companion.preRoll.slice();
          companion.preRoll = [];
          companion.silenceMs = 0;
          companion.speechMs = frameMs;
          companion.activeSpeechMs = frameMs;
          companion.peakZcrHz = zcrHz;
          companion.lastInterimMs = 0;
        }
      } else {
        companion.speechChunks.push(copy);
        companion.speechMs += frameMs;
        if (isCont) {
          companion.silenceMs = 0;
          companion.activeSpeechMs += frameMs;
          if (zcrHz > companion.peakZcrHz) companion.peakZcrHz = zcrHz;
        } else {
          companion.silenceMs += frameMs;
        }

        const shouldFlush =
          companion.silenceMs >= END_SILENCE_MS || companion.speechMs >= MAX_SPEECH_MS;
        const shouldInterim =
          !shouldFlush &&
          companion.activeSpeechMs >= 150 &&
          companion.speechMs - companion.lastInterimMs >= INTERIM_MS &&
          !companion.inFlight;

        if (shouldFlush) {
          const minRequiredMs =
            companion.peakZcrHz >= UNVOICED_ZCR_START_HZ
              ? MIN_UNVOICED_SPEECH_MS
              : MIN_VOICED_SPEECH_MS;
          const hadRealSpeech = companion.activeSpeechMs >= minRequiredMs;
          const chunksToSend = hadRealSpeech ? companion.speechChunks : null;
          companion.speaking = false;
          companion.speechChunks = [];
          companion.silenceMs = 0;
          companion.speechMs = 0;
          companion.activeSpeechMs = 0;
          companion.peakZcrHz = 0;
          companion.lastInterimMs = 0;
          if (chunksToSend) {
            const blob = encodeWav16k(chunksToSend, ctx.sampleRate);
            sendAudioSegment(blob, { isInterim: false });
          }
        } else if (shouldInterim) {
          companion.lastInterimMs = companion.speechMs;
          const blob = encodeWav16k(companion.speechChunks, ctx.sampleRate);
          sendAudioSegment(blob, { isInterim: true });
        }
      }
    };

    const silentGain = ctx.createGain();
    silentGain.gain.value = 0;
    source.connect(processor);
    processor.connect(silentGain);
    silentGain.connect(ctx.destination);
    companion.listening = true;
    return true;
  } catch (e) {
    setCompanionMessage(
      "Could not access the microphone. Check browser mic permissions, or use Lab / Next word."
    );
    return false;
  }
}

function stopMicCapture() {
  companion.listening = false;
  $("#mic-dot").classList.remove("hearing");
  if (companion.processor) {
    try { companion.processor.disconnect(); } catch (e) {}
    companion.processor = null;
  }
  if (companion.source) {
    try { companion.source.disconnect(); } catch (e) {}
    companion.source = null;
  }
  if (companion.audioCtx) {
    try { companion.audioCtx.close(); } catch (e) {}
    companion.audioCtx = null;
  }
  if (companion.stream) {
    companion.stream.getTracks().forEach((t) => t.stop());
    companion.stream = null;
  }
  companion.preRoll = [];
  companion.speechChunks = [];
  companion.pendingSegments = [];
  companion.speaking = false;
}

async function startCompanion() {
  if (!currentStory) return;
  companion.active = true;
  companion.micPaused = false;
  $("#companion-toggle").classList.add("active");
  $("#companion-toggle-label").textContent = "Listening...";
  $("#companion-controls").classList.remove("hidden");
  $("#companion-feedback").classList.remove("hidden");
  $("#companion-listen-btn").textContent = "⏸ Pause mic";

  const page = currentStory.pages[pageIndex];
  await loadCompanionPage(page.sentence);

  // Load local phonetic model on demand
  setCompanionMessage("Waking up local phonics model...");
  try {
    const res = await fetch("/api/companion/preload", { method: "POST" });
    const status = await res.json();
    if (!companion.active) return;
    if (!res.ok || status.error) {
      companion.modelReady = false;
      $("#companion-toggle-label").textContent = "Reading helper";
      setCompanionMessage(
        status.error || "Local speech model unavailable. Parent controls and Lab still work."
      );
      return;
    }
    companion.modelReady = true;
    $("#lab-model").textContent = status.model_id || "—";
    $("#lab-device").textContent = status.gpu_name
      ? `${status.device} (${status.gpu_name})`
      : status.device || "—";
    try {
      const ttsRes = await fetch("/api/companion/tts/status");
      const tts = await ttsRes.json();
      $("#lab-tts").textContent = tts.configured
        ? `ElevenLabs (${tts.model_id}, ${tts.cached_clips} cached)`
        : "Browser voice (set ELEVENLABS_API_KEY in .env for ElevenLabs)";
    } catch (e) {}
  } catch (e) {
    if (!companion.active) return;
    companion.modelReady = false;
    setCompanionMessage("Could not load local speech model.");
    return;
  }

  const micOk = await startMicCapture();
  if (!companion.active) return;
  if (micOk) {
    $("#companion-toggle-label").textContent = "Listening";
    const wp = companion.words[companion.activeWordIndex];
    setCompanionMessage(
      wp
        ? `Ready! Sound out "${wp.word}" or read it aloud.`
        : "Ready! Read aloud whenever you're ready."
    );
  } else {
    $("#companion-toggle-label").textContent = "Reading helper";
  }
}

function stopCompanion() {
  companion.active = false;
  companion.pageGen += 1;
  stopHintSpeech();
  stopMicCapture();
  clearBookCelebration();
  $("#companion-toggle").classList.remove("active");
  $("#companion-toggle-label").textContent = "🎤 Read with me";
  $("#companion-controls").classList.add("hidden");
  $("#companion-feedback").classList.add("hidden");
  $("#companion-lab").classList.add("hidden");
  $("#next").classList.remove("pulse-ready");
  if (currentStory) {
    $("#page-sentence").classList.remove("companion-active");
    renderSentence($("#page-sentence"), currentStory.pages[pageIndex].sentence);
  }
}

$("#companion-toggle").addEventListener("click", () => {
  if (companion.active) stopCompanion();
  else startCompanion();
});

$("#companion-listen-btn").addEventListener("click", () => {
  companion.micPaused = !companion.micPaused;
  $("#companion-listen-btn").textContent = companion.micPaused ? "▶ Resume mic" : "⏸ Pause mic";
  $("#companion-toggle-label").textContent = companion.micPaused ? "Paused" : "Listening";
  setCompanionMessage(
    companion.micPaused ? "Microphone paused. Tap Resume mic when ready." : "Listening again!"
  );
});

$("#companion-hint-btn").addEventListener("click", showGentleHint);
$("#companion-say-word-btn").addEventListener("click", sayActiveWordAloud);
$("#companion-voice-btn").addEventListener("click", () => {
  companion.voiceEnabled = !companion.voiceEnabled;
  if (!companion.voiceEnabled) stopHintSpeech();
  $("#companion-voice-btn").textContent = companion.voiceEnabled ? "🔊 Voice" : "🔇 Muted";
});
$("#companion-complete-btn").addEventListener("click", parentCompleteActiveWord);
$("#companion-reset-btn").addEventListener("click", resetActiveWord);
$("#book-read-again-btn").addEventListener("click", () => {
  if (!currentStory) return;
  pageIndex = 0;
  renderPage();
});
$("#book-shelf-btn").addEventListener("click", () => {
  $("#close-book").click();
});
$("#companion-lab-btn").addEventListener("click", () => {
  $("#companion-lab").classList.toggle("hidden");
});
$("#lab-ipa-send").addEventListener("click", () => {
  const input = $("#lab-ipa-input");
  const val = input.value.trim();
  if (!val) return;
  sendSimulatedIpa(val);
  input.value = "";
});
$("#lab-ipa-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    $("#lab-ipa-send").click();
  }
});

// ---------- Boot ----------
loadLevels();
loadShelf();
