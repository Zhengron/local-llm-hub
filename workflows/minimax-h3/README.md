# MiniMax H3 Native Quality Workflows

All commands run from `D:\local-llm` against independent ComfyUI at
`http://127.0.0.1:8188`. Start with `Start-ComfyUI.ps1` or the catalog service
`z-image-comfyui`. The model-manager process is not required for generation.

`quality-t2v-api.json` is a ComfyUI API graph. Submit through `/prompt` or use
the client below; it is not a model-manager request or the graphical editor's
layout JSON. All nodes are native to the installed ComfyUI 0.34.0.

```powershell
# Full-compute baseline: no Turbo LoRA, no denoising cache.
.\tools\ComfyUI\.venv\Scripts\python.exe services\comfy_h3.py

# Resource adaptation, same complex prompt and seed.
.\tools\ComfyUI\.venv\Scripts\python.exe services\comfy_h3.py --width 960 --height 544 --steps 20

# Place owned images under inputs/comfyui, then name them relative to that folder.
.\tools\ComfyUI\.venv\Scripts\python.exe services\comfy_h3.py --first first.png --last last.png --prompt 'The craftswoman lifts the red cup, examines it, then places it beside the blue vase. A soft ceramic clink accompanies the final movement.'

# Separate reference model; tags are 1-based in the prompt.
.\tools\ComfyUI\.venv\Scripts\python.exe services\comfy_h3.py --reference reference.png --prompt 'Use the woman and ceramic objects in <Picture 1>. She turns toward the window holding the red cup. Natural studio ambience and quiet instrumental music.'

# Longer continuity experiment: inspect the five-second baseline first.
.\tools\ComfyUI\.venv\Scripts\python.exe services\comfy_h3.py --width 960 --height 544 --steps 20 --first first.png --frames 243 --prompt 'Continue the same studio shot as she lifts the red cup, rotates it slowly, then places it back on the workbench. The camera gently moves closer. Quiet room tone and a synchronized ceramic clink.'
```

Run one command at a time. The client refuses an already occupied queue, saves
the actual request and prompt ID before waiting, and records hardware samples
in `outputs/minimax-h3-runs/<run-id>/`. Completed files are listed in
`result.json`; videos live in `outputs/comfyui/minimax-h3/`. A wait timeout does
not cancel a ComfyUI job. Never resubmit merely because the terminal disconnected;
look up the saved prompt ID in `/history/<id>` or ComfyUI's queue first.

The 1344x768/124-frame/25-step profile is the quality baseline; 960x544/20-step
is the resource adaptation profile. Ref2VA initially uses reference size
`match`. Keep seeds and prompts fixed for comparisons. No automated nightly
schedule or unbounded generation loop is enabled.

For a verified face-close-up delivery profile, generate at 1280x736 because
both dimensions must be divisible by 32, then center-crop eight pixels from
both the top and bottom to 1280x720 without scaling. A 124-frame, 25-step run
completed in 814.574 seconds with the face fully visible in all 12 timeline
samples and the Mandarin line recovered by local ASR. Keep dialogue close-ups
separate from hand and object actions. See the
[720p face acceptance report](../../docs/research/models/H3_FACE_CLOSEUP_720P_TEST_2026-09-09.md).

For mobile portrait delivery, generate at 736x1280 and center-crop eight pixels
from both the left and right to 720x1280 without scaling. A 124-frame, 25-step
full-body run completed in 814.401 seconds. The subject stayed fully visible in
all 12 timeline samples and completed the step-and-wave sequence, but the
requested rightward step became a slight forward step. Text alone is therefore
not an accepted control for exact movement direction. See the
[portrait acceptance report](../../docs/research/models/H3_PORTRAIT_720P_TEST_2026-09-09.md).

A two-person portrait dialogue at the same 736x1280/124-frame/25-step profile
completed in 818.663 seconds. Fixed left/right identity and clothing constraints
kept both people stable; timeline samples showed woman-then-man turn-taking, and
local ASR recovered both short Mandarin lines in order with a clean pause. The
decoded audio peaked at -0.1 dB, so final production needs loudness and true-peak
gates plus human speaker/voice review. See the
[two-person dialogue report](../../docs/research/models/H3_TWO_PERSON_DIALOGUE_PORTRAIT_720P_TEST_2026-09-09.md).

On 2026-09-09, 960x544/243 frames/20 steps completed in 785.505 seconds.
A 124-frame continuation using that actual final frame completed in 258.545
seconds. Both decoded fully with stereo audio. See the
[long-video acceptance report](../../docs/research/models/H3_LONG_VIDEO_WORKFLOW_2026-09-09.md)
for exact saved prompts, output paths, visual caveats and resource samples.
This validates segment generation, not seamless audio or precise sampler resume.
The generic SaveLatent node does not support the installed H3 NestedTensor directly.

For the verified 1080p-class profile, use 1920x1088 because both dimensions
must be divisible by 32. A 124-frame, 20-step run completed on 2026-09-09 in
2501.827 seconds. Crop the delivery master to 1920x1080 after generation; do
not submit height 1080 to this client. See the
[acceptance report](../../docs/research/models/H3_1080P_QUALITY_TEST_2026-09-09.md).
