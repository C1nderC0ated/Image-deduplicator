# Image Inventorization

A three-stage pipeline, plus a recycler, that finds duplicate, re-encoded, resized, rotated,
mirrored, cropped, black-and-white and locally edited images in large libraries. Tested from 1,500 to 36,000
images. Everything runs on your own machine: nothing is uploaded, and there
is no account to make. Runs on Windows, Linux and macOS.

Nothing is ever deleted automatically. The pipeline produces a visual
report, a selection list you edit yourself, and a recycler script that
re-checks every file at the moment of deletion and asks before doing
anything. There is no "clean everything" button. You read the report, mark
what should go, and whatever the recycler removes lands in the Recycle Bin
or Trash rather than being erased.

```
your image folder
   │
   ▼  Collect-Image-Inventory.bat        (hash + thumbnail + metadata scan)
image-inventory.jsonl
   │
   ▼  Embed-Images.bat                   (CLIP vectors — skippable, but see below)
image-embeddings.jsonl
   │
   ▼  Analyze-Inventory.bat              (pair sweep, tiers, safety invariants)
report.html  +  selection list  +  Recycle-Duplicates.py (+ .bat / .sh)
   │
   ▼  you edit the list (X = delete, . = keep), run the Recycle script
Recycle Bin / Trash
```

On Linux and macOS the same stages run through
`./imgdedup.sh collect|embed|analyze`, with `setup` and `doctor` alongside.

Each stage writes plain files next to your images, so you can stop at any
point, inspect everything in a text editor, and re-run stages independently.

---

## Repository contents

| Path | Role |
|------|------|
| `Find-Duplicates.bat` | All three stages on one folder, then opens the report |
| `Collect-Image-Inventory.bat` + `collect-image-inventory.py` | Stage 1 — scan a folder into `image-inventory.jsonl` |
| `Embed-Images.bat` + `embed-images.py` | Stage 2 — CLIP embeddings. Skippable, but **cropped copies are only found with it** (see [Skipping the embed stage](#skipping-the-embed-stage)) |
| `Analyze-Inventory.bat` + `analyze-inventory.py` | Stage 3 — find duplicates, write report / list / recycler |
| `Check-Image-Tools.bat` + `check-image-tools.py` | Doctor — every Python on the machine and what each can actually do |
| `imgdedup.sh` | POSIX launcher: `setup` / `collect` / `embed` / `analyze` / `doctor` |
| `_setup.py` | GPU detection + guided install, shared by every launcher. `--check` reports only, `--yes` skips the prompts, `--offline` skips index discovery |
| `_offer-setup.bat` | Shared "something is missing" handler for the .bat launchers |
| `_trash.py` | The only code that can make a file disappear — one trash backend per OS |
| `_pick-python.bat` | Shared interpreter chooser used by every `.bat` launcher |
| `_why-no-python.bat` | Shared failure report — prints what each Python candidate *actually said* |
| `requirements.txt` | Package list (see [Requirements](#requirements)) |
| `CHANGES.md` | Version history, including the bugs and what they taught the tool |
| `CONTRIBUTING.md` | The standard a change is held to, the settled defaults, the measured dead ends |
| `.benchmarks/agent-control/` | Scored benchmark for driving the toolkit through an AI agent; its own README explains the protocol |
| `LICENSE` | MIT |

Generated at run time, next to your images:

| File | Written by | What it is |
|------|-----------|------------|
| `image-inventory.jsonl` (+ `.partN` above ~200 MB) | Collect | One JSON line per image: path, size, SHA-256, dimensions, colour mode, transparency, EXIF, JPEG quality fingerprint, AI-generation text chunks, 128 px thumbnail |
| `image-embeddings.jsonl` | Embed | One CLIP vector per unique image, keyed by SHA-256 |
| `<name>-report.html` | Analyze | Every cluster as pictures, **numbered to match the list** — keeper green, drops red, review amber, **weaker-evidence slate** (Tier C, no suggested keeper), **linked violet-dashed** (in the group via another member, not the keeper), grey = editable in another cluster. Click any tile to mark it, including the keeper. A tile refuses with “last copy” when a marked file would be left with no unmarked copy it was matched with. “Mark all Tier B suggestions” and “Clear Tier B marks” buttons act on the review tier; there is no “Mark all Tier C”. Dark-themed, so the thumbnails stay the brightest thing on screen |
| `<name>-list.txt` | Analyze | The selection list you edit: first character `X` = delete, `.` = keep. A re-run of Analyze keeps a list you edited as `<name>-list.edited.txt` before writing the new one |
| `Recycle-Duplicates.py` + `.bat` / `.sh` | Analyze | The only thing that deletes — after verification and your y/N. The `.py` holds every rule; the `.bat`/`.sh` only find a Python and run the `.py` of the same name. Versioned (`Recycle-Duplicates-2.*`) when the inventory is, so each stays bound to its own list |

---

## Requirements

- **Windows 10/11, Linux, or macOS.** Windows gets a `.bat` per stage to
  drag folders onto; elsewhere use `./imgdedup.sh`. GPU acceleration (Embed
  only) works with **NVIDIA, AMD, Intel and Apple silicon**; see [AMD GPUs](#amd-gpus)
  for the one platform that needs care. Deleted files go to the
  Recycle Bin, the freedesktop Trash, or `~/.Trash` respectively. The one
  way to a permanent delete is Windows asking first, where its Recycle Bin
  cannot take a file, and you answering yes.
- **Python 3.11 or newer** (tested on 3.14 and 3.15). No admin rights, no
  installer. 3.9 and 3.10 still run every stage, but both are end-of-life
  and get no fixed Pillow: 13.0.0, which closed more than forty published
  vulnerabilities, a heap overflow in the JPEG decoder among them, needs
  3.11. Current PyTorch needs 3.11 too. On 3.10 setup installs PyTorch
  2.14, and on 3.9 it may find no GPU build for Embed, and it says so
  rather than guessing.
- Packages, by stage:

| Stage | Needs |
|-------|-------|
| Collect | Pillow |
| Collect (HEIC/HEIF phone photos) | pillow-heif *(optional; setup does not install it, `pip install pillow-heif` does)* |
| Analyze | Pillow + numpy |
| Analyze (crop detection) | OpenCV *(recommended)* |
| Embed | torch + transformers |

  By hand on Windows that is
  `py -3 -m pip install pillow numpy opencv-python-headless`, and the
  same with `python3` on a Linux distro that permits it. pip switches to a
  per-user install by itself when it cannot write to Python's own folder,
  so `--user` is not needed; forced on a conda or pyenv Python, it puts
  packages where the system Python of the same version reads them too.

  **Several no longer permit it, and Arch is one of them.** Arch, Debian
  12+, Ubuntu 23.04+, Fedora 38+ and Homebrew all mark their Python as
  *externally managed* ([PEP 668](https://peps.python.org/pep-0668/)), and
  pip refuses to install into it at all. `--user` is refused too. That is
  the part that catches people out, and so is `pip uninstall`. There, the
  install **must** go into a virtual environment. `./imgdedup.sh setup`
  detects this, offers to create one beside the toolkit, and installs into
  it; every launcher then prefers that `.venv` over the system Python
  automatically, so nothing else changes.

  **`pip` may not be there at all**, which is a different problem with a
  different fix. It is packaged separately from Python on most distros, `python-pip` on Arch, `python3-pip` on Debian/Ubuntu, `python314-pip`
  and friends on openSUSE, so a base install has none, and every pip
  command simply reports `No module named pip`. Setup and
  `./imgdedup.sh doctor` both check and name the package. Where pip is
  missing but `venv` works, a virtual environment supplies its own, so the
  venv route fixes both problems at once. Debian and Ubuntu are the
  exception worth knowing: they split `ensurepip` into `python3-venv`, so
  `python3 -m venv` imports and *then* fails until that package is added.

**Easiest: let the toolkit install it.** Setup detects your GPU
(NVIDIA / AMD / Intel / Apple), asks which PyTorch build you want, shows the exact
pip command and waits for a yes. It never installs anything silently:

```
Windows        Check-Image-Tools.bat      (offers setup when something is missing)
Linux / macOS  ./imgdedup.sh setup
```

The per-stage launchers do the same: if a stage cannot run, they offer
setup instead of just failing.

By hand, PyTorch is installed separately because the right build depends on
your hardware; pick one, then `pip install transformers` either way:

| Hardware | Command |
|---|---|
| CPU only | `pip install torch --index-url https://download.pytorch.org/whl/cpu` |
| NVIDIA (CUDA) | `pip install torch --index-url https://download.pytorch.org/whl/cu132` |
| NVIDIA before Turing: GTX 9xx/10xx, Titan X/Xp/V, Quadro M/P | `pip install torch --index-url https://download.pytorch.org/whl/cu126` |
| AMD on **Linux** (ROCm) | `pip install torch --index-url https://download.pytorch.org/whl/rocm10.0` |
| AMD Vega and Radeon VII on Linux | `pip install torch --index-url https://download.pytorch.org/whl/rocm7.2` |
| Intel (XPU) | `pip install torch --index-url https://download.pytorch.org/whl/xpu` |
| Apple silicon (Metal) | `pip install torch` — the stock wheel includes MPS |
| AMD on **Windows** | not from PyPI — see [AMD GPUs](#amd-gpus) |

> Those suffixes **move**: `cu128` became `cu132`, and `rocm7.2` became
> `rocm7.14` and `rocm10.0`. Setup reads the current list from
> download.pytorch.org rather than trusting a number printed in a README,
> so prefer it to copying these.
> (It also sorts them numerically — `rocm7.14` is *newer* than `rocm7.2`,
> which string and float comparison both get backwards — and it checks that
> the index it picks actually carries a torch 2.6 or newer wheel for your
> Python and platform. A directory can exist with nothing usable in it:
> `cu134` first appeared holding only torch 2.0 wheels, and `rocm10.1`
> still did on 2026-12-07. Torch 2.0 is older than the current
> transformers accepts.)
> PyTorch 2.15 publishes two CUDA builds, `cu132`, its default, and
> `cu134`. Setup takes the newer index when both carry the same PyTorch.

> **Older NVIDIA cards.** PyTorch's CUDA 12.8 and newer builds carry no
> kernels for cards before Turing (compute capability 7.5). The card is
> still detected, and Embed then fails at its first step with "no kernel
> image is available". Setup recognises these cards, by `nvidia-smi` when
> the driver is in and by model name before that, and installs from
> `cu126` or older. The doctor and the embedder name the same fix.
> PyTorch 2.15 stopped building for CUDA 12, so `cu126` ends at PyTorch
> 2.14.1, the last release these cards get.

> **Setup replaces a wrong build.** Some installed builds can never use
> the GPU here: a CPU build, a build for another vendor's GPU, or a CUDA
> build with no kernels for an older card. Setup names the problem and
> offers to replace the build. The uninstall is shown and asked like
> every other step, because pip treats an installed torch as done and
> would otherwise install nothing from the new index.

> **Setup upgrades an old Pillow.** Every scanned picture goes through
> Pillow's decoders, and 13.0.0 closed more than forty published
> vulnerabilities, some of them in those decoders. The doctor marks an
> older Pillow `[OLD]`, and setup offers the
> upgrade and asks first. On a Python older than 3.11 neither can: Pillow
> 13 does not install there. On a system-managed Python the system's
> package manager does it. Pillow 13 also resamples tall, narrow pictures
> slightly differently, so an inventory resumed across the upgrade holds
> thumbnails of both kinds. Answering no when Collect asks to reuse the
> previous inventory (`--no-resume`) makes it uniform.

> **Python 3.14 and 3.15 note:** the old `cu121` index has wheels for
> neither.

### AMD GPUs

**Linux is straightforward.** `rocm10.0` carries cp311–cp315 wheels, and
`rocm7.14` and `rocm7.2` serve Python 3.10 with PyTorch 2.14.1. You need
the amdgpu/ROCm kernel
driver. Setup takes `rocm-smi` running, or `/dev/kfd` existing, as the
sign it is there. One thing that looks wrong but isn't: a ROCm build
still reports its device as `cuda`, because HIP deliberately reuses that
namespace. `Device: cuda (Radeon …)` is correct.

**Windows is awkward, and not because of this tool.** The wheels setup
installs are AMD's ROCm 7.2.1 set at `repo.radeon.com`: only for
**Python 3.12**, and only as full-ABI `cp312` builds, which no other
Python can load. That is a wheel-ABI fact, not a flag:
`--ignore-requires-python` skips the check and the import then fails
anyway. Upstream PyTorch ships no ROCm wheels for Windows at all.

AMD has since moved on. From ROCm 7.13 it publishes Windows builds of
PyTorch for more Pythons (3.11 to 3.14 on its install page) through a
pip index of its own: `stable.repo.amd.com/rocm/whl-next/` held PyTorch
2.11 to 2.15 for ROCm 10.0 to 10.2 on 2026-12-07. AMD's
[PyTorch install page](https://rocm.docs.amd.com/projects/ai-ecosystem/en/latest/frameworks/pytorch/install.html)
has the commands. **Setup does not install those.** This toolkit has not
been run on them, and setup prints no command it has not seen work. If
you install one by hand, the doctor reports what the Embed stage can do
with it.

Three honest options:

1. **Install Python 3.12 alongside** your main Python, run setup with it,
   and point *only* the Embed stage at it, `set "IMGDEDUP_PYTHON=C:\Path\To\Python312\python.exe"`. The toolkit already
   resolves an interpreter per stage, so Collect and Analyze stay on 3.14.
   You also need AMD's stated graphics driver (26.2.2 for ROCm 7.2.1).
2. **Use the CPU build.** Embedding a few thousand images is a coffee, and
   it is resumable, a perfectly reasonable choice.
3. Not recommended: `torch-directml`. In maintenance mode, last release
   2024, hard-pins `torch==2.4.1` (older than the current transformers
   accepts), is *also* cp312-or-older, and is not a
   drop-in `cuda` device, so it costs the same Python constraint while
   adding an incompatible device API.

Setup detects which case you are in and says so, instead of printing a
command that cannot work.

Not sure what you have? **Run the doctor first** (`Check-Image-Tools.bat` /
`./imgdedup.sh doctor`). It lists every Python on the machine, tests each
one *functionally*, reports your GPUs and whether a compute driver is
actually present, and offers to install what is missing. torchvision is
probed but **not needed**. It is only reported because a broken install of
it takes transformers down (see [Troubleshooting](#troubleshooting)).

---

## How to run

**The short way: drag your folder onto `Find-Duplicates.bat`.** It runs
all three stages in order and opens the report at the end. If PyTorch is
not installed it says so and carries on with pixel comparison alone,
rather than stopping — you lose the pass that catches recoloured and
heavily cropped copies, not the tool. A folder with no images stops after
the scan and says so. Running it again on the same folder uses the new
scan and opens its report, not the first one. On Linux/macOS the same
thing is `./imgdedup.sh collect <folder>` then `embed` then `analyze`.

`Ctrl+C` stops the stage that is running, and the window then waits at
"Press any key". In `Find-Duplicates.bat`, `Ctrl+C` during the optional
stage 2 goes on to stage 3 with pixels only: press it again there to
stop. cmd's own "Terminate batch job (Y/N)?" comes after that key, if at
all, when either answer ends the run.

Then open the report, click the pictures you want gone, press **Download
duplicates-list.txt**, save it over the old one, and run the recycler.
Arrow keys move and <kbd>X</kbd> toggles. Any file can be marked, the
suggested keeper included, as long as every marked file keeps an
unmarked copy it was matched with; the tile says "last copy" otherwise,
the same rule the recycler enforces. The download is the list as the
scan wrote it plus the marks made on the page, so edits made to the .txt
in an editor are not in it.

The stage-by-stage route below still works and is worth knowing when a run
goes wrong, since it lets you re-run one stage without redoing the others.

1. Copy the whole toolkit folder anywhere (or leave it where it is, the
   launchers find their scripts next to themselves).
2. **Drag the folder you want scanned onto `Collect-Image-Inventory.bat`**
   (or double-click it to scan the folder the .bat sits in). The scan runs
   on a thread pool; ~1,600 images take well under a minute on an SSD.
3. *(Optional but worth it)* drag the new `image-inventory.jsonl`, or its
   folder, onto `Embed-Images.bat`. First run downloads the CLIP model
   (~600 MB, cached forever after). **Skip this and cropped copies are not
   found** — see [Skipping the embed stage](#skipping-the-embed-stage).
4. Drag the same folder onto `Analyze-Inventory.bat`.
5. Open `<name>-report.html`, look at the pictures. Each group is labelled
   **`cluster N`**, the same number the list uses, search the .txt for
   `cluster 91` to land on the same group (clicking the number in the
   report links to it). Then edit `<name>-list.txt` if you disagree with
   any decision, the first character of a line is the whole interface:
   `X` deletes, `.` keeps. **Every cluster member is an editable line, the
   suggested keeper included, prefer a different copy? Just move the `X`.**
6. Run `Recycle-Duplicates.bat` (Windows) or `./Recycle-Duplicates.sh`
   (Linux/macOS), read the preview, answer `y`. Both just run
   `Recycle-Duplicates.py`, which is where every safety rule lives. The
   preview names the image folder it will act on.
   If Tier B is untouched it asks first (once you have marked any Tier B
   file yourself, it stops asking and just uses your list):
   `Enter` for Tier A only (the default, and what happens with piped input
   or no terminal), `b` to include them, `q` to stop and review. Either way
   they go through the same survivor and hash checks as everything else.
   Tier C is never bulk-offered: mark those files yourself if you want them
   recycled.

On Linux/macOS, steps 2–4 are `./imgdedup.sh collect <folder>`,
`./imgdedup.sh embed <folder>`, `./imgdedup.sh analyze <folder>`.

Deleted something you regret? It is in the **Recycle Bin / Trash**.
Restore it.

---

## The pipeline in detail

### Stage 1 — Collect

Walks the folder tree, 17 extensions, the ones that actually turn up in an
image gallery: `.jpg .jpeg .jfif .jpe .png .apng .webp .gif .tif .tiff .bmp
.tga .qoi`, plus `.heic .heif .hif` when pillow-heif is present and `.avif`
(native on Pillow 11.2+; pillow-heif covers older Pillow only before its
1.0, which dropped AVIF). Icons, cursors, Photoshop files, game textures
and the legacy encodings are deliberately excluded (an asset folder
reuses the same texture on purpose, so every "duplicate" found there is
intended); `collect-image-inventory.py` lists each exclusion and the
reason for it. Camera RAW is not supported at all, Pillow cannot decode
it. It writes one JSON line per
image: relative path, byte size, mtime, **SHA-256**, format, colour mode,
whether it has transparency, dimensions, key EXIF fields (timestamp, camera, software, orientation), a
**JPEG quantization fingerprint** (`qsum`, lower means less recompressed),
any **AI-generation text chunks** found in PNGs (Stable Diffusion /
ComfyUI `parameters`), and a 128 px thumbnail, rotation-corrected, as JPEG
at quality 80 (`--lossless-thumbs` also tries lossless WebP and keeps it
when smaller). The stored text is cut at 300 characters, so a digest of
each generation value is kept beside it: the seed sits at the end of a
long prompt, where the cut used to lose it.

- **Read-only.** It never touches an image. Its own output files are the
  only thing it writes.
- **Parallel.** Hashing, decoding and thumbnailing run on a thread pool
  (`--workers`, default CPU cores, clamped to 2–8); each file is read from disk
  once. Records stream out in scan order, so the output is deterministic.
- **Resume.** Re-running offers to reuse the previous inventory: files with
  unchanged size+mtime are carried over without re-reading, so a re-scan
  after a cleanup takes seconds. Unreadable files are always retried, installing `pillow-heif` and re-running with resume fills in exactly the
  HEICs. The newest previous inventory wins. Records are never reused
  from an inventory made with a different `--thumb` or `--lossless-thumbs`
  setting, or by a version that recorded less about each file; the run
  says so and scans every file. Superseded inventory files are listed as
  safe to delete (it will not delete them itself).
- **Portable output.** Paths are stored with forward slashes, so an
  inventory made on one OS resolves on another.
- **Each file once.** A junction, symlink, hard link or mount point that
  leads back to something already scanned is skipped and listed with its
  target. Scanned twice, one file shows up under two names as its own
  duplicate, and the recycler could trash the real file while the link
  stood in as its surviving copy. A symlinked folder is not followed:
  when its target is inside the scanned folder it is scanned under its
  real name, and when it points outside, it is listed so you can scan
  the target directly. A link to a single file outside the folder is
  kept, since it is the only route to that picture.
- **Nothing drops out silently.** A folder that cannot be listed is
  reported with everything under it. A folder with no images ends with
  "Nothing to do." and exit code 3, which Find-Duplicates takes as a stop.
- **Unattended runs.** With nobody to answer the resume question, as
  with piped input, it rescans fresh and says so.
- **Big libraries.** Output rolls into `.part2`, `.part3`… at ~200 MB;
  every later stage understands parts automatically.
- **Skipped folders:** anything starting with `.`, plus `venv`, `.venv`,
  `__pycache__`, `node_modules`, `$RECYCLE.BIN`, `System Volume
  Information`, `_inventory`, the Linux trash/system dirs (`.Trash-*`,
  `lost+found`, `.cache`, `.thumbnails`) and the NAS ones (`#recycle`,
  `@Recycle`, `@eaDir`, `#snapshot`), which hold deleted files and
  generated thumbnails. macOS `._name` companion files are skipped too:
  they are metadata, not images.
- **Checked before the scan.** An `--out` folder that does not exist or
  cannot be written to stops the run at once, not after the walk.
- Corrupt files are logged as unreadable, counted by extension at the end,
  and never crash the scan. `Ctrl+C` aborts safely; a partial inventory is
  still usable.

### Stage 2 — Embed

Opens each **original** image and computes a CLIP embedding
(`openai/clip-vit-base-patch32` by default, `--model` to change). Output is
keyed by the file's SHA-256, so renaming or moving images does not
invalidate it, and byte-identical files share one vector.

Why bother: pixel comparison cannot see that a cropped image is "the same
picture", the pixels genuinely differ. CLIP can. In testing this stage
caught a crop whose pixel difference was **nine times** the duplicate
threshold; no pixel method would ever have flagged it.

#### Skipping the embed stage

Everything still runs without it, and exact, re-encoded, resized, rotated,
mirrored and black-and-white duplicates are all still found — those are
pixel work.
**Cropped copies are not.** That is not a degradation, it is close to a
total loss, and the report gives no sign of it: a Tier B section still
appears, built from whatever crops happened to survive.

The reason is the prefilter. Before any pixel comparison, all pairs are
swept on an 8x8 colour signature and only those within `--sig-cut` (8.0 by
default) go further; with embeddings, CLIP nominates candidates as well.
A crop moves the signature far more than a re-encode does, so it is the
CLIP path that carries crops through. Measured over 200 real images, the
share of cropped copies whose signature exceeds the cut:

| crop keeps | median signature distance | never reaches the crop matcher |
| ---------- | -------------------------: | -----------------------------: |
| 97%        | 3.15                       | 0%                             |
| 90%        | 10.53                      | **74%**                        |
| 80%        | 20.66                      | 97%                            |
| 70%        | 30.20                      | 98%                            |

So anything trimmed by more than a few percent needs CLIP. Raising
`--sig-cut` is not a substitute: catching 90% crops needs roughly 30, and
the sweep already keeps 96,255 pairs out of 662 million at 8.0.

- **Pipelined.** Images are decoded and preprocessed on a thread pool that
  runs ahead of the model, so the GPU never waits for the disk; JPEGs
  decode via libjpeg draft mode at ~4x the model input (`--no-draft` opts
  out). EXIF orientation is applied before embedding, the same correction
  Stage 1 applies to thumbnails.
- **GPU-first, honestly.** The launcher probes for a Python whose torch can
  actually drive a CUDA GPU before settling for a CPU build, and when the
  embedder still lands on CPU it prints *why*, the usual culprit is the
  CPU-only torch wheel (`+cpu` in the version), which can never use a GPU
  regardless of code. A CUDA build with no kernels for the card, such as
  a CUDA 12.8+ build on a GTX 10xx, is caught at the start rather than
  failing at the first batch: the run falls back to the CPU and names the
  `cu126` build that runs there. `--device cuda` forces the matter (clean
  error if impossible, with advice for the device you asked for),
  `--device cpu` opts out of the lecture.
- **Optional GPU preprocessing.** `--gpu-preprocess` moves resize and
  normalization for opaque still images with a 2x-or-larger downscale onto
  the accelerator. Smaller images, transparent images, animations, and
  decoded RGB frames over 4 MP retain the established Pillow path. It can
  help when CPU preprocessing is the bottleneck; it can be slower when
  several fast CPU cores already keep the model fed, so it is never enabled
  automatically. On a CPU run the flag does nothing, and the run says so.
  Torch and Pillow use different bicubic kernels, so the mode has its own
  provenance stamp and cannot resume into a Pillow-built embeddings file.
  JPEG draft/full-resolution mode is stamped too, so changing `--no-draft`
  also requires a fresh embeddings file.
- **Resumable.** Re-running skips every SHA already embedded and appends;
  failed files are retried every run, like the collector. One pathological
  image cannot kill the run, a failed batch is retried in halves and
  only the offender is logged. A GPU that runs out of memory gets smaller
  batches for the rest of the run, and the run names the `--batch` that
  fits. If a byte-identical twin of a missing file exists, the twin is
  read instead.
- **A re-scan does not re-embed.** A second scan writes
  `image-inventory-2.jsonl`, and its embeddings file starts with every
  vector an earlier embeddings file in the folder already holds for the
  same file content, model, preprocessing and precision. Only new and
  changed files go through the model.
- **A file edited since the scan is not embedded.** Its vector would be
  stored under the hash of what it used to be. A different size is
  recorded as unreadable, with the reason; Collect then Embed picks the
  new file up. A last line cut short by
  a crash or a full disk is skipped when reading, and new vectors start
  on a line of their own. `--share` copies the file even when there was
  nothing new to embed.
- **Refuses to mix models.** A file built with a different model (or
  vector width) stops the run with instructions instead of silently
  corrupting the results. So does a file whose header is missing, since
  nothing then says which model built its vectors. A file from before
  precision was recorded is read as float32, so `--fp16` is refused on it.
- GPU is used automatically when available; CPU works and is just slower
  (roughly 5–15 images/second).

### Stage 3 — Analyze

Sweeps **every possible pair** on an 8×8 colour signature through BLAS with
a provably lossless bound (`--self-test` asserts set equality against brute
force), adds each image's nearest CLIP neighbours, re-scores survivors at
full thumbnail resolution (in worker processes once there are 40,000
pairs or more), and sorts findings into three tiers. Rotated/mirrored,
grayscale/recoloured, locally edited and cropped copies get their own
detectors, each applied only to pairs every cheaper test rejected.
Rotated and mirrored copies, and black-and-white copies of colour
pictures, are also nominated on pixels, by sweeps of their own, whether
or not embeddings exist: on 51 test pictures CLIP alone missed 24 of the
quarter-turns.
Images whose SHA-256 is missing from the embeddings file are judged by
pixels alone, and byte-identical files are always clustered:

| Tier | Meaning | Evidence required | Pre-set |
|------|---------|-------------------|---------|
| **A — duplicate** | Same picture: re-encoded, resized, format-converted | mean pixel difference ≤ 4/255 **and** (when embeddings exist) CLIP cosine ≥ 0.99 — two independent measures must agree. The pictures' structure must agree too (luma correlation ≥ 0.90), no 8×8 tile may differ by 20 or more, or by 12 or more when that is five times the mean (that is an edit: a changed expression, people erased from a street, a watermark), and neither thumbnail may be blank; a pair that fails one of these is shown for review or as weaker evidence, unmarked. Borderline pairs (thumbnail difference above 2, not byte-identical) are re-scored at 512 px from the original files, at most 64 per run, and demoted to review when that disagrees. The cluster is then rebuilt without that pair, so copies that still match each other stay in Tier A under a keeper of their own | `X` |
| **B — crop / variant** | Structurally the same, genuinely different pixels: crops, rotations, recolours, local edits, re-rolls — plus pixel-identical pairs that CLIP disputes | CLIP ≥ 0.995 **and** pixel difference ≤ 12 (refused in dense screenshot pockets and when PNG generation text disagrees), or containment ≥ 0.90 with CLIP ≥ 0.90 outside dense/dark pockets, or containment ≥ 0.95 alone for an image's two nearest neighbours with CLIP between 0.80 and 0.90 that are not the same framing (the crop band), or luma/orientation match at duplicate level with the brightness layouts correlated, or a local edit: at least 75% of the detailed 16×16 tiles agree while one differs by 24 or more. A rotated copy may score up to 8 when the difference is thumbnail noise, gone at a quarter of the resolution. An image is in a dense pocket when 16 or more other pictures reach CLIP 0.90 with it, whatever `--clip-neighbors` is set to; copies that pass the Tier A test count as one picture. A local edit is refused in a dense pocket, or under CLIP 0.90: that shape is two screenshots of one app, the same frame with other content, and goes to C | `.` always |
| **C — weaker evidence** | Related according to CLIP, but the pixel match is cheap chrome, near-black noise, or a high cosine with no crop confirm; or pixels that agree only because there is little in either picture. Components larger than 16 are omitted (weak-edge chaining, not a reviewable set) | containment ≥ 0.95 **in** a dense CLIP pocket or on two near-black thumbs, or CLIP ≥ 0.97 after luma/orientation also missed, or a containment pass where a quarter of the detailed 8×8 tiles at the matched window, four at least, do not correlate (one app's frame around other content, one view under another sky), or a pair inside the Tier A gate that is blank, whose layouts do not correlate, or whose difference sits in one region while CLIP is under 0.90 or the pocket is dense (one frame, other content) | `.` always, **no suggested keeper**. You may still mark `X`; as everywhere, a file is deleted only while a copy it was matched with stays |

Within a cluster the **keeper** is chosen by, in order:

1. most animation frames, so a trimmed copy never outranks the full clip;
2. colour over greyscale;
3. transparency over a flattened copy;
4. highest resolution;
5. full colour over a 256-colour palette;
6. a lossless format (PNG, BMP, TIFF) over a lossy one;
7. largest file;
8. finest JPEG quantization (`qsum`), the least-recompressed copy.

It is only a *suggestion*: every member of every cluster is an editable
line in the list. The rule is a reasoned heuristic, not a measured one.
Its blind spot was that resolution ranks before everything else, so an
upscale was kept over the picture it was made from. Since v4.4.4 a
keeper at least 1.8x a member's width and 1.8x its height, matched with
it directly, is compared with it at its own resolution: a plain resample holds no
pixel-scale detail beyond what the smaller copy supplies, a genuine
original does, and a keeper found to be an upscale yields to the best
of the other members. The test is asked only when the pair has enough
textured tiles to decide (a flat picture is left alone), of at most 64
pairs a run, and never at 1.5x or less, where the margin is too thin to
trust; an upscaler that invents detail passes as an original. Tier B
suggests deleting only files matched with the keeper directly, never
ones linked through another member. It also never suggests deleting an
animation to keep a still of it, a colour picture to keep a greyscale
copy, or a transparent picture to keep a flattened one; each holds
something the other lacks, so those stay unmarked for you. Nor does it
suggest anything across a local edit, a patch or a watermark: nothing
here can tell the original from the edited copy. Tier C elects no keeper: every file there starts unmarked so you
pick, or leave them.

A blank or single-colour image never counts as a crop or luma match of
anything. A flat picture "matches" everywhere inside any other, so it
used to chain unrelated images into one cluster. Two blank thumbnails
are never pre-marked against each other either, unless the files are
byte-identical: white artwork on a transparent background thumbnails as
a white square, whatever it shows. Such pairs appear as weaker evidence.

Numbers you will see in the report:

- **mad**: mean absolute pixel difference, 0–255. 0 is identical; a JPEG
  re-save lands around 1–3; unrelated images land in the tens. Two dark
  or near-plain pictures land low whatever they show, which is why a
  pair is pre-marked only when its brightness layouts also line up.
- **cos**: CLIP semantic similarity. Beware its high baseline: in a
  single-genre library *random* pairs average ~0.76 and can exceed 0.98,
  which is why Tier A demands 0.99 *and* pixel agreement, not either alone.
- **ncc**: how well the smaller image matches somewhere *inside* the
  larger one (1.0 = perfect containment). This is the crop detector; it
  needs OpenCV, and the run tells you if that is missing. The cheap pass
  is 64 px; scores in [0.85, 0.90) are retried at the 128 px thumbnail,
  closest to the gate first, at most 1028 pairs per run. The retry can only
  raise a score. The matcher stops early only once a score clears 0.95,
  the stricter gate that dense and dark pairs need, so a crop is not
  capped at 0.90 and then lost there.

Long runs print per-stage elapsed times, so you can see where the time
goes. If the folder is clean, Analyze writes **only the report** (which
says so), no selection list and no recycler. The verdict covers what was
compared: files that could not be read, or a scan that did not finish,
are named beside it. Stale outputs from earlier
runs are named for manual removal; it deletes nothing itself.

A list you edited is never overwritten. When a re-run finds marks that
differ from what the last run wrote, it renames that list to
`<name>-list.edited.txt` first and says so; the new list starts from
the scan, so carry your marks over by hand.

Given a folder, Analyze and Embed take its newest **complete**
inventory. A newer one that an aborted scan left short is passed over,
with a note. An inventory copied along with its folder still names the
original folder, and its recycler would act on the original. Analyze
warns when it runs on such a copy: scan the copy first to clean it.

### Stage 4 — Recycle

The generated `Recycle-Duplicates.py` (run via its `.bat` on Windows or
`.sh` elsewhere; both only locate a Python and run the `.py` of their own
name) is deliberately paranoid. It enforces safety **per file and per
cluster**, not per line:

1. a file marked `X` is deleted only while a copy it was matched with
   directly, or is byte-identical to, stays unmarked, still exists, and
   still matches its scan-time SHA-256: its *surviving witness*. A member
   that reached it only through other files does not count, since the far
   end of a chain can be a different picture;
2. the witness must be a different file on disk from everything being
   deleted, not a symlink, junction or hard link to one of them. A link
   reads straight through to the bytes about to go, so it passes any hash
   check;
3. a cluster with every member marked `X` is refused outright ("unmark at
   least one");
4. the file itself must still match its scan-time size and SHA-256;
5. a file shared between two clusters is deletable only in the cluster
   that owns its line, so one `X` can never become two deletions and a
   refusal cannot be bypassed through a reference row;
6. lines whose path matches nothing in the manifest are warned about and
   ignored rather than guessed at, and a path that leads outside the
   scanned folder is never deleted through;
7. on Windows, paths too long to recycle are **refused**. Past 259
   UTF-16 units, where an emoji counts as two, the OS deletes permanently
   while reporting success, so the recycler will not attempt them at all.
   For the other cases where Windows would delete permanently, such as a
   Recycle Bin turned off or too small, it is asked to warn first; a "no"
   leaves the file and is reported as a failure.

A file that belongs to two clusters, an exact duplicate that is also the
uncropped original of something, gets its editable line in exactly one;
the other shows it as an `also in cluster N (edit it there)` comment, so
two lines can never disagree about the same file.

This is what makes keeper-swapping safe: whichever copy you leave unmarked
becomes the witness, and no edit, deliberate or accidental, can make a
picture lose its last verified copy. The script names the image folder,
shows the count and total size, asks `y/N`, and moves files to the OS
trash. A question is answered by what you type after it is shown: keys
typed earlier, while the files were being checked, are dropped. A piped
answer is left alone, and so are keys typed in a terminal that gives
Python a pipe in place of a console. Rule 7 above is the one case where
Windows may ask to delete a file for good. The exit code is the number
of failures, capped at 255 so that 256 failures cannot read as success.

The list may be saved as UTF-8, with or without a BOM, or as UTF-16,
which is what PowerShell 5.1 writes. A list saved in an ANSI code page
with non-ASCII names in it is refused with nothing changed, because
those names would not match.

Trash backends: Windows uses the same Recycle-Bin call Explorer makes;
Linux implements the freedesktop.org Trash specification (per-volume trash
directories, `.trashinfo` records, atomic name claiming); macOS moves to
`~/.Trash` (restorable by hand; Finder's "Put Back" needs private metadata
no dependency-free tool can write). A file on a different filesystem from
its trash directory is refused, not silently copied.

---

## Safety model

Two layers, because they protect against different things.

**The generated recycler protects against the world changing**, files
edited, moved, or replaced between scan and delete. That is the re-hashing
above, plus the on-disk identity check: a folder swapped for a junction
to its twin after the scan hashes perfectly, and is still refused as a
witness.

**The analyzer protects against itself.** Before writing anything, it
asserts four invariants over its own output:

1. every file appears **at most once** as a deletion candidate;
2. a file chosen as a **keeper never appears as a candidate** anywhere;
3. every candidate's keeper exists and is not itself a candidate;
4. no cluster has fewer than two members.

A violation aborts the run with nothing written. This is not theoretical:
crop relationships chain (A is a crop of B, B of C), and an earlier
revision built Tier B from raw pairs, leaving files marked KEEP in one
entry and delete-candidate in another. The invariants exist because that
happened, and `--self-test` re-proves all of them in a second.

---

## Command line

Every `.bat` accepts one dragged-and-dropped argument; `imgdedup.sh` passes
everything after the subcommand straight through. A dropped folder whose
name holds `&`, `,`, `;`, `=` or `^` arrives whole. Explorer quotes a
dropped path only when it contains a space, so cmd used to split such a
name, scan a different folder and run the rest as a command. A relative
path typed at a prompt is taken from the folder you typed it in. The
Python scripts offer more:

**collect-image-inventory.py** `[folder]`

| Option | Default | Meaning |
|---|---|---|
| `--thumb N` | 128 | thumbnail max side, px |
| `--workers N` | auto (2–8) | parallel hash/decode/thumbnail threads |
| `--lossless-thumbs` | off | also try a lossless WebP thumbnail and keep it when smaller. Switching it on or off rescans every file, so one inventory never mixes the two. ~2.2× slower. Across 36,410 images it changed no duplicate decision, which is why it is no longer the default — but a collection that is mostly screenshots, UI captures or pixel art has a far larger share of qualifying thumbnails, and this keeps their pixels exact |
| `--split-mb N` | 200 | roll output to a new `.partN` past this size |
| `--resume` / `--no-resume` | ask | reuse previous inventory for unchanged files. With no terminal to ask, a fresh scan |
| `--out FILE` | `<folder>/image-inventory.jsonl` | output path |
| `--share` | off | also copy the output into the shared folder for an AI assistant. The copy replaces this folder's earlier copy and removes its stale `.partN` files; a different folder of the same name gets a numbered copy of its own |
| `--mirror-dir DIR` | off | copy the output to a custom folder instead |

**embed-images.py** `<inventory.jsonl | folder>`

| Option | Default | Meaning |
|---|---|---|
| `--model NAME` | `openai/clip-vit-base-patch32` | HF model id (~600 MB first download) |
| `--root DIR` | from inventory header | override the image folder |
| `--batch N` | 64 GPU / 8 CPU | batch size. Halved automatically when the GPU runs out of memory |
| `--workers N` | auto (2–8) | decode/preprocess threads feeding the model |
| `--no-draft` | off | decode JPEGs at full resolution (slower). Recorded in preprocessing provenance; changing it requires a fresh embeddings file |
| `--fp16` | off | float16 on the GPU (~2.9× faster; Apple Metal needs torch 2.5 or newer). Vectors shift by up to 0.0006 pairwise cosine — enough to move a pair sitting exactly on the Tier A floor into review. Recorded in the header; a resumed file of the other precision is refused |
| `--gpu-preprocess` | off | move opaque 2x+ downscale and normalization to the GPU. Transparent, animated, smaller, and decoded-over-4-MP images stay on Pillow. Useful on CPU-constrained runs; not pixel-identical, so it has separate resume provenance and requires a fresh embeddings file |
| `--device D` | auto | `auto` / `cuda` / `xpu` / `mps` / `cpu` — auto prefers the GPU and explains any fallback. ROCm builds are `cuda` |
| `--share` / `--mirror-dir` | off | as in Collect |

**analyze-inventory.py** `<inventory.jsonl | folder>`

| Option | Default | Meaning |
|---|---|---|
| `--tier-a-mad N` | 4.0 | pixel-difference ceiling for Tier A |
| `--tier-a-cos N` | 0.99 | CLIP floor for Tier A |
| `--tier-b-mad N` | 4.0 | pixel floor for the review tier |
| `--tier-b-cos N` | 0.90 | CLIP floor before a pair may enter Tier B. Matches the floor that nominates neighbours, so no pair is scored and then discarded on it. The crop band (CLIP 0.80 to 0.90, containment ≥ 0.95) is admitted whatever this is set to. Raise to 0.94 for a shorter review list that misses about half of all moderate crops |
| `--sig-cut N` | 8.0 | signature prefilter ceiling (default auto-raises to 2× `--tier-a-mad`; an explicit value is used verbatim) |
| `--clip-neighbors N` | 16 | nearest neighbours each image contributes from the embeddings; bounds the candidate set on large libraries (a binding cap is reported). Cannot cost a Tier A candidate — the cut line never approaches the 0.99 that tier needs |
| `--no-orient` | off | skip rotation/mirror matching — a little faster, but rotated and mirrored copies are missed |
| `--no-embeddings` | off | ignore embeddings even if present |
| `--self-test` | — | run the invariant + sweep-equality tests and exit |

**Interpreter choice.** The `.bat` launchers call `_pick-python.bat`,
which tries `py -3.15` … `py -3.9`, then `py -3` (only versions that
`py -0` lists), then a `.venv` beside the toolkit, then `python`;
`imgdedup.sh` probes `.venv`, `python3.15` … `python3.9`, then
`python3`/`python`. Both try `IMGDEDUP_PYTHON` first (it
wins whenever it passes the probe; a failing override is reported and the
search continues) and probe *functionally*: the candidate must actually
import and call into the packages the stage needs. To pin an interpreter
for everything:

```
set "IMGDEDUP_PYTHON=C:\path\to\python.exe"      (Windows)
export IMGDEDUP_PYTHON=/usr/bin/python3.12       (Linux/macOS)
```

On Windows the quotes keep a path holding `&` or `^` intact. A toolkit
folder, `.venv` or override path holding `&`, `%` or `^` works too. The
override has to be `python.exe` itself. A batch file, such as the
`python.bat` shim pyenv-win puts on PATH, is refused with a message: run
from a launcher it would never return, and the window would close with
nothing said. With pyenv-win, `pyenv which python` prints the real path.

---

## Working with an AI assistant (optional)

The toolkit is fully standalone, no stage needs an AI assistant, a network
connection (after the one-time model download), or anything outside your
machine. **By default nothing is copied anywhere.**

If you *want* a second pair of eyes, asking your AI assistant (e.g.
Claude) to sanity-check a borderline cluster or tune thresholds, pass
`--share` to Collect or Embed. That drops a copy of the output into a
shared data folder the assistant can be pointed at (per-platform default;
`IMGDEDUP_SHARE_DIR` or `--mirror-dir <path>` to choose your own).

The shared copy only ever contains inventories and embeddings, hashes,
metadata and small thumbnails, never your original image files.

---

## Troubleshooting

Newest lessons first. Most were discovered the hard way, on this very
machine.

- **Close the toolkit's windows before you unpack a new version over the
  folder.** cmd reads a running `.bat` from disk as it goes. A launcher
  from v4.4.4g or older that is replaced while its window is still open,
  scanning or waiting at "Press any key", is read on from the wrong
  place. It has started the scan a second time, once with no folder,
  which makes it scan the toolkit's own, and it has run a piece of a line
  as a command. It deletes nothing. From v4.4.4h a launcher that is
  replaced while a stage runs, at the setup question or at "Press any
  key" carries on as if it had not been. The seconds in which it is
  choosing a Python are not covered, so close the windows all the same.
- **After reinstalling torch, Embed dies with "entry point not found" /
  "DLL load failed while importing _C" pointing at `torchvision\_C.pyd`.**
  torchvision's compiled extension is linked against one exact torch
  build, so replacing torch leaves it stale. It still *looks* installed,
  which is why transformers picks it up and dies. The embedder detects
  this, ignores the broken torchvision and carries on via Pillow, since
  nothing in this toolkit needs torchvision. Clean it up anyway with
  `pip uninstall torchvision`, and do not reinstall it for this toolkit.
  A reinstall line naming one CUDA index would also swap a ROCm or XPU
  torch for a CUDA one. Rule of thumb for anything else that needs it:
  torch and torchvision are reinstalled together, from the same index,
  always.
- **Embed falls back to the CPU on a GTX 9xx or 10xx, a Titan X/Xp/V or
  a Quadro M/P, or fails with "no kernel image is available".** PyTorch's
  CUDA 12.8 and newer builds carry no kernels for cards before Turing.
  Run setup: it recognises the card and installs from `cu126`, which
  holds PyTorch 2.14.1, the last release built for it.
- **Embedding runs on the CPU although I have an Nvidia GPU.** Almost
  always the installed torch is the CPU-only wheel. The version says so
  (`2.x.y+cpu`), and no setting can route a `+cpu` build to a GPU. The
  doctor and the embedder both point at setup, which picks the build for
  your card and replaces the CPU one. Only the Embed stage uses the GPU
  at all; Collect and Analyze on CPU is correct, not a bug.
- **A tool picked a Python that "has" a package, yet imports fail, or the
  doctor shows `[EMPTY]`.** A package whose files were deleted but whose
  *folder* survived still imports as an empty namespace package, so plain
  `pip list` / `import` checks lie. Every probe in this toolkit is
  functional, and the doctor reports such corpses as `[EMPTY]`. On
  Windows, if a folder under `Downloads` keeps losing files, check whether
  **Storage Sense** is set to auto-clean Downloads.
- **A launcher says `python` on PATH is a batch file.** It found a
  wrapper such as pyenv-win's `python.bat` where it expected
  `python.exe`. Set `IMGDEDUP_PYTHON` to the real interpreter;
  `pyenv which python` prints it.
- **Analyze found 0 duplicates and wrote "only" a report.** Intended on a
  clean folder. If the run lists stale `Recycle-Duplicates.*` / list files
  from an earlier pass, delete them; they no longer describe reality.
- **Setup cannot install transformers on a Python that is a few weeks
  old.** pip stops while building one of the packages transformers needs:
  that package has no ready-made build for the new Python yet, and
  compiling it needs a C compiler. PyYAML had none for Python 3.15 until
  2026-11-20, six weeks after 3.15.0. Setup installs Pillow, numpy and
  OpenCV first, so Collect and Analyze work. For Embed, run setup with an
  older Python installed beside it, for example `py -3.14 _setup.py`.
  `Embed-Images.bat` then finds it by itself.
- **`pip install torch` says "no matching distribution" on Python 3.14
  or 3.15.** You are on the `cu121` index; it has wheels for neither.
  Use `cu132` (or
  `/cpu`). These suffixes move, `cu128` became `cu132`, so prefer the
  setup helper, which reads the current list from the index instead of
  trusting a number written here.
- **Embed refuses to run: "built with a different model".** Deliberate, vectors from different models are not comparable. Re-run with the old
  `--model`, or move/delete the embeddings file to start fresh.
- **Embed refuses to resume after changing `--gpu-preprocess` or
  `--no-draft`.** Deliberate: Pillow/Torch resize and draft/full JPEG decode
  can feed different pixels to the model, so mixing those vectors in one file
  makes cosine comparisons inconsistent. Move the old embeddings file aside
  and re-embed the inventory from scratch.
- **The run says OpenCV is missing.** Crop detection degrades to what CLIP
  alone can see. `pip install opencv-python-headless` fixes it (on a
  distro-managed Python, `./imgdedup.sh setup`; see PEP 668 above).
- **HEIC/HEIF files show as unreadable.** Install `pillow-heif`, then
  re-run Collect with `--resume`, only those files are re-read. AVIF
  files need Pillow 11.2 or newer instead: pillow-heif stopped decoding
  AVIF at its 1.0.
- **Analyze is slow on a huge library.** It prints per-stage times, so you
  can see where it is. `--no-orient` skips rotation matching; on 36k
  images the full default run measured ~19 minutes on an adversarial
  synthetic set, and real libraries are faster. Since v4.3.7 the
  rotation sweep is banded like the main one, so `--no-orient` buys much
  less than it used to, and since v4.4.3 it is one sweep instead of
  seven — try it only if the printed orientation stage is actually where
  your run is spending its time.
- **Two inventories ended up in one folder.** Collect never overwrites: a
  second run writes `image-inventory-2.jsonl`. Embed, Analyze and
  Find-Duplicates pick the newest complete one automatically; the
  recycler and list carry the same `-2` suffix so they stay bound to each
  other. Before v4.4.2, Find-Duplicates always analyzed the first scan.
- **A cluster was refused with "no copy would survive", but its own lines
  show a `.`.** One of its members is marked `X` in a different cluster, the same file can appear in two, and the refusal names the file and
  the cluster where it is editable. Unmark it there.
- **A file I marked `X` was skipped or refused.** Read the printed
  reason. Its bytes changed since the scan, it could not be read (open in
  another program), it is already gone, or every copy it was matched
  with is marked `X` or has changed. Its unmarked copy may be the same
  file on disk, a symlink, junction or hard link to it. On Windows its
  path may be too long to recycle safely. That is the guard doing its
  job.
- **The recycler says the list "is not saved as UTF-8".** An editor saved
  it in an ANSI code page. Save it as UTF-8 and run the recycler again.
- **Analyze says the inventory "sits in a copy" of the folder it lists.**
  The folder was copied with its inventory, and the inventory still
  names the original. Its list and recycler would act on the original.
  Scan the copy first.

---

## Notes & caveats

Comparisons run on 128 px thumbnails, which is what makes a million-pair
sweep fast. The one exception is the 512 px confirm: borderline Tier A
pairs are re-read from the original files before they are allowed to
drop. The thresholds were calibrated against real libraries with
contact-sheet review: a JPEG re-save scores mad ≈ 1–3, genuinely different
images 10 or more. Borderline pairs get surfaced in Tier B or C rather
than decided.

Tier B is a review queue, not a verdict. Same-prompt AI re-rolls, inpaint
variants and crops are *structurally* alike, and only you know which of
them you count as "the same picture". That is why every line there starts
pre-set to `.`. Tier C is the same unmarked queue on weaker evidence
(screenshot chrome, near-black thumbs, CLIP-strong with no crop confirm).
The recycler never bulk-offers it; mark what you want in the list.

What it will miss: crops retaining under about a third of the original,
and, without the Embed stage, most crops and the brightness, contrast
and hue edits, because nothing nominates those pairs for scoring in the
first place. Measured on 51 pictures with 25 known variants each, the
pipeline finds **93% of the variants with embeddings and 78% without**,
so run the semantic stage. What it still misses with embeddings is
mostly heavy crops: 30 of 51 crops keeping 55% of the picture, 13 of 51
keeping 70%. A crop CLIP scores under its floor is reached by the crop
band since v4.4.4: among each image's `--clip-neighbors` nearest, its
two nearest between 0.80 and 0.90 that are not the same framing (one
aspect ratio and much the same pixel count) are asked the containment
question alone, and admitted at 0.95. That set is built, not a real
library. On a real library
of 36,000 pictures, photos, art and screenshots, the previous release
pre-marked three files and every one was a picture with a small edit: a
changed expression, people erased from a street, a diagram edited. This
release pre-marks none of them and shows them for review. Review there
went from 343 files in 88 clusters, the largest 22, to 208 in 70, the
largest 14. What it still collects: screenshots of one app whose
difference is small and sits in one region, a new line in a chat, which
no pixel measure tells from a drawing with a retouched detail.

Animated GIF, WebP and APNG are compared by 25 frames sampled across the
whole animation rather than by the first one alone. Frame 0 is not enough:
two completely different animations that happen to start the same way
score a perfect pixel match, and so does a still lifted out of a GIF. Both
used to be reported as automatic duplicates. An animation and a still are
now never auto-deleted against each other, and neither are two animations
whose frames diverge; those go to the review tier instead. Only animations
pay for the scan, and not much: a 30-frame GIF costs about what one
900×900 photo does, and the frame fingerprint adds roughly 6 KB beside a
thumbnail of several KB.

Paths in Cyrillic, Japanese, emoji, typographic quotes and non-printable
characters all work. Each of those became a test case after breaking
something once. A name that is not valid Unicode at all, bytes from an
old Linux archive or an unpaired UTF-16 unit on NTFS, is scanned and
shown in the report. Its line in the list is escaped and cannot be
edited, so that file is always kept; rename it to act on it.

### Why video is out of scope

Not mainly because decoding it is expensive. A GIF is an image file Pillow
already opens, so extending to it cost one seek loop; video needs a decoder
this toolkit does not have. OpenCV's wheels bundle FFmpeg, but OpenCV is
*optional* here, so video support would either become a hard dependency or
work only sometimes, and working only sometimes is worse than not working.

The deeper problem is that the pixel-plus-CLIP model does not describe
video at all. The same clip in two containers, at two frame rates, from a
resolution ladder, or trimmed a second differently is the same video, and
every one of those pairs would score as unrelated.

And the safety model does not survive the trip. This whole design rests on
you *seeing* a thumbnail of each file before approving a deletion, which
one still frame of a ten-minute video cannot give you. Deduplicating video
properly is a different tool, not a flag on this one.

---

## Tests

`analyze-inventory.py --self-test` runs the built-in suite: the four
invariants, emission-plan rules, the pair-chaining case that caused the
original keeper/candidate bug, and exact set-equality of the BLAS sweep
against brute force (including pairs placed deliberately at the band
edge). It also writes real files to a temporary folder and runs the
generated recycler on them with the trash call replaced by a stub. Those
cases cover the survivor rule, hard links, list parsing and list
encodings. Every guard was validated by *mutation testing*, deliberately
re-breaking the code and confirming the check fires.

During development the stages were also run end-to-end on synthetic
image sets (exact copies, re-encodes, resizes, crops, rotations, mirrors,
grayscale copies, EXIF rotations, corrupt files, Unicode filenames) and
the recycler through a Recycle-Bin round-trip and the freedesktop trash
layout on real files. Since v4.4.3 detection is also scored against
corpora with known answers, described in CONTRIBUTING.md, and each
release is run beside the previous one on a real library of 36,000
pictures, with every pair that changed tier looked at. Those
harnesses are not in the repository. What is
tracked is `.benchmarks/agent-control/`, a scored benchmark for driving
the toolkit through an AI agent, with its own README.

---

## Version

**v4.4.4j** (2026-12-15). Full history, including every bug and what it
taught the tool, lives in [CHANGES.md](CHANGES.md).

Changing it? [CONTRIBUTING.md](CONTRIBUTING.md) has the standard a change
is held to, the settled defaults and why they are set where they are, and
the list of optimisations already measured and rejected.

---

## License

[MIT](LICENSE). Use it, change it, ship it; just keep the copyright
notice.

One clause is worth reading rather than skimming, because this tool moves
your files: the software is provided **as is, without warranty**. It is
built to be careful. Nothing is deleted without a list you edited
yourself, and everything goes to the recycle bin or trash rather than
being erased, but the guarantees end at the license text. Keep backups
of anything you cannot replace.

Third-party dependencies, Pillow and NumPy, plus optionally OpenCV,
PyTorch, Hugging Face Transformers and pillow-heif, are installed from
PyPI under their own licenses, and none of their code is bundled here.

One nuance if you ever ship a *frozen bundle* rather than source: a few
of those wheels embed binaries under copyleft terms
(`opencv-python-headless` carries LGPL-2.1 FFmpeg, `pillow-heif` carries
GPL-2.0 x265). That constrains a redistributed binary. It does not
constrain this source release, which ships no one else's code.

---

*The pipeline never deletes on its own, the human holds the list, the
script holds the trash, and the trash holds everything else. Built with
Claude, 2026.*
