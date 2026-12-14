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

Xync Swap Character replaces people, props, or clothing in a video using reference images. Character swaps follow the original performance and keep the source audio. Motion transfer uses a source clip to guide movement across the whole frame.

---

## 📦 First-time installation

1. Download the repository from GitHub using **Code → Download ZIP**, then extract it. You can also clone the repository.
2. On Windows 10 or 11, make sure your NVIDIA driver is installed and Git is on your PATH. Allow about **60 GB of free disk space** for a fresh install. Plan for **64 GB of RAM** and an NVIDIA GPU with **16 GB of VRAM**. Use **480 · Fast** and short clips on a 16 GB card.
3. Double-click `Install.bat` in the extracted folder. It sets up ComfyUI Portable and H3 Relay and downloads about **46 GB of models**. If it asks to install FFmpeg through Windows Package Manager, type `y`. If Windows Package Manager is unavailable, install FFmpeg and FFprobe and add them to your PATH, then run `Install.bat` again.
4. When installation finishes, double-click `Start Swap.bat` and open [Swap Character](http://127.0.0.1:8014/). Use `Start Swap.bat` for later sessions and `Stop Swap.bat` to shut it down.

If a download is interrupted, run `Install.bat` again to resume.

---

## 🎬 How to use it

1. Choose **Character swap** in **Create video**. Add a source video and a clear character reference image.
2. Under **Tracking target**, describe the person and choose how to select them. Use **Point on chosen frame** to pick them manually, then **Preview mask** to check the selection.
3. To trim the clip, set **Start** and **End** under **Source video**. Choose **480 · Fast** for a test or **768 · Best** for the final render. If you edit the prompt, keep `<Video 1>` and `<Picture 1>`.
4. Click **Swap character**. When the render finishes, use **Compare** to check the result, then click **Download MP4**. You can reopen finished renders from **History**.

Use **Object swap** for props or clothing and **Motion transfer** for a full-frame rendition. For more control, use **Reference nodes** to add supporting images, **Batch versions** for multiple takes, or the character and mask editor to work with multiple targets or repair a finished swap.

---

## 📜 Credits

- **Character Swap V1.5** and the swap workflow by [Akatz Labs](https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA) ([MiniMax H3 Community License](https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA/blob/main/LICENSE))
- **H3 Relay** by [akatz-ai](https://github.com/akatz-ai/h3-relay)
- **MiniMax H3** weights, packaged by [Comfy-Org](https://huggingface.co/Comfy-Org/MiniMax-H3)
- **Turbo 8-step** LoRA by [lightx2v](https://huggingface.co/lightx2v/Minimax-h3-Turbo)
- **SAM 3.1**, packaged by [Comfy-Org](https://huggingface.co/Comfy-Org/sam3.1)
- **ComfyUI** by [Comfy Org](https://github.com/comfyanonymous/ComfyUI)
