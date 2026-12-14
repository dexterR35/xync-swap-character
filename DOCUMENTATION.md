# Xync-swap-character — Build Documentation

| | |
|---|---|
| **Product** | Xync-swap-character, a local web app with per-person swap references, tracked mask repair and layered MP4 editing |
| **Engine** | ComfyUI (portable) running MiniMax H3 Ref2VA + **H3 Character Swap LoRA V1.5** |
| **Sibling app** | Xync-image-upscale (`D:\llm\upscale`) — same UI system, same server pattern, same security model |
| **Status** | Implementation and build reference. See README.md for launch instructions. |
| **Upstream** | [akatz-ai/MiniMax-H3-Character-Swap-LoRA](https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA) · [H3 Relay 2.0](https://github.com/akatz-ai/h3-relay) |

---

The [README](README.md) covers the shipped multi-person editor and video layers. The [Character Swap workflow design](docs/CHARACTER_SWAP_WORKFLOW.md) records the broader engine proposal.

## 1. What it does

The user supplies three things:

1. **Source video** — one continuous shot containing the person to replace (the "performance").
2. **Character reference** — one image of the character who should appear instead.
3. **Target + prompt** — a short text naming which person to replace, and a prompt describing the character.

The app returns an MP4 in which the selected person is replaced by the reference character. The character follows the source pose, gaze, expression and movement. The rest of the scene and other people are preserved, and the original soundtrack is kept.

Out of scope for v1: multi-shot videos with cuts, swapping more than one person per run, lip-sync guarantees, and pasting the result back through the mask (the recipe outputs the raw generation).

---

## 2. Architecture

```
 Browser (http://127.0.0.1:8014)
   │  HTML/CSS/JS — same component system as Xync-image-upscale
   ▼
 server.py  (aiohttp, port 8014)
   │  validates uploads, builds the API graph, tracks jobs, serves the library
   │  localhost-only middleware + strict CSP (copied from the upscaler)
   ▼
 ComfyUI  (port 8193, child process, --offline)
   │  --disable-all-custom-nodes --whitelist-custom-nodes h3-relay
   │  input  → xync-swap-character\input
   │  output → xync-swap-character\output
   ▼
 GPU: H3 Ref2VA INT8 + Turbo 8-step LoRA + Character Swap V1.5 LoRA
      Qwen3-VL text encoder, H3 video VAE, H3 audio VAE, SAM 3.1
```

**Ports.** Upscale uses 8012/8191, Image 3D uses 8013/8192, and Swap uses **8014/8193**. On a 16 GB GPU, run one ComfyUI generation at a time.

**Custom nodes.** Only `h3-relay` is whitelisted. Everything else the graph needs (`MiniMaxH3ReferenceToVideo`, `MiniMaxH3AddGuide`, `MiniMaxH3SigmaShift`, `SAM3_*`, `StartLoop`/`EndLoop`, `LTXVSeparateAVLatent`, `SelectCLIPDevice`, `LoadVideo`/`CreateVideo`/`SaveVideo`) is core ComfyUI. All of these were confirmed present in the local install (ComfyUI **0.45.0**, minimum required 0.37.0; h3-relay **2.0.2**).

**Folder layout**

```
xync-swap-character\
  DOCUMENTATION.md        this file
  README.md               user guide
  Install.bat             → install.ps1
  install.ps1             ComfyUI + h3-relay + models, SHA-256 verified, resumable
  Start Swap.bat          launches server.py with ComfyUI's embedded Python
  Stop Swap.bat           shuts down the web server and its private engine
  server.py               HTTP API, queue and library
  engine.py               launches and talks to the private ComfyUI engine
  workflow.py             builds the API graph from validated settings (pure function, unit-testable)
  models.json             expected model sizes, SHA-256 digests and sources
  workflows\              H3 Relay API graph and attribution
  web\
    index.html  style.css  palette.css  swap.css  components.js  studio.js
  input\                  uploaded videos, references (uuid names)
  output\                 Swap_00001_.mp4 + Swap_00001_.json, mask previews
  .runtime\user  .runtime\temp
  comfy.log
```

Copy `palette.css` and `components.js` from the upscaler unchanged. Keep one design system across Xync apps.

---

## 3. Models

All paths are relative to `ComfyUI\models\`. Sizes and SHA-256 are from the upstream repositories. "This PC" was checked against `D:\llm\ComfyUI_windows_portable_nvidia\ComfyUI_windows_portable`.

| Role | File | Folder | Size | SHA-256 | This PC |
|---|---|---|---|---|---|
| **Base model** (H3 Ref2VA, INT8) | `minimax_h3_ref2va_pruned_int8_convrot.safetensors` | `diffusion_models` | 20.97 GB | `9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779` | Hash-verified app-local copy |
| **Text encoder** (Qwen3-VL 32B, NVFP4 AWQ) | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` | `text_encoders` | 15.69 GB | `35a88d51044231fe332301d7a62aa81e3f2cba62febeb446e2c1e3e0ef76f2c6` | Present |
| **Video VAE** | `minimax_h3_video_vae_fp16.safetensors` | `vae` | 5.21 GB | `7c1f131492e7eddacaac9069a61b81bdd39de5cc96561e677c5eab1cdce5e522` | Present |
| **Audio VAE** | `minimax_h3_audio_vae_fp32.safetensors` | `vae` | 0.61 GB | `8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48` | Present |
| **Character Swap V1.5** (the LoRA) | `h3_character_swap_v1.5.safetensors` | `loras` | 0.16 GB | `8f2c3c3eba161df8d0c6099598b4730f641f5ce01e04cd16d2427cff8a35218f` | Present, **hash verified** |
| **Turbo 8-step** (FL2V, 768p) | `minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors` | `loras` | 1.96 GB | `08cfe946033af7d27719b964b6e0a0e50c32138daabbd6ce4137e23df6bf9980` | Present, hash verified |
| **SAM 3.1** (person mask) | `sam3.1_multiplex_fp16.safetensors` | `checkpoints` | 1.75 GB | `9ba99c92703c2e8b4f47de2d34a539bb8e18923049e238b780d70dbe6368eb03` | Present |

Total for a clean install: about **46.4 GB** of models plus about 6 GB for ComfyUI Portable.

Download sources:

| File | URL |
|---|---|
| Base, text encoder, VAEs | `https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/<folder>/<file>` (pinned revision `1c41cfca8ebba91d0af792a05c5761fb2c3a7975`) |
| Character Swap V1.5 | `https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA/resolve/main/h3_character_swap_v1.5.safetensors` |
| Turbo 8-step 768p | `https://huggingface.co/lightx2v/Minimax-h3-Turbo/resolve/main/minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors` |
| SAM 3.1 | `https://huggingface.co/Comfy-Org/sam3.1/resolve/main/checkpoints/sam3.1_multiplex_fp16.safetensors` |

### Rules

- **Use V1.5, never V1, never both.** V1.5 was trained *from* V1 and replaces it. The model card states it must not be stacked on V1. The app ships with V1.5 only; V1 (`h3_character_swap_pro4500_1000.safetensors`) is not offered.
- **LoRA filename.** The upstream workflow refers to `h3-v2-challenge-eval-20261013/v2-1000.safetensors` (the internal name). The app uses the published name `h3_character_swap_v1.5.safetensors` directly in `LoraLoaderModelOnly`. No renaming or copying.
- **Turbo LoRA.** The tested recipe uses the **768p** 8-step v1.0 Turbo file. This PC has a different file, `minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors` (SHA `2339acdf…`), which is the non-768p build. The installer downloads the 768p file; the app must not fall back to the other one silently.
- **Not in the recipe.** `qwen3vl_32b_minimax_h3_int4_convrot` and `minimax_h3_video_vae_int8_convrot` exist on this PC. They are not part of the qualified recipe and are not used by default. They may be evaluated later as a low-memory profile (see §10).
- **Every model is checked** by size on start and by SHA-256 in the installer, exactly as `upscale\install.ps1` does.

---

## 4. Hardware and runtime

| Item | Requirement | This PC |
|---|---|---|
| GPU | NVIDIA, CUDA. Upstream qualified on **24 GB** (RTX 4090) | RTX 5060 Ti **16 GB** — below the tested card |
| VRAM policy | Normal offloading. Never `--highvram` or `--gpu-only` (full residency ran out of memory even on 24 GB) | Use defaults |
| System RAM | Offloaded weights (≈21 GB base + ≈16 GB encoder) live in RAM. Plan for **64 GB** and a large page file | Check before release |
| ComfyUI | ≥ 0.37.0 (qualified on commit `79be670e`) | 0.45.0 |
| h3-relay | 2.0.x | 2.0.2 |
| comfy-kitchen | Needed for `comfy kitchen attention` | Present (used by the upscaler) |
| FFmpeg + FFprobe | Must be on the **PATH of the ComfyUI process** (`H3RelayPrepareSource` calls them) | ffmpeg 9.0.2 via winget. `server.py` must pass its folder in `PATH` when it starts ComfyUI |
| Disk | ~53 GB first install; ~1 GB per minute of 768 output with previews | — |

**16 GB note.** The recipe has only been proven on 24 GB. On this card the defaults are the **480** canvas and a short first clip. The **768** option stays available but is marked "may run out of memory" until it has been tested here. Out-of-memory errors are caught and reported in plain words (§8.4).

---

## 5. The pipeline

This is the H3 Relay 2.0 Character Swap API graph, which the app builds in `workflow.py`. Node ids are kept from upstream so saved metadata stays readable.

| # | Stage | Nodes | What happens |
|---|---|---|---|
| 1 | Load models | `UNETLoader` → `MiniMaxH3SigmaShift` → `ModelAttentionBackend` → `LoraLoaderModelOnly` (Turbo) → `LoraLoaderModelOnly` (Swap V1.5) | Base + sigma shift + attention backend + both LoRAs at 1.0 |
| 2 | Text encoder | `CLIPLoader` (type `minimax`) → `SelectCLIPDevice` → `H3RelayTextMemory` | Qwen3-VL encoder; Text Memory frees the VAEs while it encodes |
| 3 | VAEs | `VAELoader` ×2 | Video VAE fp16 and audio VAE fp32 |
| 4 | Prepare source | `LoadVideo` → optional `Video Slice` → `H3RelayPrepareSource` | Trim video and audio to the requested range, prepare at 24 fps and fit the H3 canvas |
| 5 | Find the person | `ImageFromBatch` → `SAM3_Detect` | Automatic selection uses the first frame of the excerpt. Point selection uses the chosen frame and the mask containing the click |
| 6 | Track + clean | SAM3 video tracking, mask expansion and preview | Automatic selection tracks forward and recovers empty masks. Point selection tracks in both directions. Empty frames remain empty when the point-selected person leaves the shot |
| 7 | Plan windows | `H3RelayWindowPlan` | Split the clip into generation windows with overlapping history |
| 8 | Loop per window | `StartLoop` → `H3RelayWindowInputs` → `MiniMaxH3ReferenceToVideo` → `H3RelayApplyHistory` → `VAEEncode` → `H3RelayApplyEditMask` → `MiniMaxH3AddGuide` → `H3RelaySamplingMemory` → `SamplerCustomAdvanced` → `LTXVSeparateAVLatent` → `VAEDecode` → `H3RelayAppendWindow` → `EndLoop` | Condition on source window + reference image + source audio, carry history from the previous window, sample 8 steps, decode, append |
| 9 | Finish | `H3RelayFinishWindows` → `CreateVideo` → `SaveVideo` | Join windows, trim to the exact source frame count, mux the **source** soundtrack, write MP4 |

---

## 6. Settings

### 6.1 Locked (the qualified recipe — not shown in the UI)

Changing any of these breaks the tested recipe. They live in `workflow.py` as constants, the same way the upscaler fixes its engine settings in `job_settings`.

| Setting | Value | Node |
|---|---|---|
| Steps | **8** | `BasicScheduler` |
| CFG | **1.0** | `CFGGuider` |
| Sampler | **er_sde** | `KSamplerSelect` |
| Scheduler | **normal** | `BasicScheduler` |
| Denoise | 1.0 | `BasicScheduler` |
| Sigma shift | video **12.0**, audio **3.0** | `MiniMaxH3SigmaShift` |
| Swap LoRA strength | **1.0** | `LoraLoaderModelOnly` |
| Turbo LoRA strength | **1.0** | `LoraLoaderModelOnly` |
| Attention | `comfy kitchen attention` | `ModelAttentionBackend` |
| Weight dtype | `default` | `UNETLoader` |
| Frame rate | 24 fps | `H3RelayWindowInputs` |
| Reference history | on | `H3RelayWindowInputs` |
| History audio | `source` | `H3RelayWindowInputs` |
| Reference image size | `match` | `MiniMaxH3ReferenceToVideo` |
| Target audio guide | on; first-frame guide off | `H3RelayApplyHistory` |
| Window schedule | `adaptive` | `H3RelayWindowPlan` |
| Missing audio | `silence` | `H3RelayPrepareSource` |
| Final audio | `source` | `H3RelayFinishWindows` |
| Output | MP4, H.264, re-encode, CRF 16 | `SaveVideo` |
| SAM refine iterations | 2 | `SAM3_Detect` |
| SAM track | detection 0.5, max 1 object, detect every frame | `SAM3_VideoTrack` |
| Recover empty frames | on | `H3RelayRecoverMasks` |

### 6.2 User settings (validated on the server)

The server rejects anything outside these ranges with HTTP 400 and a plain message, like the upscaler's `job_settings`.

| UI control | Key | Default | Allowed | Effect |
|---|---|---|---|---|
| Quality | `resolution` | `"480"` on < 20 GB VRAM, else `"768"` | `"480"` (≤ 0.5 MP), `"768"` (≤ 1.0 MP) | Output canvas pixel budget |
| Start / End | `clip_start`, `clip_end` | `0`, `null` | Source seconds, end after start | Selects video and audio before the 24 fps workflow. Older API clients can still send `duration_seconds` for a prefix |
| Target point | `anchor_frame`, `point_x`, `point_y` | unset | Excerpt frame from zero, normalized coordinates from 0 to 1 | Seeds tracking on the clicked performer |
| Who to replace | `subject` | `"person"` | 1–120 printable chars | SAM text query, e.g. "woman in red jacket" |
| Which match | `selection` | `largest` | `largest`, `leftmost`, `rightmost`, `index`, `point` | Picks one person when several match |
| Match number | `index` | 0 | 0–15 (only with `index`) | Used with `selection = index` |
| Detection sensitivity | `threshold` | 0.35 | 0.10 – 0.90 | Lower finds more candidates |
| Mask growth | `expansion_px` | 64 | 0 – 256 | Room for different hair, clothes, silhouette |
| Window | `window_frames` | 124 (≈5.2 s) | 22, 39, 56 … 362 (17n + 22) | Frames generated per pass |
| History | `history_frames` | 18 | 0, 1, 18, 35 … 341 (17n + 18) | Frames carried into the next window for continuity |
| Seed | `seed` | random, shown | 0 – 2⁶⁴−1 | Re-roll for a different take |
| Seed mode | `seed_mode` | `fixed` | `fixed`, `increment` | Same seed for every window, or +1 per window |
| Prompt | `prompt` | template (§7) | 1–2000 chars | Character + performance directions |
| Notes | `notes` | empty | 0–1000 chars | Saved in the sidecar JSON only |

Rules:

- `history_frames` must be smaller than `window_frames`.
- Keep the upstream defaults (124 / 18) unless continuity at the joins is poor (§9).
- Defaults in the sidecar JSON make every result reproducible: same inputs + same settings + same seed → same output.

---

## 7. Reference, prompt and source guidance

### 7.1 Character reference image

The reference is what the model copies. Its quality decides the result more than any setting.

| Do | Avoid |
|---|---|
| One character, alone in the frame | Groups, or a second face in the background |
| Face clearly visible, eyes open, roughly front or ¾ view | Profile-only, sunglasses, masks, heavy motion blur |
| Hair and outfit fully visible (waist-up minimum, full body best) | Tight face crops when the source shows the whole body |
| Even light, plain or simple background | Busy scenes, strong colour casts |
| ≥ 768 px on the short side, PNG/JPEG/WebP | Tiny, compressed, watermarked images |
| Similar framing to the source person | Seated reference for a standing, walking performance |

Stylised characters (anime, 3D, illustration) are supported; V1.5 keeps stylised faces and hair better than V1.

### 7.2 Source video

- **One continuous shot.** No cuts. Cuts break tracking and continuity.
- **Choose a frame where the person is clearly visible.** In Point mode, SAM tracks in both directions. Automatic match options use the first frame of the excerpt.
- Start with a **short test** (about 5 s = one 124-frame window) before running a long clip.
- Clear view of the person. Heavy occlusion (crossing people, objects in front) is a known weak spot.
- Any frame rate and size; the app normalises to 24 fps and the 32-px grid. Containers: MP4, MOV, WebM, MKV.

### 7.3 Prompt

The native reference node receives the source performance as **`<Video 1>`** and the character reference as **`<Picture 1>`**. Use these tokens. The recommended template from the model card:

```
Replace the selected person in <Video 1> with the character in <Picture 1>.
Keep the reference character's face, hair and clothing. Follow the source
performance's pose, gaze, expression and movement. Preserve the scene and the
other people.
```

The UI pre-fills this template and offers a **prompt builder** with three optional fields that are inserted into it:

| Field | Example | Inserted as |
|---|---|---|
| Who is being replaced | "the man in the grey hoodie on the left" | "Replace **the man in the grey hoodie on the left** in <Video 1> …" |
| Character details | "silver bob haircut, green eyes, black leather jacket, red scarf" | "The character has **…**." after sentence 1 |
| Keep / extra direction | "keep the coffee cup in her hand" | Appended at the end |

Prompt rules shown as hints:

- Describe the **character's identity** (face, hair, clothing, colours). Do not re-describe the scene; the scene comes from the video.
- Name what must survive: objects held, other people, background.
- Be concrete and short. Adjectives the reference does not show tend to drift.
- No negative prompt: CFG is 1, so a negative prompt has no effect.

---

## 8. User interface

The layout, components, colours, icons, cards, progress ring, History panel and delete confirm are taken from Xync-image-upscale. Only the content changes.

### 8.1 Layout

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ ✕ Xync-swap-character                       ● Engine ready     [▦ History]  │
├───────────────────┬─────────────────────────────────────────┬────────────────┤
│ 1 Source video    │                                         │ History        │
│  [▶ thumb] clip.mp4│     ┌───────────── stage ─────────────┐  │ ┌──┐ ┌──┐     │
│  1920×1080 · 8.3 s│     │  Source │ Mask │ Result │ Compare│  │ │▶ │ │▶ │     │
│                   │     │                                   │  │ └──┘ └──┘     │
│ 2 Character       │     │        synced video players       │  │ ┌──┐ ┌──┐     │
│  [ref thumb]      │     │        wipe divider in Compare    │  │ │▶ │ │▶ │     │
│                   │     └───────────────────────────────────┘  │ └──┘ └──┘     │
│ 3 Who to replace  │   ▶ ❚❚  ──●──────────── 00:03 / 00:08      │                │
│  [person      ]   │   [Fit] [1:1] [−][+]       [⬇ Download MP4] │                │
│  Largest ▾ [Find] │                                           │                │
│                   │                                           │                │
│ 4 Quality         │                                           │                │
│  [480 Fast][768 HQ]│                                          │                │
│  Start / End      │                                           │                │
│                   │                                           │                │
│ 5 Prompt          │                                           │                │
│  [template…    ]  │                                           │                │
│  + Builder        │                                           │                │
│                   │                                           │                │
│ ▸ Advanced        │                                           │                │
├───────────────────┤                                           │                │
│ 832×480 · 200 fr · 2 windows                                  │                │
│ [ Swap character ]│                                           │                │
└───────────────────┴───────────────────────────────────────────┴────────────────┘
```

### 8.2 Settings column (left)

| Card | Contents |
|---|---|
| **1 Source video** | File picker, clip start/end times and buttons to mark the preview playhead. Shows poster frame, name, size, duration and fps |
| **2 Character** | Image picker. Shows the reference and a quality hint (e.g. "Low resolution — use 768 px or more") |
| **3 Who to replace** | Subject text, automatic match options and **Point on chosen frame**. **Find person** previews sampled frames from the selected range (§8.5) |
| **4 Quality** | **480 · Fast** / **768 · Best**. On < 20 GB VRAM the 768 segment carries a "may run out of memory" note |
| **5 Prompt** | Textarea pre-filled with the template. Builder fields from §7.3. Notes field |
| **Advanced** (collapsed) | Mask growth, Detection sensitivity, Window, History, Seed + dice button, Seed mode |
| **Submit bar** | Live estimate: output size, frame count, number of windows. Primary button **Swap character**; disabled until video, reference and an engine-ready status exist |

### 8.3 Stage (centre)

- Tabs: **Source**, **Mask** (source with the expanded mask overlay), **Result**, **Compare**.
- **Compare** plays source and result in sync with a draggable wipe divider (the upscaler's divider, applied to two `<video>` elements locked to one clock).
- Transport: play/pause, scrubber, frame step (← →), time code. Space toggles play.
- Zoom: Fit, 1:1, − / +, scroll to zoom, drag to pan — same behaviour as the upscaler.
- **Download MP4** saves the result with the source soundtrack.

### 8.4 Progress

The upscaler's progress ring card over the stage, with these steps:

`Upload → Queue → Find person → Window 1/N … N/N → Encode → Finish`

- Window progress comes from the ComfyUI websocket (`executing` / `progress` events for the loop body), mapped to "Window k of N, step s of 8".
- Elapsed time and an estimate after the first window completes.
- **Cancel** removes the job from the queue or interrupts only this job (same logic as the upscaler's `cancel`).
- Plain-language errors:

| Engine error | Message shown |
|---|---|
| CUDA / out of memory | "Ran out of graphics memory. Use 480 quality, a shorter window, or a shorter clip." |
| SAM found nothing on the selection frame | Choose a clearer frame or change the subject description. |
| FFmpeg not found | "FFmpeg is missing. Run Install.bat." |
| Any other | "The swap failed. See comfy.log." |

### 8.5 Mask preview ("Find person")

`POST /mask` previews the mask over sampled frames of the excerpt. Cache entries include the source, range, resolution, subject, selection, threshold and expansion. Point selection also includes the clicked coordinates and anchor frame. Change the frame or point and press **Find person** to preview a new selection.

### 8.6 History (right)

- Tiles show a poster frame of each result, duration badge, and quality (480/768).
- Hover: play a muted preview loop; bin icon → Yes/No confirm → permanent delete of the MP4, its sidecar JSON, mask previews, and its inputs if no other result uses them.
- Click: loads the result, its source, reference and every setting back into the form ("Use these settings").
- Infinite scroll, 24 per page — same as the upscaler.

---

## 9. Getting a better swap

| Problem | Fix, in order |
|---|---|
| Wrong person replaced | Make the subject text specific ("woman in the yellow dress"); use Leftmost/Rightmost/Number; check with Find person |
| Edges of the old person visible (old hair, old clothes) | Increase Mask growth (64 → 96–128). The new character can only occupy the masked area |
| Character drifts back to the source look | Better reference (§7.1); describe the character's face, hair and clothing in the prompt; try another seed |
| Identity changes between windows | Increase History (18 → 35); keep Seed mode **fixed** |
| Visible jump at window joins | Increase History; or larger Window so there are fewer joins (more VRAM) |
| Hands, limbs, crossings look wrong | Expected weak spot (occlusion). Try another seed; trim the clip around the occlusion |
| Out of memory | 480 quality → smaller Window → shorter Length. Close the upscaler engine |
| Soft or low detail | 768 quality (if memory allows); run the result through Xync-image-upscale per frame is **not** recommended (flicker) |

The upstream card is explicit: this is an **experimental** model. Identity, timing, expressions, occlusions and cuts can drift; V1.5 is better on selected shots, not uniformly better. Review every result, especially each window join.

---

## 10. Backend specification

### 10.1 Routes

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | `web/index.html` |
| GET | `/status` | Engine ready? GPU, VRAM, missing models (by exact filename), recommended default quality |
| POST | `/upload/video` | Raw body. Max **1 GB**. Validate with `ffprobe` (must have a video stream; duration ≤ 150 s). Saved as `input/<uuid32>.<mp4\|mov\|webm\|mkv>`. Returns name, width, height, fps, duration, frame count, has-audio |
| POST | `/upload/image` | Character reference. Same validation as the upscaler's `/upload` |
| POST | `/mask` | Mask-only preview job (§8.5). Returns a job id |
| POST | `/jobs` | JSON settings (§6.2), ≤ 16 KB. Builds the graph with `workflow.py` and queues it. Returns job id |
| GET | `/jobs/{id}` | `queued` (+ jobs ahead), `running` (+ window k/N, step), `complete` (+ URL), `failed`, `cancelled` |
| POST | `/jobs/{id}/cancel` | Remove from queue, or interrupt only this prompt id |
| GET | `/library?offset=` | Paged results, newest first |
| GET | `/library/{name}` | The MP4 (`?download=1` for attachment). Supports HTTP range requests for seeking |
| GET | `/library/{name}/{poster\|source\|reference\|mask}` | Poster WebP, original inputs, mask preview |
| DELETE | `/library/{name}` | Permanent delete (§8.6) |
| GET | `/assets/*` | Static web files |

### 10.2 Files and naming

- Output: `SaveVideo` with `filename_prefix = "Swap"` → `output/Swap_00001_.mp4`. Accept only `Swap_\d+_\.mp4`.
- MP4 has no PNG text chunks, so settings go into a **sidecar** `Swap_00001_.json` written by `server.py` when the job completes: inputs, every user setting, seed, model filenames + hashes, ComfyUI and h3-relay versions, timings.
- Posters: first frame of the result via `ffmpeg -frames:v 1`, cached as WebP 256 px.
- All filenames are matched with a strict regex and resolved inside their folder, exactly like `local_file()` in the upscaler.

### 10.3 Engine launch

```
python_embeded\python.exe -s ComfyUI\main.py --windows-standalone-build
  --listen 127.0.0.1 --port 8193 --disable-auto-launch --offline
  --disable-assets --database-url sqlite:///:memory:
  --disable-all-custom-nodes --whitelist-custom-nodes h3-relay
  --input-directory  <app>\input   --output-directory <app>\output
  --user-directory   <app>\.runtime\user --temp-directory <app>\.runtime\temp
```

Environment: `AIOHTTP_NOSENDFILE=1`, and `PATH` prefixed with the FFmpeg `bin` folder (from `SWAP_FFMPEG_DIR`, else found with `shutil.which`). No VRAM flags.

`/status` reports ready only when: the engine answers, a CUDA device exists, all seven model files exist, and `/object_info` lists `H3RelayPrepareSource`, `MiniMaxH3ReferenceToVideo` and `SAM3_VideoTrack`.

### 10.4 Security

Copied from the upscaler and kept:

- Requests accepted only for host `127.0.0.1:8014`; cross-site `Origin` / `Sec-Fetch-Site` rejected.
- CSP `default-src 'self'; img-src 'self' blob:; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'`, plus `nosniff` and `same-origin` resource policy.
- Prompt and subject text are passed as node inputs only; never into a shell or a file path.
- ComfyUI listens on 127.0.0.1 only and is never exposed.

### 10.5 Installer (`install.ps1`)

Extends the upscaler installer:

1. Checks: Windows 10 1803+, `curl.exe`, NVIDIA GPU (warn under 24 GB, block under 12 GB), free disk, FFmpeg (offer `winget install Gyan.FFmpeg` if missing).
2. ComfyUI Portable (skip if present); require ComfyUI ≥ 0.37.0.
3. `h3-relay` into `custom_nodes\h3-relay` at a pinned 2.0.x tag; install its `requirements.txt` with the embedded Python.
4. The seven models in §3 with size + SHA-256, resumable (`curl -C -`), `-Verify` to re-hash.
5. Reuse shared weights that match. If a shared weight differs, download the verified copy into `.runtime/models` and give that path priority for Swap.

---

## 11. Acceptance tests

| # | Test | Pass |
|---|---|---|
| 1 | `/status` on this PC with all models | Ready; reports the missing Turbo 768p file before it is installed |
| 2 | Upload a 5 s 1080p MP4 + a PNG reference | Shows the canvas size and 120 source frames. The model pads its single window to 124 frames. |
| 3 | Find person with "person", then "man on the left" | Mask overlay on the correct person; cached on repeat |
| 4 | Full swap, 480, 5 s | MP4 with source audio, exact source frame count, sidecar JSON written |
| 5 | Same inputs + same seed again | Identical output hash |
| 6 | 12 s clip | 3 windows; no visible jump at the joins at History 18 |
| 7 | 768 on 16 GB | Either completes or shows the out-of-memory message; engine keeps running |
| 8 | Cancel during window 2 | Job stops; other queued jobs are untouched |
| 9 | Delete from History | MP4, JSON, poster and unused inputs removed |
| 10 | Request from another origin | 403 |
| 11 | Graph check | Steps 8, CFG 1, er_sde, normal, both LoRAs 1.0, V1.5 file, no V1 anywhere |

---

## 12. Licence and responsible use

- The LoRA and base model are under the **MiniMax H3 Community License Agreement**. The app does not bundle or redistribute weights; the installer downloads them from the original repositories. Show the licence links in the README and on first run.
- Swapping a real person's likeness can mislead or harm. Use characters you own or have permission to use, and do not depict real people without their consent.
- The About panel and the sidecar JSON state that results are AI-edited. Do not strip that record.

---

## 13. Sources

- Model card and files: <https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA> (`README.md`, `versions.json`, `SHA256SUMS`, `examples/README.md`, `examples/H3-Character-Swap-Relay-V2.api.json`, `training/base-model-files.json`, `training/v1.5/run-summary.json`)
- H3 Relay toolkit guide: <https://github.com/akatz-ai/h3-relay/blob/main/example_workflows/toolkit/README.md>
- Base weights: <https://huggingface.co/Comfy-Org/MiniMax-H3>
- Turbo LoRA: <https://huggingface.co/lightx2v/Minimax-h3-Turbo>
- SAM 3.1: <https://huggingface.co/Comfy-Org/sam3.1>
- Local reference implementation: `D:\llm\upscale` (server pattern, UI system, installer)
