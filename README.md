# 📚 VirgeBooks

A tiny AI story-book generator to help a young child learn to read.

Stories are built from simple words, with a **reading level** you choose per story so
the difficulty can grow with your reader:

- **Three-letter words (CVC)** — the default; everything is consonant-vowel-consonant,
  like *cat, dog, sun, hat*.
- **Mostly CVC + some four-letter words** — still mostly CVC, but sprinkles in a few
  easy, sound-it-out four-letter words like *frog, jump, fish, milk* for variety once a
  reader is ready for them.
- **Plenty of four-letter words** — a free mix of CVC and easy four-letter words (still
  all simple sound-it-out spellings), for a reader comfortable blending longer words.
- **Longer words: sh, ch, th + long vowels** — mostly four-letter words with some
  five-letter ones. Every sentence practices a *sh, ch, th,* or *wh* sound (*fish, chop,
  bath, when*), and many pages add a long vowel word (*cake, bike, rain, feet, boat*).

Example words are randomly sampled for every story so the generator doesn't fixate on
the same few words from a fixed list.

Each page shows **one short sentence and one picture**, and every picture in every book
shares the same friendly illustration style. Stories are saved so they can be re-read
any time — the home screen is a shelf of past stories plus a box to make a new one.

It runs as a small local web app, so it works on **any platform** (Windows, Mac, Linux,
and tablets/phones on the same network) through a web browser.

## Setup

1. **Pick an AI backend.**
   - Gemini API key backend: get a free-tier key at https://aistudio.google.com/apikey
   - Codex CLI backend: install/login once with your Codex subscription:
     ```bash
     npm install -g @openai/codex
     codex login
     ```
2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```
3. **Configure your backend.** Either copy `.env.example` to `.env` and edit it, or set
   variables in your shell.

   Gemini text + Gemini PNG pictures:
   ```bash
   export VB_TEXT_PROVIDER=gemini
   export VB_IMAGE_PROVIDER=gemini
   export GEMINI_API_KEY=your_key_here        # macOS / Linux
   set GEMINI_API_KEY=your_key_here           # Windows (cmd)
   ```

   Codex text + Codex PNG pictures, using your logged-in Codex subscription:
   ```bash
   export VB_TEXT_PROVIDER=codex
   export VB_IMAGE_PROVIDER=codex
   ```
4. **Run it:**
   ```bash
   python app.py
   ```
5. Open **http://localhost:5000** in any browser.

   To read on a tablet/phone, open `http://<your-computer-ip>:5000` on a device on the
   same Wi-Fi.

## Using it

- **Make a story:** Optionally type what it should be about (e.g. *"a pig and a red hat"*),
  pick a **reading level** and how many pages, and tap **Make a story**. Leave the box
  empty for a surprise.
- **Read a story:** Tap a book on the shelf. Books open on a cover page showing the title
  and cover art; tap the **left or right half of the picture** (or the big arrows / keyboard
  arrows) to turn pages — one sentence at a time.
- **Read with me (local phonics companion):** Tap **🎤 Read with me** while reading any book.
  The child can sound out a word chunk by chunk (`c / a / t`, `sh / i / p`, `f / r / o / g`)
  and watch each sound light up before blending the whole word, or read the whole word directly.
  Parent controls let you tap any word to jump to it, press **💡 Hint** / **🗣️ Say word**, or
  hit **✓ Next word** (`Space`/`Enter`) anytime.

## Local Reading Companion & Home Server Setup

Speech recognition runs **100% locally** using [`drivendata/pasketti-phonetic`](https://huggingface.co/drivendata/pasketti-phonetic)
(a WavLM-large CTC model trained on child speech, ~1.26 GB in fp32). Microphone audio is decoded
in RAM and immediately discarded — no recordings are saved to disk and no external speech-to-text
APIs are used.

One host machine (such as a home server or desktop with a GPU) can run the backend so phones,
tablets, and laptops just open the web app in a browser with nothing installed locally.

### 1. Python environment (Python 3.10–3.13 recommended)

Use Python 3.10–3.13 (3.12 tested; avoid 3.14 until PyTorch wheels catch up).

- **Modern NVIDIA GPU (RTX 20/30/40/50 series):**
  ```bash
  pip install -r requirements.txt -r requirements-companion.txt
  ```
- **Older Pascal NVIDIA GPU (GTX 10-series / `sm_61`, e.g. GTX 1080):**
  PyTorch CUDA 12.8+/13.x wheels dropped Pascal (`sm_61`) support and will fail with
  `CUDA error: no kernel image is available`. Install PyTorch from the **CUDA 12.1 (`cu121`)**
  index instead (the model only uses ~1.26 GB of the 1080's 8 GB VRAM and runs in fp32):
  ```bash
  pip install torch==2.5.1 --index-url https://download.pytorch.org/whl/cu121
  pip install transformers==4.57.6 safetensors huggingface-hub numpy scipy soundfile
  pip install -r requirements.txt
  ```
- **CPU-only machine (no NVIDIA GPU):**
  ```bash
  pip install torch --index-url https://download.pytorch.org/whl/cpu
  pip install -r requirements.txt -r requirements-companion.txt
  ```
  `speech_engine.py` automatically selects CUDA when available and falls back to CPU (override
  with `VB_SPEECH_DEVICE=cpu` or `VB_SPEECH_DEVICE=cuda`).

The first time **🎤 Read with me** is clicked (or `POST /api/companion/preload` is called),
`drivendata/pasketti-phonetic` downloads once into `~/.cache/huggingface/hub` (~1.26 GB) and
runs offline afterward.

### 2. Optional ElevenLabs spoken phonics hints

Without an ElevenLabs key, spoken hints fall back to the browser's built-in voice. To use
ElevenLabs (`eleven_v4_turbo` with native inline `/IPA/` phonics sounds), add to `.env`:

```env
ELEVENLABS_API_KEY=your_key_here
VB_ELEVENLABS_VOICE_ID=XrExE9yKIg1WjnnlVkGX   # optional (defaults to Sarah)
VB_ELEVENLABS_MODEL_ID=eleven_v4_turbo         # default; supports inline /IPA/
```

Only short hint text strings are sent to ElevenLabs (never child microphone audio). Generated
MP3 clips are cached locally in `.hint_audio_cache/` (gitignored) so recurring phonics hints
replay instantly.

### 3. HTTPS for remote devices (tablets / laptops over Wi-Fi)

Browsers allow microphone access (`getUserMedia`) on `http://localhost:5000`, but **block the
microphone on plain `http://<lan-ip>:5000`** from other devices. To let tablets/laptops use
the server's GPU over the network, expose port `5000` over HTTPS — for example with Tailscale:

```bash
tailscale serve --bg 5000
```

Then open `https://<host>.<your-tailnet>.ts.net` on any device. (Caddy or `mkcert` on LAN also
works.)

### 4. Refreshing / restarting the locally running server

When pulling updates onto a running host, keep `stories/`, `.env`, and
`.hint_audio_cache/` intact (all three are gitignored):

```bash
git pull
# Install/update deps if requirements changed (preserve cu121 torch on GTX 1080!)
python -m unittest discover -s tests
# Restart the running app.py process (or systemd service) so Python changes reload;
# static JS/CSS/HTML changes take effect on browser refresh.
```

Verify the companion backend is healthy after restart:
```bash
curl -s http://127.0.0.1:5000/api/companion/status
curl -s http://127.0.0.1:5000/api/companion/tts/status
```

## How it works

- `VB_TEXT_PROVIDER=gemini` uses `gemini-2.5-flash` to write the story as structured JSON
  (title, character, one sentence per page).
- `VB_IMAGE_PROVIDER=gemini` uses `gemini-2.5-flash-image` (Nano Banana) to draw PNG pages.
- `VB_TEXT_PROVIDER=codex` and `VB_IMAGE_PROVIDER=codex` use the local `codex` CLI and your
  logged-in Codex subscription. Story text is generated as JSON, and pictures are generated
  as PNG illustrations with Image Gen 2, so no separate image API key is required.
- A fixed style prompt plus the first page used as a visual reference keeps the art and
  character consistent.
- **Pictures are drawn concurrently.** Page 1 is drawn first as the style/character
  anchor, then the remaining pages and the "The End." page are generated in parallel —
  all referencing that same anchor, so they stay consistent while finishing several
  times faster (~4x in practice).
- Each story is saved under `stories/<id>/` as `story.json` plus `page_N.png` images.

## Notes

- The UI uses **Andika** (SIL Open Font License), a font designed for beginning
  readers: every letter is distinct (capital I has crossbars, lowercase l has a tail,
  single-story a and g). It's bundled in `static/fonts/`, so every device — including
  tablets on the LAN — renders the same letterforms with no internet needed.

- **Reading levels** are defined in the `LEVELS` dict near the top of `app.py`. Each
  level just swaps the word-building rules in the story prompt (sentence length, tone,
  and everything else stay the same), so adding a new difficulty is a few lines — give it
  an `id`, a `label`, and its `word_rules` (with `{cvc}`/`{four}` placeholders filled
  from the `CVC_WORDS`/`FOUR_LETTER_WORDS` banks, freshly shuffled per story). The UI fills its dropdown from `GET /api/levels`,
  and `POST /api/generate` accepts a `level` field (unknown/missing levels fall back to
  `DEFAULT_LEVEL`, currently `cvc`). The chosen level is saved in each story's `story.json`.
- Providers and models are configurable with environment variables (`VB_TEXT_PROVIDER`,
  `VB_IMAGE_PROVIDER`, `VB_TEXT_MODEL`, `VB_IMAGE_MODEL`, `VB_CODEX_MODEL`), and the
  illustration style is configurable near the top of `app.py` (`ILLUSTRATION_STYLE`).
- Image concurrency defaults to 10 parallel draws (`VB_IMAGE_WORKERS`). Rate-limited
  (429) requests retry automatically with exponential backoff, so a throttled draw waits
  and retries instead of dropping a picture. Lower the worker count if you're on a
  low-quota tier and want to avoid the backoff waits.
- Codex Image Gen 2 generation defaults to 2 parallel draws because each picture is a separate
  Codex CLI run. Increase `VB_IMAGE_WORKERS` if you want more speed.
- If image generation fails for a page, the story still saves and shows the sentence
  without a picture.
