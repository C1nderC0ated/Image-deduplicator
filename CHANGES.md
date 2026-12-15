# Image Inventorization — change log

Honest history, bugs included: each fix names what actually went wrong,
because half of these guards only exist since something broke for real.

## v4.4.4j — 2026-12-15 (current)

**The launchers ask `py` only for a Python that is installed, and
`Find-Duplicates.bat` runs from a folder with `%F` in its path. Detection
is unchanged.** The launchers had been ported to another project,
Audio-deduplicator. A review of that port found both bugs in lines that
had come from here as they were.

What was wrong:

- **`_pick-python.bat` ran `py -3.15` down to `py -3.9`, then `py -3`,
  without looking at what was installed.** According to Python's
  documentation, the `py` launcher tries to install a missing version
  from the Microsoft Store when `PYLAUNCHER_ALLOW_INSTALL` is set, and
  the newer Python install manager installs a Python by itself when there
  is none yet. The output of these calls went to `nul`, so nothing of
  that was on screen, and the calls could read the keyboard. v4.4.4h's
  launchers were run with a stand-in `py.exe` that lists 3.12 and 3.11,
  and that offers to install any other version. They asked it for all
  seven versions. The first offer, for 3.15, took the `y` that was first
  in the input. `_offer-setup.bat` and `_why-no-python.bat` ran `py -3`
  without looking, too.
- **The generated `Recycle-Duplicates.bat` ran `py -3` whenever `py` was
  there.** With a `py` that lists no Python 3 of its own the recycler did
  not start, and a working `python` on PATH was not tried.
- **`Find-Duplicates.bat` stopped in a folder with `%F` in its path**,
  such as one named `100%Fun`. It looks for the toolkit's files in a
  `for` loop over `%%F`, and cmd put the loop's value into the folder's
  name as well. It said that `collect-image-inventory.py` was not there.
  The other four launchers look outside a loop, and they ran.

What changed:

- **`py` is asked only for versions that `py -0` lists**, and `py -3` is
  run only when it lists some Python 3. While a launcher looks for a
  Python, `py` reads from `nul`, not from the keyboard. After `py` the
  search goes on to a `.venv` and to `python` on PATH, as before. When no
  Python is found, the report says if `py -0` lists no Python 3. The
  extra look takes time: on one PC the pick went from 0.30 to 0.34
  seconds, and from 0.67 to 0.75 when no Python passed.
- **`Recycle-Duplicates.bat` does the same, and tries `python` on PATH
  next.** An analysis writes the new one. A recycler that an older
  version wrote is not changed by this update.
- **The file check in `Find-Duplicates.bat` reads the folder late**, as
  `!TOOLDIR!`, after cmd has put in the loop's value.

What was measured again and is unchanged:

- **A typed argument with a quote inside it**, such as
  `"C:\My Photos"\sub`. The entry for v4.4.4h says that the launcher ends
  there and nothing runs. One shape gets through: for `"R&D"\"a & b"` the
  launcher takes the folder `R&D\` and cmd tries to run `b"` as a
  command. A second rewrite of the line, with `call set`, read every test
  folder right and was still refused. It ran a file named `set.bat` from
  the current folder or from PATH, and with that switched off, an escaped
  `>` in the argument made a file. Explorer cannot produce these shapes.

Checks: 48 new ones run the launchers and a generated recycler with the
stand-in `py.exe`, with no `py` at all, and from a folder named
`tk (x86) & b!ng ^c %d% 100%Fun`. 32 of them fail on v4.4.4h. The fixes
were then taken out in 17 ways, one at a time, and each was caught. The
588 cases from v4.4.4h give the same output, exit code and stage
arguments with the old and the new launchers. All eight launchers and a
generated `Recycle-Duplicates.bat` pass the windows-shell-dev checker's
strict analyzer, menu scan and byte report. Its list has 126 pitfalls,
two more than at the last check, and neither new one calls for a change.
In `analyze-inventory.py` only the text of the generated `.bat` changed.
The self-test has 89 checks and passes on Python 3.9 and 3.14, and the
mutation suite caught 28 of 28. The doctor, Collect and Analyze were
also run with the real scripts from a folder named `tk 100%Fun`, with
Python 3.14 found through `py`. Not run: Python 3.15, a real install by
`py`, Linux and macOS. There, the one difference is the text of the
`.bat` that an analysis writes.

## v4.4.4h — 2026-12-08

**A launcher that is replaced while it waits no longer goes wrong, the
recycler's questions no longer take keys typed before they are shown,
and hub kernels are pinned off. Detection is unchanged.** v4.4.4g's
launchers passed every tool of the windows-shell-dev checker. Its
pitfall list had grown since they were last read against it. One new
rule, which no tool can flag, applied to every launcher, and another to
the recycler.

What was wrong:

- **cmd does not load a batch file. It reads the next line from disk, at
  a byte offset, each time it needs one.** Every launcher waited and then
  read on: on Python, on the setup question, at "Press any key". With the
  toolkit's batch files replaced during such a wait, as an update
  unpacked over the folder replaces them, cmd read on from the old offset
  in the new text. v4.4.4g's launchers were held at each of their waits
  with stand-in stage scripts while every `.bat` was replaced by a copy a
  few bytes longer, a few bytes shorter or one line longer. 320 of 451
  such runs went wrong. A piece of a line ran as a command in 283
  (`'ON_CMD' is not recognized`). A stage started a second or a third
  time in 119, in 14 of them with no folder, which makes collect scan the
  toolkit's own. A stage did not run at all in 35. A window left at
  "Press any key" asked for the key again in 74. Nothing was deleted by
  any of it: no launcher holds a command that deletes, the three stages
  delete nothing, and the recycler, whose `.py` did start twice in 11
  runs, asks before it deletes each time it starts.
- **The recycler's two questions were answered by keys typed before they
  were shown.** A console keeps what is typed while a program is busy,
  and the next question takes it. v4.4.4g's recycler was run in a console
  window with keys written into the window's input queue before Python
  had started. `q` and Enter answered the Tier B question. Enter, `n`,
  Enter answered both questions, the second before the count of verified
  files was on screen, and the recycler ended without having waited. A
  `y` typed the same way was not tried on it: it would have been the yes.

What changed:

- **Each launcher is one block from its first long wait to its last
  line.** cmd reads a block whole before it runs any of it. The five
  launchers, `_offer-setup.bat` and the generated `Recycle-Duplicates.bat`
  changed. Held and replaced the same way, all 451 runs of the new ones
  gave the output, the exit code and the stage arguments of the same run
  left alone.
- **In that block the exit code and the chosen Python are read late, as
  `!NAME!`.** A `%NAME%` is pasted into a block when the block is read,
  before Python has run. Read late, a value is not parsed again, so a
  folder name passes with every `!`, `%`, `^`, `&` and `)` it holds.
  Delayed expansion is off at each call of a helper that picks a Python,
  which would otherwise lose a `!` in a path.
- **Ctrl+C no longer brings up cmd's "Terminate batch job (Y/N)?"
  straight after the stage.** cmd asks that when it next reads a line of
  the batch file, and a block is not read again. Measured with the real
  scripts in a console window. Before: the stage printed its "Aborted"
  line, cmd asked, N went on to "Press any key" and Y closed the window
  at once with exit code 255. Now the stage prints its "Aborted" line
  and the window goes straight to "Press any key". A run started the way
  Explorer starts it then closes with the stage's exit code, 130. A run
  that ends with `exit /b` is asked cmd's question after that key, when
  either answer ends it, N with 130 and Y with 255: Collect started from
  a batch file, and the recycler's window. The doctor's launcher ends
  the same way. In `Find-Duplicates.bat`, Ctrl+C during the optional
  stage 2 goes on to stage 3, as an N did before, and no longer offers
  to stop there. A second Ctrl+C, during stage 3, stopped the run with
  "Stage failed".
- **The setup question is read late too**, so a typed quote no longer
  has to come out before the answer can be compared. A quoted `"y"`
  still counts as yes.
- **Each of the recycler's questions empties the keyboard queue before
  it asks.** In the same console window the new recycler waited at both
  questions in four runs out of four, with `q`, with Enter and `n`, with
  Enter and `y`, and with `b` and `y` typed ahead, and no file was
  moved. Answers typed after a question were taken as before: `y` sent
  the one marked test file to the Recycle Bin, `b` added the Tier B
  file, `q` quit. A piped answer is left alone, `n` and `y` both
  arrived. On Linux and macOS the queue is emptied with
  `termios.tcflush`, which was not run: see Checks.
- **Hub kernels are pinned off in the embedder.** It sets
  `USE_HUB_KERNELS=NO` before it imports transformers, unless the
  variable is already set. v4.4.4g measured that the default, on since
  transformers 5.25, did not reach this script. The pin keeps that true
  if the script's way of loading the model or the default changes. The
  embeddings file is the one v4.4.4g writes, 1,272 vectors, on the CPU
  with torch 2.15.0 and on an NVIDIA GPU with torch 2.11.0.
  `USE_HUB_KERNELS=YES` in the environment still turns them on.
- **torch 2.15.0 on a GPU, which v4.4.4g had not run.** With the CUDA
  13.4 build on the same NVIDIA card the embedder writes the same file
  as with torch 2.11.0: with the pin, with `USE_HUB_KERNELS=YES`, and as
  v4.4.4g shipped it, all three with the Hub offline, and with the pin
  and the Hub online, started through `Embed-Images.bat`.

Two facts about blocks that the fix depends on:

- **`setlocal EnableDelayedExpansion` sets the exit code to 0.** A form
  that switched it on after Python had run lost Python's code in 84 runs
  of 84, in a probe made before any launcher was changed. It is switched
  on before Python starts.
- **An `exit /b 1` with any command after it in the same block ends
  `cmd /c` with exit code 0**, whether or not that command runs. A
  calling batch file and the prompt still see 1. The first version of
  the fix had one, and "No Python found" came back as success. Running
  the old and the new launchers through the same cases and comparing
  output and exit codes caught it. Every way out is now the last command
  of its branch, which is why the three stages of `Find-Duplicates.bat`
  nest.

What was checked and changes nothing:

- **A typed argument with a quote inside it**, such as
  `"C:\My Photos"\sub`, which is what cmd leaves when a folder name is
  completed with Tab and a subfolder is typed after it. The launcher
  ends at its argument line with cmd's own syntax error and exit code
  255, and nothing runs. The usual rewrite of that line was measured and
  is worse: `C:\"R&D"\x` ran the text after the `&` as a command and
  left the parent folder as the target. Unchanged. Explorer cannot
  produce these shapes.
- **Keys typed ahead of setup.** The checker's list has it measured that
  a question asked with `set /p` takes keys typed before it is shown,
  and the one such question here is "Run setup now?". Setup's own
  questions are asked with the call the recycler's were, so they take
  typed-ahead keys as well. Both are unchanged: an answer there installs
  packages or makes a virtual environment, and deletes nothing.
- **The other new rules.** No launcher restarts itself, none uses
  `start`, and the one comment that begins with a percent sign sits
  after an unconditional `goto`, on a line that is not run.

Not covered by the block: the seconds in which a launcher is choosing a
Python, where `_pick-python.bat` is still read line by line. That is at
the start of every launcher, after setup, and in `Find-Duplicates.bat`
again between stage 1 and stage 2. Not covered either: batch files that
are deleted during a wait instead of replaced. With every `.bat`
deleted, 67 of 82 runs ended differently from the run left alone: cmd
printed "The batch file cannot be found." at the next `exit /b` or the
next call of a helper, mostly with exit code 1. The 15 that ended as
they should were stage launchers started the way Explorer starts them,
waiting on their last stage or at "Press any key".

Not covered by the recycler's drain: a terminal that hands Python a pipe
in place of a console. Keys typed ahead there are piped input to the
recycler and still arrive. No such terminal was run.

**Updating from an older version: close the toolkit's windows first.**
The launchers that go wrong are the old ones, when this version is
unpacked over them.

Checks: the old and the new launchers, and the recycler launcher each
analysis writes, were run through the same 588 cases with stand-in stage
scripts. Three toolkit folders, one named `tk (x86) & b!ng ^c %d%`. Four
target folders, one named `(1) & !x! %y% ^z`, and none. Started the way
Explorer starts them and from a batch file. Exit codes from 0 to a
crash's negative one. No Python, a broken override, a broken override
beside a working `.venv`, missing files, and eighteen answers to the
setup question. Output, exit code and stage arguments were the same in
all 588. The new Collect launcher was also started through the shell
itself, as a quoted drop, as an unquoted drop with `&` and as a
double-click: the stage got its arguments, and on a key the window
closed with the stage's exit code. All eight launchers
and a generated `Recycle-Duplicates.bat` pass the checker's strict
analyzer, menu scan and byte report (CRLF, no BOM, ASCII), on its copy
of 2026-12-04 with 123 pitfalls. On the truth set the old and the new
`analyze-inventory.py` write the same inventory, list, report and
`Recycle-Duplicates.sh`, with embeddings and without; the recycler's
`.bat` and `.py` differ as described. The self-test has two new checks,
89 in all, and passes on Python 3.9, 3.14 and 3.15.0rc1. The mutation
suite caught 28 of 28, seven of them new: each question asked without
the drain, the drain run before the hash check, the drain run with no
keyboard, a keyboard that is never seen, the queue looked at and not
read, and the wrong queue flushed.

The change was then read by four AI reviewers, each given the diff and
one question and allowed to run nothing, and five of their nine findings
were each read again by another, told to refute it. One finding was a
difference the 570 cases then run had no case for: the first version
made the second Python pick of `Find-Duplicates.bat` after the embedder,
which moved one "[WARN]" line below the embedder's output when
`IMGDEDUP_PYTHON` cannot run. Eighteen cases with such an override
beside a working `.venv` were added, six of them differed, and both
picks went back to where they were. Two findings were about the new
self-test checks: neither ran the recycler's own test for a keyboard,
and neither tied the second drain to the count of verified files. Both
do now, and the last two mutations above are theirs. The other
findings were comments and sentences that the change had left untrue,
corrected here.

The real stage scripts were then run through the new launchers, with
Python 3.14, torch 2.15.0 and transformers 5.27.0, on two small folders,
one named `pics (2026) & more!`: Collect, Embed on the GPU, Analyze, the
generated recycler answered no (it moved nothing), Collect with no
folder (it scanned the toolkit's own folder and found no pictures), the
doctor, and all three stages through `Find-Duplicates.bat`. Not run:
Linux and macOS, and a drag with the mouse. Two changes are reached on
Linux and macOS, the embedder's pin and the recycler's drain. The
self-test runs the drain's branch for those systems against a stand-in
for `termios`, on every platform, and that is all the testing it has
had.

## v4.4.4g — 2026-12-08

**The dependencies read again, 26 days on. Detection and the launchers
are untouched.** The three stage scripts and the eight launchers are the
files v4.4.4f shipped. `_setup.py` words one note differently, and the
README, `requirements.txt` and CONTRIBUTING carry this round's dates.

| Upstream, read on 2026-12-07 | Since v4.4.4f | Here |
|---|---|---|
| PyYAML 6.0.4 (2026-11-20) | has a Python 3.15 wheel | Embed installs on 3.15 |
| transformers 5.27.0 (2026-12-07) | seven releases, torch floor still 2.6, hub kernels on by default from 5.25 | `MIN_TORCH` stays, same vectors on the CPU and on a GPU |
| OpenCV 5.1.0.95 (2026-11-17), numpy 2.5.5 (2026-11-15) | new | same bytes as OpenCV 5.0.0.93 with numpy 2.5.4 |
| pillow-heif 1.9.0 (2026-11-24) | needs Python 3.11 and Pillow 13 | same records as five older releases |
| Pillow 13.0.0 | still the newest, no advisory against it | `SAFE_FLOOR` stays |
| PyTorch 2.15.0, its indexes, Python 3.15.2 | unchanged | fallbacks and launcher lists stay |
| AMD's own index | PyTorch 2.15 for ROCm 10.2 on Windows | README re-dated, setup still installs 7.2.1 only |

What changed:

- **Embed installs on Python 3.15.** v4.4.4f said it could not, because
  PyYAML, which transformers needs, had no 3.15 wheel. 6.0.4 has one. In
  a new Python 3.15 environment on Windows setup installed Pillow 13.0.0,
  numpy 2.5.5 and OpenCV 5.1.0.95, then transformers 5.27.0, then a CPU
  torch 2.15.0, and the embedder wrote the same file there as on 3.14,
  1,272 vectors. For Linux x86_64 and Apple silicon PyPI holds a 3.15
  wheel of every compiled package that install brought in, except
  MarkupSafe, which pip built from source here without a compiler. The
  README no longer tells a 3.15 user to keep an older Python for Embed.
- **Setup's note for a transformers that did not install named PyYAML
  and Python 3.15.** It now names the general case, a package with no
  ready-made build for this Python yet, since that returns with every new
  Python. It is printed when pip ran and failed, and no longer when the
  question was answered no.
- **OSV lists 43 advisories against Pillow 12.3.0, not 41.** Two were
  published on 2026-11-12 after the count was taken, both fixed in
  13.0.0. The README gave the number without a date and called all of
  them decoder bugs; it now says "more than forty" and "some of them in
  those decoders".

What was checked and changes nothing:

- **OpenCV 5.1.0.95 and numpy 2.5.5.** Setup installs both unpinned, so
  new installs already have them. v4.4.4f run on the truth set under
  both library sets gives the same inventory, list, report and recycler,
  with embeddings and without. The run without embeddings scores 8,294
  pairs in the crop matcher, so last release's "same bytes" for OpenCV
  4.8.0 against 5.0.0 was a test of the matcher too, and it holds with
  embeddings as well.
- **pillow-heif 1.9.0.** Since 1.8.0 its Pillow plugin has a `draft`
  that decodes an embedded thumbnail in place of the picture. The three
  scripts call `draft` on JPEG files only, so it is not reached. Sixteen
  HEIC files give identical records under 1.1.0, 1.3.0, 1.5.0, 1.7.0,
  1.8.1 and 1.9.0, width, height and thumbnail included. Ten are from an
  iPhone and four were made here, all fourteen with an embedded
  thumbnail; one is multi-frame.
- **transformers 5.27.0**, with huggingface-hub 2.6.0 (transformers
  needs 2.4 or newer from 5.25). On the CPU with torch 2.15.0, and on an
  NVIDIA GPU with torch 2.11.0, the embedder writes the same file as
  transformers 5.14.1 does on that device, 1,272 vectors. It read the
  model from the cache already on this machine, with no download.
- **Hub kernels, on by default since transformers 5.25.0.** From that
  release `from_pretrained` asks the `kernels` library, a new dependency,
  to replace some layers with code fetched from the Hub, and CLIP's
  activation is on its list for CUDA, ROCm and XPU. The embedder loads
  the model on the CPU and moves it afterwards, and nothing was replaced
  or fetched: on the GPU the activation still ran transformers' own
  code, a cache holding only the model gained no kernel, and the
  embeddings file was the same with `USE_HUB_KERNELS=NO`, with the
  default offline and with the default online. Run with transformers
  5.27.0 and torch 2.11.0 on one NVIDIA card. Not run: torch 2.15 on a
  GPU, ROCm, XPU, and a model loaded straight onto a GPU, where the
  source suggests a kernel would be chosen.

Checks: the self-test's 87 on Python 3.9 with the oldest libraries, and
on 3.14 and 3.15.0rc1 with Pillow 13.0.0, numpy 2.5.5 and OpenCV
5.1.0.95, deprecation warnings as errors. Setup as shipped was run on
Python 3.15 three ways: through to torch, answered no at transformers,
and with pip failing there. The embedder was compared on the CPU and on
an NVIDIA GPU. On 3.15 it ran with the warning filter limited to the
toolkit's own code: a compiled dependency of transformers 5.27 raises a
DeprecationWarning at import there (CONTRIBUTING has the flag). No stage
script and no launcher changed, so the mutation suite and the launcher
checks had nothing new to judge and were not rerun. Not run on Linux or
macOS.

## v4.4.4f — 2026-11-12

**Brought up to date with upstream. Detection is unchanged.** Python
3.15, Pillow 13, PyTorch 2.15 and a new torch floor in transformers had
arrived, the first two before v4.4.4 shipped, and the toolkit had
followed none of them. On the truth set, with and
without embeddings, v4.4.4 and this release give the same inventory, the
same clusters and the same marks. The list and the report differ only in
the two texts named under "Stale statements".

| Upstream, read on 2026-11-12 | v4.4.4 | v4.4.4f |
|---|---|---|
| Python 3.15.0 (2026-10-09) | launchers ask for 3.14 down to 3.9 by name | 3.15 first |
| Pillow 13.0.0 (2026-10-16) closed 41 advisories open against 12.3.0 | setup never upgraded an installed package | setup offers the upgrade, the doctor marks `[OLD]` |
| transformers 5.22 refuses a torch older than 2.6 | `MIN_TORCH` 2.4 | `MIN_TORCH` 2.6 |
| PyTorch 2.15.0 (2026-10-28) needs Python 3.11, builds no CUDA 12, moved ROCm to 7.14 and 10.0 | said 3.10, printed `rocm7.2` | says 3.11, prints `rocm10.0` |
| PyYAML has no Python 3.15 wheel, and transformers needs it | setup on 3.15 installed nothing | installs Pillow, numpy and OpenCV, then says what Embed needs |
| AMD publishes Windows builds of PyTorch for more Pythons than 3.12 | said AMD ships for 3.12 only | says setup installs the 3.12 set only |

An old decoder kept in use:

- **Setup never upgraded a package it found installed, and Pillow
  13.0.0 closed 41 published vulnerabilities.** The count is the OSV
  database's against 12.3.0; five are rated critical, a heap overflow in
  the JPEG decoder among them, and none was backported. Every picture in
  a scanned folder goes through those decoders. Setup now reports a
  Pillow below 13.0.0 and offers `pip install --upgrade pillow`, shown
  and asked like every other step. The doctor marks it `[OLD]` and names
  the command for the Python the scan would use. Pillow 13 needs Python
  3.11: on 3.9 and 3.10 both say so. On a system-managed Python both
  point at the system's package manager. `requirements.txt` asks for
  13.0.0 from Python 3.11 and 11.3.0 below it, OpenCV 4.8.1.78 (the
  first build without the libwebp bug CVE-2023-4863) and transformers
  5.10.0 from Python 3.10.
- **Pillow 13 resamples tall, narrow pictures in a different order, so
  their thumbnails change.** Measured on the truth set, same toolkit,
  Pillow 12.3.0 against 13.0.0: 102 of 1,326 thumbnails differ, all of
  pictures more than twice as tall as wide, by 0.67 of 255 on average
  after the JPEG encode. Without embeddings the candidate pairs went from
  12,530 to 12,525 and one review entry, a watermarked variant, was no
  longer found; no mark changed. Plain `resize` is what changed, so the
  toolkit cannot pin it. An inventory resumed across the upgrade holds
  both kinds, and a scan with `--no-resume` makes it uniform.

Python 3.15:

- **The launchers did not ask for it.** `_pick-python.bat` tried `py
  -3.14` down to `py -3.9` and reached 3.15 only through `py -3`, after
  all six had failed, so a machine with 3.14 and 3.15 ran 3.14.
  `imgdedup.sh` and the doctor had the same list. All three now start at
  3.15. Collect and Analyze give the same bytes on 3.15.0rc1 as on 3.14
  with the same libraries.
- **On a machine with only Python 3.15, setup installed nothing.**
  transformers needs PyYAML, whose newest release (6.0.3, 2025-09) has no
  3.15 wheel, and building it needs a C compiler. Setup installed Pillow,
  numpy, OpenCV and transformers in one pip command, and pip installs all
  of a command or none, so Collect was left without Pillow. transformers
  now has a command of its own, before torch: when it fails the other
  three are already in, the torch download is not started, and setup says
  that Embed needs Python 3.11 to 3.14 until PyYAML has a 3.15 build.
- **The doctor's fallback decoder asked Python for its preferred
  encoding**, which on 3.15 is UTF-8 whatever the code page, for bytes
  that had just failed as UTF-8. It asks for the locale's encoding.

PyTorch and transformers:

- **transformers has moved its torch floor**: 2.4 in 5.10 to 5.14, 2.5
  in 5.17 and 5.18, 2.6 in 5.22. `MIN_TORCH` follows, so
  setup no longer takes an index whose newest wheel for this Python is
  2.4 or 2.5 and offers to replace such a torch. The embedder was run on
  transformers 5.22.2 with torch 2.15.0 beside 5.14.1 with 2.11.0, on the
  CPU: 1,272 of 1,272 vectors identical.
- **PyTorch 2.15 needs Python 3.11**, and setup's note for a Python with
  no build still said 3.10. It builds no CUDA 12, so `cu126`, where setup
  sends cards older than Turing, ends at 2.14.1: it still installs and
  runs, and it is now the last. It moved AMD on Linux from ROCm 7.2 to
  7.14 and 10.0 and dropped the kernels for Vega and Radeon VII: the
  README and `requirements.txt` print `rocm10.0`, and `rocm7.2` for those
  two. Setup's offline fallback stays `rocm7.2`, which has a wheel for
  every Python from 3.10 to 3.15. `cu134`, the README's example of an
  index with nothing usable in it, now carries PyTorch 2.15.
- **AMD on Windows is no longer Python 3.12 only.** From ROCm 7.13 AMD
  publishes Windows builds for more Pythons through an index of its own.
  Setup still installs the ROCm 7.2.1 set on Python 3.12 and nothing
  else, and now says that instead of saying AMD ships nothing else. The
  newer builds were not tried: there is no AMD card here.

Stale statements, each checked against the code:

- **"Never a permanent delete"** stood in the analyzer's header, the
  generated recycler's header and twice in the README. On Windows, where
  the Recycle Bin cannot take a file, the shell asks, and a yes deletes
  it for good; the recycler counts and reports those. All four say so.
- **The list's header said Tier A pre-sets "the rest to X".** A member
  that reached its cluster through another file is left on `.` and has
  been since v4.3.6. The header says so, in two more comment lines. The
  report's Tier A text now lists transparency in the keeper order and the
  upscale exception.
- README: the Tier B row and `--tier-b-cos` now mention the crop band;
  the launcher runs `py -3.14`, not `py -V:3.14`.
- Launchers: `Embed-Images.bat` promised "the reinstall command" for "an
  Nvidia GPU", and the embedder prints the setup command for any GPU;
  `Find-Duplicates.bat` said a machine with only Pillow gets a working
  tool, and Analyze needs numpy; `Collect-Image-Inventory.bat` named one
  output file where a second scan and a split write others;
  `_offer-setup.bat` counted three launchers and four call it.
- Comments: `quality_key` still called the upscale blind spot uncaught;
  `media_kind` and `write_list_and_script` described fewer values than
  they return; `shown_dims` named a function that does not exist; the
  dense-pocket constant counted files where the code counts pictures.

Checks: the self-test's 87 on Python 3.9 (Pillow 10.0.0 and 11.3.0,
numpy 1.24.0, OpenCV 4.8.0 and 4.8.1), 3.14 and 3.15.0rc1 (Pillow
13.0.0, numpy 2.5, OpenCV 5.0), deprecation warnings as errors; 21 of 21
mutations caught; Python 3.9 with the oldest libraries gives the same
bytes as 3.14 with Pillow 12.3.0. Setup's new paths were run for real:
the Pillow upgrade on Python 3.14, a new Python 3.15 where transformers
fails, and Python 3.9 where the upgrade cannot be offered. The five
edited launchers pass the windows-shell-dev analyzer in strict mode, the
menu scan and the line-ending report. Not run on Linux or macOS.

## v4.4.4 — 2026-10-21

**Two detection gaps closed, each measured first.** The heavy crops
that v4.4.3 still missed, and the keeper rule's blind spot for
upscales, the one it had carried since the rule was written.

| | v4.4.3 | v4.4.4 |
|---|---:|---:|
| Truth set, variants found with embeddings | 91.8% | 92.9% |
| Truth set, crops keeping 55% / 70% / 80% / 90% found | 19 / 34 / 42 / 47 of 51 | 22 / 39 / 45 / 48 of 51 |
| 3,000 crops: crop relations in review / `X` against another window | 783 / 2 of 284 | 817 / 2 of 284 |
| 3,000 crops: Tier A keepers that were 2x upscales of a member, replaced | 0 of 14 | 6 of 14 (0 of 7 genuine originals touched) |
| 20,000 crops: planted crops found / `X` against another window | 108 of 648 / 86 of 1,200 | 116 of 648 / 86 of 1,200 |
| Analyze time, 3,000 / 20,000 crops, both measured again today | 45 s / 688 s | 53 s / 690 s |
| Real library, 29,044 pictures: crop-band passes to review / to weaker evidence / keepers replaced | - | 38 / 2 / 0 |
| Self-test checks / mutations caught | 85 / 16 | 87 / 21 |
| Real library: analyze time, both measured again today | 177 s | 206 s |

Missed duplicates:

- **A crop CLIP scored under its floor was never looked at.** The
  signature sweep cannot see a crop, since the 8x8 signature moves with
  the framing, and CLIP's 0.90 neighbour floor was the only other way
  in: on the truth set 27 of the 51 crops keeping 70% of the picture
  sat under it, 25 of them between 0.80 and 0.90, ranked sixth to
  eleventh among their original's neighbours, and 12 of those score
  0.95 or better on containment. Among each image's `--clip-neighbors`
  nearest, its two nearest in that band are now asked the containment
  question alone, with a 128 px retry of their own for a score between
  0.90 and 0.95, and admitted
  to review at 0.95, the gate dense pockets already need; in a dense or
  dark pocket the pass is weaker evidence, and the window rule applies
  as to any pass. On the truth set the crops keeping 70% missed go from
  17 to 12, those keeping 80% from 9 to 6. Not asked: a pair that is one framing twice, one
  aspect ratio and pixel counts within 20% of each other. That test
  came from the real library, where the band's passes of that shape
  were the pairs review knows too well (photographs of one view from
  one or two cameras, screenshots of one app) and its passes between
  files of two shapes or sizes were crops: a screenshot and the piece
  cut from it, a drawing and its gallery crop, a post and the picture
  inside it. Among 3,000 unrelated truth-set pairs in the band 2
  reached 0.95. Crops keeping 55% mostly do not reach 0.90 on
  containment at all and stay missed. On the 29k library the band is
  19,770 extra matcher pairs (26 s in the crop matcher) and admits 38 passes to
  review and 2 to weaker evidence: 40 review pairs, looked at one by
  one, of which some 35 are the crops it exists for - Android's
  cropped screenshots beside the screenshot they were cut from, drawings
  beside their gallery crops, posts beside the picture they hold, a photo
  beside the piece cut from it - and the rest two shots of one room and
  two app screens. The band's first form, without the framing test,
  admitted 61: the extra 21 were the sunsets from one window and the
  screenshots of one app, and the one-size pairs among them were all of
  that kind.

Could pre-mark the wrong file:

- **An upscale was the copy kept.** The keeper rule ranks area first,
  so a resample of a picture to twice its size outranked the picture
  it was made from, and the original was the copy marked `X`. Whether
  the larger copy holds detail the smaller cannot supply is measurable
  at the larger copy's own resolution: resize the smaller up to it and
  compare, tile by tile, how much pixel-scale detail each has. A plain
  resample has none of its own (its ratio sits at 1.0 to 1.15 whatever
  the scale, filter or encoding); a genuine original has more wherever
  there is texture. The margin depends on the scale, so the test is
  asked only of pairs 1.8x apart in both dimensions that matched each
  other directly, inside the 512 px confirm so the confirm sees the
  final keeper, decided only with 400 textured tiles in hand, and at
  most 64 pairs a run, smallest ratios first; a keeper found to be an
  upscale yields to the best of the other directly matched members,
  not to the copy it was compared with (an upscale of a 50% copy is
  also an upscale of the full-size original beside it). Measured on
  51 pictures at 2x: 34 of 51 upscales caught and the other 17
  undecidable for want of textured tiles (every decidable upscale
  measured 1.17 or less against a 1.20 cut, every decidable genuine
  original 1.32 or more); on the 3,000-crop corpus the six
  keepers it replaced were all windows the corpus had itself upscaled
  2.2x to 3.2x, and none of the seven genuine originals 2x over a
  member was touched. On the real library, which holds no Tier A
  cluster, two review keepers were compared and neither replaced. The 1.5x case
  stays open: there the safest cut still miscalls 1 of 66 genuine
  originals (a textured one), and at 1.33x the two cannot be told
  apart; CONTRIBUTING has the numbers. An upscaler that invents detail
  passes as an original.

What the two cost: on the 3,000-crop corpus 45 s became 53 s, most of
it the upscale check reading 63 clusters' originals (every picture
there has a half-size copy); on the 20,000-crop corpus 688 s became
690 s; on the real library 177 s became 206 s, nearly all of it in
the crop matcher. That cost is per image the band touches, not per
pair: one neighbour per image instead of two saves 4 s there and loses
3 of the 70% crops and 2 of the 55% crops on the truth set, so two it
stays.

Measured and refused: the crop band at 0.90 containment (9 of 3,000
unrelated pairs reach it) and over every in-band neighbour (130,000
extra matcher pairs on the library for the same crops); the upscale
test at 1.5x and 1.33x (above); grain in flat tiles as the upscale
signal (both copies are re-encoded, and JPEG grain is grain).

## v4.4.3 — 2026-09-30

**A second bug audit, and the first detection and speed pass scored
against known answers.** Five areas were reviewed to the end (tiers and
keepers, the recycler, collect, the list and report, scoring). The embed,
setup, launcher and cross-stage reviews were stopped half way, and what
they had run was re-checked by hand; the launchers were also checked
against the current batch-file pitfall list. For detection, three
corpora were built from 51 real pictures: a truth set of 25 known
variants of each, a sparse one of 3 variants each, and 3,000 and 20,000
crops whose windows are known, so every reported pair can be scored.
None of them is a real library, so the release was then run beside
v4.4.2 on one: 35,953 pictures - photos, art, screenshots, memes - on
one inventory, with every pair that changed tier listed and the changed
pairs looked at. Three rules were changed by what that showed and are
described below; the corpora had said nothing about any of them. v4.4.2's
own decision changes still have no A/B of their own, since both sides
of this one carry them.

| | v4.4.2 | v4.4.3 |
|---|---:|---:|
| Truth set, variants found with embeddings | 60.9% | 91.8% |
| Truth set, variants found without | 72.9% | 78.5% |
| Sparse truth set, with / without embeddings | 88.9% / 71.2% | 93.5% / 77.1% |
| 3,000 crops: pre-marked `X` against a keeper showing another window | 41 of 323 | 2 of 284 |
| 3,000 crops: planted rotations found / planted crops found | 52 of 76 / 26 of 75 | 76 of 76 / 37 of 75 |
| 20,000 crops: pre-marked `X` against a keeper showing another window | 316 of 1,422 | 86 of 1,200 |
| 20,000 crops: planted rotations found / planted crops found | 262 of 589 / 86 of 648 | 551 of 589 / 108 of 648 |
| Analyze time, 3,000 crops / 20,000 crops | 43 s / 1,116 s | 43 s / 709 s |
| Real library, 35,953 pictures: files pre-marked `X` | 3, all wrong | 0 |
| Real library: files in the five review clusters chained by same-frame screenshots | 21, 18, 16, 16, 12 | 7, 8, 14, 0, 5 |
| Real library: review files / weaker-evidence files, largest review cluster | 343 / 198, 22 | 208 / 350, 14 |
| Real library: analyze time | 216 s | 200 s, 228 s on two runs |

No run on the truth sets pre-marked a file of another picture, before or
after. On the 20,000-crop corpus v4.4.2 pre-marked 3 files against a
different picture altogether; none is now. On the 3,000-crop corpus the two pre-marks that still face
another window are both crops of near-solid blue, alike to the eye. The three real-library pre-marks
were a drawing whose copy has another facial expression, a street photo
whose copy has the people erased, and a diagram with a small edit: each
`X` would have recycled a picture that exists nowhere else. They are in
review now, with nothing suggested.

Could pre-mark, suggest or trash the wrong file:

- **White artwork on a transparent background was a duplicate of any
  other.** Alpha is composited onto white, so a white logo thumbnails as
  a white square. Four different logos scored a difference of 0, became
  one Tier A cluster, and three were pre-marked `X`. Two blank
  thumbnails are now never pre-marked against each other unless the
  files are byte-identical; they appear as weaker evidence.
- **A resumed scan switched the v4.4.2 keeper fix off.** `--resume`
  reused records written before `mode` and `txth` existed, so the keeper
  rule read a greyscale PNG as colour, kept it, and marked the colour
  original `X`. The record format now counts what a record holds, and an
  inventory from before is rescanned. The run says so.
- **Two pictures with almost nothing in them were duplicates.** The Tier
  A gate is an absolute difference, and a dark panel with two divider
  lines is within 4 grey levels of any other such panel. That is the
  table's third and fourth lines. A pair is now pre-marked only when the
  two brightness layouts also correlate (0.90 or better; true copies
  measured 0.976 and up). The luma check and the rotated-copy check ask
  the same. A pair that fails is weaker evidence, not review, so it no
  longer chains different pictures into one cluster.
- **A watermark or a pasted patch was a re-encode.** The gate is a mean
  over the whole thumbnail, and a mean hides a small region: a copy with
  a watermark box scored under 4 and was pre-marked, by file size, so
  the edited copy could be the one kept. A pair inside the gate whose
  worst 8×8 tile differs by 20 or more is now a local edit: reviewed,
  never pre-marked, and never suggested, since nothing here can tell
  the original from the edit. The tiles cover the whole thumbnail. A
  grid that stopped at the last whole 16-pixel tile skipped the bottom
  rows, which is where a watermark goes: with it, 15 of 51 watermarked
  copies still reached Tier A, and 4 do now.
- **A small edit was a re-encode.** The rule above asks for a tile at
  20. The real library's three pre-marks were smaller than that: a
  changed expression, erased people and an edited diagram put their
  worst tile at 16 to 23 with the whole-picture mean at 0.25 to 1.7,
  and two of them were under 20. What gives them away is the ratio: a
  re-encode's noise is spread evenly, and over 407 re-encodes, resizes,
  palette and upscale copies of the 51 pictures the worst tile never
  exceeded 3.8 times the mean, where those three sat at 9 to 68 times.
  A tile at 12 or more that is five times the mean is now an edit. No
  planted copy on any corpus is caught by it.
- **The keeper rule could not see transparency.** A flattened export was
  kept and the transparent original pre-marked. Collect records
  transparency, the keeper ranks it after colour, and Tier B never
  suggests deleting a transparent picture to keep a flattened one.
- **Two animations sharing a first frame became a bulk suggestion.** The
  shorter clip was suggested against the longer one, and the recycler's
  `b` answer trashed it. A suggestion now needs the same animation test
  Tier A uses.
- **A path with `..` in an inventory reached outside the scanned
  folder.** Analyze listed `../outside/copy.jpg`, pre-marked it, and the
  recycler trashed it. Collect never writes such a path; an edited or
  damaged inventory could hold one. Analyze now ignores those records
  with a warning, and the recycler refuses to delete through one.
- **The 512 px confirm never ran on HEIC, or on originals over 179
  megapixels.** Analyze did not register the HEIF decoder or raise
  Pillow's pixel limit as Collect does, so those borderline pairs were
  counted "could not be read" and kept their `X`. It now opens what
  Collect opens. A pair whose files are present but will not open goes
  to review; only a pair whose files are not on this machine is left as
  it was.

Missed duplicates:

- **Embeddings cost rotated copies.** With embeddings covering every
  image the pixel orientation sweep was skipped, on the reasoning that
  CLIP sees a rotated picture as the same. It does not: of 51
  quarter-turns 23 were missed with embeddings, nearly all because CLIP
  scored the pair under its 0.90 neighbour floor, against 3 without.
  Half-turns lost 14 and mirrors 7. The sweep now runs either way. It is
  also one sweep instead of seven: a signature with each rotation
  orbit's values sorted is the same in all eight orientations and bounds
  every one of them, so one pass nominates and only its survivors are
  scored. The candidate set is identical on all three corpora, in about
  a fifth of the time.
- **A rotated screenshot was not a rotated copy.** Two copies of a
  picture thumbnail through the same JPEG block grid, so thumbnail noise
  cancels. Rotate the picture and it no longer does: lossless half-turns
  of screenshots scored 4.4 to 7.4 against the 4.0 gate and 10 of 51 were
  missed. A rotated pair may now score up to 8 when its difference at a
  quarter of the resolution, where noise has averaged out, is within 3.
- **A black-and-white copy needed CLIP to be found.** Its colour
  signature is far from the original's, so only an embedding could
  nominate the pair, and CLIP reads a greyscale picture differently more
  often than it seems: 25 of 51 missed with embeddings, 26 without, and
  1 now either way. A sweep of greyscale pictures against colour ones,
  on the brightness signature, nominates them on pixels.
- **An edit that lifted the mean over the gate was dropped.** With the
  density rule below out of the way, 29 of 51 pictures with a noise
  patch over 9% of the frame were still never shown; 10 are now. A
  pair is a local edit when at least three quarters of its detailed
  16×16 tiles still agree and one differs by 24 or more. Blank tiles do
  not count on either side, so two logos on white, or two pages of
  text, do not pass. No pair of different pictures passed among 38,854
  candidates on the 3,000-crop corpus.
- **A picture with many copies counted as a crowd.** The density rule
  demands stronger crop evidence in a pocket of 16 or more CLIP
  neighbours, and it counted files. A picture's own copies filled the
  pocket, so its crops needed 0.95 and were lost: on the truth set,
  where every picture has 25 variants, a 97% crop was missed 40 times
  in 51 with embeddings and 4 times without. Copies that pass the Tier
  A test now count once, and that crop is missed twice. "Pass the Tier
  A test", not "agree in pixels": the first version of this fix took
  any pair within the gate as one picture, and on the real library
  that merged the screenshots of one app - same frame, a little other
  content, within the gate - into one "picture", so their pocket
  stopped being dense and 147 review pairs of screenshots appeared.
  The stricter count costs planted crops on the crop corpora, 3 of 75
  on the 3,000 and 32 of 648 on the 20,000 (3 more go to the window
  rule below), where every picture has 59 or 390 windows and is dense
  by construction; the looser count had been merging near-solid
  windows of one wallpaper into a "copy" and thinning those pockets by
  accident.
- **A file rescued from Tier A lost its matches.** When a Tier B
  cluster's member was a Tier A drop, its keeper stood in without the
  drop's matches: the rescued file could never be recycled, and the
  refusal named marks that did not exist. The stand-in now carries them.
  The Tier C size cap is applied after the stand-ins, so one picture
  with many copies and one weaker match is no longer dropped as a
  hairball.
- **A Tier B keeper that was also a Tier A keeper lost its label.** The
  list called one of the crops "suggested keeper", every other crop
  became "linked via another file", and the suggestions vanished. The
  reference line now carries the keeper label and the suggestions are
  made against it.

Review clusters that were not worth reviewing:

- **Screenshots of one app chained into review clusters of twenty.**
  Two screenshots share their frame - the toolbar, the row of
  participants - and differ in the middle. Their mean difference is
  within the gate and sits in one region, which is the shape of a
  picture with a local edit, so the pair went to review, and the
  reviews chained: 21 screenshots of a video-call app in one cluster,
  18 of a browser, a 16-file cluster of dark photos, screenshots and
  memes. On the real library 247 of the 281 within-gate pairs of that
  shape were two screenshots of one app, and 21 of the 24 over the
  gate. A pair of that shape is now review only outside a dense pocket
  and at CLIP 0.90 or better; the rest is weaker evidence, and a
  genuinely edited copy that CLIP scores under 0.90 goes there with
  it. The four clusters are 14, 8, 0 and 5 files now; 330 review pairs
  went, 172 moved to weaker evidence, and of the 22 pairs gained the 4
  in review are drawings with a small change each (a nail colour, a
  hair colour).
- **A crop match on the frame alone was a crop.** The crop matcher
  says the smaller picture correlates with a window of the larger; it
  does not say where the agreement comes from. Two screenshots of one
  app share their frame, and a frame of dark panels and identical
  icons correlates at 0.99 whatever the pane in the middle shows; 22
  photographs of one sunset from one window, and six of a notebook's
  pages, share their edges under other skies and other text. After the
  fix above those still made review clusters of 22, 14 and 7. At the
  matched window the tiles that carry detail are now compared one by
  one, and a pass where a quarter of them, four at least, do not
  correlate is weaker evidence. On the real library that is 113
  passes: 67% of the
  same-app screenshot pairs the matcher had admitted and 29% of the
  same-view photographs, against 6% of the planted crops the
  3,000-crop corpus admits, which are shown as weaker evidence instead
  (none is lost). The sunsets are an oversized weaker-evidence cluster
  now, omitted; review holds 208 files in 70 clusters, the largest 14,
  where v4.4.2 held 343 in 88 with 22. Costs 3 s on the real library,
  4 s on the 3,000-crop corpus and 30 s on the 20,000-crop one, where
  nearly every image is a pass to check; the last also loses 3 of its
  648 planted crops to oversized weaker-evidence clusters. A pass the
  128 px retry admitted is not judged, since the window it would be
  judged on is the 64 px one the retry exists to repair. Three other
  measures at the window were refused; CONTRIBUTING has their
  numbers. What review still collects: screenshots of one app
  whose difference is small and sits in one region, which no pixel
  measure tells from a drawing with a retouched detail.

Wrong or misleading output:

- **"No duplicates found - this folder is already clean"** was printed
  for an interrupted scan and for a folder of unreadable files. The
  verdict now names what was not compared.
- The console counted files as droppable whose list line cannot be
  edited. "Pixel-identical but CLIP-vetoed" was printed for an animation
  beside its still on runs with no embeddings; the two causes have a
  line each. The report's `X`, `J` and `K` keys did nothing on a
  Russian, Greek, Hebrew or Arabic layout. Report tiles showed 44
  characters of a path with no tooltip. The no-duplicates report opened
  with instructions for a list that was not written.
- **The recycler said "contents changed" about a file it could not
  read**, and ended a re-run after a successful pass with "Nothing
  survived verification". It now says unreadable, and already gone. A
  permanent delete confirmed at Windows' own prompt is reported as one.
  The generated `.py` wrote an emoji in the folder path as two escapes,
  which broke it on Linux and macOS.
- **A list edit could be overwritten.** A re-run did not see an edit
  that deleted a line, or one on a name holding U+2028, U+2029 or
  U+0085, and replaced the edited list.
- **Parts were read out of order.** `part10` sorted before `part2`, so
  an inventory of ten parts or more gave differently numbered clusters
  than the same scan unsplit. A file named `holiday.partial.jsonl` was
  read as part of `holiday.jsonl`.

Launchers:

- **A batch-file Python ended the launcher without a word.** With
  `IMGDEDUP_PYTHON` naming a `.bat` or `.cmd`, or with a `python.bat`
  shim such as pyenv-win's the only `python` on PATH, the first probe
  handed control to that batch file and never got it back: no output,
  no pause, and the generated recycler closed the same way. `call` is
  not the fix, since it parses every argument a second time and loses a
  `%` or `^` in a folder name. A batch file is now refused by name, in
  the launchers and the generated one, with the way to find the real
  `python.exe`.
- A generated `.bat` with a stale `IMGDEDUP_PYTHON` printed only "The
  system cannot find the path specified"; it now says so and tries the
  others.

Collect:

- A junction met before its target claimed it: the real folder was
  reported as a second route to itself and its files recorded under the
  junction's name. macOS `._name` companion files were scanned and
  reported corrupt. Synology and QNAP trash and thumbnail folders
  (`#recycle`, `@Recycle`, `@eaDir`, `#snapshot`) were scanned, so
  deleted files came back as duplicates. An `--out` folder that cannot
  be written to ended in a traceback after the whole walk.
- `--resume --lossless-thumbs` reused every lossy thumbnail without a
  word. The setting is part of the record format now.
- A file that failed to decode was read whole to see whether it was
  truncated: 404 MB and 5.5 s for a 400 MB file. Large files are checked
  by seeking.

Embed:

- **Out of GPU memory, the retry failed too.** The one-by-one retry ran
  inside the exception handler, where the failed batch's tensors were
  still referenced, so every image of the batch was written down as an
  error and the run stopped as "systemic". The retry now runs outside
  the handler, in halves, and the batch size is halved for the rest of
  the run.
- **A re-scan re-embedded everything.** The new inventory's embeddings
  file now starts with the vectors an earlier one already holds for the
  same content, model, preprocessing and precision.
- A file edited in place after the scan was embedded as it is now and
  stored under the hash of what it was. A changed size is now an error
  for that file. The shared-folder copy used the bare folder name, so a
  second library called "Photos" overwrote the first one's vectors.
  HEIC files with no decoder in the embedding Python ended as "cannot
  identify image file"; the run now says why, up front. A torch too old
  for the installed transformers ended in "PyTorch was not found"; the
  run, setup and the doctor now say what it is.

Setup and the doctor:

- A torch that is installed but will not import was "already satisfied"
  to pip: setup printed OK, then "Now installed: torch not installed",
  and exited 0. It is now removed first, and a torch that still does
  not load is a failure.
- Setup said "Everything the toolkit needs is present" over torch 2.3,
  which transformers 5 refuses.
- The doctor called a working `IMGDEDUP_PYTHON` dead when the value was
  set with quotes. A toolkit folder with two `İ` in its path read the
  command line one character off for each, and a dropped
  `Photos&Videos` was scanned as `Photos`.

Speed:

- **The pixel pass and the orientation check run in worker processes**
  once there are enough pairs, sharing one pool with the crop matcher.
  On threads they were one interpreter taking turns: 8 threads ran the
  pixel score 1.5 times as fast as one, and the score plus luma exactly
  as fast. The outputs are byte-identical to the thread path.
- The luma check is scored in the pixel pass, where the pair is already
  at one shape. It was a phase of its own that resized every pair again,
  and on the 20,000-crop corpus it was half the run. Byte-identical
  outputs on all corpora.
- The thumbnail resize reads the array in place instead of copying it.
- The signature sweep is bounded. A library of thousands of
  near-identical pages makes every pair a candidate, at about 290 bytes
  each; past 6 million pairs each image keeps its nearest partners, and
  the run says so.

The 3,000-crop corpus gains little: half its run is the crop matcher,
which was in worker processes already. On the 20,000-crop one half the
run was the luma phase.

Measured and refused: OpenCV for PNG decoding in Collect (5% faster
alone, 22% slower once the pixels are handed back to Pillow); a test
for upscaled copies in the keeper rule (it caught 51 of 51 upscales and
13 to 20 of 51 genuinely larger originals, so the blind spot stays
documented); the signature sweep's candidates as the density rule's
"same picture" (they chain, and a pocket of same-app screenshots would
stop being dense); three of the four measures at the crop matcher's
window meant to tell the same view on another day from a crop (the
tile-by-tile one is in; the residual after a brightness fit, a stricter
full-frame gate and the window's size each caught less at a higher
cost in genuine crops).

## v4.4.2 — 2026-09-23

**A bug audit of v4.4.1, and every finding fixed.** Eight reviewers each
took one area: the recycler, analyze scoring, tiers and keepers, the list
and report, collect, embed, setup and the doctor, and the launchers.
Every finding needed a concrete failure case, and most were reproduced
on real files in a scratch folder. They found 3 critical, 8 high, 21
medium and 31 low. **Several of these fixes change duplicate decisions,
and none of those has been measured on a real library yet**; see the
last paragraph.

Could trash a file that should survive:

- **A symlinked copy vouched for its own target.** Collect recorded a
  file symlink and its target as two files with one SHA, so they
  clustered as exact duplicates. When the link sorted first it became
  the keeper, the real file got the `X`, and the recycler's hash check
  read straight through the link and passed it as the survivor: the
  "kept" copy was left dangling. A folder swapped for a junction to its
  twin after the scan did the same, and needs no admin rights. Collect
  now records each physical file once: a link whose target the walk
  reaches anyway is skipped and listed, and so is a second hard link.
  The recycler assembles its whole trash plan first and refuses any
  witness that reaches a file in it, by device and inode and by
  resolved path.
- **Find-Duplicates.bat always analyzed the first scan.** It named
  `image-inventory.jsonl`, and collect writes `image-inventory-2.jsonl`
  on a re-run. So every re-run embedded and analyzed the old scan,
  overwrote the edited list with it, and brought back files already
  trashed. On a copied folder it was worse: the copied inventory still
  named the original as its root, and the recycler written in the copy
  trashed the marked files in the original. It now passes the folder,
  so the newest complete inventory is used, and analyze opens the report
  it actually wrote. Analyze warns when an inventory sits in a copy of
  the folder it lists, and the recycler's preview names the image folder
  it will act on.
- **The list parser could move an `X` onto another file.** The pattern
  that strips the trailing `[WxH, size]` block excluded only `]`, so a
  search began at the first two-spaces-then-`[` inside a name:
  `a.png  [v2.png` read as `a.png`, and the `X` meant for one file
  trashed the other. Neither bracket may now appear inside the block.

Wrong decisions, silently wrong output, or a broken install:

- **Windows could destroy a file and report it recycled.** The long-path
  guard counted characters, but the shell limit is 260 UTF-16 units and
  an emoji is two. A 259-character path of 260 units passed the guard;
  Windows deleted the file permanently and reported success. It now
  measures UTF-16 units, and sets `FOF_WANTNUKEWARNING`, so Windows asks
  before any other permanent delete (a bin turned off, a file bigger
  than the bin) and a "no" comes back as a failure.
- **Tier B bulk suggestions included files the keeper never matched.**
  Since v4.3.6 Tier A has left LINKED members unmarked; Tier B did not.
  "Mark all Tier B suggestions" and the recycler's `b` answer marked
  them, and the keeper passed as their survivor. They were 43% of review
  tiles on the reference library. Only direct matches are suggested now.
- **A blank or solid-colour image was a perfect crop of anything.**
  OpenCV's normalised match returns 1.0 everywhere for a constant
  template, so blank pages, colour swatches and fully transparent PNGs
  entered Tier B as crops, and one of them could chain unrelated images
  into a cluster. A flat template (luma standard deviation under 1.0) is
  skipped, and the luma matcher, which removes a brightness offset and
  with it the whole of a swatch, returns no match for one.
- **The 512 px confirm could hand the keeper role to the copy that
  failed it.** When a keeper failed against all its drops, the cluster
  was dissolved even where the drops still matched each other. Tier B
  then elected the larger, failed file as keeper and flagged every
  unedited copy. Tier A is now rebuilt without the failed pairs until
  nothing more fails, so copies that still match keep a keeper of their
  own.
- **The keeper rule could not see animation, colour or palette.** A
  trimmed 56-frame GIF at a slightly larger size was kept over the full
  60-frame clip, and a 256-colour PNG made from a JPEG over the
  full-colour original. Collect now records the colour mode, and the
  keeper ranks most frames, then colour over greyscale, then area, then
  full colour over palette, then lossless, then size, then `qsum`. Tier B
  never suggests deleting an animation to keep a still, or a colour
  picture to keep a greyscale copy. The rule is still reasoned rather
  than measured, and its known blind spot remains: a large upscale
  outranks its smaller original.
- **A symlinked folder could hide the real folder from the scan.** The
  v4.3.6 junction fix recorded a symlink's target as walked, but
  `os.walk` never enters symlinks. With `albums/best -> ../photos/2020`
  met first, `photos/2020` was then skipped as a second route and
  scanned zero times. A symlinked folder no longer claims its target;
  one pointing outside the tree is listed instead of silently missing.
  This was a v4.3.6 regression, mostly on Linux and macOS.
- **The doctor lost interpreters on non-ASCII paths.** `py -0p` writes
  UTF-8, and the doctor decoded it in the ANSI code page. A "ü" dropped
  that interpreter, and one byte undefined in cp1252 (from Ł, Á, or most
  Cyrillic) failed the whole decode, so a user with such an account name
  could be told no Python existed. Output is read as UTF-8 first, and
  the probes are told to write it.
- **Setup installed a CUDA build that older NVIDIA cards cannot run.**
  PyTorch's CUDA 12.8 and newer builds start at Turing (compute 7.5), so
  a GTX 9xx or 10xx, a Titan X, Xp or V, or a Quadro M or P failed at
  the first kernel while the doctor reported GPU acceleration. Setup
  recognises these cards, by `nvidia-smi` when the driver is in and by
  model name before that, and installs from `cu126` or older. The doctor
  and the embedder check the build's kernel list against the card and
  say so.

Medium, by area:

- **Analyze decisions.** A LINKED Tier A member counted as the survivor,
  so marking the keeper could trash every copy of a picture while a
  different picture survived: each deletable row now carries the members
  it matched directly or is byte-identical to, and the recycler and the
  report page both require one of those as its witness. The crop matcher
  stopped at the first scale clearing 0.90, which truncated scores the
  0.95 dense/dark gate then refused; it now stops at 0.95, a dense or
  dark score in [0.90, 0.95) falls through to the CLIP test instead of
  being dropped, and the final Tier C pass gets the dense and dark flags
  it was called without. Density was tied to `--clip-neighbors`, so in a
  folder of 16 images or fewer an image was "dense" whenever every other
  image was CLIP-similar to it, and a crop in a two-image folder was
  lost to the stricter gate. It is now 16 neighbours at CLIP 0.90, which
  gives the old answer on a default run over 17 or more images. The
  generation-text veto compared text cut at 300 characters, so the seed
  at the end of a long prompt was lost and re-rolls looked identical;
  collect now stores a digest of each full value, and only `parameters`,
  `prompt` and `workflow` can veto, not Software or Comment.
- **Outputs and recycler.** Re-running analyze overwrote an edited list
  without a word; a list whose marks differ from what the last run wrote
  is now kept as `<name>-list.edited.txt`. The generated `.bat` broke on
  inventory names holding `)`, `%` or non-ASCII (a `--share` copy of
  "Fotos (2019)", a downloaded `image-inventory (1).jsonl`), and a
  non-ASCII name crashed analyze with a 0-byte `.bat` and no report. The
  wrappers now name no file at all: each runs the `.py` of its own name.
- **Collect and embed data.** A file name that is not valid Unicode
  (common from old Linux zip archives) crashed the scan, and a resumed
  scan crashed at the same file; in the root folder it crashed analyze
  after it had truncated the list. Such names are now written as escaped
  JSON, shown in the report, and listed as uneditable lines. A torn last
  line after a power loss or a full disk broke resume, and a cut inside
  a multi-byte character crash-looped embed and analyze; readers now
  decode line by line and skip it, and embed starts a new line before
  appending. Embed's resume guards passed whenever a header field was
  missing, so fp16 vectors went into pre-v4.2 fp32 files and a file with
  no header accepted any model. Share and mirror copies kept stale
  `.partN` files and mixed libraries that share a folder name; collect
  now clears its own stale parts and numbers a second library's copy,
  and analyze and embed read only the parts written by one run.
- **Launchers.** A native crash ends with a negative exit code, which
  `if errorlevel 1` does not catch, so Find-Duplicates analyzed half an
  inventory and exited 0. A dropped folder named with `&`, `,`, `;`, `=`
  or `^` and no space arrived split, because Explorer quotes only paths
  with spaces: `D:\Photos&Videos` scanned `D:\Photos` and ran the rest as
  a command. The launchers now keep cmd's raw command line and take the
  real path from it, and end a dropped run with `exit`. The Microsoft
  Store python stub made `_offer-setup.bat` report an installed Python
  with packages missing. An exported `CDPATH` could send `imgdedup.sh`
  or a generated `.sh` into another folder of the same name. A toolkit,
  `.venv` or `IMGDEDUP_PYTHON` path holding `&`, `%` or `^` broke
  interpreter selection, through the `set "X="%path%""` idiom and the
  second expansion inside `call`. A relative folder argument resolved
  against the toolkit folder.
- **Setup and the doctor.** The v4.4.1 index check accepted a torch
  wheel of any age, so Linux aarch64 on Python 3.10 and 3.11 still got
  cu134's torch 2.0.1, which transformers 5 refuses; the index must now
  offer torch 2.4 or newer for this Python and platform, and when none
  does the backend is shown as unavailable rather than falling back to
  an index that fails the same way. `--user` was forced on conda and
  pyenv Pythons, putting packages where the system Python of the same
  version reads them. An XPU build with no visible device was called
  CPU-only, and a CUDA build on an AMD or Intel machine was called a
  driver problem; builds are now classified by what they were built for,
  and setup offers to replace a build that cannot use the GPU here,
  uninstalling it first. The doctor printed commands that failed or did
  harm when pasted: a torchvision fix that swapped a ROCm or XPU torch
  for CUDA, uninstall advice PEP 668 refuses, a same-build reinstall for
  Windows AMD users off Python 3.12, an unquoted `export`, a relative
  `_setup.py`, pip lines for an interpreter with no pip, and
  `./imgdedup.sh setup` for a uv-managed Windows Python. The apt and
  pacman hints named packages for the distro's default `python3`, not
  the `python3.X` setup was running under.

Low, in brief:

- Report and recycler: the page refused edits the recycler allowed in
  reference-only clusters; the Download button's tooltip now says it
  carries the page's marks, not edits made in a text editor; a list
  re-saved as UTF-16 crashed the recycler, which now reads it and
  refuses an ANSI one in words; the exit code, the failure count,
  wrapped to 0 at 256 on POSIX and is capped at 255; droppable totals
  counted LINKED members the list does not mark; the 512 px confirm
  counted unreadable files as checked and against its cap, and on Linux
  read a backslash in a name as a separator.
- Collect: "Reuse it?" crashed with no input (Windows reports NUL as a
  terminal); a PNG whose text chunk inflates past 1 MB, easily a ComfyUI
  workflow, was recorded as unreadable; folders that could not be
  listed dropped out silently; an aborted run's partial `-2` inventory
  was picked as the newest; the v4.4.1 AVIF check assumed pillow-heif
  decodes AVIF, which its 1.x does not, and printed a warning on every
  run under Pillow older than 11.2.
- Analyze scoring: the main sweep could miss a pair at exactly the cut
  distance on a block boundary; the pixel score of a differently-sized
  pair depended on which file sorted first, by up to 0.44, so swapping
  two names could move a pair across the Tier A gate.
- Embed: a failed `--device` got advice for the wrong backend;
  `--gpu-preprocess` was silently ignored on CPU; transformers 5's
  `SizeDict` was not read, so non-default models used a 224 px edge;
  `--share` did nothing when nothing was new; an inventory not ending in
  `.jsonl` was ignored; `--fp16` was refused on Apple Metal, and now
  works there from torch 2.5.
- Setup: the PEP 668 menu returned 0 after a failed venv step; its
  distro route never mapped OpenCV to a package; Intel and AMD-on-Windows
  compute drivers were always "not found"; Python 3.9 with an AMD GPU
  fell back to an index with no wheel for it.
- Launchers: a symlinked `imgdedup.sh` looked for the toolkit beside the
  link; delayed expansion turned on in the registry ate `!` in paths;
  Find-Duplicates' torch probe lacked the Pillow import Embed's has; a
  failing `IMGDEDUP_PYTHON` was dropped without a word on Windows; stages
  2 and 3 ran on a folder with no images, which collect now reports with
  exit code 3; the `imgdedup.sh` failure report omitted the override and
  the `.venv`; `imgdedup.sh` said "Setup finished" and exited 0 without
  running the stage; `usage()` broke under zsh.

Found afterwards by a review of the .bat files against a catalog of cmd
pitfalls. Each was reproduced in real cmd runs before it was fixed:

- **Double-clicking Collect, Analyze or Embed crashed them.** With no
  argument, the line that makes a trailing backslash safe expanded to
  text cmd could not parse. The `if defined TARGET` in front of it, on
  the same line, could not prevent that: cmd expands and parses a whole
  line before running any of it. The window closed on "The syntax of the
  command is incorrect." before anything printed, and had since v4.2f,
  although the README says Collect can be double-clicked. The test now
  sits below its own guard line; Embed sets its default folder first.
- **A lone double quote typed at "Run setup now? (Y/N)" killed the
  launcher** the same way. Quotes are stripped from the answer before it
  is compared.
- **The no-Python report crashed on an `IMGDEDUP_PYTHON` set with quotes
  around a path holding a parenthesis**, such as a Python under
  `Program Files (x86)`. `_why-no-python.bat` did not strip the quotes as
  the other helpers do, so the `)` closed its block early. The doctor
  reaches that report whenever no interpreter works.
- **Setup said "A Python is installed" for an `IMGDEDUP_PYTHON` naming a
  file that does not exist**, and offered a setup command that could not
  start. The override now has to run, as `py` and `python` already did.
- **After a drop split at `&`, a failed run still ran the rest of the
  name as a command.** Only the success paths ended with `exit`; the
  "file missing" and "no Python" exits returned with `exit /b`, and cmd
  then ran the tail. Every launcher now leaves through one `:quit` label
  that ends a dropped run properly.

A cmd harness covers the five: 25 checks, all passing on the fixed
launchers. On the unfixed ones every one of the 16 fix checks fails and
the 9 regression checks still pass.

The self-test gained 13 checks: the hard-link witness, the bracket in a
name, the per-file witness, parts from another run, lone surrogates,
the edited list, UTF-16 and ANSI lists, LINKED Tier B members, the
keeper ranking, size-order symmetry, the 512 px rebuild, flat images
and the UTF-16 length count. Four of them run the generated recycler on
real files in a temporary folder with the trash call stubbed. Each was
mutation-checked: disabling its fix fails it. Launcher fixes were tested
in real `cmd.exe` runs, including an unquoted drop through a space-free
8.3 path, since Explorer quotes any path with a space and hides the bug.

**Not yet measured.** CONTRIBUTING asks for a decision-level A/B on a
real library for anything that changes decisions. That covers the flat
image rule, the 512 px rebuild, the keeper rule, the crop matcher's
early exit and lane, the density definition, the generation-text veto,
the resize direction and the sweep's band margin. None has had one: no
library inventory was available where these changes were made. What
was checked is narrower. Across 14 synthetic fixtures, 6 lists changed,
and with exactly those fixes reverted every one of them comes out
identical to v4.4.1, so nothing else in this release moved a decision.
Until the A/B runs, treat those changes as reasoned, not measured.

Also untested on the platform they are for, since the work was done on
Windows: the Linux and macOS paths (the `/dev/kfd` and Level Zero driver
probes, `imgdedup.sh` through a symlink, under zsh and after setup,
`rocm7.14` index selection), fp16 on Apple Metal, and the Windows
permanent-delete warning dialog, which needs a drive whose Recycle Bin
is turned off.

## v4.4.1 — 2026-09-20

**Setup could pick a PyTorch index with no wheels in it.** Nothing here
changes a duplicate decision.

- **Index discovery checks for a wheel, not a directory name.**
  download.pytorch.org now lists `cu134`, which holds only torch 2.0
  aarch64 wheels, and the newest-name rule chose it on every NVIDIA
  machine, so the install could not resolve. The newest few candidates
  are now checked for a torch wheel matching this Python and platform.
  The offline fallback is `cu132`, not the superseded `cu128`.
- **Intel and Apple GPUs get the GPU batch size.** `--batch` defaulted to
  64 only on `cuda`; XPU and MPS ran with 8. `--device` accepts `xpu` and
  `mps`, so those backends can be forced as well as detected.
- **`--clip-neighbors` help said default 48.** It is 16, as the README
  and the docstring already said.
- **AVIF is not reported as missing a codec when Pillow decodes it
  natively.** The pre-scan notice and the unreadable-extension hint
  counted `.avif` with HEIC whenever pillow-heif was absent.
- **`_why-no-python.bat` reports the `.venv` candidate** that
  `_pick-python.bat` has probed since the venv step was added.
- **Docs.** README: thumbnails are JPEG at quality 80 (lossless is the
  opt-in, since v4.3.3); animations are compared by 25 frames, not five,
  and the fingerprint is about 6 KB, not 440 characters; the 512 px
  Tier A confirm and the 1028 crop-retry cap are described; Apple Metal
  is in the hardware table; the worker floor of 2, the `.venv` probe
  step, the `_setup.py` flags and the Tier B report buttons are listed;
  the test section no longer claims a recycler harness that is not in
  the repository. CONTRIBUTING points at `.benchmarks/agent-control/`.
- **Dead code.** Two unused sets in `main()`, an unused 128 px NCC call
  in the self-test, an unused import, a redundant device comparison.

## v4.4 — 2026-08-14

**Tier C: weaker-evidence review, so B is less cluttered.** Nothing here
widens Tier A. Defaults stay permissive: every C line is `.`, there is no
suggested keeper, and there is no “Mark all Tier C”. You can still mark
`X` in the list or the report; the last remaining copy in a cluster still
refuses.

- **NCC ≥ 0.90 in a dense CLIP pocket (screenshot chrome) or on two
  near-black thumbs** leaves B and lands in C. Dead-zone pixel-agree
  (CLIP veto), the CLIP-only shortcut, luma/orientation matches, and
  clean (not dense, not dark) crop matches stay in B. Pairs demoted from
  the 512 px confirm stay in B.
- **CLIP ≥ 0.97 after luma and orientation also missed** is the bounded
  “can't tell” set (was 0.94; that band is same-subject different photos).
  Dense/dark NCC now needs 0.95, not the 0.90 B crop gate (chrome). Cosine
  at the 0.90 neighbour floor with an NCC miss is not dumped into C.
- **The rotated-crop NCC pass is gone.** On a 36k library it searched
  37,362 CLIP-strong misses, spent 35 s, and recovered 9 pairs that were
  not clearly genuine. Unrotated crop matching and the 8-orientation
  pixel check for rotated/mirrored *saves* are unchanged.
- **64 px crop near-misses are retried at 128 px.** The cheap pass keeps
  95% crops (99% vs 90% at 128) and misses some 80% crops (84% vs 97%).
  Only scores in [0.85, 0.90) are retried, closest to the gate first, cap
  1028. The retry only raises a score, so 95% crops that prefer 64 are
  not demoted. On the 36k library at cap 512: **5–10 s extra, 4 new
  pairs, 3 genuine.** Raising the cap to 1028 added about a second and
  one more genuine pair. The 0.80 band was tried first and cut to 0.85 as
  too generous before these measurements.
- **List and report label it.** Slate tiles, a WEAKER EVIDENCE pill, and
  “weaker evidence” on every C line. The recycler never bulk-offers C
  (`sd` stays B-only). A C-only scan still writes the list so you can
  mark files.
- **C does not keep giant connected components.** Weak edges in a dense
  genre chain into one cluster (measured: 1233 different photos of feet).
  Components larger than 16 (one CLIP neighbourhood) are omitted, not
  shown as a strip you cannot review. Small C groups are unchanged.

Self-test covers the B/C lane, C invariants (no drops, A-drop stand-in),
emission (one home per file), an all-dot list with no suggested keeper,
a report that shows the weaker label, no KEEP tile, and the last-copy
rule, and that oversized C components are dropped.

## v4.3.9 — 2026-08-14

**Tighter review admission, a bounded 512 px check on borderline Tier A
pairs, and predicted crop scales.** None of these widen Tier A.

- **CLIP-only 0.995 no longer skips every pixel test.** A pair still needs
  MAD ≤ 12 (3× the default Tier A gate) to enter Tier B on cosine alone.
  Same-genre screenshots and same-prompt re-rolls were landing there with
  pixel distances in the tens. Pairs that fail the new gate go through
  crop matching instead of being admitted or dropped.
- **Dense CLIP pockets (the screenshot clusters that hit the K=16 cap) and
  disagreeing PNG generation text refuse that shortcut too.** Collect has
  stored `parameters` / `prompt` / `workflow` all along; Analyze never
  read them. A shared key with different values is now a veto, one-sided
  or missing text is not.
- **Borderline Tier A keeper-drop pairs are re-scored at 512 px**, not
  native resolution. SHA twins and MAD ≤ 2 skip it; the cap is 64 pairs so
  a 9k-drop library cannot become a second Collect. A pair that fails is
  demoted to review. Unreadable originals (including non-ASCII Windows
  paths, which `cv2.imread` cannot open) are left in Tier A: the thumbnail
  already passed two gates, and the recycler will refuse if the file is
  gone. Paths are joined the same way the recycler does (`/` split, then
  `os.path.join`), and `..` is refused.
- **Crop matching tries the geometrically predicted scale first**
  (`s_max = min(big/small)` in each dimension, then 0.97/0.95 of that),
  then the existing grid, skipping duplicate integer template sizes, and
  stops once the 0.90 gate is cleared. Off-grid sizes (a square inside
  16:9 at 0.5625, a 93% crop between 0.92 and 0.95) were falling in gaps
  the last absolute-grid fill never closed.
- **Rotated crops that CLIP already saw get a second NCC pass.** 90/180/270
  of the smaller image, only for pairs whose unrotated score missed 0.90
  and whose cosine is still ≥ 0.94. `--no-orient` skips it. Identity is
  not repeated. Process-pool scores match the threaded path.

Self-test covers the admission helpers, predicted scale, Unicode path
confirm, `..` refusal, and a synthetic demotion.

## v4.3.8 — 2026-08-13

**Opt-in GPU preprocessing, with the unsafe surface cut away.**
`embed-images.py --gpu-preprocess` moves antialiased bicubic resize and CLIP
normalization to the accelerator only for opaque still images being
downscaled by at least 2x. Transparent images, animations, smaller resizes,
and decoded RGB frames over 4 MP stay on the existing byte-identical Pillow
path. (JPEG draft decoding can bring a larger source below that decoded
ceiling.)
Torch's fractional bicubic result is clipped and rounded to match the uint8
samples Pillow feeds into normalization. Raw source batches and GPU working
sets are bounded: decoded futures have a 768 MiB ceiling and the active model
batch has a separate 256 MiB ceiling.

The separate `exif+pil+flat+torch-aa-down2x-opaque+jpeg-draft` provenance tag
is load-bearing: adding or removing the flag on a resumed embeddings file
stops before model load, because mixing two resize kernels would make cosine
comparisons inconsistent. `--no-draft` has a distinct `jpeg-full` tag for the
same reason.

The accepted boundary took several rejected whole-library A/Bs to find.
Torch upscales moved tiny pixel art badly; GPU-processed animations moved an
unsafe GIF deletion; GPU-processed transparent sprites introduced two new
`X` marks on facial-expression variants. All three classes now stay on
Pillow. On the final 35,910-image A/B, 26,118 vectors were byte-identical and
the 9,792 GPU vectors had median cosine 0.999945, minimum 0.995336, none below
0.995. The decision gate then matched all 3,439 Tier A member sets and every
one of the 9,335 editable Tier A `X` paths. Tier B kept 1,812 clusters and
5,821 candidates; one information-only relation changed references only.

It is not automatically faster. The hardened mixed-library run reached
277.4 img/s against Pillow's 310.3 on a 24-thread Ryzen, 10.6% slower. A
deterministic 2,623-image large-JPEG run limited to two decode threads reached
226.4 img/s against 214.8–216.2, about 5% faster after bounding decoded
run-ahead. The option therefore remains off by default and is documented for
CPU-constrained preprocessing, not as a universal accelerator.

## v4.3.7 — 2026-08-12

**The whole pipeline is about 25% faster, and every byte of output is
identical.** Measured end to end on the same 36,410-image library, same
machine, nothing else running:

| stage | v4.3.6 | v4.3.7 |
| --- | --- | --- |
| collect | ~2m 45 | ~2m 45 |
| embed | 4m 55  (123 img/s) | 4m 18  (139 img/s) |
| analyze (with CLIP) | 4m 03 | ~3m 00 |
| analyze (`--no-embeddings`) | 5m 56 | 3m 03 |

Every accepted change was gated the same way: run it on the real
library and compare the output files byte for byte against the run
before it. The inventory, all 36,234 stored vectors, and all five
analyze outputs (list, report, and the three recycler scripts) are
identical to what v4.3.6 produced. Nothing here trades a duplicate for
a second.

**The crop matcher got its own interpreters.** It was the one stage
still cheated of its parallelism. Its pair loop makes about 23 tiny
GIL-released C calls per pair — a template resize, a `matchTemplate`, a
max — with Python glue between them, and at 168,120 pairs the glue is
what runs. Eight threads measured 28% efficient: 127 s of wall clock
for roughly 200 core-seconds of work. Large pair lists now slice across
worker processes, and the worker *is* `compute_nccs` itself, so the
scores cannot disagree with the threaded path — which is still what
small lists and any machine that cannot spawn will use. Crop matching
127 → 88 s; the stage 243 → ~180 s.

The worker count has a floor of four, and that floor is the part worth
reading. Replaying the same 168,120 pairs at two, four, six and eight
workers gives 163.6, 92.5, 84.1 and 83.3 s — **two processes are slower
than the threads they replace**, because each chunk redoes the decode
and grayscale for every image its pairs touch and at two workers that
duplicated work outweighs the second interpreter. The obvious
`cores // 2` default would have handed exactly two workers, and a
measured 0.78x, to every four-thread machine. Below four logical cores
there is no count that absorbs the duplication, so those machines stay
on threads. Above the floor the exact number matters far less than the
isolated replay implies: in a real run the parent is also holding a
~1.2 GB thumbnail store, and six workers finished in 87.7 s against
four workers' 88.9 s, inside the run-to-run spread.

Three plausible refinements on top of it were each implemented and each
measured slower, so none of them shipped: packing pairs by connected
component (147 s — the candidate graph puts 98% of pairs in two
components, so packing collapses onto two busy workers), shipping
decoded grayscales instead of the stored base64 (98.6 s — pickling
hundreds of megabytes through the parent costs more than letting each
worker decode its own slice), and tuning the inner loop with a
size-keyed template cache and `cv2.minMaxLoc` (102.8 s — the 64 px
scale steps rarely collide, so the cache bought nothing and paid dict
overhead on every call).

**The orientation cross-sweep got the band the main sweep has always
had.** `mean|a-b| >= |mean(a)-mean(b)|` means rows whose signature
means differ by more than the cut cannot pair, so sorting by mean turns
every-pair into a band. The main sweep has done this since it existed;
the cross-sweep — image *i* as stored against image *j* re-oriented —
ran seven full n×n grams instead, because nothing about the bound cares
that B is a permuted copy. That was 256 s of a 356 s `--no-embeddings`
run, and it is 81 s now. With full CLIP coverage the cross-sweep never
runs, so that path is untouched; partial coverage gets the same
banding.

One wrinkle the main sweep does not have: a re-oriented row sums in a
different order, so the two float32 means of a *true* pair can differ
by rounding. The band is widened by 0.01 — mean error over 192 values
in 0..255 stays under 1e-3 — and every survivor is still re-checked
exactly, so the widening can cost extra checks and never a pair. The
self-test now holds the cross-sweep to a brute-force oracle, full sweep
and `rows=` subset both.

**Two hot paths stopped copying frames that were already RGB.** Pillow's
`convert('RGB')` on an image that is already RGB is documented to
return `self.copy()` — a full-frame allocate and memcpy.

The embedder ran it on every drafted frame. JPEG decodes straight to
RGB, and the draft lands larger than "4x the model input" suggests: a
4000x3000 JPEG drafts to 2000x1500, because both edges must stay at or
above 896 and 1/2 is then the deepest scale libjpeg will pick — so the
wasted copy was about 9 MB per photo. The rescale-and-normalize chain
was also computing per pixel what only 256 values can produce; it is
now three per-channel table gathers, built in the exact scalar op order
the processor uses. That order is not incidental: rescale upcasts to
float64 before multiplying and normalize runs in float32, and getting
either backwards shifts the vectors by ~5e-07, which is small enough to
look like nothing and still change which pairs get nominated. The
startup probe that proves the fast path byte-for-byte against the real
processor is what makes that safe to assert, and it still runs every
time. Together: 123 → 139 img/s, and a 250-file A/B across JPEG, PNG,
WebP, GIF and BMP, alpha and grayscale included, matched tensors
exactly.

The collector's `frame_signature` ran the same copy on every sampled
animation frame — and Pillow 9.1 and later already composite GIF frames
after the first to RGB during the seek, so at `FRAME_SAMPLES` 25 that
was up to 24 wasted full-frame copies per animation. Fingerprints
byte-identical on 40 of 40 real animated files.

**Two more candidates were measured and rejected**, recorded here
because the measurements are the useful part.

Memoizing the shape-mismatch resize across pairs looked obvious: nine
of ten candidate pairs mix thumbnail shapes, and the LANCZOS resize in
front of the comparison costs ~470 us against ~6 us for the comparison
itself. A locked cache serialized the scorers that had been running
eight wide and made the run *slower* (3m 33). Lock-free it reached 3m
10, still worse than the 2m 58 it was trying to beat: the resizes
release the GIL, so what looked like redundant work was already
overlapping, and removing it removed the overlap.

Deepening the collector's in-flight window was tested against a stall
counter that reported 156 s of head-of-line blocking on the real
library — which sounded decisive and was not. Alternating A/B/A/B: the
current window ran 163 s and 173 s, the deep window 162 s and 168 s.
The spread *within* one variant is larger than the gap between them.
The counter measured how long the writer waited on the head future,
which is not the same as workers going idle — they were busy on the
other 31 in flight the whole time. A metric that is not the quantity
reaching the decision, again.

## v4.3.6 — 2026-08-12

A bug audit, and then the bugs. Ten agents read the three stages and the
launchers looking for defects rather than for improvements; twenty
findings survived, nineteen of them after a second pass whose job was to
refute the first. Nothing here came from a user report, which is the
point: these are the failures that had not happened yet.

### The five that could lose a file

**A Windows junction made one folder look like two, and the copies
inside it look like duplicates.** `os.walk` does not stop at a reparse
point and `os.path.islink()` returns False for one, so a junction was
followed and every file behind it inventoried a second time under a
second path. Two paths, one file, identical SHA - which is exactly what
an exact duplicate looks like, and the recycler would have deleted a
"copy" that was the original seen twice. The walk now resolves each
directory and visits each physical one once, whatever route reaches it,
and says so when it skips a second route rather than quietly finding
fewer files than you expect.

**`--resume` reused records written in a format the run no longer
uses.** The guard compared the thumbnail size and nothing else, so both
of v4.3.5's changes went straight past it: thumbnails at quality 78 sat
beside quality 80 ones (~2.35 MAD apart, against a 4.0 gate), and
5-frame animation fingerprints beside 25-frame ones. `frames_agree`
cannot compare two lengths and falls back to bare frame-count equality -
two unrelated 40-frame GIFs sharing only their first frame passed it and
landed in one Tier A cluster with one of them pre-marked X. The guard is
now the whole record format, and a record with no format stamp counts as
a mismatch.

**A mark could move to the wrong file.** The recycler read the list back
by stripping whitespace from each line, so a filename beginning with a
space matched the line above it. The mark you put on ` photo.jpg` was
read as a mark on the previous entry. The separator is now taken by
width, because two spaces is the format and one leading space is a
filename.

**Tier A pre-marked files its keeper had never been compared with.** A
cluster is a connected component: A matches B, B matches C, and C
arrives with an X on it without anything ever having tested C against A.
Those are still shown, still in the cluster, but no longer pre-marked -
the report labels them LINKED and says which claim is which.

**`Find-Duplicates.bat` ate exclamation marks and accepted a gutted
PyTorch.** Delayed expansion was on in that one file and nowhere else in
the fleet, so `D:\Wow! Photos` arrived as `D:\Wow Photos` and a folder
named `!New` - the kind people create to sort first - became whatever
`$New` happened to be. The torch probe checked only that the name
imported, which an emptied install passes as a namespace package. Both
now match what every other launcher does.

### The rest

**The keeper rule preferred a big JPEG over the PNG it was exported
from.** After pixel count, `quality_key` ranked on file size - a fair
proxy for detail within one encoding and no proxy at all across two,
since a JPEG re-save of a PNG is routinely larger than its original.
Demonstrated end to end: a gradient saved as a 10 KB PNG and re-saved as
a 105 KB JPEG at the same size put the X on the PNG. A lossless format
(PNG, BMP, TIFF - not GIF, whose 256-colour cap makes it the worse copy
of a photo) now ranks between pixels and size. On the real library this
flips nothing today - the two selection lists are byte-identical - so it
is purely the guard for the day a re-save shows up.

**Four promises the report page was not keeping.** A control-character
filename was drawn red, labelled DROP and styled as already marked, with
no button to change it - a deletion the list refuses to perform, offered
with no way to decline. "Clear Tier B marks" skipped the keepers, so a
mark you put on a Tier B keeper survived the button that says it clears
them. The last-copy guard looked a file up in one cluster when a file
can be in several, and emptying any of them is the thing it exists to
prevent. Ctrl+X marked a file instead of copying, because the key
handler ignored modifiers.

**An Intel Arc owner was told they had no GPU.** Two places knew only
`torch.cuda`. AMD was covered by accident - a ROCm build reuses the
`torch.cuda` namespace - but XPU and Apple Metal set neither, so
`Embed-Images.bat` sent an Arc machine down its CPU path with a message
saying so, and the doctor offered a reinstall for a setup already using
the GPU.

**`./imgdedup.sh doctor` died before it started on macOS.** /bin/sh
there is bash 3.2, which under `set -u` treats an empty `"$@"` as an
unbound variable.

**The setup menu counted backwards.** `usable[int(raw) - 1]` is a Python
index, so typing `0` at a three-way PyTorch menu installed the last
entry and `-1` the second-to-last, both silently. Verified against the
old code: `0` gave the CPU build, `-1` gave ROCm.

**Three ways the collector's output path misbehaved.** `--out` into a
folder that does not exist was not discovered until the scan was over,
because that is when the file is first opened - minutes of reading
thrown away and then a traceback. `--split-mb` is a float and `int()`
came before the multiply, so `0.5` meant 1 MB and `1.7` meant 1. And a
new part was opened the instant the previous one filled, so a scan whose
last record filled a part ended with a `.partN` holding a header, a
footer and nothing else.

## v4.3.5 — 2026-08-12

**Thumbnail quality 78 -> 80, which found real crop and letterbox pairs
the old setting was losing.** Confirmed on the 36,410-image library. The
whole pipeline now runs in about **12 minutes**: collect ~3, embed ~5,
analyze ~4.

The quality curve is not monotonic, which two sample points had hidden.
Mapped on 420 real thumbnails, differential noise reaching the 4.0 gate:

| q | median | p95 | p99 | bytes/img |
| --- | --- | --- | --- | --- |
| 74 | 0.983 | 2.796 | 3.151 | 3334 |
| 78 | 0.610 | 1.484 | 1.905 | 3588 |
| **80** | **0.351** | **1.146** | **1.520** | **3732** |
| 82 | 0.399 | 1.239 | 1.946 | 3919 |
| 85 | 0.863 | 4.363 | 5.402 | 4250 |
| 92 | 0.235 | 0.895 | 1.829 | 5565 |

42% less median noise and 20% less at p99 for 4% more storage, and better
than q92 at p99 for a third of the extra. 85 is worse than 78 on every
percentile. An earlier reading of only 78 and 92 concluded "quality buys
more than size"; the full curve does not support it, and the comment now
carries the curve instead of that conclusion.

**Why it surfaced letterbox pairs specifically**, which was not the
intent: at q78 the ringing around a hard black-to-content edge smears the
bar boundary, so `trim_bars` cuts in slightly different places on two
copies of the same framed image and the trimmed regions no longer line
up. Cleaner edges make the trim land consistently. The letterbox fix from
v4.3.4 was being partly undone by the quality of the thumbnail feeding
it.

Existing inventories store q78 thumbnails, so a `--resume` scan mixes the
two - the same caveat `--lossless-thumbs` carries, and for the same
reason. Re-collect for a uniform set.

**`_pick-python.bat` no longer expires.** It hardcoded `py -3.14` down to
`-3.9` with nothing saying the list has a shelf life. When 3.15 ships it
is never tried, and the file falls through to `.venv` and then bare
`python` - often a Store stub or absent on Windows - so a machine whose
only Python was 3.15 could be told there is none while `py -3.15` sat
there working. `py -3` is tried after the explicit list now: it means
"newest Python 3 the launcher knows about" and never needs editing. It
sits below the list rather than replacing it, because each entry is
probed functionally and an older interpreter should still win when the
newest cannot import what a stage needs. `imgdedup.sh` carries the same
list and degrades safely, since `python3` almost always is the newest,
which is now stated rather than assumed.

**Two constants gained the measurements they never had.** `gray_small`'s
64 px cap looked like a cheapness with no accuracy check on record; it
costs nothing (94% average crop acceptance against 93% at full 128 px,
and half the time). `quality_key` - the rule that decides which of your
files is proposed for deletion - had no docstring at all, and now names
the blind spot it cannot see: area wins first, so a heavily-compressed
upscale beats a pristine original and the ORIGINAL is the copy marked X.
Still unmeasured, but written down as a heuristic rather than left
looking like a result.

## v4.3.4f — 2026-08-11

**Two animations that differ in the middle were being called the same, and
on a real corpus that happened 36% of the time.** Examining the last two
unexamined constants found one sound and one hiding a false-delete path.

`FRAME_SAMPLES` was 5. Five samples of a 60-frame animation look at frames
0, 15, 30, 44 and 59 - eight per cent of the timeline - so a change
anywhere else is invisible. Six of eight planted differences scored
**0.0000**: byte-identical fingerprints for animations that genuinely
differ. Sharing frame 0 they also share a thumbnail and a CLIP vector, so
nothing else would have caught it and one of them was a Tier A delete.

Sampling is now 25 frames, which costs nothing - GIF seeking replays from
frame 0, so once the walk to the last frame is paid for the samples along
the way are free, and K=5 and K=25 both measure ~15 ms on a 120-frame GIF.

**But more samples alone made it worse**, which is the part worth
remembering. The comparison took the mean over the whole fingerprint, so
one bad frame was divided by however many agreed: with the mean, 5 samples
missed 6 of 8 and 17 samples missed 7 of 8. Sampling harder diluted the
evidence.

So the fingerprint is now judged on two questions, neither asked to do the
other's job. The **mean** answers "do these look alike overall" and keeps
its 6.0 cut. A new **worst-frame** test asks whether any single sampled
frame disagrees badly, at 60.0. Both must pass.

Calibrated on 603 real animation pairs from a live library, not on
synthetic ones - which mattered, because two plausible fixes died there:

| | mean | worst frame |
| --- | --- | --- |
| same clip, re-encoded (70 pairs) | up to 6.65 | up to 47.09 |
| same clip, stretch replaced (39) | up to 13.51 | up to 127.13 |
| genuinely different (494) | never below 22.82 | never below 24.89 |

Planted differences missed: **14 of 39 before, 1 of 39 now**. Different
clips wrongly allowed: 0 of 494. The two re-encodes it blocks already fail
the mean test today, so the new check costs nothing.

Rejected after measuring, both of which looked right on synthetic data:

- **Worst-frame alone**, dropping the mean. On real animations the
  distributions overlap - re-encoded copies reach 47.09 while genuinely
  different clips start at 34.40 - because palette quantisation moves
  single frames a lot. That is exactly the noise the mean absorbs.
- **Segment averaging**, folding every frame into one of K buckets so
  nothing goes unsampled. It fixes coverage and breaks trim tolerance: the
  buckets cover different frames when the length changes, so a genuinely
  trimmed copy scored 13.9 against a weakest real difference of 12.4.
  Point sampling picks frames by FRACTION of the timeline, which is what
  survives a trim.

Fingerprints are now 4,800 bytes rather than 960, so an inventory written
by an older version is a different size and falls through the existing
size-mismatch path rather than being misread.

`HUGE_PX` (80 M pixels) was examined and left alone: it only annotates a
record and prints a summary, gating nothing, and 80 M warns just below
Pillow's own 89.5 M bomb threshold, which is the right side to err on.

## v4.3.4 — 2026-08-11

**Crops are found far more often, review clusters explain themselves, and
the suggested keeper stopped being a fixture.** Scanning is 2.16x faster
as well. Every number below was measured on the same 36,410-image library,
and Tier A came out at 3 clusters / 4 droppable in every single run - no
change here made anything newly deletable.

### The crop tier was failing in three places at once

- **A hole in the scale grid.** Acceptance was not monotonic in crop size:
  a 90% crop was accepted 79% of the time while an 80% crop managed 84%.
  That is what a gap looks like, not a threshold set wrong -
  `NCC_SCALES` stepped 0.85 -> 0.9 -> 0.95 and a 90% crop fell between the
  teeth. Filling it with 0.88/0.92/0.97 took 90% crops to 97%.
- **The gate was set for a grid that had holes.** 0.92 -> 0.90, which with
  the filled grid gives 90% crops 100%, 85% 98%, 80% 91%, 70% 94%.
  Unrelated pairs top out at 0.816 over 296 samples, so the margin is
  0.084, and this gate feeds Tier B - never deleted without review.
- **The CLIP floor was throwing away what the pixels had accepted.**
  `--tier-b-cos` was 0.94 while neighbours are nominated at 0.90, so every
  pair in that band was decoded, template-matched and then discarded on a
  criterion it could never satisfy. It was the binding constraint: 56% of
  80% crops died there *after* passing the template match. Now 0.90.

**Letterbox bars are trimmed before matching.** Phone screenshots of
vertical artwork carry big black bars, identical between unrelated
pictures and most of the frame, so template matching correlated on them:
with 30% bars at each end 2% of unrelated pairs cleared the gate, with 40%
bars 11% did, against 1% bare. Removing them is also net *additive* on
real data, because it aligns genuinely letterboxed pairs that previously
failed to match.

### Review clusters now say why each file is in them

A review cluster is a connected component, so a member can be there
because it matches the keeper or because it matches something that
matches the keeper. The report drew both the same way, which is how
eighteen screenshots read as a bug rather than as a chain. **REVIEW**
matched the keeper; **LINKED**, dashed violet, arrived through another
file. On the reference library that is 257 of 601 review tiles - 43% -
which measures how much the old display was hiding. The list says it too.

Cliques were tried first and rejected after testing: forcing every member
to match every other splits a chain into groups that each elect their own
keeper, so the same picture gets proposed for keeping several times and
the relation between the pieces disappears.

### The suggested keeper can be overruled

The keeper tile had no toggle, so preferring the other copy could not be
expressed in the report at all - the one decision the list exists to let
you make. Every tile is toggleable now; what the page refuses is binning
the *last remaining copy* in a cluster, which is the rule the recycler
enforces anyway. References count as members for that check, because the
recycler treats an unmarked reference as a surviving copy.

### Scanning

**`--fast-thumbs` is the default; `--lossless-thumbs` brings the old
behaviour back.** The lossless-WebP attempt cost 135x the JPEG encode and
won 2 times in 2,000 - most of the scan for a tenth of a percent of the
thumbnails. Settled by running the whole pipeline both ways: collect
382.1 s -> 176.5 s, same 350 list lines, same marks, same clusters. Three
extra candidate *pairs* appeared, which is the noise reaching the
prefilter and stopping short of a verdict.

Two attempts to reason about that were wrong before it was measured
properly, and both are worth remembering. Absolute JPEG noise has a
median of 4.437, *above* the 4.0 gate, which would say the tool cannot
work at all; it works because JPEG is deterministic, so two copies of one
picture thumbnail to identical bytes and the error cancels. What reaches
the gate is the *differential* between two similar images: max 1.66 over
478 real pairs, zero verdict flips.

### Smaller

- **`--clip-neighbors` 48 -> 16.** Going from 48 to 16 moves the cut line
  by 0.003 - the neighbours sit in a narrow cosine band, so a bigger K
  buys near-identical matches rather than better ones, and the cut never
  approaches the 0.99 Tier A needs at any K from 16 to 64. Confirmed on
  the real library: no visible difference, and faster.
- **The dense clusters that make the cap necessary are screenshots**: 21
  of the 25 densest images, and 2,047 of the 3,070 with 500+ neighbours,
  came from Screenshots folders. Without the cap they alone contribute
  2.7 million pairs.
- **Skipping the embed stage costs crops, and now says so.** Without
  embeddings a copy trimmed to 90% never reaches the crop matcher 74% of
  the time, 80% -> 97%. A Tier B section still appeared, which is what
  made the silence misleading.

### Measured and declined

`cv2.resize(INTER_AREA)` for the signatures (2.49x on that step, but under
1% of the pipeline against a silent recall gate); raising `ONE_READ_LIMIT`
(8 files of 36,420 exceed it); skipping PNG EXIF (147 ms looked decisive,
but end to end it is 125.55 vs 126.21 ms - it was only paying the decode
`make_thumb` needs anyway); `os.scandir` (`stat` is 0.03%); more workers,
deeper queues, process pools and thread pinning (all inside the noise, and
processes are 4x *slower* - each reloads transformers); and keeping
OpenCV's BGR buffers (would shift every crop score for ~1 ms a thumbnail).

Embedding is at the hardware ceiling on the reference machine: 34.97 ms of
CPU per image across 4 physical cores is 114 img/s, and it measures
114-125. The GPU sustains ~390, waiting.

## v4.3.3 — 2026-08-11

**Scanning is 2.16x faster, and the duplicate decisions did not move.**
382.1 s to 176.5 s on the 36,410-image library. The lossless-WebP
thumbnail attempt is no longer the default; `--lossless-thumbs` brings it
back.

That attempt cost 135x the JPEG encode (21.97 ms against 0.16 ms) and won
2 times in 2,000, so it was most of the scan for a tenth of a percent of
the thumbnails. Dropping it is not free in principle - those thumbnails
become lossy - so it was settled by running the whole pipeline both ways:

| | default | `--lossless-thumbs` |
| --- | --- | --- |
| collect | **176.5 s** | 382.1 s |
| list lines | 350 | 350 |
| marks that differ | \- | **0** |
| Tier A clusters / droppable | 3 / 4 | 3 / 4 |
| Tier B clusters | 95 | 95 |
| candidate pairs | 376,663 | 376,660 |

Three extra candidate *pairs* appeared. That is the thumbnail noise
showing up in the prefilter and stopping short of any verdict, and it is
recorded here rather than rounded away.

**Why it is safe is worth stating, because two earlier attempts to reason
about it were wrong.** The obvious measurement - how much noise JPEG
injects into one thumbnail - gives a median of 4.437, which is *above* the
4.0 Tier A gate and would suggest the tool cannot work at all. It does
work, because JPEG is deterministic: two copies of one picture thumbnail
to byte-identical output, so the error cancels rather than accumulating.
What reaches the gate is the *differential* between two similar images,
and measured on real pairs that tops out at **1.66** against a gate of
4.0, with zero verdict flips in 478 pairs.

`--fast-thumbs` still runs, and now does nothing, so existing commands and
scripts keep working.

Also measured and declined, from a set of externally suggested
optimisations:

- **`cv2.resize(INTER_AREA)` for the 8x8 signatures** is real - 2.49x on
  that step, and zero prefilter changes across 4,295 pairs. It is declined
  anyway: `decode_signatures` is ~12.5 s of a 164 s analyze, so it buys
  under 1% of the pipeline, while the pair distances it produces differ by
  up to 4.786 against a sweep cut of 8.0. Perturbing a recall gate that
  fails *silently* to buy 1% is the wrong trade.
- **Raising `ONE_READ_LIMIT`** to avoid double-reading large files: 8 of
  36,420 images exceed the current 32 MB. Median file is 0.14 MB.
- **Skipping EXIF on PNG**: `getexif()` costs 147 ms on a PNG against
  0.0037 ms on a JPEG, which looks decisive until measured end to end -
  125.55 ms with it, 126.21 ms without. It was only paying the decode
  `make_thumb` needs anyway.
- **`os.scandir` to avoid a `stat` per file**: `os.stat` is 0.013 ms,
  0.03% of per-image cost.
- **More workers**: 8/12/16 gave 57.1/56.5/56.4 s, and a deeper in-flight
  window 64.3 s against 64.6 s. Both inside the noise on an 8-core box.
- **Keeping OpenCV's native BGR buffers**: saves a `cvtColor`, but
  `gray_small` feeds `convert('L')`, which would apply the red weight to
  the blue channel. Crop-matching scores shift, so the 0.92 NCC gate would
  need recalibrating for ~1 ms per thumbnail.

## v4.3.2h — 2026-08-11

**The recycler could not tell "not read yet" from "read, and keeping
it".** Reported from real use, and correct: after marking some Tier B
files in the report and putting the list back, it still offered to bin
every Tier B file left on `.` - which is exactly the set just spared on
purpose. The edits were read correctly, and a file marked `X` was
excluded, but nothing distinguished a deliberate keep from an unreviewed
one, so a reviewed list looked ignored.

Every editable row now records the mark this run wrote. If any Tier B row
reads differently, the list has been through a human and it wins outright:
no question is asked, and it says so. The bulk answer is offered only for
a genuinely untouched Tier B, which is the case it was added for.

- **A mislabel in the dangerous direction, found while fixing the above.**
  The default read `[Enter] Tier A only, and leave Tier B alone`, but it
  never did that - it proceeded with the list as written, Tier B `X` marks
  included. Marking Tier B files and then pressing a key that promises to
  leave them alone would have deleted them. It now reads `go with the list
  exactly as it stands`, which is what it has always done.
- The prompt points at the report as the more precise route, since marking
  per file is what stops it asking.
- Wording throughout the prompt, the review bar and the launcher was cut
  back to what is happening, without the commentary around it. Each choice
  names what it acts on rather than a bare count, since the eye lands on
  the options without reading the header above them: "also trash the 3
  Tier B files", not "also trash all 3".

The selection list is unchanged - the new field lives in the recycler's
manifest, and the list is still byte-identical to v4.3.2's for the same
inventory.

## v4.3.2g — 2026-08-10

**An audit of yesterday's two releases, which found four defects, all four
of them introduced by those releases.** One could have deleted a file the
tool promises in writing to keep.

- **HIGH. The bulk Tier B answer could delete a file the list calls
  "always kept".** A name containing control characters gets no editable
  line on purpose, so it cannot be marked and cannot be deleted through the
  list. But the manifest row was flagged as a Tier B suggestion anyway, and
  the recycler's new `b` answer marks by manifest row, not by list line. So
  the one route added yesterday walked straight around a guarantee the file
  prints two lines above itself. Reachable on Linux, where a newline in a
  filename is legal; not on Windows, which forbids the characters. The flag
  is now conditional on the file actually having a line to be suggested in,
  and a self-test pins it.
- **MEDIUM. A path containing `</script>` broke the whole report.** One
  directory called `a<` and a file called `script>` is all it takes, and it
  is legal on Linux. The list is embedded in the page as JSON, and a
  literal `</script>` inside a string closes the element early: every
  control dies and the rest of the code spills onto the page as text. HTML
  does not parse escapes inside a script, so the fix is in the JSON -
  `<` is the same string to JavaScript and not a tag to the parser.
  Also pinned, by generating a real report from a hostile path.
- **MEDIUM. `build_fast_preprocess` crashed instead of declining.** A
  processor carrying `resample=None` reached `int(None)`, which raises -
  and the call sits outside the try that catches everything else, so it
  took the whole embedding stage down. That inverts the entire point of a
  function whose job is to refuse anything it does not recognise. Only
  reachable with a non-default `--model`.
- **LOW. "Clear every Tier B mark" cleared more than Tier B.** It unmarked
  every line that started as `.`, which includes Tier A keepers - so moving
  an `X` onto a keeper by hand, then clearing Tier B, silently undid the
  edit. It now clears exactly the Tier B lines, and a manual Tier A mark
  survives it.

Checked and found sound: the `.bat` interpreter dance in
`Find-Duplicates.bat` (a failed probe clears `PYTHON_CMD` and the restore
works), quote and non-ASCII handling in the tile attributes, and whether
bulk-marking can strand a cluster with no survivor (it cannot - the
existing per-cluster check catches it and refuses).

The selection list is still byte-identical to what v4.3.2 wrote for the
same inventory.

## v4.3.2f — 2026-08-10

**Tier B stopped being homework.** Reviewing it meant reading a few
hundred lines of text and moving characters by hand, which is why almost
nobody did. Two ways out, and neither one deletes anything on its own.

- **The report is now the review tool.** Click a thumbnail to mark or
  unmark it, or walk the strip with the arrow keys and toggle with
  <kbd>X</kbd>. A running count sits in the bar with **Mark all Tier B
  suggestions**, **Clear every Tier B mark** and **Reset to as-scanned**,
  and one button downloads the selection list with your marks in it. Drop
  that over the old file and run the recycler as before.
  The page holds the list *verbatim* and only ever rewrites the first
  character of a line it was told is editable. It cannot invent a line,
  reorder one, or touch a comment - rendering the format a second time in
  JavaScript would leave two implementations free to drift, which this
  project has already been bitten by. Verified: the downloaded bytes are
  identical to the file the run wrote, BOM and CRLF included.
  Keeper tiles get no toggle at all, so a cluster cannot be emptied here.
- **The recycler asks about Tier B instead of ignoring it.** When rows the
  scan nominated are still unmarked it offers, in plain words, `[Enter]`
  Tier A only, `b` to include Tier B, `q` to quit and review first. Enter
  is the default and changes nothing. Piped input or no terminal prints a
  note and continues with Tier A alone, so scripts behave exactly as
  before. Whatever is chosen still passes the same survivor and hash
  checks; this decides what to *propose*, never what is safe.
- **`Find-Duplicates.bat`**: drag a folder on, get all three stages and
  the report. Windows had a .bat per stage and no way to just run the
  thing; Linux has had `imgdedup.sh` for a while. The CLIP stage is
  treated as optional out loud - without PyTorch it says what is lost
  (recoloured and heavily cropped copies) and carries on with pixels,
  rather than stopping.
- **The Tier B count in the report was overstating the work.** It counted
  relations found, but a Tier B drop already editable in a Tier A cluster
  is shown as a reference and cannot be marked there - so a report saying
  "6 candidates" offered 3. It now counts what the page actually renders,
  which is also what the review bar can touch.

The selection list is byte-identical to the one the previous version
wrote for the same inventory; only the report and the recycler changed.

## v4.3.2 — 2026-08-10

**Embedding and analysis both got substantially faster, and neither
output moved by one byte.** On the 36,410-image reference library:
embedding 8.3 min to 4.8 min, analysis 242 s to 162 s. All 36,410 CLIP
vectors came out byte-identical, and `duplicates-list.txt` kept the md5 it
had before, down to every intermediate count.

### Embedding: the card was waiting on the CPU

Preprocessing costs 36 ms per image against 10.5 ms of wall time, so the
GPU was never the constraint - eight decode threads were.

- **Most of the image processor's time was not spent processing images.**
  Its four operations, called directly, cost 14.35 ms against 22.96 ms
  through `proc()`: about 8.6 ms per image of validation, list wrapping,
  dtype probing and channel-format negotiation. `build_fast_preprocess`
  does the same four operations itself, and throughput went from 95 to 126
  images per second.
- **Two details decide whether it is exact.** `rescale` upcasts to float64
  before multiplying and casts down to float32 only at the end, and
  `normalize` then runs in float32 with mean and std cast to the image's
  dtype. Multiplying in float32 directly - the obvious way to write it -
  is off by one ULP, ~5e-07. That is small enough to look like nothing and
  still move which pairs the analyzer nominates, so it is not tolerated:
  measured byte-identical across 1,500 images spanning 295 distinct sizes,
  then across all 36,410 vectors of a full run.
- **It refuses rather than guesses.** The fast path engages only when every
  processor setting matches what it replicates, and then only after being
  checked byte-for-byte at startup against the processor it stands in for,
  across five shapes: both orientations, already-square, an extreme aspect
  ratio, and an upscale. Any mismatch or exception and the real processor
  is used, with a printed note. A different model gets the slow path, not
  wrong vectors.

### Analysis

- **The hottest function in the tool was on the slow path.** v4.2f gave
  `absdiff_mean` a fast OpenCV route, but `mad_pair` carried its own copy
  of the old body and never got it. That is the single most-called
  function here, 376,660 pairs on the reference library and 99.8 s of a
  242 s run, so the one place it mattered most was the one place the
  speedup missed. It shares `absdiff_mean` now instead of duplicating it,
  which is also why the omission was possible in the first place.
- **`cv2.norm(NORM_L1)` replaced `cv2.absdiff().mean()`.** It sums the
  absolute differences in one pass with no intermediate image, so there is
  no uint8 difference buffer and no float32 pair. Dividing by `A.size`
  recovers the mean *exactly* rather than approximately, because the sum
  is over integers: measured 0.000e+00 apart over 400 trials, and again
  over 2,700 comparisons spanning 2-D grayscale, 1x1, and non-contiguous
  views. About 13x faster, 85.0 -> 6.3 us per pair.
- **Orientation got 2.2x faster for free**, 18.3 s to 8.4 s, because
  `oriented_mad` already called `absdiff_mean` and simply inherited it.
- Scoring itself is 2.8x rather than 13x faster, because what remains is
  no longer the arithmetic: only about a tenth of candidate pairs share a
  thumbnail shape, so the rest pay a Lanczos resize that now dominates the
  phase.
- Against the numpy fallback the values shift by ~1e-6, unchanged from
  v4.2f and in the more accurate direction. Zero verdict changes at the
  4.0 and 12.0 gates across 8,654 real pairs, and the full run is
  byte-identical.

### Collecting: measured, and left alone

Nothing here got faster, which is the honest result rather than a gap.

Almost all of it is one thing: the lossless-WebP attempt costs 135x the
JPEG encode on a real library (21.97 ms against 0.16 ms) and wins **2 times
in 2,000**. Skipping it looks like a 2x win for a rounding error's worth of
thumbnails, and it is still refused, because "which encoder wins" decides
the stored pixels: WebP is lossless where JPEG q78 is not.

The tempting fix is to predict the winner and only attempt WebP when it
might. It does not work, and the counterexample is the one already named in
`make_thumb`'s comment. A smooth RGB gradient has **every pixel unique** -
a distinct-colour ratio of 1.0000, indistinguishable by that measure from
photographic noise - and lossless WebP still beats JPEG on it by 23x. Any
threshold cheap enough to be worth computing skips that image. On real
content the two populations overlap directly: WebP wins up to a ratio of
0.0195 and starts losing at 0.0169.

Worker count is exhausted too. The default is already `min(8, cpu_count)`,
and 8 against 12 against 16 workers on 6,282 real images came out 57.1 s,
56.5 s, 56.4 s - 1.01x, inside the noise - with byte-identical inventories
at every setting.

So the only lever in this stage is the existing `--fast-thumbs`, which
trades those ~0.1% of thumbnails for roughly twice the speed. That stays a
choice rather than a default.

Rejected after measuring, recorded so they are not tried again: folding
the luma into one matmul (5% for 2.3e-05 of drift), cv2 for the
post-matmul luma MAD (faster but no more accurate), thread pinning (a win
under load that reverses on an idle machine), a deeper signature window
(noise), WebP thumbnails (64 of 36,410 qualify), and `cv2.imread` for
loading files, which returns `None` rather than raising on non-ASCII paths
on Windows and would have silently skipped part of a real library.

## v4.3.1 — 2026-08-09

**Four defects found by auditing this session's own changes**, three of
them introduced by it. Two were false DELETE recommendations, which is the
one outcome this tool exists to avoid.

- **Short animations got shorter fingerprints.** `frame_signature` built
  its sample indices with a *set* comprehension, so they deduplicated: a
  2-frame GIF emitted 384 bytes, 3-frame 576, 4-frame 768, ≥5 frames 960.
  Fingerprints of different lengths are positionally incomparable, and the
  comparison treated that as "nothing to say" and returned True, which
  reads as consent. Unrelated animations sharing a first frame have
  byte-identical thumbnails, so pixels and CLIP both agree and the
  fingerprint was the only thing standing between them and an automatic
  delete. Measured: **8 of 8 unrelated pairs allowed through, now 0 of 8**.
  Fixed in both directions, the collector always emits 5 tiles now
  (repeating an index when the animation is shorter, seeks still ascending
  for APNG), and a size mismatch falls back to the frame count instead of
  abstaining, because inventories written earlier today hold short ones.
- **`I;16B` was dropped from the inventory entirely.** `point()` is
  implemented for `I`, `I;16` and `F` only; the byte-order variants raise.
  `I;16B` is what a big-endian 16-bit TIFF opens as, ordinary scanner and
  Adobe output, and the raise took `make_thumb` down, so the file got no
  sha, no thumbnail, and was never compared against anything. Converts via
  `I` now.
- **A float image containing `Inf` or `NaN` turned solid black.** The span
  became infinite, the scale `0.0`, and every pixel mapped to 0, so two
  unrelated such images scored a perfect match and one was offered for
  deletion. Refused now, with a reason, so the file is reported rather than
  compared wrongly. Clamping in place is not available: Pillow's `point()`
  accepts only affine expressions for these modes, and Collect is
  deliberately Pillow-only with no numpy to fall back on.
- **`--fp16` checked the flag, not the precision actually used.** The flag
  is honoured only on a GPU, so a run that asks for fp16 and lands on the
  CPU writes fp32, and the guard compared against the flag, saw a match,
  and appended fp32 vectors to a file whose header said fp16. Exactly the
  silent mixing it exists to prevent, and invisible because the opposite
  direction was caught correctly. The device is resolved before the guard
  now, and the guard and the header stamp share one expression. When the
  flag was given but ignored, the message says so instead of advising a
  re-run with a flag that is already set.

Two self-test cases pin the fingerprint: the sample count is fixed for
every length, and a size-mismatched fingerprint is not consent.

## v4.3 — 2026-08-09

**Animations are compared as animations.** Until now the collector
thumbnailed frame 0 and nothing else ever looked further, which made every
animation that starts the same indistinguishable. Measured on real GIFs,
all three scoring a perfect MAD 0.0000:

| pair | before | now |
|---|---|---|
| two **different** animations, same first frame | reported as duplicates | not auto-deleted |
| a **still** lifted out of a GIF, vs the GIF | reported as duplicates | not auto-deleted |
| the same animation re-encoded | duplicates | duplicates *(unchanged)* |

The first two were false delete recommendations, and the second one is
worse than it looks: keeping the still and dropping the GIF discards every
frame after the first.

- **Five frames are sampled across the whole animation** and stored as an
  8x8 grey fingerprint each. Five rather than two because GIF seeking is a
  *replay from frame 0*, not random access, 2.6 ms to reach frame 1 and
  128 ms to reach frame 119 of the same file. Once the walk to the end is
  paid for, extra samples along the way are nearly free (K=4 and K=8 both
  measured 112 ms on a 120-frame GIF), so sampling generously costs nothing
  over sampling meanly.
- **Only animations pay.** A 30-frame GIF costs 33 ms including the scan, less than a 900×900 still at 38 ms. Stills store no fingerprint at all.
  The fingerprint is ~440 base64 characters against a thumbnail of several
  KB.
- **`anim` is finally read.** README has promised since the field existed
  that "the frame count is recorded so a still never silently 'duplicates'
  an animation". The field was recorded and never looked at, so the promise
  was not kept. It is now, and the README says what the code actually does.
- **The sampled frames decide, not the frame count.** The first rule
  refused any pair whose frame counts differed, and a real corpus of 2739
  GIFs disproved it immediately: four pixel-identical pairs were rejected
  purely on count, and the fingerprint scored them 0.97, 2.63, 2.94 and
  10.25, three of those sit *inside* the 0.00–1.93 range of the 45 pairs
  that were allowed through. They were re-encodes with a few frames
  trimmed, not different animations. Frame count is now only the fallback
  for records with no fingerprint.
- **`FRAME_CUT` is 6.0, set from that corpus rather than guessed.** Same
  animation with matching counts scored 0.00–1.93; same animation trimmed,
  0.97–2.94; the same base clip where one file is a longer loop, 10.25;
  genuinely different animations, 62–85. Six sits above every confirmed
  re-encode and below the loop variant, which is the right side to err on, a trimmed or extended clip goes to review instead of onto a delete list,
  and the margin to 62 keeps unrelated animations out regardless.
  Net effect on that library: 48 Tier A clusters instead of 45, with one
  pair held back for review.

Video is out of scope, and deliberately so; see the README.

## v4.2.7 — 2026-08-09

**Dual-camera phone photos are treated as the JPEGs they are.** A `.jpg`
from a phone with two lenses or a depth sensor carries a multi-picture
header, so Pillow returns an `MpoImageFile` with `format='MPO'` and
`is_animated=True`. Two consequences, on exactly the libraries this tool
is pointed at:

- **The libjpeg draft fast path was silently lost.** It was gated on
  `format == 'JPEG'`, so every MPO decoded at full resolution. Measured on
  a 3000px frame: 750x750 drafted versus 3000x3000 undrafted, **16x the
  pixels**, and 0.120s -> 0.061s per file. Fixed in both the collector and
  the embedder.
  This does move MPO thumbnails (UI content MAD 2.25), and that was worth
  checking rather than assuming, because a similar shift was rejected one
  version ago. Here it goes the right way: an MPO and an ordinary JPEG
  export of the *same photo* previously scored 1.87 against each other
  because only one of them was drafted, and now score **0.80**, the pair a
  deduper most needs to match got 2.3x tighter. The earlier rejection was
  of a change that moved thumbnails away from everything for no gain; this
  one moves them toward their own twin.
- **`anim` was set on ordinary still photos.** MPO frames are the second
  lens or a depth capture of the same instant, not animation, so recording
  `anim: 2` inverted what that field means. Excluded now.

`fmt` still reports `MPO`, which is what the file actually is. Plain JPEG
records are byte-identical.

## v4.2.6 — 2026-08-09

**Partial files are now named as partial**, and the obvious way to do
that was measured, found dangerous, and rejected.

- **Truncated files are identified by name.** An interrupted download, a
  bad copy or a half-synced cloud folder now reports as
  `TruncatedFile: incomplete download or copy`, distinct from a genuinely
  corrupt file, because the user can go and re-fetch one and not the
  other. Detection is a structural walk of the container's own length
  fields (JPEG segments, PNG chunks, RIFF size) over the bytes already
  read for the SHA-256, so it costs nothing. It touches no Pillow state
  and no globals, which matters at eight workers. Verified 12/12
  truncations caught across JPEG, PNG, WebP and EXIF-bearing JPEG, with
  **zero false positives** including the cases that defeat a naive tail
  check: a JPEG with an appended MP4 (every phone "motion photo"), a PNG
  with trailing junk, and a JPEG whose EXIF thumbnail carries its own
  end-of-image marker. Anything unrecognised is never accused.
- **`ImageFile.LOAD_TRUNCATED_IMAGES` was NOT enabled**, though it is the
  obvious fix and was the plan. Measured on this pipeline: Pillow fills
  the undecoded remainder with a *constant*, grey for JPEG, black for
  PNG, so two unrelated photos cut to 1200 bytes both become the same
  flat square and score **MAD 0.0710** against a Tier A gate of 4.0.
  Intact, that pair scores 97.21. It is the 16-bit white-square bug again,
  an order of magnitude worse (0.07 vs 0.71), and it would put real files
  on a delete list.
  It also buys nothing. A truncated file does not match *its own intact
  original*: self-MAD 8.4 / 37.8 / 67.3 with 90% / 50% / 10% of the bytes
  kept, every one outside the gate. So the feature would have added a
  false-delete risk in exchange for a duplicate match that does not
  happen. Partial pixels are never compared; the file is reported instead.

## v4.2.5 — 2026-08-09

**Large images no longer eat the machine, and PIL stops accusing your
photos of being an attack.**

- **Peak memory roughly halved on big non-JPEG images.** JPEG already
  escaped via `im.draft()`, which decodes at 1/8 inside libjpeg; PNG, TIFF,
  WebP and BMP have no equivalent and were decoded whole, then copied by
  `exif_transpose`, then copied again by `convert('RGB')`. Measured on this
  box: a 144 Mpx PNG peaked at **1135 MB → 590 MB** (−48%, and 1.5× faster);
  64 Mpx went **522 → 286 MB**. That peak is *per worker*, and the default
  fan-out is eight; which is how a folder of 12k textures became a
  `MemoryError`, reported to the user as nothing more than one more
  "unreadable" file.
  **Gated on size, deliberately.** `reduce()` followed by LANCZOS is not
  identical to LANCZOS alone, measured at up to MAD 1.18 on sharp/UI
  content, a third of the Tier A budget of 4.0. Applying it everywhere
  would shift every stored thumbnail to save memory on images that were
  never a problem. Verified: at 4, 36 and 80 Mpx the output is
  **byte-identical** to before; only above 80 Mpx does anything change, and
  there the alternative was running out of memory and being dropped from
  the report entirely. Palette modes are excluded, since `reduce()` would
  average palette *indices*.
- **The decompression-bomb warning is ours now.** Pillow wrote this
  straight to unbuffered stderr, so it appeared *above* the tool's own
  banner:
  `DecompressionBombWarning: Image size (324000000 pixels) exceeds limit
  ... could be decompression bomb DOS attack.`
  To someone scanning their own holiday photos that reads as a crash and as
  an accusation. The guard is aimed at untrusted uploads; here the user
  owns every file. Suppressed at module level, *not* with
  `catch_warnings()`, which is process-global state and not thread-safe
  across the eight workers, and replaced with a plain summary of very
  large images, their sizes, and the `--workers` lever. Sizes come from the
  lazy `Image.open` header, so they cost nothing and are known *before* the
  decode that might fail. `DecompressionBombError` (the >2× case) is a
  different class and still raises, and is still recorded as unreadable.

`pre` becomes `exif+pil+flat+big`.

## v4.2.4 — 2026-08-09

**Transparent images are composited, not flattened by accident.**
`convert('RGB')` discards the alpha band and keeps whatever RGB happens to
sit *under* transparent pixels, colour no human has ever seen, because
every viewer paints those pixels as background.

Measured before: two cut-outs a human sees as identical (same black
square, transparent background, junk RGB of `(255,0,0,0)` vs `(0,255,0,0)`
underneath) scored **MAD 146** against each other and were never reported
as duplicates. The same artwork saved once transparent and once flattened
onto white missed each other the same way, a headline use case for a
deduplicator, silently failing on the difference between two invisible
backgrounds.

After: both pairs score **0.0000**. Composited onto white, because that is
what viewers and file managers flatten onto.

Two properties worth stating, both verified rather than assumed:

- **Fully-opaque images are byte-unchanged.** Compositing an alpha=255
  image over anything returns that image, so ordinary screenshots and PNG
  exports keep the exact pixels they already had. An opaque RGBA and the
  same pixels as RGB thumbnail identically.
- **It subsumes the palette-transparency fix.** Going via RGBA is precisely
  what Pillow's "should be converted to RGBA images" warning asks for, so
  that branch collapsed into this one. Confirmed silent for byte-array
  tRNS, integer tRNS and LA.

`pre` becomes `exif+pil+flat`, and the resume warning is now cumulative, it names exactly which changes a given file predates, so an ancient file
is told all three and a nearly-current one only what actually differs.

**This changes stored thumbnails and vectors for any image with
transparency.** If you have inventories or embeddings covering such
images, re-run without `--resume` rather than mixing.

## v4.2.3 — 2026-08-09

**A false DELETE recommendation, which is the one thing this tool must
never produce.** Found while investigating two harmless-looking warnings.

- **16-bit and float images were destroyed, then called duplicates of each
  other.** Pillow's `I;16 -> RGB` path *clips* at 255 instead of rescaling,
  so every pixel above 1/257 of full scale became pure white and a 16-bit
  photo thumbnailed to a near-solid white square, Photoshop/Krita exports,
  depth maps, scientific TIFFs, AI-upscaler output.
  That is not merely an ugly thumbnail. Measured: two *visibly different*
  16-bit images both went 99.7% white and scored **MAD 0.71 against a Tier
  A gate of 4.0**, reported as automatic duplicates, one of them offered
  up for deletion. The identical pair as 8-bit scores 72.3 and is correctly
  rejected.
  Now rescaled before conversion. `1/257`, not `1/256`, because 257 is
  65535/255 and it makes a 16-bit image **byte-identical to its own 8-bit
  export** (verified, max diff 0). After the fix the two different images
  score 72.29, *exactly* the 8-bit number, and a 16-bit image against its
  own 8-bit twin scores 0.0000. So this removes a false positive **and**
  recovers a true positive the tool had been missing. 32-bit int and float
  carry no defined range, so those normalise by the image's own extrema.
- **`pre` is now a named constant, `exif+pil`.** Changing the image
  processor (below) altered what the model sees wherever torchvision was
  installed, and the header still said `exif`, so a resumed embeddings
  file could have quietly mixed two vector populations, the exact trap the
  model and precision guards exist to prevent. Kept a WARN rather than a
  STOP because both changes are *conditional*: no torchvision means no
  difference at all, and the rescale only touches high-bit-depth sources.
  That matches how the EXIF change was handled; the precision guard stops
  because it affects every vector.

Two warnings that fired on ordinary input and pointed at nothing useful:

- **Palette transparency.** A PNG whose tRNS is a byte array (per-entry
  alpha) made Pillow warn on every `convert()`. Going via RGBA is what it
  asks for and is pixel-identical, measured, since RGBA→RGB keeps the
  palette colours and drops only the alpha channel RGB has no room for.
  pngquant and TinyPNG output hits this constantly. Worth noting the first
  version of this fix's own comment claimed one warning *per image*; CPython
  dedupes by (message, category, module, lineno), so it is one line per run.
  The comment now says so.
- **torchvision.** transformers printed `CLIPImageProcessor requires
  torchvision (not installed); falling back to CLIPImageProcessorPil` and
  then returned that class regardless, verified, both paths construct the
  identical object. Asked for by name now. Deliberately unconditional
  rather than preferring the torchvision backend where it exists: the two
  resample differently, and vectors that depend on which optional package a
  machine happens to have are not comparable across machines.

### Windows launchers

- **`_pick-python.bat` now sees a `.venv`**, which `imgdedup.sh` already
  did. Setup offers the venv route whenever pip is missing, and that is not
  gated on platform, so on a Windows Python with broken pip it could
  install everything into a `.venv` every `.bat` then refused to look at,
  reporting those same packages missing while the fix sat on disk.
  Ordered *below* the `py` launcher, unlike Linux: a PEP 668 distro forces
  everything into the venv so it must win there, while on Windows `py` is
  the idiomatic entry point. Verified against real `cmd.exe`.
- **The doctor branches on platform too.** It was hard-coding the Linux
  order, which made its label "what the launchers use" false on Windows.

## v4.2.2 — 2026-08-08

**pip itself is now checked before anything tries to use it.** It is not
part of Python on most Linux distros, Arch splits it into `python-pip`,
Debian into `python3-pip`, so a base install genuinely has none, and
every command the toolkit printed would have died with `No module named
pip`, which reads like a broken toolkit rather than a missing system
package.

- **Setup reports pip and venv** beside the Python version, and stops with
  the distro's package name rather than letting the failure surface later.
  Where pip is missing but `venv` works, it offers the venv route instead:
  `ensurepip` carries a bundled pip wheel, so a fresh environment gets its
  own pip even where the system has none. That is exactly why Arch works.
- **The doctor reports pip per interpreter**, in the same `[ok]` / `[MISS]`
  style as everything else. An interpreter can be perfectly healthy and
  still have no way to install anything.
- **`requirements.txt` names both as prerequisites**, since they are what
  *runs* the rest of the file rather than anything in it.

Three defects found while verifying, each worth more than the feature:

- **A half-built venv is now removed.** `python -m venv` writes the
  interpreter and `pyvenv.cfg` *before* provisioning pip, so an abort left
  something that looked like a working environment and could install
  nothing. The launchers prefer a `.venv` beside them over any Python on
  PATH, so one failed setup would have captured every later run,
  including the setup meant to repair it. Only ever removes what that call
  created; a pre-existing `.venv` is never touched, and there is a test
  for both. `setup`'s launcher probe now requires `pip` as well, so a
  hand-made pip-less venv cannot trap it either.
- **The venv route is no longer recommended where it cannot be taken.**
  Debian 12 with `python3-pip` present but `python3-venv` absent is an
  ordinary state, and precisely the machine PEP 668 forces down that path.
  Setup recommended, and under `--yes` auto-selected, a route the
  machine could not follow. Note the split is narrower than usually told:
  the `venv` module is in the base `python3`; `python3-venv` adds only
  `ensurepip` and the wheels, so `python3 -m venv` imports fine and *then*
  fails.
- **openSUSE has no `python3-pip`.** The packages are version-flavoured
  (`python314-pip`). Every distro name here was checked against that
  distro's own package database rather than recalled, which is how this
  one was caught.

Also: the missing-pip explanation no longer tells a Windows user that
their situation is "normal on Linux", same symptom, three different
causes, and it now names the one that applies.

## v4.2.1 — 2026-08-07

**Installation was impossible on Arch, and the test suite could not see
the configuration it was breaking.** Both found by a tester on a real
machine rather than by anything here.

- **`setup` now works on distro-managed Python.** Arch, Debian 12+,
  Ubuntu 23.04+, Fedora 38+ and Homebrew mark their interpreter
  *externally managed* ([PEP 668](https://peps.python.org/pep-0668/)) and
  pip refuses to install into it. `pip_base()` was appending `--user` on
  exactly that path, on the assumption that `--user` is exempt. It is not, pip rejects it identically, and blocks `pip uninstall` too (verified
  against pip 26.2.1's own source, not from memory). Setup dead-ended
  with `pip exited 1` and no way forward.
  It now detects the marker and offers three routes, defaulting to the
  one that works: **a virtual environment beside the toolkit**, created
  and populated for you. `--break-system-packages` is offered but never
  taken silently. It is the thing the distro is actively preventing.
  Rather than guess package names, it quotes the marker's own `Error`
  text, so the advice is the distro's, and is right on distros this
  script has never heard of.
- **Every launcher now prefers that `.venv`.** Without this the fix would
  install into an environment no stage ever used.
- **`in_venv()` matches pip's own test.** The first version also accepted
  `$VIRTUAL_ENV`, which an activated venv exports even while the
  interpreter actually running is the system one. We would have believed
  ourselves exempt exactly where pip refuses.
- **A failed base install no longer reports success.** The return value of
  the first `pip install` was discarded, so a refusal fell through to
  `return 0` and the launcher printed "Setup finished" having installed
  nothing. That is *how* Arch failed silently.
- **The 17 printed `pip install --user ...` hints** across the four stage
  scripts were all wrong on those distros. They now route through one
  helper that knows the difference.
- **A `cv2` that imports and then fails** (numpy ABI mismatch, missing
  libGL) crashed `compute_nccs`, which caught only `ImportError` while
  the module-level guard caught `Exception`. Widened to match.

### Tests: the OpenCV-free path is now actually covered

The `absdiff_mean` recursion below shipped because **every test here runs
where OpenCV is installed**, so the fallback branch was unreachable, a
suite cannot cover a configuration it never enters. There are now 16
checks that take OpenCV away and compare against the real thing.

Two switches are needed and neither alone is enough: `_cv2 = None` reaches
`absdiff_mean` and `imdecode_rgb`, but `compute_nccs` imports `cv2`
*locally* and keeps scoring happily, only `sys.modules['cv2'] = None`
reaches it. A test setting just the first would have proved nothing about
the crop tier.

Validated by mutation, as everything else here is: reintroducing the
recursion produces 6 failures, swapping the Pillow fallback to BGR
produces 3, and making `compute_nccs` raise produces 1, with no
traceback in any case, because a check that raises is reported as a
failure rather than killing the run and hiding every check after it.

## v4.2f — 2026-08-07

**Faster and lighter, with the precision-affecting parts left off by
default.** Everything was measured before and after; nothing here is a
guess, and two promising ideas were *rejected* on the evidence.

Default (nothing to opt into, detection unchanged, recall still 20/20 with
embeddings, 15/20 without, zero false positives):

- **Orientation matching 4.4x faster**, the analyzer's single biggest cost
  at scale. It was resizing shape-changing rotations so it could compare
  them, but the collector thumbnails the *rotated* image, so a genuine
  rotated copy already has a transposed thumbnail and the orientation that
  matches it restores the original shape. Comparing a resized, distorted
  rotation is work that cannot succeed. Skipping those: 1846 -> 420 us per
  pair, **zero verdict changes** across thousands of measured pairs, and a
  real rotated copy still scores exactly 0.0000.
- **Thumbnail decoding ~2.6x faster** via `cv2.imdecode`, verified
  **pixel-identical** to Pillow across 240 JPEG and lossless-WebP
  thumbnails in both orientations, byte-for-byte, not merely close. Falls
  back to Pillow when OpenCV is absent.
- **Pixel scoring ~1.3x faster** using `cv2.absdiff` on uint8 instead of
  building float32 temporaries. Worth stating plainly: the values move by
  ~1e-6, and they move in the *more accurate* direction, absdiff's mean
  accumulates in float64 where the old path accumulated in float32. No tier
  verdict changed in measurement.
  **Fixed same day, after release:** this edit also replaced the
  OpenCV-free fallback with a call to the function itself, so Analyze died
  with `RecursionError` on any machine without OpenCV, a configuration
  `requirements.txt` explicitly calls optional. Nothing caught it because
  the self-test runs where OpenCV is installed, so the fallback branch was
  never entered. The numpy path is restored and now checked against
  `cv2.absdiff` on identical, random, off-by-one and full-range inputs
  (agreement to 1e-4); an AST sweep of every module confirmed no other
  function was left calling itself the same way.
- Luma comparison folded into one matmul and one mean (it was three
  multiply-adds per channel and two means).

Opt-in, because they change stored bytes or vectors:

- **`--fp16`** (Embed): float16 on the GPU, **2.9x faster**, 343 -> 999
  img/s measured on a batch of 64. Vectors shift: max pairwise-cosine change
  0.0006, enough to move a pair sitting exactly on the Tier A cosine floor
  into the review tier. The header records `"prec"`, and resuming a file
  built at the other precision now **stops** rather than silently mixing
  vectors, the same guard the model check has always had.
- **`--fast-thumbs`** (Collect): skips the lossless-WebP attempt, **~2.7x
  faster scanning** (35 ms -> 13 ms per image). Thumbnails become always-JPEG,
  so flat/UI content loses its smaller lossless copy and its stored pixels
  differ from a default run.

**Rejected on measurement**, and worth recording so nobody retries them:

- *Auto-gating the WebP attempt.* It costs 44x the JPEG encode and wins
  0/60 on photo and noise content, so a predictor looked obvious. Neither
  candidate works: JPEG size overlaps in both directions (WebP wins from
  818–4223 bytes and loses from 1660–4770), and colour-count fails outright
  because a smooth gradient has *every pixel unique* yet compresses 30x
  better losslessly (44 bytes vs 1478). Measuring the predictor also cost
  half a WebP encode. No cheap test predicts the winner, so the default
  behaviour stands and the speedup is offered as a flag instead.
- *Lower WebP effort.* Only 1.5x faster (20 -> 13 ms) and it **flipped the
  JPEG-vs-WebP winner** on 2 of 24 samples, which would change stored
  pixels. Not worth it.

## v4.2 — 2026-08-07

**AMD and Intel GPUs, and a setup helper that installs the right one.**

- **`_setup.py`, one guided installer, shared by every launcher.**
  `./imgdedup.sh setup`, `Check-Image-Tools.bat`, and each per-stage `.bat`
  all hand off to it rather than carrying their own install logic; the
  `.bat` side goes through `_offer-setup.bat` for the same reason. Code
  that *changes the user's machine* is the last place to let three
  launchers drift apart. It detects the GPU, asks which PyTorch build you
  want, prints the exact command and waits for a yes, never silent, and
  it installs `torch` only (never `torchvision`, which nothing here needs
  and a stale copy of which breaks transformers).
- **GPU detection without vendor toolchains.** `rocm-smi`/`nvidia-smi` only
  exist *after* a working install, which is precisely the case setup is
  fixing. It reads PCI vendor IDs instead, sysfs `/sys/class/drm/card*`
  on Linux, `Win32_VideoController` PNPDeviceID on Windows (`wmic` is
  deprecated). Same ID space both sides, so one vendor table serves both.
  Those tools are still used, but only to tell "card present" from
  "compute driver usable", a distinction the report now makes.
- **Fixed: the embedder told AMD users their GPU could never work.**
  `resolve_device` treated any build without `torch.version.cuda` as
  CPU-only and prescribed a CUDA wheel. But a ROCm build reports
  `torch.cuda.is_available() == True` (HIP reuses the `torch.cuda`
  namespace) and `torch.version.cuda` is **not** a reliable discriminator, PyTorch's own `collect_env.py` overrides it inside the HIP branch. Build
  detection now checks `torch.version.hip` first, and every fallback
  message names the vendor actually present. Intel XPU and Apple Metal are
  recognised too.
- **Index versions are discovered, not hardcoded.** The stable ROCm index
  moved 6.4 → 7.0 → 7.1 → 7.2 in a few releases, and CUDA is now `cu132`, the `cu128` this README had been repeating was already stale. Setup reads
  the live PEP-503 listing and sorts **numerically**: `rocm7.14` is newer
  than `rocm7.2`, which both string and float comparison get backwards.
  Pinned values remain only as an offline fallback.
- **AMD on Windows is explained instead of half-offered.** AMD ships
  ROCm-for-Windows only as full-ABI `cp312` wheels from `repo.radeon.com`;
  3.13/3.14 cannot load them, and no flag changes that. Setup detects the
  case and points at the fix that actually works, install Python 3.12
  alongside and aim *only* the Embed stage at it with `IMGDEDUP_PYTHON`,
  which the per-stage interpreter resolution already supports. `torch-directml`
  is documented as a dead end (maintenance mode, 2024, pins torch 2.4.1,
  also cp312-or-older, and not a drop-in `cuda` device).
- The doctor is fully platform-neutral now: GPU inventory for all three
  vendors with driver status, ROCm-aware verdict, POSIX-correct pip
  commands, and an offer to run setup when something is missing. The
  developer-machine venv fallback is gone from the launchers.

## v4.1 — 2026-08-07

**Analyze scales to tens of thousands of images.** A 36k library ran 40+
minutes with no end in sight. Profiled at that size, five causes fixed,
the 20/20 detection truth set re-checked after every change:

- **Thumbnails no longer all held in RAM** (1.24 GB at 36k, and a hard
  `MemoryError` past that). Preloaded when they fit a budget measured from
  actual free memory; decoded on demand with a bounded cache otherwise.
- **CLIP candidates bounded per image** (`--clip-neighbors`, default 48).
  A flat cosine-0.90 floor admitted a *fifth of all pairs* on a
  high-baseline library, 130M pairs at 36k. A duplicate is always among
  its original's nearest neighbours, so top-K finds the same pairs while
  the count stays linear. A binding cap is reported, never silent.
- **Expensive per-pair tests (luma, orientation) run last**, only on pairs
  every cheaper test rejected, each behind a coarse 8×8 screen with a wide
  3× margin. Measured: luma 1.65M → 546k pairs, orientation 1.65M → 235k.
- **Orientation sweep skipped when embeddings exist**: it is seven extra
  full O(n²) passes whose only job is discovering rotated pairs on pixels
  alone, which CLIP (rotation-insensitive) has already done. Still runs
  with `--no-embeddings`, where it is genuinely needed.
- **The all-pairs sweep is banded**: `mean|a-b| >= |mean(a)-mean(b)|`, so
  rows sorted by signature mean only need comparing within `cut`. Exact, `--self-test` proves set equality with brute force, including a pair
  placed deliberately just inside the band edge. 166s → 89s at 36k.
- Gram matrix in float32 with a widened bound (survivors re-checked
  exactly); the exact re-check no longer materialises ~800 MB of
  temporaries per chunk; every stage prints its elapsed time.

End to end on the 36k set: **18.7 min**, versus not finishing. That set is
deliberately adversarial (2.4M pairs survive to scoring); real libraries
are substantially faster.

**Release review** (adversarial pass over the final state; every finding
verified by reproduction before fixing):

- **Volumes without a Recycle Bin are refused on Windows.** On removable /
  FAT drives and network paths the shell delete call does not fail. It
  silently deletes PERMANENTLY and reports success, same family as the
  long-path case. The recycler now refuses UNC paths and queries the
  volume for a usable bin (`SHQueryRecycleBinW`) before touching anything.
- **Partial embedding coverage no longer disables rotation discovery for
  the uncovered images.** The v4.1 "skip the orientation sweep when
  embeddings exist" shortcut skipped it for *everyone*; images missing
  from the embeddings file (analyze accepts ≥50% coverage) had no path
  left that could discover their rotated copies. The sweep now runs for
  exactly the uncovered rows, using re-oriented signature grids (pure
  permutations, no decodes), so it costs |uncovered|×n, not n².
- **A filename containing a newline can no longer forge mark lines.**
  Written raw into the selection list, such a name splits across lines and
  everything after the newline parses as a fresh mark that can override
  another file's `X` or `.`. Control-character names now get a commented,
  non-editable entry (they stay in the manifest unmarked: still witnesses,
  never deletable via the list).
- The "cap is binding" note counted rows with *exactly* K qualifying
  neighbours; it now tests the (K+1)-th neighbour, so it fires only when
  something was actually dropped. `imgdedup.sh` help no longer truncates
  mid-sentence (the sed range now tracks the header's closing rule). The
  embedder docstring no longer claims an AI assistant consumes the
  embeddings; the analyzer does. The developer-machine venv path is gone
  from all four files that carried it, along with its fallback probes.
- Refuted by the same review, for the record: the ThumbStore preload was
  claimed to complete a doomed decode before falling back (it cancels),
  and the vendored-module splice was claimed fragile (it is anchored and
  the generated recycler is compile-verified in the suite).

## v4.0 — 2026-08-07

**Runs on Linux and macOS.** The Python stages were always portable; the
deletion stage existed only as PowerShell, so elsewhere the pipeline
stopped one step short of useful.

- **One recycler, every OS**: `Recycle-Duplicates.py` plus thin `.bat`/`.sh`
  launchers that only find a Python. Every safety rule lives in one place, the deciding argument, since duplicated launcher logic was a real v3 bug
  and v3.8 found a critical hole in the PowerShell survivor rule. The
  manifest is JSON, retiring the PowerShell quoting problem entirely.
  **Regenerate any `Recycle-Duplicates*.ps1` you still intend to run.**
- **Trash on every platform, never permanent deletion.** Windows:
  `SHFileOperationW` + `FOF_ALLOWUNDO` (Explorer's own call), with a
  correct `SHFILEOPSTRUCTW` declaration, the widely-copied one is wrong
  on 32-bit. Linux: the freedesktop.org Trash spec, per-volume trash
  dirs, `.trashinfo` with RFC 2396 byte-wise encoding, collisions won by
  `O_EXCL` (trashing six `IMG_1234.jpg` from six folders is this tool's
  normal case). macOS: `~/.Trash` ("Put Back" needs private metadata; said
  plainly rather than pretended). Cross-filesystem trashing is refused,
  not silently turned into a whole-file copy, glib refuses too.
- **`./imgdedup.sh collect|embed|analyze|doctor`**: one POSIX entry point
  with the same functional interpreter probing as the `.bat` fleet.
- **Fixed for Linux:** `--share`'s hardcoded `C:\Users\...` path would
  have silently created a directory *named* that on POSIX (now a
  per-platform data dir, `IMGDEDUP_SHARE_DIR` to override); inventories
  stored `sub\file.jpg` and could not move between OSes (now `/`,
  normalised on read); scans would have walked `~/.local/share/Trash`,
  `.Trash-*` and `lost+found`, offering deleted files back as duplicates.
- The doctor discovers interpreters per platform (`py` launcher on
  Windows; `python3.N`, `~/.local/bin`, Homebrew, `$VIRTUAL_ENV`
  elsewhere) and gives platform-correct advice.

Tested as far as this Windows machine allows: the freedesktop backend
against real files via `XDG_DATA_HOME` (24 checks, layout, header, date
format, encoding incl. non-ASCII and newlines, same-name collisions, stray
files never overwritten, symlink not target), generated `.sh` under a real
`sh`, the full pipeline through `imgdedup.sh`, and the 13-case recycler
safety suite with a verified Recycle-Bin round-trip. **Not verified:**
cross-filesystem trashing, desktop "Restore" integration,
undecodable-filename round-trips, those need a real Linux box.

## v3.10 — 2026-08-07

**One data-loss fix and a large precision gain**, both measured.

- **CRITICAL: long paths were deleted PERMANENTLY while reporting
  success.** At ≥260 resolved characters Windows' shell delete API
  destroys the file instead of recycling it, rc=0 either way (measured:
  259 recycles, 260 is gone). `\\?\` prefixes are rejected by the API and
  the 8.3 short-name trick is a no-op on modern Windows, so the script now
  **refuses** such files loudly, measuring the *expanded* path
  (`GetLongPathNameW`).
- **Recall 8/20 → 20/20** on a truth set of known same-picture
  transformations, no new false positives (unrelated pairs: mad ≥ 52.9;
  true duplicates: ≤ 3.2). Four causes: the CLIP veto silently discarded
  pixel-identical pairs (no branch matched, and CLIP is the weaker
  signal: an unrelated pair scored 0.982, above several real duplicates;
  such pairs now go to review); rotated/mirrored copies never became
  candidates (all eight orientations now swept; `--no-orient` opts out);
  grayscale copies missed (luma compared when colour rejects); gentle
  crops lost to scale-grid quantisation (0.9→1.0 jump; grid now finer).
  Everything routes to **Tier B (review)**, verified Tier A output
  byte-identical on a 3,050-image run.
- Cost at 3,050 images: 13.6s without orientation, 23.0s with. A cheaper
  luma gate was tried and **reverted**. It cost three truth-set cases and
  saved nothing. Without Embed the set scores 15/20 (CLIP is what
  nominates brightness/grayscale/crop pairs).

## v3.9 — 2026-08-07

**Review pass over v3.8, plus a dark report.** Every fix reproduced
against shipped code first.

- **CRITICAL: one filename could abort an entire scan.** v3.8's filename
  restore used `re.sub(..., repr(rel), ...)`. A string replacement is a
  regex *template*, and `repr()` of a non-printable (U+00A0 from a
  browser paste, soft hyphen, BOM) emits `\xNN`, which the template
  parser rejects. The error handler itself raised, truncating the scan
  with a footer claiming zero errors. Now a callable replacement, and the
  handler is wrapped so "never raises" is actually true.
- **Aspect-changing crops were still invisible**: v3.8 fixed only the
  exact-area tie, but thumbnails are capped on the long side, so a
  square crop of a 16:9 photo gets the *larger* thumbnail and the
  original was searched inside its own crop. Both directions always tried
  now; measured 0.406 → 0.963 on a real crop (gate 0.92). Strictly
  additive over 106 verified pairs.
- The cross-cluster refusal's explanatory branch was dead code (iterated
  the already-filtered list), the blocking file is now named. The
  embedder recorded the first path instead of the path actually read when
  twin fallback engaged. An explicit `--mirror-dir` beside the scan root
  silently copied nothing. `errors='replace'` narrowed to stdout only.
- **The last "appears nowhere" case**: a crop group reduced below two
  members by Tier A's drops was discarded whole, hiding any file whose
  only relation was to those drops. The drops' Tier A keeper now stands
  in (same pixels), nothing pre-marked; moved into `build_tier_b()` so
  `--self-test` proves all three cases.
- **The report is dark-themed**: read next to pictures, the thumbnails
  should be the brightest thing on screen. Same colour language.

## v3.8 — 2026-08-07

**Bug-audit pass.** Verified by a recycle-script harness, re-analysis of a
real 5,011-image scan, and new self-test cases.

- **CRITICAL: the Recycle script could delete a file its own safety rule
  had just refused.** A file shared by two clusters produced a deletion
  plan entry in both, at worst bypassing a home cluster's refusal through
  the reference row and recycling the last intact copy. Latent since v3.5.
  X-selection now requires the cluster to own the row; references still
  count as witnesses.
- Crop detection was direction-blind for same-size thumbnails (the
  equal-area tie made container choice arbitrary, filename order decided
  whether a crop was found). Equal-area pairs now try both directions.
- Tier B groups with no suggested deletions were silently discarded, including files with no other cluster, which then appeared nowhere.
  Now emitted as informational clusters, nothing pre-marked.
- The analyzer allocated a full n×n CLIP matrix (~10 GB at 50k images);
  now computed per row block, byte-identical output.
- The doctor dropped the `*`-marked DEFAULT Python from `py -0p` output.
  Ctrl+C could hang the embedder mid-decode (untimed future waits).
  The embedder errored on a missing file while a byte-identical twin sat
  on disk (now tries every known path per sha). Collector errors said
  `<_io.BytesIO object at 0x...>` instead of the filename. Console output
  survives redirection under a legacy codepage.

## v3.7 — 2026-08-06

**Speed pass over all three stages, same results, proved.** Inventory
records/thumbnails byte-identical, analyzer list/report byte-identical on
identical inputs, embedding cosines 1.0000 (two deliberate exceptions).

- **Collect ~5.6× faster** (240 full-HD JPEGs: 11.4s → 2.0s): thread pool,
  one disk read per file, deterministic output order, WebP effort 75.
- **Embed ~3.2× more GPU throughput** (19 → 60 img/s): threaded decode
  ahead of the model, JPEG draft decode (vector effect ≤ 0.00003 cosine),
  `inference_mode`, pinned transfers, GPU batch 64. A poisoned batch is
  retried one image at a time.
- **Analyze ~2.8× faster at 3,050 images**: BLAS signature sweep with a
  provably lossless bound (self-test asserts set equality), uint8 thumbs,
  threaded scoring, per-image grayscale/template caches.
- **Detection fixes:** a sha missing from the embeddings file read as
  cosine 0.0 and silently blocked every tier, even byte-identical copies
  (missing now means "judge by pixels"; SHA-equal files force-clustered).
  The embedder ignored EXIF orientation while thumbnails corrected it, so
  the CLIP veto blocked genuinely identical rotated pairs (header records
  `"pre": "exif"`). The embedder never registered pillow-heif (HEICs
  failed to embed); failed embeds were never retried; `--resume` could
  reuse wrong-size thumbnails and preferred the *oldest* inventory.
- **Safety/robustness:** versioned recycler names (a second analysis
  can't rebind an edited list); `[brackets]` in paths no longer break
  discovery; `.part` in a folder name no longer truncates stems; orphaned
  `.partN` never overwritten; aborted scans record `done: false`; the
  list parser strips only the trailing info block (`photo  [final].jpg`
  stays matchable); drive-root drag-and-drop fixed; systemic embed
  failures abort loudly after 8 in a row; duplicate error records written
  once; Python gate raised to 3.9 (the stale 3.8 gate and an `--out`
  truncation hazard were caught by this release's own review).

## v3.6 — 2026-08-06

- **Cluster numbers in the report**, matching the list exactly, with
  anchor links. Report and list generate from the same emission plan so
  numbering cannot drift. Files editable elsewhere show as grey
  `IN CLUSTER N` tiles instead of being invisible.

## v3.5 — 2026-08-06

- **Fixed: one file could get an editable line in two clusters**, and the
  lines could disagree, the Recycle script keys marks by filename, last
  line wins, which turned one real cluster's `.`+`X` into "every copy is
  marked X". First cluster to claim a file now owns its line (Tier A
  first); others show a comment. A new `check_emission` invariant refuses
  double lines; refusals name the cluster where the file is editable.

## v3.4 — 2026-08-06

- **Survives a stale torchvision after a torch reinstall** ("DLL load
  failed" from `_C.pyd` linked against a replaced torch). The embedder
  hides a present-but-unloadable torchvision, transformers then uses its
  Pillow path, same vectors, and prints both cleanup options. Nothing in
  this toolkit needs torchvision; it is probed only because a broken one
  takes transformers down. The old error blamed the wrong causes.

## v3.3 — 2026-08-06

- **Keeper choice is yours to edit.** Every cluster member is an editable
  line (the old `#  KEEP` comment made an `X` on the keeper a silent
  no-op). The Recycle script enforces the surviving-witness rule per
  cluster; an all-`X` cluster is refused. Verified against five scenarios.

## v3.2 — 2026-08-05

- **The GPU actually gets used, and silence about it is gone.** The
  launcher probes for a CUDA-capable Python first; the embedder explains
  any CPU fallback (CPU-only wheel vs driver), checks `nvidia-smi`, and
  prints the exact reinstall command; `--device` gives manual control.

## v3.1 — 2026-08-05

- **Sharing is opt-in** (`--share` / `--mirror-dir`); by default every
  stage is fully local and says so.

## v3 — 2026-08-05

**New: `analyze-inventory.py`**, the duplicate analysis is a tested
script, not logic re-derived per run.

- **Keeper/candidate collision fixed**: crop relationships chain, and
  Tier B built from raw pairs could mark one file KEEP in one entry and
  delete-candidate in another (three real files hit this). Tier B is
  clustered before keeper election; four invariants asserted before
  anything is written; violation aborts. `--self-test` added, every
  check mutation-tested.
- Clean folders get only the report, no empty-manifest deletion script;
  stale outputs are named for manual removal.
- **Launcher fleet drift fixed**: three launchers with three different
  interpreter orders became one shared `_pick-python.bat` with functional
  probes. The doctor no longer drops interpreters with spaces in their
  paths. Footer/record key collision fixed (schema `img-inv/3`).
- Embedder output named after its inventory; model/width mismatch stops
  instead of silently mixing vector spaces.

## v2 — 2026-08-05

**New: CLIP semantic stage and doctor.** v2 collector: resume, `.partN`
splitting, adaptive-lossless 128px thumbnails, `qsum`, PNG AI-parameter
capture, HEIC/AVIF awareness, mirror folder.

- **Hollow-venv false positive fixed**: a gutted install still imports as
  an empty namespace package, so presence probes lied. All probes became
  functional; the doctor reports `[EMPTY]`.
- transformers 4.x/5.x `get_image_features` incompatibility handled.
- cu128 (not cu121) guidance for torch on Python 3.14.

## v1 — 2026-08-05

First release: SHA-256 + 96px thumbnails collector. Proved on a real
4,854-image folder (2.95 GB in 66 s, zero errors); that scan's analysis
set the calibration baselines the analyzer still uses.
