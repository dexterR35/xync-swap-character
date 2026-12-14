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

### Choose a creation mode

In **Create video**, choose **Character swap** for a tracked performer, **Object swap** for a prop or garment, or **Motion transfer** for a full-frame rendition guided by a driving clip. Motion transfer uses MiniMax H3 video-reference conditioning. The source supplies timing and camera movement, and the reference images guide appearance. Use **Preview mask** to check the target in either tracked mode.

Open **Reference nodes** below the preview. Picture 1 is the primary reference. Add up to eight supporting images and assign each a Character, Outfit, Prop, or Location role. In a tracked swap these references affect the masked region. For several independently tracked targets, open the mask editor and choose **Add person** or **Add object**. Each target has its own references, corrections and replacement prompt.

Use the **Timeline** track to scrub the source. Drag **In** and **Out** to select the render interval on the 24 fps grid. Out marks the first excluded frame. The start and end fields also accept times in seconds. In the mask editor, each target has a color-coded correction track. Click a mark to select its target and frame, or focus the track and use the arrow keys to visit adjacent corrections.

For a batch, choose two to eight **Batch versions**. Each job gets a consecutive seed. To vary the primary reference too, choose alternate images for V2 onward. The other references, prompt and trim carry across all versions. The local queue renders one job at a time. Select a version in **Queue** to monitor or cancel it, and open a finished version from **History** to compare or download it.

### 1. Add a video and a character
- **Video:** upload a continuous shot (MP4, MOV, WebM or MKV). Under the video, enter the start and end times or scrub the source preview and use **Set start here** and **Set end here**. A range of 10–20 seconds exports a ten-second MP4 with that section’s audio.
- **Character:** one image (PNG, JPEG or WebP) with a clear face, hair and outfit.

### 2. Choose who to replace
Under **Who to replace**, choose **Point on chosen frame**, then **Choose frame and point**. Scrub to a clear frame inside the selected range, click the person’s torso and confirm with **Use this point**. Tracking runs backward and forward from that frame. **Find person** previews the mask at several times in the excerpt. The automatic Largest, Leftmost, Rightmost and Match number options select on the first frame of the excerpt.

### 3. Choose the quality

| Option | Use it for |
|---|---|
| **480 · Fast** | First tries and short tests |
| **768 · Best** | Final results |

For the full video, leave the start at zero and the end blank.

### 4. Write the prompt
Edit the prompt or use the builder. Keep **`<Video 1>`** (the source performance) and **`<Picture 1>`** (your character) in it.

### 5. Swap
Click **Swap character**. The monitor shows the progress, the current step and the video timeline. Use **Cancel** to stop.

### 6. Check and download
Play the **Result**, drag the wipe in **Compare**, then click **Download MP4**. Every result is also saved in **History** with its settings.

### Swap multiple people on the first render

Choose a source video and click **Open character & mask editor**. Start with one person. Use **Add reference photos** to assign up to nine views of that character. In **Replacement prompt**, use `<Picture 1>`, `<Picture 2>` and `<Video 1>` to refer to the photos and source. An empty field uses the project prompt. Use **Add person** for another character, then select that person's mask, photos and prompt. Each replacement runs its own MiniMax pass.

Set **In** and **Out** around the action. **Track between corrections** uses SAM to follow your target. **Paint individual frames** applies brush strokes only to the frames you mark. To adjust a tracked result, preview the masks, select the person, and choose **Touch up this tracked mask**. Step with the arrow buttons, paint or erase, and preview again.

**Generate selected range** saves the marked frames as a standalone MP4 in `output` and **History** and automatically applies the clip at its original time. Play the edited timeline from In or use **Generated clips** to play or download the short clip. **Build full MP4** in the sequence editor saves the assembled cut.

Each target has an independent SAM 3.1 description, mask color, include/exclude points and paint/erase tools. **Protect** reserves the target's pixels. **Remove with background fill** borrows visible background from nearby aligned frames and fills remaining holes from their edges. Detailed backgrounds and large moving subjects can leave visible artifacts. To reuse an earlier mask for a shorter range, open **Mask settings** and choose the person's layer under **Starting mask**.

### Cut and export a layered sequence

Open **Edit video layers** from a swap or repair project. Choose original footage, the accepted timeline, an individual generation, or **Add media** for another video or image. Set the source In and Out to insert or append a clip. The sequence In and Out control **Cut In–Out** and **Replace In–Out**. Select a timeline clip to adjust its trim, position, size or opacity. V1 carries the main picture and sound. V2 through V4 composite pictures above it in track order.

To paint or swap on added footage, mark the sequence In and Out and click **Mask In–Out**. You can narrow the range again in the mask editor. **Generate selected range** returns you to the sequence with the generated clip selected on V5 at its original position. If you recut the parent sequence during generation, the clip stays in project media for manual placement.

Cuts save in the project. **Build full MP4** assembles the current sequence at 24 fps with FFmpeg. Use **Preview exported file** or **Download MP4** when it finishes. You can return to **Swap & masks** for source-aligned corrections and rebuild the sequence after accepting them.

### Repair a finished swap

Open a swap from **History** and click **Edit characters & masks**. The timeline covers the entire finished MP4. **Original source** stays aligned even when that swap came from the middle of an upload.

1. Scrub or step through the video. Use **Set In here** and **Set Out after frame** around the error. The Out time is the first frame after the repair. You can also enter seconds, or use **I** and **O** outside a text field.
2. Select a person and choose their reference photo. **Include** and **Exclude** points guide SAM3. **Paint** and **Erase** change the mask directly on the selected frame. Add corrections on additional frames or mark the person absent. **Load original mask** shows the full mask sequence and makes it available as a starting mask. Older swaps rebuild it on demand.
3. Use **Add person** for another replacement or set their action to **Protect**. Each of the four available slots has its own mask color, exclusion color and corrections. Protected people take priority where masks overlap. Between two replacements, the earlier slot takes priority.
4. **Preview masks** lets you play or scrub the tracked masks. **Generate selected range** uses the original source and each person's references. The compositor applies those results to the current edit inside the masks.
5. Play the timeline from In to review the applied edit, or choose **Undo last repair**. **Download full timeline** saves the edited video with its soundtrack.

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
