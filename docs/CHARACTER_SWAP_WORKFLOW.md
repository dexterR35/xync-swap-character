# Xync Character Swap engine specification

**Status** · Build specification for the next engine release. Nothing here is implemented yet. The shipped app is the quality and speed baseline. Every change below must beat or match that baseline in a matched test render before it becomes a default.

This revision covers the engine: masks, conditioning, window rendering, passes and assembly. Interface work is deferred and listed briefly at the end. Each claim is tagged with the source it was checked against. **Verified** means checked in the installed code or the published model card. **Proposed** means a design that still needs a test render.

[Build documentation](../DOCUMENTATION.md) · [Current graph](../workflows/character-swap-api.json) · [Graph builder](../workflow.py) · [Job server](../server.py) · [Engine launch](../engine.py)

## Sources checked

| Source | Version | What it settles |
| --- | --- | --- |
| H3 Relay (`custom_nodes/h3-relay`) | 2.0.2, installed | Window planning, history, edit mask, mask tools, window checkpoints |
| ComfyUI `comfy_extras/nodes_minimax_h3.py` | Installed, ComfyUI 0.45.0 | Reference node inputs and image sizing |
| [Character Swap LoRA card](https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA) | V1.5 | Recipe, prompt, stated limits |
| Relay reference graph `example_workflows/toolkit/H3-Character-Swap.api.json` | 2.0.2 | Upstream graph to compare against |
| [OpenJutsu node pack](https://github.com/D3voz/comfyui-h3-oneclick-swap) | Commit `e44a56e`, 29 Oct 2026 | Multi-person passes, mask headroom, grey guide, cut detection |
| [Higgsfield Genjutsu](https://higgsfield.ai/genjutsu/) and [help center](https://higgsfield.ai/creator-hub/help-center/tools/how-do-i-use-genjutsu) | Read 3 Dec 2026 | Product behaviour only |
| Xync result sidecars `output/Swap_*.json` | 22 renders | Measured run times |

## The current recipe is the upstream recipe

**Verified.** Xync's graph matches Relay's reference Character Swap graph node for node. The only difference is the LoRA file name. Xync's default prompt is the LoRA card's recommended prompt word for word.

| Setting | Value | Source |
| --- | --- | --- |
| Base model | MiniMax H3 Ref2VA INT8 | Card |
| Character Swap LoRA | V1.5 at strength 1.0 | Card |
| Turbo LoRA | FL2V Turbo 8-step 768p at strength 1.0, required | Card |
| Sampler | 8 steps, `er_sde`, `normal` schedule, CFG 1 | Card, Relay graph |
| Window / history | 124 / 18 | Relay graph. This is the only pair Relay has rendered and reviewed on a GPU |
| Reference images | One, as `<Picture 1>` | Card |
| Reference image size | `match` | Relay graph |
| Mask growth | 64 px Euclidean | Relay `H3RelayExpandMask` default |

The card describes the model as "experimental" and says identity, source timing, expressions, occlusions and cuts "can still drift." It states no limits for multiple people, profile views, hands or props. Better swaps therefore come from better masks, cheaper recovery from bad windows and better assembly, not from retuning the sampler.

## Known limits of the current engine

All points in this section are **verified** in the installed code.

### Output is regenerated, not composited

- `H3RelayApplyEditMask` starts the masked latent from the encoded source plate and sets a noise mask. The whole frame is still decoded by the video VAE. `H3RelayFinishWindows` reports `body_composited: False`, and Relay's toolkit guide says output "is not pasted back through the mask."
- `pool_edit_mask` widens the mask to 32 px blocks with `max_pool2d` and merges it across each latent time span of 1 or 4 frames.
- Result: the background and other people pass through the VAE and can soften or shift. The edit region is coarser than the SAM outline.

### Mask selection and recovery can change identity

- Detection runs only on frame 0 (`first_frame` → `SAM3_Detect`). A person who enters later cannot be selected.
- `H3RelayRecoverMasks` re-detects empty frames and applies the same Largest, Leftmost, Rightmost or Index rule. If the target is missing, it can pick a different person.
- Recovery calls `SAM3_Detect` with a fixed threshold of 0.35. The app's Detection sensitivity setting affects only frame 0.
- `H3RelayExpandMask` stops on any empty frame. `H3RelayLoadMask` only rejects frames that a `present` array marks missing, and `H3RelaySaveMask` never writes that array. A saved mask with a lost track would load without error.

### One reference image

- `MiniMaxH3ReferenceToVideo` accepts up to 9 images, 3 videos and 3 audio clips. It uses only the first image of each image input (`img[:1]`).
- The card documents one character image. Relay's `H3RelayWindowedEdit` also keeps only the first reference image.
- `ref_image_size="match"` scales the reference down to the output's pixel area, about 0.5 MP at the 480 preset. `"max"` keeps up to a 2048 px short edge. The node's tooltip calls `max` "best identity fidelity" and says it "can be several times slower."

### Memory and speed

- `H3RelaySamplingMemory` reserves a 17 GiB activation estimate, measured on 24 GB cards. Its effect on a 16 GB card has not been measured.
- Measured run times on the reference machine (RTX 5060 Ti 16 GB), from result sidecars:

| Clip | Preset | Frames | Run time |
| --- | --- | --- | --- |
| 5 s | 480 | 120 | 433–555 s |
| 30 s | 480 | 697–721 | 3185–3240 s (about 4.4 s per frame) |
| 30 s | 768 | 721 | 7989 s (about 11 s per frame) |

A failed window currently means rerendering the whole clip.

## Improvements, in build order

### 1. Reliable masks

**Proposed.**

1. **Keep the same person during recovery.** Re-detect with the user's threshold. Among detections, pick the one with the highest overlap with the nearest tracked frame, not the selection rule. Record recovered frames in the job report and flag frames whose mask area or centre jumps sharply.
2. **Headroom and temporal hold.** Replace the uniform 64 px growth with OpenJutsu's `person_mask` method (MIT): headroom above the top of the person only, sized as a share of that person's height (OpenJutsu default 0.2), plus a max-pool over a few neighbouring frames (default 4) so a quick duck does not shrink the region. Compare it with 64 px on the same clip.
3. **Save and reload the reviewed mask.** Save the recovered mask before expansion with `H3RelaySaveMask`. Load it with `H3RelayLoadMask` and skip the SAM branch for later renders. Before loading, Xync must reject any empty frame itself, because the loader does not.
4. **Manifest.** Store the source hash, prepared frame count and dimensions, crop policy, SAM settings, recovery report and the mask file's SHA-256. A changed source, length or crop makes a new mask revision. A changed character, seed or prompt reuses it.

The installed `H3RelayRefineMask` can correct one frame from a prior mask and points. It needs at least one include point and returns one frame, so splicing it into the sequence is Xync code.

### 2. Window checkpoints and rerender from window N

**Verified building blocks, proposed wiring.**

- `H3RelayWindowedEdit` saves exact windows and rerolls from any window, but it has **no mask input**. It edits the whole frame and cannot replace Xync's graph.
- `H3RelayReviewWindows` is the right piece. It sits between `H3RelayWindowPlan` and the native loop, restores saved windows and tags pending windows so `H3RelayAppendWindow` saves them. Relay's Person Removal workflow uses it this way.
- It keys saved windows on workflow ID plus node ID (`removal_cache.scope_key`). Through the API, the workflow ID is empty and the node ID is stable, so the key stays stable.
- The ComfyUI page normally writes the `window_controls` JSON that locks earlier windows. Xync must send it itself, with each locked window's record ID.
- Checkpoints are stored under `output/__h3_removal_cache/` and are never deleted automatically. Xync needs its own cleanup.

This gives resume after a crash or restart, and "rerender from window N" while keeping earlier windows. Later windows must be rerendered, because they use the changed window as history.

### 3. Reference image size

**Proposed experiment.** Render the same clip, mask and seed with `ref_image_size` set to `match` and `max`. Record identity, sampling time and peak VRAM on the 16 GB card. Make `max` the default only if identity improves at an acceptable cost.

### 4. Paste-back through a feathered mask

**Proposed.** After `H3RelayFinishWindows`, composite the generated frames over the prepared source through a feathered copy of the reviewed mask, then encode. Outside the feather the source must pass through unchanged. Open question: whether the next window's history should use raw or composited frames. Raw frames are what the model was tested with, so start with raw history and composite only the final output.

Multi-person passes and any regional edit depend on this step.

### 5. Two or three people: one pass per person

**Proposed, following OpenJutsu's Montage approach.**

- Track each selected person separately and give each a stable track ID.
- Render one masked pass per person, with only that person's mask and photo as `<Picture 1>`. Pass 1 edits the source. Each later pass edits the previous pass's composited result.
- OpenJutsu limits Montage to two replaced people per clip and shortens clips where more would be on screen. Start with the same limit.
- Without step 4, every extra pass sends the whole frame through the VAE again.
- When two people are close, their 32 px edit blocks overlap. Test two people standing apart and two people crossing before enabling this.

Each pass adds its own window count. Two people on a 30 s shot at 480 means roughly 1.8 hours on the reference machine.

### 6. Several shots

**Proposed.** Detect hard cuts, track and render each shot separately, and reset generated history at every cut. Leave shots without the character unchanged. Assemble at the original frame boundaries and mux the source soundtrack once. A change to one shot invalidates only that shot and the final assembly.

OpenJutsu's `find_shots` is a usable starting point: it measures the mean grey-level change between downscaled frames and counts a cut when the change exceeds 40 and is 2.5 times the local median.

### 7. Several images of one character

**Proposed experiment.** Neither the card nor Relay documents more than one image. Compare one image with two or three (for example full body plus side face) on the same mask, seed and windows. Add a separate image input per picture, because each input passes only its first image. Keep one image as the default until the test shows a gain.

### 8. Prompt format

**Proposed experiment.** OpenJutsu writes prompts in H3's structured layout: `subject_definitions:`, `summary:`, `retention_analysis:` and `detailed_description:`. ComfyUI's H3 code recognises `subject_definitions:` as a native prompt form. OpenJutsu uses the base model with a different speed LoRA, not the Character Swap LoRA. Compare its layout with the card's prompt before switching.

### 9. Research only

- **Grey motion guide.** OpenJutsu's `H3GreyMannequins` turns the replaced people into blurred grey figures in the reference video and says so in the prompt, so the original look cannot leak back. The Character Swap LoRA was trained with the real source as `<Video 1>`, so this input is untested with it.
- **Face, outfit and prop edits.** At the 480 preset a 512×928 frame is 16×29 edit blocks, too coarse for a face-only region. The LoRA is documented only for whole-person replacement. These need another model or a crop-and-upscale method. OpenJutsu delegates face fixes to a separate FaceRefine pack.
- **Speed.** Relay documents a native sparse-attention option (`BlockSparseAttention`, `sol-attn`) as an experiment, with no claim of equal quality.

## OpenJutsu reference

Checked at commit `e44a56e`. MIT licence.

| Feature | How it works | Use in Xync |
| --- | --- | --- |
| Models | Ref2VA INT8 with `DMAD_4step` LoRA. No Character Swap LoRA | Results do not predict the Character Swap LoRA |
| Several people in one pass | Up to 4 pictures. Picture N is tied to Subject N in a structured prompt; others are told to stay unchanged | Experiment only |
| One pass per person | Montage: each pass sends one photo as `<Picture 1>` and masks only that person. At most 2 passes per clip | Step 5 |
| Mask | Headroom above the head, scaled to person height; temporal hold | Step 1 |
| Grey guide | Blurred grey figures in the reference video; lips kept darker so mouth motion reads | Research |
| Cuts | Frame-difference cut detection | Step 6 |
| Role matching | A separate 8B vision model matches tracks to named roles | Not installed; not planned |
| Reuse | Run name from a hash of source, pictures and settings; resume handled by the Context-Loop pack | Xync uses Relay checkpoints instead |

## Higgsfield Genjutsu reference

Product behaviour only. The pages do not name the model or describe masks, tracking, or how a reference is tied to a person.

- **Modes.** Objects swap changes what you point at and leaves the rest of the shot. Motion transfer keeps the motion and camera and builds a new scene.
- **Limits.** Input video 4–30 seconds, up to 30 images, output 480p, 720p or 1080p.
- **Prompt.** Optional; presets or references can drive the edit.
- **Also offered.** Batch versions from one setup, and a before/after wipe.

Xync's local limits stay as they are. Motion transfer would be a separate graph and is out of scope.

## Jobs, persistence and cache keys

**Proposed.**

- Keep the aiohttp server as the job owner and the private ComfyUI process as the GPU worker.
- Persist job and pass state so a job survives a server restart. Record the ComfyUI prompt ID per pass and use `/history` to reconcile after a dropped WebSocket.
- Count progress by planned pass and window IDs so repeated events cannot double-count.
- Record the ComfyUI and Relay versions, model hashes and graph version in each result, as today.

| Asset | Reused when these are unchanged |
| --- | --- |
| Prepared shot | Source hash, frame range, crop, preset |
| Mask | Prepared shot, selection, SAM settings, recovery and correction revisions |
| Window checkpoint | Mask, reference pixels, prompt, seed, sampler, models, window plan (Relay computes this key) |
| Pass result | All of its windows, plus the input plate revision |
| Export | Accepted shots and passes, source audio, encoder settings |

## Validation

Every change is compared with the unchanged baseline on the same clip, preset, seed and window plan.

| Step | Pass criteria |
| --- | --- |
| Masks | No identity switch on a clip where the target leaves and re-enters. A saved mask with an empty frame is rejected. Saved-mask rerenders run no SAM nodes |
| Checkpoints | Kill the engine mid-render and resume. Earlier windows keep identical frame hashes. Rerender from window 2 keeps window 1 identical |
| Reference size | Identity judged side by side; time and peak VRAM recorded |
| Paste-back | Pixels outside the feather match the prepared source before encoding |
| Two people | Apart and crossing clips; neither person's face is altered by the other's pass |
| Several shots | Original cut positions, frame count and audio sync preserved. Editing one shot reuses the others |

Test clips: a 5 s solo clip with head turns, a 30 s clip crossing several windows, a target who leaves and re-enters, two people apart, two people crossing, and a three-shot edit with an untouched middle shot.

## Interface work (deferred)

Kept from the previous revision for later: person tabs with stable colours, per-frame mask correction with include and exclude points, a full-canvas progress view with window and step counts, exact-frame compare with mask outline, presets, and batch variants. Build them on the engine steps above.

The previous revision of this document is in [CHARACTER_SWAP_WORKFLOW.previous.md](CHARACTER_SWAP_WORKFLOW.previous.md).
