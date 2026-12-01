<div align="center">

<img src="web/favicon.svg" width="72" alt="Xync logo">

# Xync-swap-character

**Replace a person in a video with your character, on your own PC.**

![MiniMax H3](https://img.shields.io/badge/video%20model-MiniMax%20H3%20Ref2VA-8b5cf6?style=flat-square)
![Character Swap](https://img.shields.io/badge/LoRA-Character%20Swap%20V1.5-6d4bd1?style=flat-square)
![SAM 3.1](https://img.shields.io/badge/masking-SAM%203.1-1f6feb?style=flat-square)
![ComfyUI](https://img.shields.io/badge/engine-ComfyUI-1f1f2e?style=flat-square)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4?style=flat-square&logo=windows&logoColor=white)
![NVIDIA](https://img.shields.io/badge/NVIDIA-16%20GB%2B-76b900?style=flat-square&logo=nvidia&logoColor=white)
![Private](https://img.shields.io/badge/runs-100%25%20on%20your%20PC-2ea043?style=flat-square)

![Xync-swap-character comparing the source video and the swapped result](docs/screenshots/swap-example.png)

</div>

---

## 👋 About

Swap one person in a video for a character from a reference image. The character follows the original pose, expression and movement, and the original sound is kept.

---

## 🚀 Quick start

1. Double-click **`Install.bat`** (first time only: it downloads about 46 GB of models).
2. Double-click **`Start Swap.bat`**. Open http://127.0.0.1:8014.
3. Add a video and a character image, then click **Swap character**.

---

## 💻 What you need

| | Minimum | Better |
|---|---|---|
| **Computer** | Windows 10 or 11 | |
| **Graphics card** | NVIDIA with 16 GB memory (e.g. RTX 5060 Ti 16 GB) | NVIDIA with 24 GB (e.g. RTX 4090) |
| **Memory (RAM)** | 64 GB | 64 GB + a large page file |
| **Free disk space** | about 53 GB to install | plus about 1 GB per minute of 768 output |
| **Other** | FFmpeg (the installer checks for it) | |

> [!NOTE]
> On a 16 GB card, use **480 · Fast** and short clips, and run one swap at a time.

---

## 📦 Install

Put the `xync-swap-character` folder next to your other Xync apps (for example `D:\llm\xync-swap-character`), then double-click **`Install.bat`**.

It checks your NVIDIA card and FFmpeg, then sets up everything the app needs:

| What | Size |
|---|---|
| **ComfyUI Portable** (shared with the other Xync apps) | ~6 GB |
| **H3 Relay** nodes | small |
| **MiniMax H3 Ref2VA** video model (INT8) | 21.0 GB |
| **Qwen3-VL 32B** text encoder | 15.7 GB |
| **H3 video VAE** + **audio VAE** | 5.2 GB + 0.6 GB |
| **Turbo 8-step** LoRA (768p) | 2.0 GB |
| **SAM 3.1** (finds the person) | 1.7 GB |
| **Character Swap V1.5** LoRA | 0.2 GB |

- Run it again at any time; it skips anything already installed and resumes interrupted downloads.
- Every model is checked against its official SHA-256 fingerprint.
- `Install.bat -Verify` re-checks all model files.

---

## ⏯️ Starting and stopping

| Double-click | What happens |
|---|---|
| ▶️ **`Start Swap.bat`** | Starts the app. Open http://127.0.0.1:8014 |
| ⏹️ **`Stop Swap.bat`** | Stops the app and its private engine |

Swap uses ports **8014** and **8193**, so it runs alongside Xync-image-upscale (8012) and Image 3D (8013).

---

## 🎬 How to use it

### 1. Add a video and a character
- **Video:** one continuous shot (MP4, MOV, WebM or MKV). The person you want to replace should be visible from the first frame.
- **Character:** one image (PNG, JPEG or WebP) with a clear face, hair and outfit.

### 2. Choose who to replace
Describe the person under **Who to replace** (for example "the man in the blue jacket") and pick the match. **Find person** shows the mask on the first frame and a few later frames.

### 3. Choose the quality

| Option | Use it for |
|---|---|
| **480 · Fast** | First tries and short tests |
| **768 · Best** | Final results |

Set a **length in seconds** to use only the start of the clip, or leave it at 0 for the whole video.

### 4. Write the prompt
Edit the prompt or use the builder. Keep **`<Video 1>`** (the source performance) and **`<Picture 1>`** (your character) in it.

### 5. Swap
Click **Swap character**. The monitor shows the progress, the current step and the video timeline. Use **Cancel** to stop.

### 6. Check and download
Play the **Result**, drag the wipe in **Compare**, then click **Download MP4**. Every result is also saved in **History** with its settings.

---

## 🧠 What's behind it

| Part | Role |
|---|---|
| **MiniMax H3 Ref2VA** | Generates the new video from the source performance and your character image |
| **Character Swap V1.5** LoRA | Teaches the model to swap one person while keeping the rest of the scene |
| **Turbo 8-step** LoRA | Makes each video window render in 8 steps |
| **Qwen3-VL 32B** | Understands the prompt |
| **SAM 3.1** | Finds the chosen person and tracks them through the clip |
| **H3 video + audio VAE** | Turn the generated result back into frames and sound |
| **H3 Relay** | Splits long clips into overlapping windows and joins them back smoothly |
| **ComfyUI** | Runs it all as a private engine in the background |

**The process, step by step:** the video is prepared at 24 fps → SAM 3.1 finds and tracks the person → the clip is split into windows → each window is generated with your character → the windows are joined, trimmed to the source length, and the original soundtrack is added.

The full ComfyUI graph is in [`workflows/character-swap-api.json`](workflows/character-swap-api.json). Technical details are in [DOCUMENTATION.md](DOCUMENTATION.md).

---

## 🔒 Privacy and responsible use

- Your videos, images and results stay in this folder. Nothing is uploaded.
- Each result has a JSON record with its settings, model fingerprints and an **AI-edited** label.
- Use characters and likenesses you own or have permission to use. Don't depict real people without their consent.

---

## 📜 Credits

- **Character Swap V1.5** and the swap workflow by [Akatz Labs](https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA) ([MiniMax H3 Community License](https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA/blob/main/LICENSE))
- **H3 Relay** by [akatz-ai](https://github.com/akatz-ai/h3-relay)
- **MiniMax H3** weights, packaged by [Comfy-Org](https://huggingface.co/Comfy-Org/MiniMax-H3)
- **Turbo 8-step** LoRA by [lightx2v](https://huggingface.co/lightx2v/Minimax-h3-Turbo)
- **SAM 3.1**, packaged by [Comfy-Org](https://huggingface.co/Comfy-Org/sam3.1)
- **ComfyUI** by [Comfy Org](https://github.com/comfyanonymous/ComfyUI)
