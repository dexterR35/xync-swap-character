# Xync Character Swap implementation specification

**Status** · Build specification for a future release. The current application is the performance and compatibility baseline.

The target workflow is **import → review shot boundaries → select people → correct masks → assign character references → render → review → export**. Start with one target in one shot. Add up to three targets per shot, then extend the edit across shots with the same player and timeline. Save the original performance, reviewed masks and motion guides so they can be reused when the cast changes.

The [build documentation](../DOCUMENTATION.md) describes the shipped interface. This specification uses [OpenJutsu's node pack](https://github.com/D3voz/comfyui-h3-oneclick-swap#included-nodes) as a reference for shot detection, track reuse and grey motion guides. Xync keeps its own UI, job model and ComfyUI graph.

## Current behavior and what can be improved

| Area | Xync today | Proposed change |
| --- | --- | --- |
| Source and motion | H3 Relay prepares the source at 24 fps. Each window passes the original performance to H3 as a video reference. | Save the prepared plate and a reusable guide. Add a grey guide as an optional input after testing it against the original performance. |
| Tracking and mask | SAM 3.1 selects and tracks one person. Xync saves up to four overlay previews. Full renders submit the tracking graph again. | Save each selected person's full, recovered mask. Load it directly for later renders and derive expansion from the saved mask. |
| Character reference | One image reaches the H3 node. | Give each character a labeled reference set. Pass each selected image into its own H3 image socket. |
| Multiple people | One target person per render. | Bind two or three selected source tracks to character sets and render them sequentially. |
| Face, body, outfit and props | One prompt and one person mask govern the edit. | Use labeled images for appearance and separate tracked regions when only one part or object should change. |

[Current ComfyUI graph](../workflows/character-swap-api.json) · [Graph builder](../workflow.py) · [Job and preview cache](../server.py)

## Genjutsu product review and Xync decisions

Higgsfield publishes two editing intents. **Object Swap** performs a localized edit such as replacing a person, outfit or product. **Motion Transfer** uses the performance to build a different scene around it. The product page also demonstrates batch variants and synchronized before/after comparison. The help center describes reusable image sources and an optional prompt. These sources document user-facing behavior. Higgsfield's implementation graph and tracking internals are unspecified in those sources. [Genjutsu product page](https://higgsfield.ai/genjutsu/) · [Genjutsu help center](https://higgsfield.ai/creator-hub/help-center/tools/how-do-i-use-genjutsu)

| Product behavior | Xync decision |
| --- | --- |
| Localized replacement and whole-scene motion transfer are separate intents. | Ship localized replacement first. Qualify full-scene motion transfer as a separate future graph and review flow. The saved source performance and motion guide can be inputs to either design. |
| A basic swap can run with references and a preset. | Offer **Person**, **Face**, **Outfit**, and **Prop** presets where the corresponding mask path has passed validation. A preset selects the edit region, suggests reference roles and builds the engine prompt without requiring prose from the user. An optional instruction can refine the result. |
| Named references can be attached again and addressed in a prompt. | Select from local project and saved character assets. Show role-labeled thumbnails for the references used in the active pass and keep the attachment tied to its asset ID. Compile those IDs to the correct `<Picture N>` slots when the graph is submitted. Show an unresolved reference before queueing if an attachment was removed. |
| Several versions can share one source setup. | Add **Create variants** to an approved shot or project. Select several saved character or wardrobe sets, freeze the source and reviewed track per revision, and submit one explicitly named job per output. Show variant count and summed H3 windows before queueing. Run through the normal GPU queue and allow retrying only failed variants. |
| Before/after review compares the same moment in both clips. | Extend Xync's existing Compare wipe with the prepared frame index for precise pause, step and variant switching. Show the original and result at that frame and offer the mask outline for edge review. Enable comparison during review, after the generation canvas has released playback. [Current Compare implementation](../web/studio.js) |

For a **localized edit**, make the protected content explicit in the preset. **Face** keeps hair and outfit by default and uses a face matte that excludes them. **Outfit** protects the visible head and hands. **Prop** protects the person and foreground occluders where they cross the object. Add margin to the H3 generation mask where needed, then composite through the reviewed matte over that pass's source plate. At alpha zero the source plate must pass through unchanged before final encoding. Compare at the exact same frame on head turns, speech, contact and occlusion boundaries. A tighter face or prop matte is a separate quality test from full-body replacement. [Genjutsu face-swap workflow](https://higgsfield.ai/blog/a-simple-guide-to-face-swap) · [H3 Relay latent mask pooling](https://github.com/akatz-ai/h3-relay/blob/v2.0.2/h3_relay/toolkit.py)

Use one clear primary reference for the basic preset. Add profile, outfit or prop views when needed. For recurring characters, approve one reference set revision before applying it across shots. A per-shot reference override can add a needed angle while keeping the agreed identity and wardrobe. Validate native Ref2VA's **nine image slots** and the model card's **12 mixed inputs** against what each H3 call actually receives, including the video and audio guides. Genjutsu's published **4–30 second** input range and **30 image** allowance belong to its hosted product. Xync keeps its local limits and uses the existing 480/768 presets and Relay shot/window plan. [Genjutsu input limits](https://higgsfield.ai/creator-hub/help-center/tools/how-do-i-use-genjutsu) · [Genjutsu multi-character guide](https://higgsfield.ai/blog/two-characters-one-scene-ai-video) · [MiniMax Ref2VA limits](https://huggingface.co/MiniMaxAI/MiniMax-H3#model-variants-and-input-specifications)

## Save and reload a full mask

### ComfyUI wiring available today

1. Keep Xync's **Prepare Source → SAM detect → select → track → recover** branch. Check the first, middle and last frame, plus crossings and occlusions. The source person should be visible in the first frame in the current selection flow.
2. Connect `recover` output 0 to **Save Mask Sequence** (`H3RelaySaveMask`). Connect `prepare` output 5 (`source_frames`) to its `frames` input. Use a unique prefix such as `shots/shot-01/person-a`. This writes a binary `.npz` under the ComfyUI output directory. Save the recovered mask before expansion so the same track can fit a different hairstyle or outfit later.
3. Put the saved `.npz` under the ComfyUI input directory. In your Xync instance those directories are `output` and `input` inside the project. Set **Load Reviewed Mask Sequence** (`H3RelayLoadMask`) to that relative input path. Connect `prepare` output 0 to `images` and output 5 to `source_frames`. Set `expansion_px` to the desired margin, using Xync's existing 64 px as the baseline at the same prepared resolution.
4. Connect load output 0 (`expanded_person_mask`) to `window.mask` in place of `expand_mask` output 0. Load output 1 is the raw mask for inspection. Replace any sampler previews that still depend on the live SAM branch, or that branch can still execute. Each render still runs H3 sampling with its own references.

The loader validates the real frame count, can resize spatially and repeats the final mask for H3's padded tail. Xync should validate the source fingerprint, exact trim and crop as well. A matching frame count alone cannot identify the correct shot. The mask saver writes binary masks. A soft compositing matte should be generated separately from the reviewed mask after reload. [H3 Relay v2.0.2 mask nodes](https://github.com/akatz-ai/h3-relay/blob/v2.0.2/h3_relay/mask_tools.py)

### What Xync should store

Keep the files in a persistent project directory readable by the private ComfyUI instance. Save a manifest with the source hash, source range, 24 fps prepared frame count, dimensions, crop or resize policy, tracking settings and version, and a stable ID for each reviewed subject. Record the mask and motion-guide paths and checksums. Commit the manifest once all files have been written and validated. Rebuilding the crop, changing the trim or correcting the track creates a new revision. Changing a character image, seed or prompt reuses the saved shot. Mask growth can be recalculated from the saved raw mask.

OpenJutsu demonstrates the reuse pattern with `H3MontagePeople` and `H3MontageTracks`. Its reviewed track file is temporary. Xync can implement persistence with its own manifest and the Relay nodes above. [OpenJutsu tracking and reload nodes](https://github.com/D3voz/comfyui-h3-oneclick-swap#included-nodes)

## Save the motion guide separately

The **source plate** is the original prepared footage used to initialize the masked edit. The **motion guide** is the performance video H3 follows. Today both come from the same original clip. For the first version, keep the 24 fps prepared plate as the reusable original-performance guide. Use the actual prepared frame count from `prepare` output 5. The `prepared_video` output at index 8 has the real, unpadded timeline. For archival use, save a lossless video or a numbered PNG sequence. A small preview MP4 is useful for review. [H3 Relay source preparation](https://github.com/akatz-ai/h3-relay/blob/v2.0.2/h3_relay/video_prep.py)

Add a **grey motion guide** when the original face or clothes keep leaking into the result. OpenJutsu's `H3GreyMannequins` uses a tight body mask and a per-pixel height map from `H3PeopleMask`. It can optionally use separate face masks to retain more mouth movement. Xync's generation mask is expanded to leave room for the replacement, so derive the grey guide from the tight mask. Save the complete guide once per shot and set of neutralized people. See [OpenJutsu mask and grey-guide nodes](https://github.com/D3voz/comfyui-h3-oneclick-swap#included-nodes).

For a loaded guide, add a separate aligned video path to `reference_conditioning.ref_videos.ref_video_0`. Slice and pad it using the same Relay window boundaries and reference-history span as today's `window` output 5. Keep `window.source` on the plate and keep `encode_source`, `edit_mask`, target audio and generated continuation history on their existing paths. Reuse the guide across characters while letting each variant build its own generated history. The guide conditions motion and expression. It does not impose exact joints or lip sync. [H3 Relay window inputs and edit-mask implementation](https://github.com/akatz-ai/h3-relay/blob/v2.0.2/h3_relay/toolkit.py)

For the first upgrade the private Xync engine can stay on its current H3 Relay dependency. The optional OpenJutsu grey-guide node requires explicit installation and launch allowlisting in Xync's private engine, or a separately tested Xync implementation. [Xync engine launch](../engine.py)

## Character reference sets

Use one full-body or three-quarter image with the face visible as the primary reference. Add views only when they supply information the primary image lacks. The default comparison should be one strong reference versus that image plus the side face or other missing view.

| Reference | What it should supply |
| --- | --- |
| Primary | Face, hair and overall silhouette of the replacement character. |
| Front face | Identity details when the shot has close-ups or the primary face is small. |
| Side face | Profile, hairline and facial shape when the source turns. |
| Full body | Build, proportions and head-to-toe silhouette. |
| Outfit | Garment colors, cut, materials and accessories. Prefer a reference showing it worn when available. |
| Prop | Appearance of the named object. Use a separate object region when placement matters. |

The native `MiniMaxH3ReferenceToVideo` input supports **up to nine images per call** on Ref2VA. Add a separate `LoadImage` and `ref_images.ref_image_N` entry for each included image. Slots are zero-indexed in the graph and use one-based `<Picture N>` labels in the prompt. Insert slots in order and regenerate the labels when optional images are removed. A batch connected to one socket supplies only its first image in the current implementation. Face, body and outfit roles are Xync metadata expressed in the prompt. The model's inputs are generic image references. [ComfyUI reference node source](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy_extras/nodes_minimax_h3.py) · [MiniMax Ref2VA model limits](https://huggingface.co/MiniMaxAI/MiniMax-H3#model-variants-and-input-specifications)

Example for one render.

```text
Replace the person inside the active edit mask in <Video 1>.
<Picture 1> shows the replacement person in full body.
<Picture 2> shows the same person's face from the front.
<Picture 3> shows the same person's face from the side.
Use the outfit in <Picture 4>. Follow the source pose, gaze, turns,
hand movement and timing. Preserve the other people and the scene.
```

Include the prop in that prompt only if the active edit mask also covers the area where the prop should appear. Akatz's published V1.5 swap recipe uses one character image. Multiple image inputs are verified at the base-model and node level. Their effect on identity, outfit and motion must be compared on the Xync recipe before making them the default. [Akatz V1.5 reference recipe](https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA#use-in-comfyui)

## Two or three people in the same shot

**Several variants of one person.** Use the same saved subject mask, source plate and guide. Queue a separate render for each character set. Each output gets its own seed, references and continuation history.

**Several people in one output.** Detect and track each original person, present their masks for review, then assign each track to its replacement. The first implementation can reuse Xync's existing single-target SAM branch independently for each selected person. Distinct source selections and mask IDs matter more than whether SAM detects all people in one call. If someone enters late, seed their track on the first frame where they are clearly visible, then place the mask at that frame offset on the shared shot timeline. Keep intentional off-screen or fully occluded intervals empty. Flag unreviewed tracking gaps separately so recovery cannot silently assign a different person. The current first-frame selection and recovery path would need that extension.

Run one masked H3 pass per assigned subject. Each pass receives that subject's references and mask. The first pass edits the original plate. Later passes use the prior accepted result as their edit plate, while the saved source-aligned guide and masks supply timing and regions. Keep intermediates lossless or in memory and use the original soundtrack on the final export. Two or three people require two or three generation passes. A deduplicated analysis pass saves tracking time.

Review crossings before rendering. Keep the visible foreground person or object outside the background person's edit region where they overlap. Allow per-frame or keyframed corrections at contact and occlusion boundaries. If other pixels must match the source, composite each accepted pass through a reviewed, feathered matte over the prior plate. Xync's current latent mask can affect nearby pixels because the Relay node pools it over spatial and temporal cells. Exact preservation can be checked before the final lossy export. [Relay mask pooling and final assembly](https://github.com/akatz-ai/h3-relay/blob/v2.0.2/h3_relay/toolkit.py)

OpenJutsu's Advanced graph shows that multiple image slots can be used in one generation. Keep that approach experimental for Xync. Three people with three pictures each consume all nine slots before a prop reference, and the published Xync adapter recipe gives no guarantee that a joint pass keeps identities distinct. Separate passes give each subject its own reference budget and the option to rerender that subject. [OpenJutsu per-subject and role-mask nodes](https://github.com/D3voz/comfyui-h3-oneclick-swap#included-nodes)

## Face, outfit and prop edit regions

- **Full character replacement** uses the tracked body mask with enough margin for different hair, clothing and proportions. Body and face photos both condition the pass.
- **Face correction** uses a tracked face or head region and front and side references in a separate pass where needed. Keep the crop sequence and pasted result aligned to the original frames.
- **Outfit-only replacement** uses a garment or body region with preserved face, hands and foreground objects where they cross the clothing.
- **Replace an existing prop** with a separate prompt, photograph and tracked object mask. Protect the fingers in front of it. **Add a new prop** by keyframing its placement and visible area when no source object can be tracked. A photo guides appearance. The mask or placement guide supplies location and motion constraints. [OpenJutsu object tracking and placement](https://github.com/D3voz/comfyui-h3-oneclick-swap#adding-an-object)

## Person tabs, mask review and frame corrections

Use one shared player and timeline for a shot. The **People** row starts with one tab and adds a tab for each selected source person, up to three in the proposed multi-person workflow. Each tab shows the source thumbnail, name and color, plus the name of the assigned replacement. In a one-person shot, the same tab can switch among saved character reference sets for separate output variants.

| Control | Behavior |
| --- | --- |
| **Find people** | Show the detected people as labeled outlines on the current source frame and as selectable thumbnails. Clicking an outline or thumbnail opens that person's tab. If masks overlap at the pointer, offer the people under that point so selection is explicit. |
| **Mask** | Select or load the saved track for the active source person. Toggle between the tight outline and expanded edit area. Optional region controls show Body, Face, Outfit or Prop when those masks exist. |
| **References** | Assign a saved character set or add individual images labeled Front face, Side face, Full body, Outfit and Prop. Switching reference sets keeps the current source track and mask. Selecting a different source person changes the track and mask for that tab. |
| **Correct mask at this frame** | Pause, step with Previous frame or Next frame, and add Include and Exclude points on the active mask. Compare the correction before applying it. A brush can be added for manual edits if point refinement cannot resolve an edge. |
| **Show masks** | Toggle All people, Selected person or Off on Source, Motion guide and Result. Lock each person's color across views and windows. Use blue for Person 1, orange for Person 2 and violet for Person 3 as starting colors, with visible names and an active outline. Show overlaps separately. |

For corrections, snap to a real frame on the prepared 24 fps timeline and display its frame number and timecode. Use the installed **Refine Mask with Prior and Points** node (`H3RelayRefineMask`) for a single frame with the saved prior mask and include or exclude points. Xync must save the corrected frame to a new mask revision for that person. Offer retracking over a selected range as a separate action. Preview the frames on both sides before committing a range. A generated frame that looks wrong belongs in a separate **Rerender range** action, with Relay overlap and any affected later passes accounted for. [H3 Relay v2.0.2 mask refinement](https://github.com/akatz-ai/h3-relay/blob/v2.0.2/h3_relay/mask_tools.py)

Use the assigned colors only for on-screen overlays. H3 receives the active pass's grayscale edit mask and the clean motion guide. During render review, identify the active pass by the same person name and color. The viewer can overlay the saved mask on the corresponding result frame for inspection. Changing the selection, color or overlay visibility has no effect on the number of H3 windows.

## One character across several shots

A scene can contain several camera shots. Treat every hard cut as a new tracking and render boundary. The current Xync interface expects one continuous shot with the person visible in the first frame. Its **Length** field uses the beginning of the uploaded clip. It currently has no shot splitting or multi-shot assembly. [Current Xync input and length controls](../README.md#-how-to-use-it)

### Workflow available today

1. Split the video at hard cuts in a video editor. If a replacement target enters late, split at the appearance or leave the opening part as source footage.
2. Upload each shot that needs a replacement to Xync. Use the same character reference and describe the same outfit unless the scene needs a wardrobe change. Run **Find person** for each shot, since the actor's position, scale and surrounding people can change at the cut.
3. Put the rendered shots back in order in the editor. Keep the original footage for shots where the character is absent. Use the original full soundtrack on the assembled timeline and mute the individual shot exports to avoid duplicate audio.

### Proposed in-app workflow

Add a **Shots** row on the shared timeline. **Detect cuts** suggests boundaries and the user can add, remove or move them before rendering. Keep one saved character set for the project and assign that same character to the appropriate source track in each shot. Each shot has its own mask, motion guide and optional outfit or profile reference override. A shot without the character passes through unchanged. OpenJutsu's `H3ClipShots` and per-shot role matching are examples of hard-cut detection and tracking across shot boundaries. [OpenJutsu shot and role nodes](https://github.com/D3voz/comfyui-h3-oneclick-swap#included-nodes)

Prepare a common 24 fps timeline and store shot boundaries as frame ranges. Track each shot independently and reset H3's generated history at every hard cut. Reuse the character references across shots. Assemble the accepted shots at their original frame boundaries, trim model padding at each boundary, and mux the original soundtrack once. A correction in one shot should invalidate only that shot and the final assembly. Show the planned H3 window count for each shot and the sum for the export. Short shots may each require their own padded window.

## Full-canvas generation monitor

When **Swap character** is accepted, replace the whole media canvas with the generation view. Pause source, comparison and result playback, including the current `renderSource` preview, which the shipped UI automatically plays on sampling start. Disable timeline scrubbing and hide playback controls while the generation view owns the canvas. Use lightweight CSS animation and offer a still treatment for reduced-motion preferences. Start the movie on an explicit Play action after completion. [Current generation view code](../web/studio.js)

Show **mask and reference stills** on demand. A selected-person still uses that person's stable color and the current job's frozen mask and reference revisions. Switching stills leaves the render intact. For one person show the active target directly. For multiple people show the active shot and person, with waiting, rendering and complete markers for the other assigned people. Keep mask colors and labels in the UI preview. Export the clean result.

| State | Canvas and actions |
| --- | --- |
| Queued | **Queued** with optional queue position. Disable Swap and keep Cancel available. |
| Preparing or tracking | Show the current shot, target and actual preparation phase. If the total has not been planned, show **Planning windows…**. |
| Generating | Show target name, target clip duration, active shot and pass, current window and sampler step when supplied, completed and remaining windows for the export, elapsed time, and an estimated time remaining when timing is available. |
| Assembling or exporting | Show **Assembling video** or **Exporting** after model windows finish. Keep the final status pending until the validated output is available. |
| Cancelling, cancelled or failed | Keep Swap disabled during cancellation. Restore editable inputs at a terminal state, retain the last valid preview, and expose Retry with the frozen settings. Show the failing stage and a recoverable action where available. |
| Complete | Show the result paused on its first frame and provide Play, Compare and Download. |

Example display.

```text
Generating clip
Shot 2 of 4 · Person 1 of 2 · Maya
Target duration 00:18 · Window 3 of 5 for Maya · Step 4 of 8
Whole export · 7 completed · 5 remaining
Elapsed 02:14 · About 01:40 left
```

Elapsed time starts when the job enters preparation. Keep time spent queued separate. Count a window as complete after decode and acceptance by the timeline assembly, including results loaded from valid checkpoints. Remaining windows include the active window until it is complete. Use measured work from completed windows in the same preset and size class to estimate remaining sampling, decode and export time. Show **Estimating…** without enough observations and **Reconnecting…** when job status is stale. Announce stage changes to assistive technology and avoid announcing every step or elapsed tick.

### Status contract and window costs

Return one normalized job snapshot with its revision, state and stage, target duration, active shot and person IDs, per-pass window and step counts, and the total planned, completed and remaining windows. Include queue duration, elapsed run time, an optional estimated remaining time, and the result or structured error at a terminal state. The browser ignores older snapshots. A render window ID is scoped to its pass, so two people can each have a window 1 without a counter collision. Signal both pass completion and export completion.

Adding a reference image changes conditioning work within a window. The planned window count stays the same. Rendering character variants as separate files or adding a sequential person pass adds its own window plan. A correction pass over a shorter range adds the windows for that range and any dependent windows that need regeneration. If two people each require three windows in one shot, and one person requires a single window in a later shot, the export plans seven windows. A shot passed through unchanged adds zero.

## ComfyUI backend implementation

Keep the existing aiohttp service as the job owner and the private ComfyUI process as the GPU worker. The browser reads Xync's job status and assets. Only the server submits ComfyUI prompts. Split graph builders by analysis, render and export so one can change without altering the others.

| Stage | First implementation |
| --- | --- |
| Prepare and plan | Reuse `LoadVideo` and `H3RelayPrepareSource`. Probe and decode each source to one project frame map. Store zero-based, end-exclusive frame ranges on the prepared timeline. Show one-based frame numbers in the editor and keep the source timestamp mapping. Derive shot ranges and render windows from real frame counts after preparation. |
| Find and track | Reuse `SAM3_Detect`, `H3RelaySelectMask`, `SAM3_VideoTrack`, `SAM3_TrackToMask` and the existing recovery path. Persist one reviewed track per source person and shot. Save the tight mask with `H3RelaySaveMask` and use `H3RelayLoadMask` to skip SAM on a saved render. |
| Correct and prepare guides | Use `H3RelayRefineMask` for one-frame point corrections. Rebuild only the affected mask revision and dependent guides. Keep the original-video guide first and qualify a separate grey guide with the same window and reference-history slicing. |
| Plan render passes | Compile an ordered list of shot and person passes. Reuse Relay's window planner instead of duplicating its arithmetic in the browser. Snapshot the ordered mask, reference slots, model preset, prompt, seed and input plate per pass. Reset generated context at cut boundaries and for each new subject pass. |
| Condition and sample | Keep the current H3 Ref2VA, V1.5 adapter, Turbo profile, VAEs, `H3RelayTextMemory` and `H3RelaySamplingMemory` as the baseline. Wire the active guide and image sockets into `MiniMaxH3ReferenceToVideo`. Encode the source plate, apply the loaded edit mask and audio guide, then run the native sampler. |
| Decode and assemble | Decode and append each accepted window with `H3RelayAppendWindow`. Finish with `H3RelayFinishWindows`, then validate shot coverage. For sequential passes, use a lossless intermediate or in-memory frames as the next pass's plate. Assemble the project and apply the source soundtrack once. Publish the result after validation. |

The shipped graph uses **124 target frames**, **18 history frames**, **8 sampler steps**, **CFG 1**, `er_sde` and the `normal` schedule as its default recipe. Relay can choose a smaller legal target for the tail. Leave padding and overlap accounting to Relay and use its delivered frame counts in assembly. The job plan sums windows for each shot and pass and assigns zero H3 windows to pass-through shots. Record the plan revision with its count. [Xync graph](../workflows/character-swap-api.json) · [H3 Relay v2.0.2 planner](https://github.com/akatz-ai/h3-relay/blob/v2.0.2/h3_relay/planning.py) · [Akatz V1.5 recipe](https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA#use-in-comfyui)

### Tracking quality

- **Stable identity.** Select the source actor from a frame where they are clearly visible. Give the selection a stable Xync track ID that is independent of tracker detection order or character reference choice. For the first release, allow each actor to use the current separately seeded tracking path. Evaluate using one native SAM pass with multiple initial masks after it matches the independently tracked masks on crossings and re-entry. [Native SAM video tracking node](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy_extras/nodes_sam3.py)
- **Visibility and correction.** Track reviewed visible, off-screen or occluded, and unresolved intervals separately. Run automatic recovery only inside intervals where the actor should be visible. Flag suspicious jumps in position or area for review. Offer seeded retracking over a user-selected range if the track drifts, and constrain corrections to that range. Confirm the first and last frame of the range and the neighboring boundaries before accepting it.
- **Clean region boundaries.** Keep separate tight, generation and compositing masks. Use an extra margin for replacement hair and clothes in the generation mask, and retain foreground exclusions for hands, props and people. Inspect the mask over the source and result at face scale and around crossings. On clips with manually labeled frames, measure overlap and identity switches. Also check flicker and thin structures by scrubbing.
- **Tracking speed.** Compare SAM detection frequency and proxy size with the current path. A proxy and any full-size mask must share the same crop and frame map, with explicit coordinate conversion for point edits. Use the fastest settings that pass the tracked identity and edge checks. Keep the full-quality path available for shots where the proxy loses small details.

### Jobs, persistence and recovery

Keep durable local job metadata and published artifacts. Use a small SQLite store for job and pass state, or reuse an existing transactional store if one has been added before implementation. Continue reading existing job history sidecars. Keep large masks, guides and media as versioned files referenced by manifests. A job captures revisions at submission so changes made while it is queued affect the next job.

- **Submit once.** Add a client request ID. The server returns the existing job for a retry of the same request and tracks one active submission per project by default. Allow an intentional new variant after a terminal state. Keep prepared-media, tracking and render result keys separate so changing a reference never forces a retrack.
- **Record exact job progress.** Persist the accepted plan and the ComfyUI prompt ID for each submitted pass. Use the existing WebSocket to report node and sampler progress and the history endpoint to reconcile disconnects. Add explicit planned window and acceptance markers at the Relay loop boundaries if existing reports cannot distinguish completed windows reliably. Count by the planned pass and window IDs so reconnects and repeated events cannot increment progress twice. Expose one Xync status response for the browser to resume after refresh. [ComfyUI server routes](https://docs.comfy.org/development/comfyui-server/comms_routes) · [ComfyUI event contract](https://docs.comfy.org/development/comfyui-server/comms_messages)
- **Publish and resume at pass boundaries first.** Write each accepted shot or pass to a staging path, validate frame count and format, and publish its manifest atomically. Resume from accepted passes. If a render stops inside a pass, rerun that pass unless a compatible, validated window checkpoint exists. Record cancellation and failure without publishing a partial export. Interrupt only the active job's prompt on the private engine and confirm its terminal state before dispatching the next GPU job.
- **Invalidate downstream work precisely.** A character edit invalidates its pass and later passes that use that output as a plate. A mask edit also invalidates guides derived from that mask. A cut or crop edit invalidates analysis for the affected shot range. Each affected change invalidates final assembly. Leave independent accepted shots available for reuse. Restore an older accepted revision if the user reverts the change.
- **Pin compatibility.** Record the ComfyUI and Relay versions, required node input schemas, model hashes and workflow preset in each job's provenance. Validate required nodes with `/object_info` during engine readiness checks. Pin and test any new dependency before enabling it in the Xync engine allowlist. Keep ComfyUI loopback-only and reuse the app's managed asset paths. [Current engine launch and readiness](../engine.py) · [Model manifest](../models.json)

Cache inputs according to what each asset depends on.

| Asset | Inputs that determine reuse |
| --- | --- |
| Prepared shot | Source hash, frame range, frame-rate conversion, crop and prepared resolution. |
| Track and mask | Prepared shot, target selection and correction revisions, SAM weights, thresholds, analysis size and tracking version. |
| Motion guide | Prepared shot, tight mask revisions, optional face mask, guide type and node settings. |
| Rendered pass | Source plate revision, edit mask, guide, ordered reference hashes, prompt, seed, sampler, model hashes, graph version and window plan. |
| Export | Accepted shot results, original audio revision, timeline ordering and encoder settings. |

## Performance and release validation

Benchmark the shipped single-person workflow first on the target machine. The local GPU is an **RTX 5060 Ti with 16 GB class VRAM**. Use **480** for short iteration and include **768** in qualification. Keep the current offloading controls. Warm the engine where profiling shows a benefit and protect the available memory budget. Keep one heavy analysis or render job per GPU until measured results justify parallel execution. Throttle status and thumbnail delivery, keep the full-canvas animation client-side, and release raw frame buffers at stage boundaries.

Run cold and warm comparisons on the same input, plan, seed and output preset. Record engine start, preparation and tracking time, time to first sample and first accepted window, per-window sampling and decode time, total time to playable output, peak VRAM and RAM, and intermediate disk use. Compare a repeat with a saved track against the same clip with tracking. Record added image count and pass count alongside timing since the cost comes from different stages. Profile repeated reference encoding before adding conditioning cache logic. Keep audio and video sync checks in the benchmarks.

Use a short solo clip with turns, a longer shot that crosses a Relay window, two people crossing, three people in one shot, a visible late entry, a held prop, and a multi-shot edit with an unmodified middle shot. Check face identity, outfit, hands, occlusion boundaries, unintended edits outside the matte, continuity between windows and preservation of the original cut positions. Check the exact prepared frame count and source audio sync on export. Validate transport with cancel, duplicate submit, refresh, dropped WebSocket, engine restart, missing assets and out-of-memory scenarios. Reproduce any speed improvement on repeat runs and compare output quality against the unchanged baseline before promoting it.

## Implementation order and acceptance checks

| Order | Deliverable | Acceptance check |
| --- | --- | --- |
| 0 | Measure the shipped workflow | Save the baseline graphs, model manifest and 480/768 measurements on the reference machine. Capture source and result fixtures for quality comparisons. |
| 1 | Full-canvas monitor and durable job lifecycle | Playback stays paused for queued and running swaps. Swap cannot submit twice. Counters survive refresh, cancellation and reconnection. Completion appears only once the output is playable. |
| 2 | Save and reload a tracked shot | Restart ComfyUI and render two variants from one saved track. No SAM nodes execute for the saved rerenders. A source, trim or crop mismatch rejects the saved track. |
| 3 | Labeled image references and guide reuse | Compare one-image and multi-image renders with the same plate, mask, seed and sampler. Keep older single-image jobs and history entries loadable. Reload the original and grey guide variants and check alignment, identity, pose and mouth motion. |
| 4 | Person tabs, mask corrections and one to three targets | Clicking an outline opens the matching person tab. A frame correction changes only that person's track revision. Overlays stay outside exported pixels. Confirm sequential cost, crossing order, stable identity, audio sync and window transitions. |
| 5 | Regional face, outfit and prop passes | Test head turns, hands over clothing and an object held in moving fingers. Review contact edges and background edits before enabling a preset. |
| 6 | Multi-shot import and assembly | Render an edited shot, leave a middle shot untouched, then render the same character from a new angle. Check original cuts, frame count and audio sync. Correct the last shot and verify that the first render is reused. |
| 7 | Presets, batch variants and exact-frame review | Submit a simple person swap with one image and no written prompt. Reorder or remove attachments and verify each role reaches the intended socket. Queue two named variants and confirm analysis is reused and retry is independent. Check source, variant and mask alignment at the same frame and verify that pixels outside a protected matte match its plate before encoding. |

Verified locally with the installed H3 Relay v2.0.2 mask nodes on a disposable CPU fixture. The round trip preserved all real binary mask frames, padded the tail deterministically, applied the requested expansion, returned the same file hash, and rejected a different frame count. Visual quality and timing for the proposed multi-reference, grey-guide, multi-person and multi-shot workflows remain to be measured.
