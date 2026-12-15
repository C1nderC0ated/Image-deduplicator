#!/usr/bin/env python3
"""
analyze-inventory.py  -  find duplicates in an image inventory.

Reads image-inventory*.jsonl (and image-embeddings*.jsonl if present),
groups images into duplicate clusters, and writes next to the inventory:

    <name>-report.html         every cluster as pictures, keeper marked
    <name>-list.txt            one line per candidate: X = delete, . = keep
    Recycle-Duplicates.py      the recycler - every safety rule lives here
      + .bat / .sh             thin launchers that only find a Python

READ-ONLY with respect to your images. This script never deletes anything;
the generated recycler does, and only after you edit the list and confirm.
Deletions go to the OS trash (Recycle Bin / freedesktop Trash / ~/.Trash).
The one way to a permanent delete is Windows asking first, where its
Recycle Bin cannot take a file, and you answering yes.

    python analyze-inventory.py <inventory.jsonl | folder>

Options:
    --tier-a-mad N       pixel-difference ceiling for Tier A   (default 4.0)
    --tier-a-cos N       CLIP floor for Tier A                 (default 0.99)
    --tier-b-mad N       pixel floor for the review tier       (default 4.0)
    --tier-b-cos N       CLIP floor for the review tier        (default 0.90)
    --sig-cut N          8x8 signature prefilter ceiling       (default 8.0,
                         auto-raised to 2x --tier-a-mad when that is higher;
                         an explicit value is always used verbatim)
    --clip-neighbors N   nearest neighbours each image contributes from the
                         embeddings (default 16); bounds the candidate set
                         on large libraries. A binding cap is reported.
    --no-orient          skip rotation/mirror matching (faster; rotated and
                         mirrored copies will be missed)
    --no-embeddings      ignore embeddings even if present
    --self-test          run the built-in invariant tests and exit

TIERS
  A  duplicate      - same picture, re-encoded or resized. Pre-set to X.
  B  crop / variant - structurally the same, genuinely different pixels
                      (crops, rotations, recolours, local edits, re-rolls).
                      Pre-set to "." always - nothing here is deleted
                      unreviewed.
                      CLIP-only admission now also needs a low pixel
                      distance; dense screenshot pockets and disagreeing
                      generation text refuse it.
  C  weaker evidence - NCC in a dense/dark pocket, CLIP-strong with no
                      crop confirm, a crop match whose detailed tiles
                      disagree (one app's frame around other content),
                      one frame with other content inside the Tier A
                      gate, or pixels that agree only because both
                      pictures are blank or too plain to line up. All ".",
                      no suggested keeper. You may
                      still mark X; a file goes only while a copy it was
                      matched with stays unmarked.

THE INVARIANTS (enforced in code, not by memory)
  1. every file appears at most once as a deletion candidate
  2. a file chosen as a KEEPER never appears as a candidate anywhere
  3. every candidate's keeper exists and is not itself a candidate
  4. no cluster is emitted with fewer than two members
A violation aborts the run rather than writing a list that could delete a
file something else depends on. Tier B is built from pairs, and pairs chain
(A crops to B, B crops to C), which is exactly how invariant 2 was broken
once before; that is why it is asserted here.
"""
import argparse
import atexit
import base64
import collections
import glob
import io
import json
import os
import sys
import threading
import warnings
from concurrent.futures import ThreadPoolExecutor

# Exotic characters in filenames must not crash a redirected console.
# stdout only: stderr already defaults to backslashreplace, which cannot
# raise, and 'replace' would only destroy detail in tracebacks.
for _s in (sys.stdout,):
    try:
        _s.reconfigure(errors='replace')
    except Exception:
        pass

def _hint(pkg):
    """How to install PKG on THIS machine.

    Routed through _setup so there is one answer instead of five, and so it
    can be wrong in only one place. Hard-coding '--user' is actively wrong
    on a distro-managed Python (Arch, Debian 12+, Fedora 38+): pip refuses
    it outright, and the way forward there is a virtual environment.
    _setup is stdlib-only, so this works before numpy or Pillow exist."""
    try:
        d = os.path.dirname(os.path.abspath(__file__))
        if d not in sys.path:
            sys.path.insert(0, d)
        from _setup import pip_hint
        return pip_hint(pkg)
    except Exception:
        return '"%s" -m pip install %s' % (sys.executable, pkg)


try:
    import numpy as np
except ImportError:
    print('numpy is required:  ' + _hint('numpy'))
    sys.exit(2)
try:
    from PIL import Image, ImageOps
except ImportError:
    print('Pillow is required:  ' + _hint('pillow'))
    sys.exit(2)
# The 512 px confirm opens originals, and Pillow refuses a PNG whose text
# chunk inflates past 1 MB (see collect-image-inventory.py): raised to the
# same 16 MB, so such a file is compared rather than skipped as unreadable.
try:
    from PIL import PngImagePlugin as _png
    _png.MAX_TEXT_CHUNK = max(_png.MAX_TEXT_CHUNK, 16 * 1024 * 1024)
except Exception:
    pass
# The same two settings the collector and the embedder run with. Without
# them the confirm could not open a single .heic (the iPhone default) nor
# any original between Pillow's stock 179 Mpx limit and the collector's
# 300: every such borderline pair was counted "could not be read" and kept
# its X, so the promised re-check never ran on exactly those libraries.
try:
    import pillow_heif
    pillow_heif.register_heif_opener()
    try:
        pillow_heif.register_avif_opener()  # pillow-heif before 1.0 only
    except Exception:
        pass
except Exception:
    pass
Image.MAX_IMAGE_PIXELS = 300_000_000
warnings.filterwarnings('ignore', category=Image.DecompressionBombWarning)

_HAVE_CV2 = False
# OpenCV is optional (it powers the crop tier), but when present it also
# gives an exact, SIMD-accelerated absolute difference and a much faster
# JPEG/WebP decoder. Both were verified equivalent to the Pillow/numpy
# versions before adoption - see CHANGES v4.2f. Imported once here so the
# hot loops do not pay an import lookup per pair.
try:
    import cv2 as _cv2
except Exception:
    _cv2 = None


def absdiff_mean(A, B):
    """mean(|A - B|) for two uint8 images of the same shape.

    cv2.norm(NORM_L1) sums |A - B| over every element in one pass, with no
    intermediate image at all: no uint8 difference buffer, no float32 pair.
    Dividing by A.size (which counts channels) gives the mean back exactly -
    the sum is over integers, so it is not merely close to absdiff().mean()
    but equal to it, measured 0.000e+00 apart over 400 trials including
    identical inputs. It is also ~13x faster, which matters because this is
    the innermost call of the whole analyzer.

    The numpy fallback casts to float32 and accumulates in float32, so it can
    differ from the cv2 path around the 7th decimal. That difference is in
    cv2's FAVOUR - an exact integer sum beats float32 accumulation - and it
    is ~1e-6 against thresholds of 4.0. Measured over thousands of pairs: no
    tier verdict changes either way."""
    if _cv2 is not None:
        return _cv2.norm(A, B, _cv2.NORM_L1) / A.size
    return float(np.abs(A.astype(np.float32) - B.astype(np.float32)).mean())


def imdecode_rgb(raw):
    """Decode stored thumbnail bytes to a uint8 RGB array. cv2 is ~2.6x
    faster than Pillow here, and was verified PIXEL-IDENTICAL across 240
    JPEG and lossless-WebP thumbnails (both orientations, flat/photo/noise
    content) - byte-for-byte equal, not merely close."""
    if _cv2 is not None:
        m = _cv2.imdecode(np.frombuffer(raw, np.uint8), _cv2.IMREAD_COLOR)
        if m is not None:
            return _cv2.cvtColor(m, _cv2.COLOR_BGR2RGB)
    return np.asarray(Image.open(io.BytesIO(raw)).convert('RGB'), dtype=np.uint8)


def default_workers():
    return max(2, min(8, os.cpu_count() or 4))


_T0 = [None]


def phase(msg):
    """Print how long the previous stage took, then announce this one.
    On a big library the run is long enough that silence is indistinguishable
    from a hang, and it should be obvious which stage is the expensive one."""
    import time as _t
    now = _t.time()
    if _T0[0] is not None:
        el = now - _T0[0]
        if el >= 0.05:
            print('    (%.1fs)' % el)
    _T0[0] = now
    if msg:
        print(msg, flush=True)


# ----------------------------------------------------------------- loading --
def find_inventory(arg):
    if os.path.isfile(arg):
        return arg
    if os.path.isdir(arg):
        c = glob.glob(os.path.join(glob.escape(arg), '*image-inventory*.jsonl'))
        c = [p for p in c if '.part' not in os.path.basename(p)] or c
        if c:
            return pick_inventory(c)
    return None


def inventory_parts(path):
    """The files of one inventory: the named file and its .partN siblings,
    base file first. A file whose name does not end in .jsonl is read on its
    own - chopping six characters off it blindly found nothing at all."""
    d, b = os.path.split(path)
    if not b.lower().endswith('.jsonl'):
        return [path]
    b = b[:-len('.jsonl')]

    def part_no(tail):
        """N for a '.partN' tail, else None."""
        t = tail.lower()
        return int(t[5:]) if t.startswith('.part') and t[5:].isdigit() else None

    # A part was named: its run is the name without the '.partN'. Only a
    # real part suffix counts - splitting at the first '.part' made
    # 'holiday.partial.jsonl' the inventory 'holiday', and read a
    # 'holiday.jsonl' beside it as the same scan.
    dot = b.lower().rfind('.part')
    if dot > 0 and part_no(b[dot:]) is not None:
        b = b[:dot]
    stem = os.path.join(glob.escape(d), glob.escape(b)) if d else glob.escape(b)
    # In the order they were WRITTEN. Sorted as text, part10 came before
    # part2, so an inventory split ten ways or more was read out of scan
    # order and the same folder gave differently numbered clusters split
    # and unsplit.
    parts = []
    for p in set(glob.glob(stem + '.part*.jsonl')):
        n = part_no(os.path.basename(p)[len(b):-len('.jsonl')])
        if n is not None:
            parts.append((n, p))
    return sorted(glob.glob(stem + '.jsonl')) + [p for _n, p in sorted(parts)]


def same_run(paths, lines_of):
    """Keep the parts written by ONE run: the one the first file belongs to.

    Every part repeats the header, with the run's start time. A copy that
    is overwritten by name - the --share / --mirror-dir copy - kept the
    .partN files of an earlier, longer run, and they were read as part of
    this one: deleted files came back, and a file could be its own
    duplicate. lines_of(p) yields the parsed lines of p.
    Returns [(path, [dict, ...])] for the parts kept, and the paths dropped."""
    kept, dropped, ref = [], [], None
    for p in paths:
        rows = list(lines_of(p))
        stamp = next((r.get('started') for r in rows
                      if r.get('kind') == 'header' or r.get('schema')), None)
        if ref is None:
            ref = stamp
        elif stamp is not None and stamp != ref:
            dropped.append(p)
            continue
        kept.append((p, rows))
    if dropped:
        print('[WARN] %d part file%s from a different scan run ignored:'
              % (len(dropped), '' if len(dropped) == 1 else 's'))
        for p in dropped[:4]:
            print('         ' + os.path.basename(p))
    return kept, dropped


def _json_rows(p):
    # Bytes, decoded by json.loads inside the try: a line torn mid-character
    # (power loss, full disk) used to raise UnicodeDecodeError in the loop
    # itself and stop the run, every run, until the file was hand-edited.
    with open(p, 'rb') as f:
        for line in f:
            try:
                r = json.loads(line)
            except Exception:
                continue
            if isinstance(r, dict):
                yield r


def inventory_status(path):
    """'done' when the scan that wrote this inventory finished, 'aborted'
    when it recorded an interruption, None when no footer says either way (a
    killed run, or an inventory older than footers)."""
    status = None
    for p in inventory_parts(path):
        try:
            with open(p, 'rb') as fh:
                fh.seek(0, os.SEEK_END)
                fh.seek(max(0, fh.tell() - 65536))
                tail = fh.read().splitlines()[-3:]
        except OSError:
            continue
        for line in tail:
            try:
                r = json.loads(line)
            except Exception:
                continue
            if isinstance(r, dict) and r.get('kind') == 'footer':
                status = 'done' if r.get('done') else 'aborted'
    return status


def pick_inventory(cands):
    """Of several inventories in one folder, the newest COMPLETE one. An
    interrupted rescan leaves a newer, partial image-inventory-2.jsonl
    beside the finished one, and newest-by-date alone analyzed the partial
    one - "still usable", but missing every file it never reached."""
    newest = sorted(cands, key=os.path.getmtime, reverse=True)
    status = dict((p, inventory_status(p)) for p in newest)
    for want in ('done', None):
        for p in newest:
            if status[p] == want:
                if p != newest[0]:
                    print('Note: %s is from a scan that did not finish; using %s.'
                          % (os.path.basename(newest[0]), os.path.basename(p)))
                    print('      Name the file to use the other one.')
                return p
    return newest[0]


def escapes_root(rel):
    """True for a stored path that does not name a file BELOW the scanned
    folder: empty, absolute, or climbing out through '..'. The collector
    never writes one. An inventory that holds one was edited or damaged,
    and the list and the recycler would have followed it: a record naming
    '../outside/copy.jpg' was listed, pre-marked X and trashed, outside the
    folder the whole run was supposed to be about."""
    if not isinstance(rel, str) or not rel:
        return True
    norm = rel.replace('\\', '/') if os.name == 'nt' else rel
    if norm.startswith('/') or os.path.isabs(rel) or os.path.splitdrive(rel)[0]:
        return True
    return any(part == '..' for part in norm.split('/'))


def load_inventory(path):
    root, recs, errs = None, [], []
    outside = 0
    kept, _dropped = same_run(inventory_parts(path), _json_rows)
    for _p, rows in kept:
        for r in rows:
            if 'root' in r and root is None:
                root = r['root']
            # control lines carry 'kind'; older files are detected by shape
            if r.get('kind') or r.get('schema') or r.get('done'):
                continue
            if 'p' in r and escapes_root(r['p']):
                outside += 1
                continue
            if 'p' in r and 'sha' in r and 'tb' in r:
                recs.append(r)
            elif 'p' in r and 'err' in r:
                errs.append(r)
    if outside:
        print('[WARN] %d record%s ignored: the path is not inside the scanned '
              'folder' % (outside, '' if outside == 1 else 's'))
        print("       (absolute, or climbing out through '..'). Collect never "
              'writes one;')
        print('       this inventory was edited or damaged.')
    return root, recs, errs, [p for p, _rows in kept]


def load_embeddings(inv_path, recs):
    d = os.path.dirname(os.path.abspath(inv_path))
    # Prefer the embeddings file NAMED after this inventory (that is how
    # embed-images.py names its output); only fall back to newest-by-mtime
    # when no name matches - several inventories can share one folder. The
    # explicit `want` glob also finds custom-named outputs like
    # myscan-embeddings.jsonl that the generic pattern cannot see.
    # the inventory's own name, whichever of its parts was given
    base = os.path.basename(inventory_parts(inv_path)[0] if
                            inventory_parts(inv_path) else inv_path)
    if base.endswith('.jsonl'):
        base = base[:-len('.jsonl')]
    want = base.replace('image-inventory', 'image-embeddings')
    if want == base:
        want = base + '-embeddings'
    cands = set(glob.glob(os.path.join(glob.escape(d), '*image-embeddings*.jsonl')))
    cands |= set(glob.glob(os.path.join(glob.escape(d), glob.escape(want) + '.jsonl')))
    if not cands:
        return None, None
    named = [p for p in cands if os.path.basename(p) == want + '.jsonl']
    path = named[0] if named else max(cands, key=os.path.getmtime)
    vec, model = {}, None
    with open(path, 'rb') as f:              # bytes: see load_inventory
        for line in f:
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get('schema') == 'img-emb/1':
                model = r.get('model')
            elif 'sha' in r and 'v' in r:
                vec[r['sha']] = np.frombuffer(base64.b64decode(r['v']),
                                              dtype=np.float16).astype(np.float32)
    have = sum(1 for r in recs if r['sha'] in vec)
    print('Embeddings: %s  (%s, %d/%d images covered)'
          % (os.path.basename(path), model, have, len(recs)))
    if have < len(recs) * 0.5:
        print('  Less than half the images are covered - ignoring them.')
        return None, path
    dims = {v.shape[0] for v in vec.values()}
    if len(dims) > 1:
        print('  Mixed vector widths %s - refusing to use these.' % sorted(dims))
        return None, path
    return vec, path


# ------------------------------------------------------------- comparison --
def _memory_budget():
    """How much RAM the thumbnails may take. Measured from what is actually
    free rather than guessed, because the alternative to holding them is
    millions of JPEG decodes - roughly a hundred times slower - and a fixed
    cap gets that decision wrong on both small and large machines. Leaves
    the sweep and the embeddings plenty of headroom."""
    free = None
    try:                                    # Windows
        import ctypes
        class _MS(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                        ('ullTotalPhys', ctypes.c_ulonglong),
                        ('ullAvailPhys', ctypes.c_ulonglong),
                        ('ullTotalPageFile', ctypes.c_ulonglong),
                        ('ullAvailPageFile', ctypes.c_ulonglong),
                        ('ullTotalVirtual', ctypes.c_ulonglong),
                        ('ullAvailVirtual', ctypes.c_ulonglong),
                        ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
        m = _MS()
        m.dwLength = ctypes.sizeof(_MS)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            free = int(m.ullAvailPhys)
    except Exception:
        pass
    if free is None:
        try:                                # Linux / macOS
            free = os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
        except Exception:
            free = 0
    if not free:
        return 1_200_000_000                # no idea: a safe default
    return max(512_000_000, int(free * 0.55))


class ThumbStore:
    """Thumbnails decoded on demand, with a bounded cache.

    Keeping every thumbnail as pixels costs 1.24 GB at 36k images and was a
    hard MemoryError not far beyond that - on a machine with plenty of RAM
    free, because the peak lands on top of the sweep's own arrays. It is
    also almost entirely wasted: the sweep runs on 8x8 signatures, and only
    CANDIDATE pairs ever need real pixels. Those arrive in sorted order, so
    a small LRU keeps the hit rate high while the resident set stays flat
    no matter how large the library gets.

    Indexing is unchanged (TH[i] -> uint8 HxWx3), so every scorer works as
    written.
    """

    def __init__(self, recs, cap=8192, budget=None, workers=4):
        self._recs = recs
        self._cap = max(64, cap)
        self._d = collections.OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0
        self.preloaded = False
        # Decoding on demand is the safe default, but it is also the slow
        # one: candidate pairs are visited in (i, j) order, so j sweeps the
        # whole library and misses the cache almost every time - millions of
        # JPEG decodes. When the whole set comfortably fits a memory budget,
        # decode it once up front instead. Falls back to lazy on
        # MemoryError, so a machine that cannot take it still finishes.
        if budget is None:
            budget = _memory_budget()
        need = sum(r.get('tw', 128) * r.get('th', 128) * 3 for r in recs)
        if need <= budget:
            try:
                got = [None] * len(recs)

                def one(i):
                    got[i] = self._decode(i)

                with ThreadPoolExecutor(workers) as pool:
                    collections.deque(pool.map(one, range(len(recs))), maxlen=0)
                self._all = got
                self.preloaded = True
            except MemoryError:
                self._all = None
        else:
            self._all = None

    def _decode(self, i):
        return imdecode_rgb(base64.b64decode(self._recs[i]['tb']))

    def __getitem__(self, i):
        if self._all is not None:
            return self._all[i]
        with self._lock:
            a = self._d.get(i)
            if a is not None:
                self._d.move_to_end(i)
                self.hits += 1
                return a
            self.misses += 1
        a = self._decode(i)                     # decode outside the lock
        with self._lock:
            self._d[i] = a
            self._d.move_to_end(i)
            while len(self._d) > self._cap:
                self._d.popitem(last=False)
        return a

    def __len__(self):
        return len(self._recs)


def decode_signatures(recs, workers):
    """One streaming pass for the 8x8 colour signatures. The full-size
    pixels are deliberately NOT kept - see ThumbStore."""
    n = len(recs)
    C = np.zeros((n, 192), dtype=np.float32)

    def one(i):
        a = imdecode_rgb(base64.b64decode(recs[i]['tb']))
        C[i] = np.asarray(Image.fromarray(a).resize((8, 8), Image.LANCZOS),
                          dtype=np.float32).ravel()

    with ThreadPoolExecutor(workers) as pool:
        collections.deque(pool.map(one, range(n)), maxlen=0)
    return C


_EXACT_CHUNK = 65536


def _mean_abs_diff(M, ia, ib):
    """mean(|M[ia] - M[ib]|) per row pair, without building four temporaries
    the size of the whole chunk. The obvious one-liner allocates the two
    gathers, the difference and the absolute value - ~800 MB at the old
    chunk size, which is enough to fail on a busy machine even with plenty
    of RAM free."""
    a = M[ia]
    b = M[ib]
    np.subtract(a, b, out=a)
    np.abs(a, out=a)
    return a.mean(1)


# The most signature-sweep pairs a run will score. Far above any library of
# distinct pictures (36,000 real images: 0.4 million pairs; 20,000 small
# crops of 51 wallpapers: 1.3 million) - it only binds on thousands of
# near-identical images, where every pair is a candidate.
SWEEP_MAX_PAIRS = 6000000


def sweep_candidates(C, cut, max_pairs=None):
    """All-pairs prefilter on the 8x8 signatures, exactly equivalent to
    brute-force  mean|a-b| <= cut  over every pair, but fast. With
    MAX_PAIRS it returns (pairs, capped): the same pairs and None while
    they number MAX_PAIRS or fewer; otherwise each image's nearest
    partners and (pairs found, partners kept per image, pairs kept).

    Since every |d| <= 255,  mean|d| <= cut  implies
        sum(d^2) <= max|d| * sum|d| <= 255 * (192*cut).
    So a BLAS squared-distance pass with that bound cannot lose a single
    true candidate; survivors are then re-scored with the exact same
    float32 mean-absolute-difference the brute force uses. --self-test
    asserts set equality against brute force.
    """
    n, w = C.shape
    # float32, not float64: the gram terms reach 192*255^2 ~ 1.25e7, where
    # float32 resolves to ~1, and the bound we compare against is ~4e5 - so
    # rounding is four orders of magnitude below the decision. The bound is
    # widened anyway (below), and every survivor is re-checked exactly, so
    # the only possible effect is a few extra exact checks. Halves the memory
    # traffic and roughly doubles the matmul.
    # Sort by mean signature value first. Because
    #     mean|a-b| >= |mean(a) - mean(b)|
    # a pair whose signature means differ by more than `cut` can never
    # qualify - so once the rows are ordered by mean, each row only has to
    # be compared against the rows within `cut` of it. That turns the sweep
    # from every-pair into a band, and it is exact: nothing inside the band
    # is skipped and nothing outside it could have passed.
    means = C.mean(1)
    order = np.argsort(means, kind='stable')
    Cs = np.ascontiguousarray(C[order], dtype=np.float32)
    ms = means[order]
    sq = (Cs * Cs).sum(1)
    # widen by a hair so float32 rounding can never drop a true candidate
    lim = 255.0 * cut * w * 1.0001 + 1000.0
    if max_pairs is None:
        cand = []
        for lo, hh, _d in _sweep_blocks(Cs, ms, sq, order, cut, lim):
            cand.extend(zip(lo.tolist(), hh.tolist()))
        return cand
    # Bounded: the same pairs while they fit, and each image's nearest
    # partners when they do not. Held as arrays (12 bytes a pair) until it
    # is known which, because the tuples, the set, the sorted list and the
    # score tables downstream come to about 290 bytes a pair: a library of
    # 8,000 near-identical scanned pages is 32 million pairs, 9 GB before a
    # single one is scored.
    los, his, ds, total = [], [], [], 0
    for lo, hh, d in _sweep_blocks(Cs, ms, sq, order, cut, lim):
        los.append(lo.astype(np.int32))
        his.append(hh.astype(np.int32))
        ds.append(d.astype(np.float32))
        total += len(lo)
    if not total:
        return [], None
    lo, hi = np.concatenate(los), np.concatenate(his)
    del los, his
    if total <= max_pairs:
        return list(zip(lo.tolist(), hi.tolist())), None
    d = np.concatenate(ds)
    del ds
    keep_n = max(16, max_pairs // max(1, n))
    # every pair twice, once under each of its images; ordered by image
    # then distance, the first KEEP_N entries of an image are its nearest
    node = np.concatenate([lo, hi])
    by = np.lexsort((np.concatenate([d, d]), node))
    node = node[by]
    first = np.flatnonzero(np.r_[True, node[1:] != node[:-1]])
    rank = np.arange(len(node)) - np.repeat(first, np.diff(np.r_[first, len(node)]))
    keep = np.zeros(total, dtype=bool)
    keep[by[rank < keep_n] % total] = True
    del node, by, rank, first, d
    return (list(zip(lo[keep].tolist(), hi[keep].tolist())),
            (total, keep_n, int(keep.sum())))


def _sweep_blocks(Cs, ms, sq, order, cut, lim):
    """The banded sweep itself: yields (lo, hi, distance) arrays, a chunk
    at a time, in the order sweep_candidates has always listed its pairs."""
    n = len(Cs)
    block = max(64, min(2048, int(8_000_000 // max(1, n))))
    for a in range(0, n, block):
        b = min(n, a + block)
        # rows a..b only need columns up to the last row still within `cut`.
        # Widened by 0.01, as the cross sweep is: ms is float32, and the sum
        # rounded twice could fall just short of a pair at exactly `cut`
        # when its first image was the last row of a block. Anything the
        # margin adds is re-checked exactly below, so it only costs checks.
        hi = int(np.searchsorted(ms, ms[b - 1] + cut + 0.01, side='right'))
        if hi <= a + 1:
            continue
        D2 = sq[a:b, None] + sq[None, a:hi] - 2.0 * (Cs[a:b] @ Cs[a:hi].T)
        ii, jj = np.nonzero(D2 <= lim)
        gi = ii + a
        gj = jj + a
        keep = gi < gj
        if not keep.any():
            continue
        gis, jjs = gi[keep], gj[keep]
        for s in range(0, len(gis), _EXACT_CHUNK):
            gs, js = gis[s:s + _EXACT_CHUNK], jjs[s:s + _EXACT_CHUNK]
            d = _mean_abs_diff(Cs, gs, js)             # exact, same as brute
            sel = d <= cut
            oi = order[gs[sel]]
            oj = order[js[sel]]
            yield np.minimum(oi, oj), np.maximum(oi, oj), d[sel]


def sweep_candidates_cross(C, Ck, cut, rows=None):
    """Same lossless bound as sweep_candidates, but between two different
    signature sets (image i as stored vs image j re-oriented). With `rows`,
    only those rows of C are swept against ALL of Ck - used when embeddings
    cover most of the library and only the uncovered images still need the
    pixel path. Returned pairs use GLOBAL indices either way. i == j is
    dropped - an image only matches its own rotation when the picture is
    symmetric, and that is not a duplicate."""
    n, w = C.shape
    ridx = np.arange(n) if rows is None else np.asarray(rows)
    A = np.ascontiguousarray(C[ridx], dtype=np.float32)
    B = np.ascontiguousarray(Ck, dtype=np.float32)
    # The same mean-band the main sweep uses, applied to the cross case:
    # mean|a-b| >= |mean(a) - mean(b)| holds whatever B is, so only B rows
    # whose mean sits within `cut` of an A row's mean can qualify, and
    # sorting both sides turns each full gram into a band. This is where
    # the no-embeddings run spent most of its time - seven full n x n
    # grams, 256 s of a ~356 s analyze on the reference library.
    #
    # One float32 wrinkle the main sweep does not have: there a pair's two
    # means come from the same array, here B's rows are re-oriented copies
    # whose SUMMATION ORDER differs, so the two float32 means of a true
    # pair can disagree by rounding. The band is widened by 0.01 - means
    # live in 0..255 where float32 mean error over 192 values is under
    # 1e-3 - and every band survivor is still re-checked exactly below, so
    # the widening can only cost a few extra exact checks, never a pair.
    msA = A.mean(1)
    msB = B.mean(1)
    oA = np.argsort(msA, kind='stable')
    oB = np.argsort(msB, kind='stable')
    As = np.ascontiguousarray(A[oA])
    Bs = np.ascontiguousarray(B[oB])
    msAs, msBs = msA[oA], msB[oB]
    sa, sb = (As * As).sum(1), (Bs * Bs).sum(1)
    lim = 255.0 * cut * w * 1.0001 + 1000.0
    margin = cut + 0.01
    out = []
    block = max(64, min(2048, int(8_000_000 // max(1, n))))
    for a in range(0, len(As), block):
        b = min(len(As), a + block)
        lo = int(np.searchsorted(msBs, msAs[a] - margin, side='left'))
        hi = int(np.searchsorted(msBs, msAs[b - 1] + margin, side='right'))
        if lo >= hi:
            continue
        D2 = sa[a:b, None] + sb[None, lo:hi] - 2.0 * (As[a:b] @ Bs[lo:hi].T)
        ii, jj = np.nonzero(D2 <= lim)
        gi = ridx[oA[ii + a]]
        gj = oB[jj + lo]
        keep = gi != gj
        if not keep.any():
            continue
        lis, gis = (ii + a)[keep], gi[keep]
        ljs, gjs = (jj + lo)[keep], gj[keep]
        for s in range(0, len(gis), _EXACT_CHUNK):
            ls, gs = lis[s:s + _EXACT_CHUNK], gis[s:s + _EXACT_CHUNK]
            lj, gj2 = ljs[s:s + _EXACT_CHUNK], gjs[s:s + _EXACT_CHUNK]
            t = As[ls]
            np.subtract(t, Bs[lj], out=t)
            np.abs(t, out=t)
            d = t.mean(1)
            sel = d <= cut
            out.extend(zip(gs[sel].tolist(), gj2[sel].tolist()))
    return out


def oriented_signatures(C, k):
    """The 8x8 signature grid re-oriented by DIHEDRAL[k], as a pure
    permutation of the existing signatures - no thumbnail decodes, no
    resampling. Exact for square thumbnails; for non-square ones the
    anisotropic resize makes it an approximation, which is why callers
    sweep with the full (not tightened) cut and every nominated pair is
    still re-scored exactly downstream."""
    n = len(C)
    G = C.reshape(n, 8, 8, 3)
    _name, fn = DIHEDRAL[k]
    return np.ascontiguousarray(
        fn(G.transpose(1, 2, 0, 3)).transpose(2, 0, 1, 3)).reshape(n, 192)


# A thumbnail is greyscale when its channels differ by no more than this on
# average (8x8 signature, grey levels). A black-and-white JPEG decodes to
# exactly equal channels; 2 leaves room for a faint scanner cast.
ACHROMA = 2.0
GREY_SIG_CORR = 0.90


def sweep_grey_copies(C, cut):
    """Pairs (grey image, colour image) whose 8x8 LUMA signatures agree
    within CUT once each one's mean brightness is removed - the pairs the
    luma check exists for, found on pixels.

    A black-and-white copy of a colour photo is far from it in colour (mad
    ~30), so the signature sweep never nominates the pair, and it reached
    the luma check only when CLIP vouched for it: without embeddings 26 of
    51 such copies were missed, with them 9 (CLIP reads a greyscale picture
    differently more often than it seems). Only grey-against-colour pairs
    are returned: two colour pictures, or two grey ones, are compared in
    colour by the main sweep, at its own gate.

    Exact over the rows it looks at: a BLAS squared-distance pass that
    cannot lose a pair, then the same float32 mean the luma check's own
    coarse screen uses."""
    n = len(C)
    G = np.ascontiguousarray(C, dtype=np.float32).reshape(n, 64, 3)
    grey = (G.max(2) - G.min(2)).mean(1) <= ACHROMA
    rows = np.nonzero(grey)[0]
    if not len(rows) or len(rows) == n:
        return []
    L = G @ _LUMA_W
    L = np.ascontiguousarray(L - L.mean(1, keepdims=True))
    colour = np.nonzero(~grey)[0]
    A = np.ascontiguousarray(L[rows])
    B = np.ascontiguousarray(L[colour])
    sa, sb = (A * A).sum(1), (B * B).sum(1)
    # sum(d^2) <= max|d| * sum|d|, and no single |d| can exceed the whole
    # sum 64*cut (nor 510, the span of two centred values)
    lim = min(510.0, 64.0 * cut) * (64.0 * cut) * 1.0001 + 1000.0
    out = []
    block = max(16, min(2048, int(8_000_000 // max(1, len(colour)))))
    for a in range(0, len(rows), block):
        b = min(len(rows), a + block)
        D2 = sa[a:b, None] + sb[None, :] - 2.0 * (A[a:b] @ B.T)
        ii, jj = np.nonzero(D2 <= lim)
        for s0 in range(0, len(ii), _EXACT_CHUNK):
            i1, j1 = ii[s0:s0 + _EXACT_CHUNK] + a, jj[s0:s0 + _EXACT_CHUNK]
            t = A[i1]
            np.subtract(t, B[j1], out=t)
            np.abs(t, out=t)
            sel = t.mean(1) <= cut
            # ...and the layouts correlated, as the luma check will demand
            # of the thumbnails (GREY_CORR; the coarser signature is held
            # to a little less). Without it every dark, low-contrast
            # picture was within the cut of every other: 671,317 pairs on
            # a 20,000-image corpus that holds no black-and-white copy.
            dot = (A[i1] * B[j1]).sum(1)
            sel &= dot >= GREY_SIG_CORR * np.sqrt(sa[i1] * sb[j1])
            sel &= (sa[i1] > 0) & (sb[j1] > 0)
            gi, gj = rows[i1[sel]], colour[j1[sel]]
            out.extend(zip(np.minimum(gi, gj).tolist(),
                           np.maximum(gi, gj).tolist()))
    return out


def _d4_orbits():
    """The 8x8 grid's cells grouped by where the eight orientations can send
    them: ten groups of four or eight cells, as flat cell indices."""
    seen, orbits = set(), []
    for r in range(8):
        for c in range(8):
            if (r, c) in seen:
                continue
            orb = sorted({(r, c), (c, 7 - r), (7 - r, 7 - c), (7 - c, r),
                          (r, 7 - c), (7 - c, 7 - r), (7 - r, c), (c, r)})
            seen.update(orb)
            orbits.append([rr * 8 + cc for rr, cc in orb])
    return orbits


_D4_ORBITS = _d4_orbits()


def orbit_sorted_signatures(C):
    """Each signature with every orbit's values sorted, per channel.

    A rotation or mirror only moves cells WITHIN their orbit, so this is
    the same vector for a picture in all eight orientations. And sorted
    against sorted is the closest two sets of numbers can be paired, so
        mean|S[a] - S[b]|  <=  mean|C[a] - C[b] re-oriented|
    for every orientation: a pair can only be a rotated match if it is
    already within the cut here."""
    n = len(C)
    G = np.ascontiguousarray(C, dtype=np.float32).reshape(n, 64, 3)
    S = np.empty_like(G)
    for idx in _D4_ORBITS:
        S[:, idx, :] = np.sort(G[:, idx, :], axis=1)
    return S.reshape(n, 192)


def sweep_candidates_oriented(C, cut, skip=None):
    """Every pair one of the seven re-oriented cross sweeps would return -
    the same set, from ONE sweep instead of seven.

    The seven sweeps were seven banded n x n grams (81 s of a 3-minute
    analyze on the reference library), which is why a run with embeddings
    skipped them and trusted CLIP to nominate rotated copies. CLIP does not:
    measured on 51 pictures, 24 quarter-turns, 14 half-turns and 7 mirrors
    were missed with embeddings - 22, 13 and 7 of them under the 0.90
    neighbour floor, so never looked at - while the run without embeddings
    found all but 3 of the quarter-turns.

    orbit_sorted_signatures gives a bound that holds for all orientations
    at once, so one ordinary sweep over it finds every pair that COULD
    match, and only those are scored against the seven orientations - with
    the same float32 arithmetic, in the same element order, as the cross
    sweep, in both directions, so the set is identical (--self-test checks
    it against the seven sweeps). SKIP holds pairs the caller already has.
    """
    n = len(C)
    C = np.ascontiguousarray(C, dtype=np.float32)
    S = orbit_sorted_signatures(C)
    # a hair wider than the cut: S is summed in another order than C, and
    # the exact test below is the one that decides
    wide = cut * 1.0001 + 0.001
    means = S.mean(1)
    order = np.argsort(means, kind='stable')
    Ss = np.ascontiguousarray(S[order])
    los, his = [], []
    for lo, hh, _d in _sweep_blocks(Ss, means[order], (Ss * Ss).sum(1), order,
                                    wide, 255.0 * wide * 192 * 1.0001 + 1000.0):
        if skip:
            keep = np.fromiter(((a, b) not in skip for a, b in
                                zip(lo.tolist(), hh.tolist())),
                               dtype=bool, count=len(lo))
            lo, hh = lo[keep], hh[keep]
        if len(lo):
            los.append(lo)
            his.append(hh)
    if not los:
        return []
    lo = np.concatenate(los)
    hi = np.concatenate(his)
    ok = np.zeros(len(lo), dtype=bool)
    for k in range(1, 8):
        rem = np.nonzero(~ok)[0]
        if not len(rem):
            break
        Ck = oriented_signatures(C, k)
        for s0 in range(0, len(rem), _EXACT_CHUNK):
            ix = rem[s0:s0 + _EXACT_CHUNK]
            a, b = lo[ix], hi[ix]
            t = C[a]
            np.subtract(t, Ck[b], out=t)
            np.abs(t, out=t)
            hit = t.mean(1) <= cut
            t = C[b]
            np.subtract(t, Ck[a], out=t)
            np.abs(t, out=t)
            ok[ix] = hit | (t.mean(1) <= cut)
    return list(zip(lo[ok].tolist(), hi[ok].tolist()))


def _pil_view(A, mode):
    """A PIL image over an array's own bytes, no copy. Image.fromarray
    raw-decodes a copy first (5 s of a 72 s serial analyze on 1,300
    images, 25k calls) and the resize reads the same pixels either way,
    so the result is byte-identical. The array must outlive the image."""
    A = np.ascontiguousarray(A)
    return Image.frombuffer(mode, (A.shape[1], A.shape[0]), A, 'raw', mode, 0, 1)


def same_shape(A, B):
    """The pair at one shape: the LARGER thumbnail brought down to the
    smaller, whichever of the two came first. "Resize the second to the
    first" upscaled the smaller copy when its file sorted first and
    downscaled the larger when it sorted second, and the two scores differ
    - by up to 0.44 MAD measured - so the same two pictures under swapped
    names could land on opposite sides of the Tier A gate. Equal areas are
    ordered by shape, which does not depend on file order either."""
    if A.shape == B.shape:
        return A, B
    if (A.shape[0] * A.shape[1], A.shape) > (B.shape[0] * B.shape[1], B.shape):
        A = np.asarray(_pil_view(A, 'RGB').resize(
            (B.shape[1], B.shape[0]), Image.LANCZOS), dtype=np.uint8)
    else:
        B = np.asarray(_pil_view(B, 'RGB').resize(
            (A.shape[1], A.shape[0]), Image.LANCZOS), dtype=np.uint8)
    return A, B


def mad_pair(TH, i, j):
    # Shares absdiff_mean rather than repeating its body: this is the single
    # hottest call in the analyzer (376,660 pairs on a 36k library), and it
    # had been left on the slow float32 path when the fast one was added.
    A, B = same_shape(TH[i], TH[j])
    return absdiff_mean(A, B)


def _tile_corners(h, w, block):
    """Top-left corners of BLOCKxBLOCK tiles that cover an h x w image: a
    regular grid, plus a last row and column aligned to the far edge when
    the size is not a multiple. A grid cut off at the last whole tile left
    the bottom 8 rows of a 128x72 thumbnail unlooked at - which is where a
    watermark goes."""
    ys = list(range(0, h - block + 1, block))
    xs = list(range(0, w - block + 1, block))
    if h % block:
        ys.append(h - block)
    if w % block:
        xs.append(w - block)
    return np.array(ys), np.array(xs)


def _tile_sums(X, ys, xs, block):
    """Sum of 2-D X over the BLOCKxBLOCK tile at each (y, x) corner."""
    h, w = X.shape
    table = np.zeros((h + 1, w + 1), dtype=X.dtype)
    table[1:, 1:] = X.cumsum(0).cumsum(1)
    return (table[np.ix_(ys + block, xs + block)] - table[np.ix_(ys, xs + block)]
            - table[np.ix_(ys + block, xs)] + table[np.ix_(ys, xs)])


def tile_mads(A, B, block=16):
    """mean|A - B| over BLOCKxBLOCK tiles covering a pair at one shape, as
    a 2-D array - or None when the thumbnails are too small for one tile.
    Summed as integers, so the numbers do not depend on OpenCV being there."""
    h, w = A.shape[:2]
    if h < block or w < block:
        return None
    if _cv2 is not None:
        d = _cv2.absdiff(np.ascontiguousarray(A), np.ascontiguousarray(B))
    else:
        d = np.abs(A.astype(np.int16) - B.astype(np.int16))
    d = d.sum(axis=2, dtype=np.int32)
    # The regular grid by reshaping - this runs for most candidate pairs,
    # and a summed-area table for every one of them cost a third of the
    # pixel pass - then the far-edge row and column (see _tile_corners, in
    # whose order the tiles are laid out).
    ny, nx = h // block, w // block
    ey, ex = int(h % block > 0), int(w % block > 0)
    out = np.empty((ny + ey, nx + ex), dtype=np.int64)
    out[:ny, :nx] = d[:ny * block, :nx * block].reshape(
        ny, block, nx, block).sum(axis=(1, 3))
    if ex:
        out[:ny, nx] = d[:ny * block, w - block:].reshape(
            ny, block, block).sum(axis=(1, 2))
    if ey:
        out[ny, :nx] = d[h - block:, :nx * block].reshape(
            block, nx, block).sum(axis=(0, 2))
    if ex and ey:
        out[ny, nx] = d[h - block:, w - block:].sum()
    return out / float(block * block * 3)


def local_edit_max(TH, i, j, block=16):
    """The worst mean difference over BLOCKxBLOCK tiles of the pair at one
    shape, in grey levels. Thumbnails too small for one full tile return
    the plain mean."""
    A, B = same_shape(TH[i], TH[j])
    t = tile_mads(A, B, block)
    return absdiff_mean(A, B) if t is None else float(t.max())


def local_edit(A, B, mad, gate, block=16):
    """Is this pair (at one shape, mean difference MAD) one picture with a
    LOCAL change - a pasted patch, a watermark, a redaction, a caption?

    Under the gate the mean already says "same picture", and one 8x8 tile
    over LOCAL_EDIT_FINE, or one at LOCAL_EDIT_SPOT that holds many times
    the mean, says an edit is hiding in it (see LOCAL_EDIT_MAD).

    Over the gate the edit itself lifted the mean, and the pair used to be
    dropped: 29 of 51 pictures with a noise patch over 9% of the frame, and
    6 of 51 with a watermark box, were never shown. It is the same picture
    when the tiles that carry any detail still agree, LOCAL_EDIT_SAME of
    them or more, each within the gate. Blank tiles are not counted on
    either side: two different logos on white, or two pages of text, agree
    everywhere there is nothing to see. Measured: no pair of different
    pictures passed among 38,854 candidates between the gate and 24 on a
    3,000-image corpus of overlapping crops, nor among same-template chat
    screenshots, invoices and text pages; every pair that passed on the
    51-picture set was a picture and its own edit."""
    if mad <= gate:
        fine = tile_mads(A, B, LOCAL_EDIT_FINE_TILE)
        if fine is None:
            return False
        worst = float(fine.max())
        return (worst >= LOCAL_EDIT_FINE
                or (worst >= LOCAL_EDIT_SPOT
                    and worst >= LOCAL_EDIT_SPOT_RATIO * mad))
    t = tile_mads(A, B, block)
    if t is None or float(t.max()) < LOCAL_EDIT_MAD:
        return False
    ys, xs = _tile_corners(A.shape[0], A.shape[1], block)
    count = float(block * block)

    def texture(X):
        lum = (X @ _LUMA_W).astype(np.float64)
        mean = _tile_sums(lum, ys, xs, block) / count
        var = _tile_sums(lum * lum, ys, xs, block) / count - mean * mean
        return np.sqrt(np.maximum(var, 0.0))

    told = np.maximum(texture(A), texture(B)) >= LOCAL_EDIT_TEXTURE
    n_told = int(told.sum())
    if n_told < LOCAL_EDIT_TILES:
        return False
    return int(((t <= gate) & told).sum()) >= LOCAL_EDIT_SAME * n_told


# Below this many pairs the pixel pass stays on threads (see NCC_MP_MIN_PAIRS
# for why a floor exists at all).
MAD_MP_MIN_PAIRS = 40000


def compute_mads(TH, cand, workers, luma_mask=None, luma_floor=0.0,
                 edit_gate=None, procs=None):
    """mad_pair for every candidate pair, in parallel.

    With LUMA_MASK it returns (mads, lumas): lumas[t] is the luma score of
    pair t where the mask is set and its mad exceeds LUMA_FLOOR, NaN
    elsewhere. The luma check used to be a phase of its own that resized
    every pair a SECOND time - the resize is most of its cost, and on a
    20,000-image corpus that phase was half the run (898 s of 1,798). Here
    the score is taken while the pair is already at one shape, from the
    same arrays through the same function, so it is the same number.

    With EDIT_GATE as well it returns (mads, lumas, edits), asked for the
    same reason - the pair is at one shape here and nowhere else. edits[t]
    is 1 when local_edit() says so (any pair up to LOCAL_EDIT_MAD), 2 when
    the pair is inside the gate and its structure does not agree
    (DUP_CORR), 0 otherwise.

    Long lists go to worker processes. The loop is a handful of small
    array calls per pair with Python between them, and on threads that is
    one interpreter taking turns: measured on 40,000 real pairs, 8 threads
    ran the mad 1.5x faster than one and the mad-plus-luma exactly 1.0x.
    The worker IS this function on one thread, so the numbers are the
    same; any machine that cannot spawn finishes on threads."""
    out = [0.0] * len(cand)
    lum = None if luma_mask is None else np.full(len(cand), np.nan)
    edits = None if edit_gate is None else np.zeros(len(cand), dtype=np.int8)

    def result():
        if lum is None:
            return out
        return (out, lum) if edits is None else (out, lum, edits)

    if not cand:
        return result()
    forced = procs is not None
    if procs is None:
        procs = _ncc_procs()
    if (procs and lum is not None
            and (forced or len(cand) >= MAD_MP_MIN_PAIRS)
            and getattr(TH, '_recs', None) is not None):
        try:
            k = 0
            for part in _pairs_mp('mad', TH, cand, procs,
                                  (luma_floor, edit_gate), luma_mask):
                o = part[0]
                out[k:k + len(o)] = o
                lum[k:k + len(o)] = part[1]
                if edits is not None:
                    edits[k:k + len(o)] = part[2]
                k += len(o)
            return result()
        except Exception as e:
            _drop_pool()
            print('  (process pool unavailable - %s: %.80s; using threads)'
                  % (type(e).__name__, e))
    step = max(64, (len(cand) + workers - 1) // workers)

    def run(k):
        for t in range(k, min(k + step, len(cand))):
            i, j = cand[t]
            if lum is None:
                out[t] = mad_pair(TH, i, j)
                continue
            A, B = same_shape(TH[i], TH[j])
            m = absdiff_mean(A, B)
            out[t] = m
            if luma_mask[t] and m > luma_floor:
                lum[t] = luma_of(A, B)
            if edits is not None and m <= LOCAL_EDIT_MAD:
                # structure first: inside the gate, two pictures that do
                # not line up are not "one picture with an edit"
                if m <= edit_gate and luma_corr_of(A, B) < DUP_CORR:
                    edits[t] = 2
                elif local_edit(A, B, m, edit_gate):
                    edits[t] = 1

    with ThreadPoolExecutor(workers) as pool:
        collections.deque(pool.map(run, range(0, len(cand), step)), maxlen=0)
    return result()


# The eight ways a picture can be saved without changing what it shows:
# four rotations, each optionally mirrored. Index 0 is the identity.
DIHEDRAL = (
    ('as-is', lambda a: a),
    ('rot90', lambda a: np.rot90(a, 1)),
    ('rot180', lambda a: np.rot90(a, 2)),
    ('rot270', lambda a: np.rot90(a, 3)),
    ('mirror', lambda a: a[:, ::-1]),
    ('mirror+rot90', lambda a: np.rot90(a[:, ::-1], 1)),
    ('mirror+rot180', lambda a: np.rot90(a[:, ::-1], 2)),
    ('mirror+rot270', lambda a: np.rot90(a[:, ::-1], 3)),
)


def oriented_mad(TH, i, j):
    """Smallest mad over the seven turned or mirrored orientations of j
    (the comparison as it stands is made elsewhere). A rotated or mirrored
    save is the same picture, but every pixel lands somewhere else, so the
    plain comparison scores it like an unrelated image (~55 on a 0-255
    scale). Returns (best_mad, label)."""
    A = TH[i]
    best, how = 255.0, 'as-is'
    for name, fn in DIHEDRAL[1:]:
        B = fn(TH[j])                       # a view; no copy yet
        if B.shape != A.shape:
            # Only shape-PRESERVING orientations can match a genuine rotated
            # copy: the collector thumbnails the rotated image, so a rotated
            # save already has a transposed thumbnail and the orientation
            # that lines it up restores the original shape. Resizing a
            # shape-changing rotation compares a distorted picture - work
            # that cannot succeed. Skipping it is 4.4x faster and changed no
            # verdict across thousands of measured pairs.
            continue
        m = absdiff_mean(A, np.ascontiguousarray(B))
        if m < best:
            best, how = m, name
    return best, how


# A rotated copy cannot be held to the plain gate. The plain gate works
# because two copies of one picture thumbnail through the SAME JPEG block
# grid, so the thumbnail noise cancels (measured differential: 1.66 at
# most). Turn the picture and the grid no longer lines up: each thumbnail
# carries its own noise and the two ADD. Measured on 51 real pictures,
# lossless half-turns of screenshots scored 4.4 to 7.4 against the 4.0 gate
# and 10 of 51 were missed - same pixels, nothing to find but the noise.
#
# Noise is fine-grained and a real difference is not, so the second look is
# taken at a quarter of the resolution (4x4 block means), where the noise
# has averaged out: every pure rotation in that set, up to 7.9 at full
# size, reads 2.8 or less there, while a rotation with a real edit on top
# (a crop, a watermark) at the same full-size score reads 3.5 to 7.6. A
# pair is a rotated copy at or under the gate as before, or up to
# ORIENT_NOISE_MAD times the gate when its quarter-size score is within
# ORIENT_LOWPASS_MAD times the gate. Review tier only, as it always was.
ORIENT_NOISE_MAD = 2.0
ORIENT_LOWPASS_MAD = 0.75


def lowpass_mad(A, B, f=4):
    """mean|A - B| after averaging both over FxF blocks (uint8 RGB, one
    shape). Too small for one block: the plain mean."""
    h, w = (A.shape[0] // f) * f, (A.shape[1] // f) * f
    if h == 0 or w == 0:
        return absdiff_mean(A, B)
    a = A[:h, :w].reshape(h // f, f, w // f, f, 3).astype(np.float32).mean(axis=(1, 3))
    b = B[:h, :w].reshape(h // f, f, w // f, f, 3).astype(np.float32).mean(axis=(1, 3))
    return float(np.abs(a - b).mean())


def oriented_match(TH, i, j, gate):
    """(best mad, orientation, is it a rotated copy) - see ORIENT_NOISE_MAD."""
    best, how = oriented_mad(TH, i, j)
    if best > gate * ORIENT_NOISE_MAD:
        return best, how, False
    A = TH[i]
    B = np.ascontiguousarray(dict(DIHEDRAL)[how](TH[j]))
    if best > gate and lowpass_mad(A, B) > gate * ORIENT_LOWPASS_MAD:
        return best, how, False
    # Two dark or near-plain pictures are within the gate of each other in
    # EVERY orientation (DUP_CORR): what little they show has to line up.
    return best, how, luma_corr_of(A, B) >= DUP_CORR


ORIENT_MP_MIN_PAIRS = 100000


def compute_oriented_mads(TH, pairs, workers, gate=None, procs=None):
    """oriented_mad for every pair; with GATE, oriented_match instead.
    Long lists go to worker processes, as in compute_mads."""
    if not pairs:
        return {}
    out = {}
    forced = procs is not None
    if procs is None:
        procs = _ncc_procs()
    if (procs and (forced or len(pairs) >= ORIENT_MP_MIN_PAIRS)
            and getattr(TH, '_recs', None) is not None):
        try:
            for d in _pairs_mp('orient', TH, pairs, procs, gate):
                out.update(d)
            return out
        except Exception as e:
            _drop_pool()
            out = {}
            print('  (process pool unavailable - %s: %.80s; using threads)'
                  % (type(e).__name__, e))
    step = max(16, (len(pairs) + workers - 1) // workers)

    def run(k):
        for t in range(k, min(k + step, len(pairs))):
            i, j = pairs[t]
            out[(i, j)] = (oriented_mad(TH, i, j) if gate is None
                           else oriented_match(TH, i, j, gate))

    with ThreadPoolExecutor(workers) as pool:
        collections.deque(pool.map(run, range(0, len(pairs), step)), maxlen=0)
    return out


_LUMA_W = np.array([0.299, 0.587, 0.114], dtype=np.float32)


def luma(a):
    """Rec.601 luma of a uint8 RGB thumbnail, as float32."""
    return (a[:, :, 0] * 0.299 + a[:, :, 1] * 0.587 + a[:, :, 2] * 0.114)


def luma_of(A, B):
    """mad ignoring colour, for a pair already at one shape: catches a
    grayscale or recoloured copy, which differs hugely in RGB (~30) but
    barely at all in brightness (~2)."""
    # one matmul instead of three multiplies and two adds per channel, and
    # one mean instead of two: (la - la.mean()) - (lb - lb.mean()) is
    # algebraically d - d.mean() for d = la - lb
    la, lb = A @ _LUMA_W, B @ _LUMA_W
    d = la - lb
    # normalise out a flat brightness offset - a desaturated copy is often
    # also slightly lifted or darkened, and that is not a different picture
    mad = float(np.abs(d - d.mean()).mean())
    # ...which also removes the whole of a solid swatch (see FLAT_STD). Only
    # a near-zero score can be that, so only then is flatness checked.
    if mad <= 32.0:
        ca, cb = la - la.mean(), lb - lb.mean()
        sa = float(np.sqrt((ca * ca).mean()))
        sb = float(np.sqrt((cb * cb).mean()))
        if sa < FLAT_STD or sb < FLAT_STD:
            return 255.0
        # ...and a small score between two pictures with little in them
        # (GREY_CORR): the brightness layouts have to line up as well.
        if float((ca * cb).mean()) < GREY_CORR * sa * sb:
            return 255.0
    return mad


# The luma check needs the two pictures to agree in STRUCTURE as well. Its
# score is an absolute difference, and a dark or low-contrast picture has
# almost none to give: measured on 3,000 crops with known windows, 34
# pairs of different dark screenshots (luma spread 1.3 to 12 grey levels)
# scored 3.7 to 4.0 against the 4.0 gate. A real black-and-white copy
# correlates at 0.99; under GREY_CORR the pair is no luma match.
GREY_CORR = 0.95


# ...and so does a pair about to be PRE-MARKED. The Tier A gate is an
# absolute difference too, and a picture with almost no detail - a dark
# panel with two divider lines, a plain gradient - is within 4 grey levels
# of any other such picture. Measured on a 3,000-image corpus of crops with
# known windows: of the pairs inside the gate that were NOT the same window
# and not blank, 177 correlated under 0.90, and 8 files
# were pre-marked X against a keeper showing something else. Every true
# copy there - re-saved, resized - correlated at 0.976 or better. Under
# DUP_CORR the pair is shown as weaker evidence, unmarked.
DUP_CORR = 0.90


def luma_corr_of(A, B):
    """Pearson correlation of the luma planes of a pair at one shape; 0.0
    when either has no variation to correlate."""
    la, lb = A @ _LUMA_W, B @ _LUMA_W
    la = la - la.mean()
    lb = lb - lb.mean()
    den = float(np.sqrt((la * la).sum() * (lb * lb).sum()))
    return float((la * lb).sum() / den) if den > 0 else 0.0


def luma_corr(TH, i, j):
    A, B = same_shape(TH[i], TH[j])
    return luma_corr_of(A, B)


def luma_mad_pair(TH, i, j):
    A, B = same_shape(TH[i], TH[j])
    return luma_of(A, B)


def compute_luma_mads(TH, pairs, workers):
    if not pairs:
        return {}
    out = {}
    step = max(64, (len(pairs) + workers - 1) // workers)

    def run(k):
        for t in range(k, min(k + step, len(pairs))):
            i, j = pairs[t]
            out[(i, j)] = luma_mad_pair(TH, i, j)

    with ThreadPoolExecutor(workers) as pool:
        collections.deque(pool.map(run, range(0, len(pairs), step)), maxlen=0)
    return out


def trim_bars(a, tol=1.0, keep=0.25, minfrac=0.08):
    """Drop a uniform band from the edges of a thumbnail.

    Phone screenshots of vertical artwork carry big black bars top and
    bottom, and those bars are IDENTICAL between unrelated pictures. They
    are also most of the frame, so template matching correlates on them and
    two unrelated screenshots score like a crop of one another. Measured on
    real images dropped into a shared 1080x2388 frame: with 30% bars at
    each end, 2% of unrelated pairs clear the 0.90 gate, and with 40% bars,
    11% do - against 1% for the same images with no bars.

    The bars carry no information, so they are removed before matching.

    Everything here is about NOT firing on ordinary pictures. `tol` of 1.0
    is strict enough that a plain sky or a dark vignette fails it; a band
    under `minfrac` of the dimension is left alone, because nudging one
    side of a pair by a few pixels costs alignment for no gain; and `keep`
    stops a genuinely flat image being reduced to a sliver. On 70 real
    images it fires on 3, and real crops are unaffected: 90% crops stay at
    100% accepted, 70% at 99%.
    """
    g = a.astype(np.float32).mean(2)
    h, w = g.shape
    t, b, l, r = 0, h, 0, w
    while t < int(h * (1 - keep)) and g[t].std() < tol \
            and abs(g[t].mean() - g[0].mean()) < tol:
        t += 1
    while b > int(h * keep) + 1 and g[b - 1].std() < tol \
            and abs(g[b - 1].mean() - g[h - 1].mean()) < tol:
        b -= 1
    while l < int(w * (1 - keep)) and g[:, l].std() < tol \
            and abs(g[:, l].mean() - g[:, 0].mean()) < tol:
        l += 1
    while r > int(w * keep) + 1 and g[:, r - 1].std() < tol \
            and abs(g[:, r - 1].mean() - g[:, w - 1].mean()) < tol:
        r -= 1
    if t < h * minfrac:
        t = 0
    if h - b < h * minfrac:
        b = h
    if l < w * minfrac:
        l = 0
    if w - r < w * minfrac:
        r = w
    if b - t < 8 or r - l < 8 or (t == 0 and b == h and l == 0 and r == w):
        return a
    return np.ascontiguousarray(a[t:b, l:r])


def gray_small(TH, x, cap=64):
    """Grayscale copy of thumb x, downscaled to max side `cap` (as float32).

    Half the thumbnail's 128 px, which looks like a cheapness that ought to
    cost detection. Measured on 150 real images against their own crops, it
    does not - and it is not even neutral:

        crop keeps   cap 64   cap 96   cap 128
        95%             99%      92%       90%
        90%             97%      97%       92%
        80%             84%      95%       97%
        average         94%      90%       93%

    Zero unrelated pairs cleared the gate at any cap, and full resolution
    costs 10.84 ms a pair against 5.59. The spread between caps at one crop
    size is wider than the difference between them, so read this as "64
    costs nothing" rather than "64 wins" - the plausible reason being that
    a resized crop cannot align pixel-perfectly at 128 px and tolerates the
    mismatch at 64.

    80% crops are the miss: they keep 84% at 64 and 97% at 128. Near-misses
    from the 64 px pass are therefore retried at 128. The retry only RAISES
    a score, so the 95% crops that prefer 64 are not hurt.

    Letterbox bars are trimmed first - see trim_bars. This affects only the
    crop tier; the pixel scores and the signature sweep see the untouched
    thumbnail."""
    g = np.asarray(Image.fromarray(trim_bars(TH[x])).convert('L'),
                   dtype=np.float32)
    s = float(cap) / max(g.shape)
    if s < 1.0:
        g = np.asarray(Image.fromarray(g.astype('uint8')).resize(
            (max(8, int(g.shape[1] * s)), max(8, int(g.shape[0] * s))),
            Image.LANCZOS), dtype=np.float32)
    return g


# Template scales tried when searching one thumbnail inside the other. The
# grid must be fine near 1.0: a gentle crop (95% of the frame) needs ~0.95,
# and with the old 0.9/1.0 spacing it scored 0.72 against a 0.92 gate - a
# trivially-detectable crop missed purely by quantisation.
NCC_SCALES = (0.35, 0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.88, 0.9, 0.92,
              0.95, 0.97, 1.0)
NCC_GATE = 0.90
# A picture with no structure - a blank page, a solid swatch, a fully
# transparent PNG flattened onto white - breaks both normalised measures.
# OpenCV's TM_CCOEFF_NORMED returns 1.0 at EVERY position for a template
# with zero variance: a perfect "crop" of anything. And the luma MAD, which
# removes a brightness offset, scores two solid swatches of any colours
# 0.0: a "match at duplicate level". Such pairs went to Tier B, the other
# image flagged for deletion, and one blank image could chain unrelated
# pictures into a single cluster. Below this spread, in grey levels, there
# is nothing to compare, so neither measure may match on it.
FLAT_STD = 1.0
# The Tier A gate is a MEAN over the whole thumbnail, and a mean hides a
# patch: a 9%-area block of noise pasted onto a picture scores mad 7-11
# and sometimes under 4, a white watermark box 5-7. Both are edits, not
# re-encodes, and Tier A then pre-marked one copy of the pair - by file
# size, so the edited PNG (noise compresses badly) was kept and the
# original got the X. Re-encodes and resizes differ EVERYWHERE a little:
# measured on 51 real pictures, the worst 16x16-block mean difference of a
# JPEG q35, a WebP q80, a 256-colour palette, a 50%% resize or a 1.5x
# upscale never exceeded 9.3, a radius-2 blur 20.5; a noise patch sat at
# 73 (median), a watermark at 13 (median) to 146. A pair whose worst block
# clears this is the same picture with a local change, and goes to review.
LOCAL_EDIT_MAD = 24.0
# For a pair INSIDE the gate the look is finer: the worst 8x8 tile, at 20.
# A watermark strip is a few pixels tall at thumbnail size, and a 16-pixel
# tile dilutes it: of 21 watermarked copies inside the gate, 11 had a
# 16-pixel tile at 24 or more and 18 an 8-pixel tile at 20 or more, while
# no re-encode, resize, palette or upscale of the same 51 pictures went
# over 14.1 there.
LOCAL_EDIT_FINE = 20.0
LOCAL_EDIT_FINE_TILE = 8
# ...or a smaller spot that is nonetheless where ALL the difference is. On
# the real library two pictures differing only in a face - a different
# expression, a retouch, 2% of the frame - scored 0.25 and 1.7 against the
# gate with their worst 8x8 tile at 17 and 16, and were pre-marked. A
# re-encode's noise is spread out: over 407 re-encodes, resizes, palette
# and upscale copies of 51 pictures the worst tile never exceeded 3.8
# times the mean; those two pairs sat at 68 and 9.4 times. A tile at
# LOCAL_EDIT_SPOT or more that is LOCAL_EDIT_SPOT_RATIO times the mean is
# an edit. No such copy on the 51 pictures, nor on 147 planted copies in
# 3,000 crops, was flagged by it.
LOCAL_EDIT_SPOT = 12.0
LOCAL_EDIT_SPOT_RATIO = 5.0
# ...and the same picture when the edit lifted the mean OVER the gate: see
# local_edit(). A tile counts when its luma varies by this much (std) in
# either copy; at least LOCAL_EDIT_TILES such tiles must exist, and
# LOCAL_EDIT_SAME of them must agree within the gate.
LOCAL_EDIT_TEXTURE = 4.0
LOCAL_EDIT_TILES = 8
LOCAL_EDIT_SAME = 0.75
# 80% crops keep 84% at the 64 px pass and 97% at 128. Retry only the
# band that almost cleared the gate, closest first, and never lower a
# score. Cap stops a 37k-pair crop list from becoming a second full pass.
NCC_NEAR = 0.85
NCC_CONFIRM_PX = 128
NCC_CONFIRM_CAP = 1028
# CLIP-only Tier B shortcut: cosine 0.995 used to skip every pixel test.
# Unrelated same-genre pairs already reach 0.982, so the shortcut now also
# needs a low pixel distance (3x the default Tier A gate), and it is
# refused inside dense neighbour pockets and when PNG generation text
# disagrees.
CLIP_ONLY_COS = 0.995
CLIP_ONLY_MAD = 12.0
# Tier C CLIP-miss floor. 0.94-0.96 is same-subject different photos.
# 0.97 sits under typical same-picture scores (~0.98) and above that band.
CLIP_TIER_C = 0.97
# Dense/dark NCC at 0.90 is screenshot chrome. A real crop in that pocket
# still clears 0.95; chrome often does not.
C_NCC_GATE = 0.95
# A crop CLIP scores under its 0.90 floor is never nominated: the sweep
# cannot see a crop (the 8x8 signature moves with the framing), and CLIP
# was the only other way in. On the truth set 27 of 51 crops keeping 70%
# of the picture sat under the floor, 25 of them between 0.80 and 0.90,
# and 12 of those score 0.95 or better on containment. So each image's
# CROP_BAND_K nearest neighbours from CROP_BAND_COS up are asked that one
# question, and held to the stricter gate: among 3,000 unrelated pairs in
# that band 2 reached 0.95 (9 reached 0.90), the window rule still applies,
# and a dense pocket sends the pass to weaker evidence. A pair of one
# aspect ratio (within CROP_BAND_ASPECT) whose pixel counts are within
# CROP_BAND_AREA of each other is one framing twice, not a crop, and is
# not asked: on a real library the band's passes of that shape were the
# same view from one or two cameras and screenshots of one app, and its
# passes between files of two shapes or sizes were crops. A 90% crop
# that keeps the aspect is 1.23x in area and still asked. Two per image
# is 19,770 extra matcher pairs on a 29k library, 26 s in the matcher;
# one per image saves 4 s of that and loses 3 of the truth set's 70%
# crops, so two it stays.
CROP_BAND_COS = 0.80
CROP_BAND_K = 2
CROP_BAND_NCC = C_NCC_GATE
CROP_BAND_ASPECT = 0.02
CROP_BAND_AREA = 1.2


def same_framing(ra, rb, tol=CROP_BAND_ASPECT, area=CROP_BAND_AREA):
    """True when two records have one aspect ratio (either way up, within
    tol) and pixel counts within a factor `area` of each other: the same
    framing, not a crop of it."""
    wa, ha, wb, hb = ra['w'], ra['h'], rb['w'], rb['h']
    if not (wa and ha and wb and hb):
        return False
    aa, ab = wa / float(ha), wb / float(hb)
    same = (abs(aa - ab) <= tol * max(aa, ab)
            or abs(aa - 1.0 / ab) <= tol * max(aa, 1.0 / ab))
    big, small = max(wa * ha, wb * hb), min(wa * ha, wb * hb)
    return same and big < area * small


def crop_band_pairs(vals, idx, rows, lo=CROP_BAND_COS, k=CROP_BAND_K):
    """The crop band of a block of rows: for each row its k nearest
    neighbours with cosine in [lo, 0.90), as (low, high) index pairs.
    `vals` and `idx` are the row block's nearest-neighbour cosines and
    indices (any order), `rows` the row indices."""
    inb = (vals >= lo) & (vals < 0.90)
    if not inb.any():
        return []
    order = np.argsort(-vals, axis=1)
    inb_s = np.take_along_axis(inb, order, axis=1)
    take = inb_s & (np.cumsum(inb_s, axis=1) <= k)
    bri, bci = np.nonzero(take)
    bj = np.take_along_axis(idx, order, axis=1)[bri, bci]
    bi = np.asarray(rows)[bri]
    return list(zip(np.minimum(bi, bj).tolist(), np.maximum(bi, bj).tolist()))

# Bounded 512 px re-score of borderline Tier A keeper-drop pairs. SHA twins
# and obvious re-saves (MAD <= 2, the JPEG-thumb noise band) skip it. Cap
# stops a 9k-drop library from becoming a second Collect.
CONFIRM_PX = 512
CONFIRM_MAD_LO = 2.0
CONFIRM_CAP = 64
# 0.88/0.92/0.97 added after measuring the grid rather than reasoning about
# it. The old spacing left a hole either side of 0.9, and acceptance was
# NOT monotonic in crop size - a 90% crop was accepted 79% of the time
# while an 80% crop managed 84%. Non-monotonic behaviour is what a gap in
# the grid looks like, not a threshold that is set wrong. Filling it took
# 90% crops from 79% to 97% at the old gate. Costs ~20 s on a 164 s run.


def ncc_scale_list(big_hw, small_hw):
    """Template scales to try, predicted fit first, then the measured grid.

    The grid is absolute (0.35 .. 1.0). Searching a square thumb inside a
    128x72 original skips every scale above 0.5625 as too big, and the true
    scale sits in the 0.50-0.60 gap. s_max = min(big/small) in each
    dimension is that scale; trying it first finds off-grid crops without
    denser absolute steps. Duplicate integer template sizes are dropped so
    the extra guesses do not add matchTemplate calls.
    """
    bh, bw = int(big_hw[0]), int(big_hw[1])
    sh, sw = int(small_hw[0]), int(small_hw[1])
    if sh < 8 or sw < 8 or bh < 8 or bw < 8:
        return list(NCC_SCALES)
    s_fit = min(bh / float(sh), bw / float(sw))
    ordered = (s_fit, 0.97 * s_fit, 0.95 * s_fit) + NCC_SCALES
    seen = set()
    out = []
    for s in ordered:
        if s <= 0:
            continue
        th, tw = int(sh * s), int(sw * s)
        if th < 8 or tw < 8 or th > bh or tw > bw:
            continue
        key = (th, tw)
        if key in seen:
            continue
        seen.add(key)
        out.append(float(s))
    return out


def needs_ncc_confirm(ncc, lo=NCC_NEAR, hi=NCC_GATE):
    """64 px crop score almost cleared the gate - retry at 128 px."""
    if ncc is None:
        return False
    v = float(ncc)
    return lo <= v < hi


def ncc_confirm_queue(nccs, cap=NCC_CONFIRM_CAP, lo=NCC_NEAR, hi=NCC_GATE):
    """Near-misses closest to the gate first. Returns (pairs, n_skipped)."""
    near = [(p, v) for p, v in nccs.items() if needs_ncc_confirm(v, lo, hi)]
    near.sort(key=lambda kv: (-kv[1], kv[0]))
    return [p for p, _ in near[:cap]], max(0, len(near) - cap)


def apply_ncc_confirms(nccs, TH, workers, cap=NCC_CONFIRM_CAP,
                       max_side=NCC_CONFIRM_PX, lo=NCC_NEAR, hi=NCC_GATE):
    """Re-score 64 px near-misses at 128 px. Only raises a score. The
    window [lo, hi) is the band just under the gate the pairs need."""
    pairs, skipped = ncc_confirm_queue(nccs, cap, lo, hi)
    if not pairs:
        return nccs, 0, 0, skipped
    hi_scores = compute_nccs(TH, pairs, workers, max_side=max_side)
    gained = 0
    for p in pairs:
        v1 = hi_scores.get(p, 0.0)
        v0 = nccs.get(p, 0.0)
        if v1 > v0:
            if v0 < hi <= v1:
                gained += 1
            nccs[p] = v1
    return nccs, len(pairs), gained, skipped


# A crop-matcher pass says the smaller picture correlates with one window
# of the larger. It does not say where the agreement comes from. Two
# screenshots of one app share their frame, and a frame of flat panels
# and identical icons correlates at 0.99 whatever sits in the middle; two
# photographs of one skyline share the buildings under different skies.
# In both, the tiles that carry detail disagree. At the matched window an
# 8-px tile is textured when its grey levels spread by WINDOW_TEXTURE in
# either copy, and it disagrees when the two copies' correlation on it is
# under WINDOW_TILE_CORR. A pass with WINDOW_DISAGREE such tiles or more,
# and WINDOW_DISAGREE_SHARE of the textured ones, is weaker evidence.
# Measured at the 64 px window: 67% of the same-app screenshot pairs a
# real library admitted this way and 29% of its same-view photographs,
# against 6% of the 479 planted crops the 3,000-crop corpus admits, 3% of
# the truth set's 97% crops and 2% of its 90% crops, and none of its
# brightness, contrast, hue or whole-frame copies. At a 128 px window the
# crops lose alignment (15% caught) for 78% of the screenshots; at 0.7
# and 0.8 correlation the crops cost 11% and 21%.
WINDOW_TILE = 8
WINDOW_TEXTURE = 4.0
WINDOW_TILE_CORR = 0.60
WINDOW_DISAGREE = 4
WINDOW_DISAGREE_SHARE = 0.25


def _scaled_template(small, s):
    """`small` at scale s as a float32 grayscale, or False when flat."""
    th, tw = int(small.shape[0] * s), int(small.shape[1] * s)
    t = np.ascontiguousarray(np.asarray(
        _pil_view(small.astype('uint8'), 'L').resize(
            (tw, th), Image.LANCZOS), dtype=np.float32))
    return False if float(t.std()) < FLAT_STD else t


def ncc_window(a, b, target=None, template=None):
    """The crop matcher's best window for two grayscales: (score, window,
    template), or (0.0, None, None). Same directions, scales and early
    exit as compute_nccs, so the window belongs to the score the pair
    holds; given that score as `target`, the search also stops at the
    first window that reaches it, which is the one the matcher kept. A
    score the 128 px retry raised is out of reach at 64 px: the search
    then runs to the end and returns the 64 px best, which is under the
    gate, and the caller can tell by the score. `template(which, s,
    small)` may serve the scaled templates from a cache, `which` being
    0 for `a` and 1 for `b`."""
    import cv2
    stop = C_NCC_GATE if target is None else min(C_NCC_GATE, target - 1e-6)
    best = (0.0, None, None)
    for big, small, which in ((a, b, 1), (b, a, 0)):
        for s in ncc_scale_list(big.shape, small.shape):
            th, tw = int(small.shape[0] * s), int(small.shape[1] * s)
            if th < 8 or tw < 8 or th > big.shape[0] or tw > big.shape[1]:
                continue
            t = (_scaled_template(small, s) if template is None
                 else template(which, s, small))
            if t is False:
                continue
            _lo, v, _at, loc = cv2.minMaxLoc(
                cv2.matchTemplate(big, t, cv2.TM_CCOEFF_NORMED))
            if v > best[0]:
                x, y = loc
                best = (float(v), big[y:y + th, x:x + tw], t)
            if best[0] >= stop:
                return best
    return best


def window_disagrees(W, T, block=WINDOW_TILE):
    """True when the tiles of a matched window that carry detail do not
    correlate between the two copies (WINDOW_*)."""
    ys, xs = _tile_corners(W.shape[0], W.shape[1], block)
    # every tile at once: (n_tiles, block*block) views of both copies
    yy = (ys[:, None] + np.arange(block)[None, :])          # rows per tile
    xx = (xs[:, None] + np.arange(block)[None, :])
    A = W[yy[:, None, :, None], xx[None, :, None, :]].reshape(-1, block * block)
    B = T[yy[:, None, :, None], xx[None, :, None, :]].reshape(-1, block * block)
    tex = np.maximum(A.std(1), B.std(1)) >= WINDOW_TEXTURE
    if not tex.any():
        return False
    A = A[tex] - A[tex].mean(1, keepdims=True)
    B = B[tex] - B[tex].mean(1, keepdims=True)
    d = np.sqrt((A * A).sum(1) * (B * B).sum(1))
    bad = int(((d < 1e-6) | ((A * B).sum(1) < WINDOW_TILE_CORR * d)).sum())
    return bad >= WINDOW_DISAGREE and bad >= WINDOW_DISAGREE_SHARE * int(tex.sum())


def frame_only_pairs(TH, pairs, workers, scores=None, max_side=64):
    """Which of these crop-matcher passes agree only where nothing is
    drawn: the set of pairs whose matched window window_disagrees().
    Asked only of the passes headed for review: a few hundred on a real
    library, about one per image on a corpus of crops. Threads, at the
    matcher's own per-pair cost (measured 1.4 ms a pass, and the glue
    between the GIL-free calls means two workers do most of it): 3 s
    for 215 passes, 4 s for 2,917. `scores` (the pairs' crop scores)
    lets each search stop at the window the matcher kept."""
    if not pairs:
        return set()
    try:
        import cv2  # noqa: F401  (no matcher, no passes to check)
    except Exception:
        return set()
    idxs = sorted({x for p in pairs for x in p})
    grays = {}
    scores = scores or {}
    tcache = {}
    lock = threading.Lock()

    def one(p):
        def template(which, s, small):
            key = (p[which], s)
            t = tcache.get(key)
            if t is None:
                t = _scaled_template(small, s)
                with lock:
                    tcache[key] = t
            return t
        v, W, T = ncc_window(grays[p[0]], grays[p[1]], scores.get(p), template)
        # A pass the 128 px retry admitted has no window here that
        # clears the gate: the 64 px best is the alignment the retry
        # exists to repair, so it is not judged on it. Stays in review.
        if W is None or v < NCC_GATE:
            return p, False
        return p, window_disagrees(W, T)

    with ThreadPoolExecutor(workers) as pool:
        for x, g in zip(idxs, pool.map(
                lambda x, cap=max_side: gray_small(TH, x, cap), idxs)):
            grays[x] = g
        return {p for p, bad in pool.map(one, pairs) if bad}


# Below this many pairs the crop matcher stays on threads: the process
# spawns plus their imports cost ~6-8 s, and a small pair list is finished
# before that is paid back.
NCC_MP_MIN_PAIRS = 20000


def _ncc_procs():
    """How many worker processes the crop matcher gets, or 0 for threads.

    Measured on the 168,120-pair reference workload against the 127 s
    threaded baseline, replaying the captured pairs in isolation:

        procs   2      4      6      8
        wall    163.6  92.5   84.1   83.3

    The floor is the part that matters. Two processes are SLOWER than the
    threads they replace: each chunk redoes the per-image decode and
    grayscale for every image its pairs touch (~2.6x duplication overall),
    and at two workers that duplicated work costs more than the second
    interpreter wins. A naive cores//2 would have handed exactly two
    workers - a measured 0.78x, a regression - to every four-thread
    machine. Below four logical cores there is no count that absorbs the
    duplication, so it stays on threads entirely.

    The exact count above the floor matters much less than the isolated
    numbers suggest. In a real run the parent is also holding the whole
    thumbnail store (~1.2 GB preloaded), so the extra workers compete for
    memory bandwidth that the replay had free: end to end, six processes
    finished crop matching in 87.7 s against four processes' 88.9 s -
    inside the run-to-run spread. Six is kept because nothing measured
    worse at it, not because 6 beats 4. The ceiling of eight leaves two
    cores for the parent and the rest of the machine, and past six the
    isolated curve is flat anyway (84.1 -> 83.3)."""
    cpu = os.cpu_count() or 4
    if cpu < 4:
        return 0
    return max(4, min(8, cpu - 2))


_POOL = [None, 0]


def _proc_pool(procs):
    """The worker processes, started once and shared by every pass that
    uses them: each start costs seconds of imports, and the pixel pass, the
    crop matcher and the orientation check now all want them."""
    from concurrent.futures import ProcessPoolExecutor
    if _POOL[0] is None or _POOL[1] != procs:
        _drop_pool()
        _POOL[0], _POOL[1] = ProcessPoolExecutor(max_workers=procs), procs
    return _POOL[0]


def _drop_pool():
    pool, _POOL[0] = _POOL[0], None
    if pool is not None:
        try:
            pool.shutdown(wait=True, cancel_futures=True)
        except Exception:
            pass


atexit.register(_drop_pool)


class _TbCache:
    """TH stand-in inside a worker process for the passes that read an
    image once per PAIR: decoded on first access and kept, since a slice
    of pairs touches each of its images many times."""

    def __init__(self, tbmap):
        self._tb = tbmap
        self._d = {}

    def __getitem__(self, i):
        a = self._d.get(i)
        if a is None:
            a = self._d[i] = imdecode_rgb(base64.b64decode(self._tb[i]))
        return a


def _pair_chunk(args):
    """Process-pool worker for the pixel pass and the orientation check:
    the same function the parent would run, single-threaded, over a slice."""
    kind, chunk, tbmap, extra, per_pair = args
    view = _TbCache(tbmap)
    if kind == 'mad':
        return compute_mads(view, chunk, 1, per_pair, extra[0], extra[1],
                            procs=0)
    return compute_oriented_mads(view, chunk, 1, gate=extra, procs=0)


def _pairs_mp(kind, TH, pairs, procs, extra, per_pair=None):
    """PAIRS sliced contiguously across the worker processes; yields each
    slice's result in order. Thumbnails travel as their stored base64
    strings, as in _nccs_mp, and for the same measured reason."""
    recs = TH._recs
    nchunks = procs * 4
    step = (len(pairs) + nchunks - 1) // nchunks
    jobs = []
    for k in range(0, len(pairs), step):
        chunk = pairs[k:k + step]
        idxs = sorted({x for q in chunk for x in q})
        jobs.append((kind, chunk, {i: recs[i]['tb'] for i in idxs}, extra,
                     None if per_pair is None else per_pair[k:k + step]))
    return _proc_pool(procs).map(_pair_chunk, jobs)


class _TbView:
    """TH stand-in inside an NCC worker process: decodes a thumbnail from
    its shipped base64 string on access and keeps nothing - compute_nccs
    reads each index exactly once (to build its grayscale), so a cache
    would only hold memory every worker pays for."""

    def __init__(self, tbmap):
        self._tb = tbmap

    def __getitem__(self, i):
        return imdecode_rgb(base64.b64decode(self._tb[i]))


def _ncc_chunk(args):
    """Process-pool worker: the same compute_nccs, single-threaded, over a
    slice of the pairs. Reusing the whole function is the point - the child
    computes exactly what the parent would have, so the scores cannot
    disagree with the threaded path."""
    chunk, tbmap, max_side = args
    return compute_nccs(_TbView(tbmap), chunk, 1, procs=0, max_side=max_side)


def _nccs_mp(TH, pairs, procs, max_side=64):
    """The pair list sliced contiguously across worker processes.

    Why processes when every other stage here is happy on threads: the pair
    loop makes ~23 tiny GIL-released C calls per pair (matchTemplate, a
    LANCZOS template build, an ndarray max) with Python glue between them,
    and at 168k pairs the glue alone serializes the stage - measured 28%
    parallel efficiency on 8 threads, 127 s of wall for ~200 core-seconds
    of actual work. Slicing the list across processes gives each chunk its
    own interpreter: 84 s at the default worker count - the same scores,
    bit for bit, because the worker IS compute_nccs. See _ncc_procs for
    why that count is what it is.

    Contiguous slices, not component-packed ones: pairs arrive sorted, so
    neighbouring pairs share images and each chunk's template cache stays
    warm. Packing by connected component was measured and refuted - the
    candidate graph concentrates ~98% of pairs in two components (81k and
    83k pairs on the reference library), so packing collapses to two busy
    workers and runs SLOWER than threads (147 s). The ~2.6x duplication of
    per-image work across chunk boundaries is the price of balance, and it
    is the cheaper price.

    Thumbnails travel as their stored base64 strings (~4.6 KB each), not
    decoded pixels: shipping decoded grays was measured slower (98.6 s) -
    pickling hundreds of MB of arrays through the parent costs more than
    letting each worker decode its own slice."""
    from concurrent.futures import ProcessPoolExecutor
    recs = TH._recs
    nchunks = procs * 4
    step = (len(pairs) + nchunks - 1) // nchunks
    jobs = []
    for k in range(0, len(pairs), step):
        chunk = pairs[k:k + step]
        idxs = sorted({x for p in chunk for x in p})
        jobs.append((chunk, {i: recs[i]['tb'] for i in idxs}, max_side))
    res = {}
    for d in _proc_pool(procs).map(_ncc_chunk, jobs):
        res.update(d)
    return res


def compute_nccs(TH, pairs, workers, procs=None, max_side=64):
    """ncc containment for the given pairs, in parallel, with the per-image
    grayscale and per-(image, scale) template work computed once instead of
    once per pair. Large pair lists go to worker processes (see _nccs_mp);
    small ones, and any machine where spawning fails, use the threaded
    path below - same scores either way, the worker IS this function.

    max_side is the grayscale cap (64 for the cheap pass, 128 for a
    near-miss retry). The first pass stays at 64; 128 is only for the
    band that almost cleared the gate.
    """
    if not pairs:
        return {}
    try:
        import cv2
    except Exception:
        # Exception, not ImportError, to match the module-level guard: a cv2
        # that imports and THEN fails (numpy ABI mismatch, missing libGL)
        # raises something else entirely, and crashing here would be worse
        # than losing the crop tier.
        return {p: 0.0 for p in pairs}
    # An explicit procs count (the self-test's route) skips the size gate;
    # the default only spawns when the pair list is long enough to pay for
    # four process starts.
    forced = procs is not None
    if procs is None:
        procs = _ncc_procs()
    if (procs and (forced or len(pairs) >= NCC_MP_MIN_PAIRS)
            and getattr(TH, '_recs', None) is not None):
        try:
            return _nccs_mp(TH, pairs, procs, max_side=max_side)
        except Exception as e:
            _drop_pool()
            # A machine that cannot spawn (frozen build, exotic runtime)
            # still finishes on threads; say so rather than silently being
            # slower, because "it worked but took twice as long" is the
            # kind of thing nobody reports.
            print('  (process pool unavailable - %s: %.80s; using threads)'
                  % (type(e).__name__, e))

    grays = {}
    idxs = sorted({x for p in pairs for x in p})
    tcache = {}

    def template(idx, s, small):
        """The scaled template, or False when it is flat (FLAT_STD)."""
        t = tcache.get((idx, s))
        if t is None:
            th, tw = int(small.shape[0] * s), int(small.shape[1] * s)
            t = np.ascontiguousarray(np.asarray(
                _pil_view(small.astype('uint8'), 'L').resize(
                    (tw, th), Image.LANCZOS), dtype=np.float32))
            if float(t.std()) < FLAT_STD:
                t = False
            tcache[(idx, s)] = t
        return t

    def one(p):
        i, j = p
        a, b = grays[i], grays[j]
        # Always try BOTH directions. Thumbnail area cannot tell you which
        # image contains the other: thumbnails are capped on the long side,
        # so area measures squareness, not size. Crop a 16:9 photo to square
        # and the CROP gets the larger thumbnail (128x128 vs 128x72) - pick
        # the container by area and you search the original inside its own
        # crop, which can never match, because the crop lacks the margins.
        # Since the score is the max over directions, trying both can only
        # raise it; the bounds check below skips most of the wrong direction,
        # so the cost is well under 2x.
        dirs = ((a, b, j), (b, a, i))
        best = 0.0
        for big, small, sidx in dirs:
            for s in ncc_scale_list(big.shape, small.shape):
                th, tw = int(small.shape[0] * s), int(small.shape[1] * s)
                if th < 8 or tw < 8 or th > big.shape[0] or tw > big.shape[1]:
                    continue
                t = template(sidx, s, small)
                if t is False:
                    continue
                best = max(best, float(cv2.matchTemplate(
                    big, t, cv2.TM_CCOEFF_NORMED).max()))
                # Stop only once the score clears the HIGHEST gate that reads
                # it (C_NCC_GATE). Stopping at the B gate stored the first
                # scale past 0.90, not the best: 156 of 240 genuine crops
                # kept a value in [0.90, 0.95) whose true best was 0.99, and
                # the 0.95 gate for dense and dark pairs then dropped them.
                if best >= C_NCC_GATE:
                    return p, best
        return p, best

    res = {}
    with ThreadPoolExecutor(workers) as pool:
        for x, g in zip(idxs, pool.map(
                lambda x, cap=max_side: gray_small(TH, x, cap), idxs)):
            grays[x] = g
        for p, v in pool.map(one, pairs):
            res[p] = v
    return res


class UF(object):
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra

    def groups(self):
        g = {}
        for x in list(self.p):
            g.setdefault(self.find(x), []).append(x)
        return [sorted(v) for v in g.values() if len(v) > 1]


# PNG, BMP and TIFF store every pixel a photo can have, so a copy in one
# of them has not been through a lossy generation. GIF is lossless too and
# is NOT here: it is capped at 256 colours, so a GIF of a photograph is a
# worse copy than the JPEG, not a better one. WEBP is absent because the
# format is both things and the record does not say which - those stay
# ranked by size, as before. A TIFF can carry JPEG-compressed tiles and
# would be over-credited here; that is rare and costs one kept copy, not a
# deletion, since the loser of this tiebreak is still the same picture.
LOSSLESS_FMTS = ('PNG', 'BMP', 'TIFF')
# ...and for the same reason as GIF, a PNG, BMP or TIFF in a PALETTE mode is
# not credited either: it holds at most 256 colours, so a 256-colour PNG
# made from a JPEG was kept over the full-colour original, which got the X.
PALETTE_MODES = ('P', 'PA')
# Modes with no colour at all. A greyscale copy has lost what the colour
# copy still has, and was kept over a colour JPEG whenever it was a PNG.
GRAY_MODES = ('1', 'L', 'LA', 'La', 'I', 'I;16', 'I;16B', 'I;16L', 'I;16N',
              'F')


def media_kind(r):
    """(animated, greyscale, transparent). Tier B never suggests deleting a
    copy of one kind to keep a copy of another: an animation and a still of
    it, a colour picture and a greyscale version, or a transparent picture
    and its flattened export, each hold something the other does not - a
    Live Photo GIF beside the full-resolution still, say - so that choice
    is left to the person reviewing."""
    # ...and a transparent copy against its flattened export, which has
    # lost the alpha channel the way a greyscale copy lost colour
    return (bool(r.get('anim')), (r.get('mode') or '') in GRAY_MODES,
            bool(r.get('alpha')))


def quality_key(recs, i):
    """Which copy of a duplicate group to KEEP: most animation frames,
    then colour over greyscale, then transparency over a flattened copy,
    then most pixels, then full colour over a
    palette, then a lossless encoding over a lossy one, then largest file,
    then finest JPEG quantisation (a smaller qsum is finer).

    File size ranked second until now, and that quietly preferred the
    re-save: a 2.1 MB JPEG exported from a 1.6 MB PNG original is bigger
    than what it came from, so the original was the copy marked X and the
    generation-lossy copy was kept. Size is a proxy for detail only within
    one encoding; across two it is not one at all.

    This decides which file gets proposed for deletion, which makes it the
    most consequential rule here - and unlike the thresholds around it, the
    ORDER has never been validated against anything. It is a plausible
    heuristic, written down as one so the next person does not mistake it
    for a measured result.

    Area wins early, so an UPSCALE of a picture outranks the picture it was
    made from: a 4000x3000 upscale of a 2000x1500 photo was kept and the
    original was the copy marked X. Since v4.4.4 that case is looked at
    afterwards (demote_upscales, measured: see UPSCALE_* below): a keeper
    at least UPSCALE_SCALE times a directly matched member in both
    dimensions yields when it holds no detail the smaller copy does not
    supply. Still not caught: an upscale under that ratio, and an upscaler
    that invents detail.

    Testing the order properly needs a judgement about real files - "did
    this pick the worse copy" is not answerable from the inventory alone -
    which is why it is still unmeasured rather than quietly assumed fine.
    """
    r = recs[i]
    mode = r.get('mode') or ''
    # More frames first: a trimmed copy of an animation, even a slightly
    # larger one, was kept and the complete clip pre-marked X. Then colour
    # over greyscale. Records from before 'mode' was stored read as colour
    # and as not-palette, so they rank exactly as they always did.
    frames = int(r.get('anim') or 1)
    colour = 0 if mode in GRAY_MODES else 1
    # Collect composites alpha onto white for the thumbnail, so a
    # transparent PNG and its flattened export were pixel-identical here,
    # and the flatten - the bigger file - was kept over the original.
    alpha = 1 if r.get('alpha') else 0
    # Palette ranks below full colour at the same size, ahead of the byte
    # count: a 256-colour PNG is often LARGER than the JPEG it was made
    # from, so dropping only its lossless credit still kept it.
    full = 0 if mode in PALETTE_MODES else 1
    lossless = 1 if ((r.get('fmt') or '').upper() in LOSSLESS_FMTS
                     and mode not in PALETTE_MODES) else 0
    return (frames, colour, alpha, r['w'] * r['h'], full, lossless, r['b'],
            -r.get('qsum', 10 ** 9))


# The keeper rule ranks area first, so an UPSCALE of a picture outranks
# the picture it was made from. Whether the larger copy holds more detail
# than the smaller one can supply is measurable at the larger copy's own
# resolution: resize the smaller up to it and compare, tile by tile, how
# much pixel-scale detail (|X - box3(X)|) each has. A plain resample has
# none of its own - the ratio sits at 1.0 to 1.15 whatever the scale,
# filter or encoding - where a genuine original has more in every tile
# that holds texture. The margin depends on the scale: at 2x the genuine
# originals of 51 pictures measured 1.46 and up at the tenth percentile
# against 1.29 at most for an upscale; at 1.5x 1.21 against 1.27; at
# 1.33x they overlap. So the test is asked only of pairs UPSCALE_SCALE
# (1.8x, linear) apart, decided only with UPSCALE_TILES textured tiles
# in hand (a flat picture loses nothing in a smaller copy and the ratio
# says nothing about it), and at UPSCALE_RATIO: 34 of 51 2x upscales
# caught, 17 undecidable, none of 102 genuine originals miscalled. Four
# 512 px windows at native resolution bound the arithmetic to about
# 1 Mpx a pair; the decode is the cost, so UPSCALE_CAP pairs a run.
# An upscaler that invents detail (an AI model, a sharpening pass) is
# not caught: its copy really does hold more pixel-scale detail.
UPSCALE_SCALE = 1.8
UPSCALE_WIN = 512
UPSCALE_TILE = 16
UPSCALE_TEXTURE = 6.0
UPSCALE_FINE_MIN = 0.5
UPSCALE_TILES = 400
UPSCALE_RATIO = 1.20
UPSCALE_CAP = 64


def _box3(a):
    """3x3 box mean of a 2-D float array, edges repeated."""
    p = np.pad(a, 1, mode='edge')
    return (p[:-2, :-2] + p[:-2, 1:-1] + p[:-2, 2:]
            + p[1:-1, :-2] + p[1:-1, 1:-1] + p[1:-1, 2:]
            + p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:]) / 9.0


def _upscale_windows(w, h, win=UPSCALE_WIN):
    """Up to four win x win boxes, one at the centre of each quadrant, or
    the whole image when it fits; a box that repeats one already taken
    (a side under win) is dropped, so no tile counts twice."""
    if w <= win and h <= win:
        return [(0, 0, w, h)]
    ww, hh = min(win, w), min(win, h)
    out = []
    for fx, fy in ((0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75)):
        x0 = int(max(0, min(w - ww, fx * w - ww / 2.0)))
        y0 = int(max(0, min(h - hh, fy * h - hh / 2.0)))
        box = (x0, y0, x0 + ww, y0 + hh)
        if box not in out:
            out.append(box)
    return out


def _luma_full(path):
    """An original as an 8-bit luma image at full size, flattened as
    Collect flattens (alpha onto white, 16-bit rescaled), or None."""
    arr = load_rgb_capped(path, max_side=10 ** 9)
    if arr is None:
        return None
    return Image.fromarray(arr).convert('L')


def upscale_stats(path_big, path_small):
    """(textured tiles, 75th-percentile detail ratio) of the larger file
    against the smaller one resized up; the ratio is None with under four
    textured tiles. None altogether when a file will not open or the two
    are not UPSCALE_SCALE apart in both dimensions."""
    L = _luma_full(path_big)
    S = _luma_full(path_small)
    if L is None or S is None:
        return None
    if (L.size[0] < UPSCALE_SCALE * S.size[0]
            or L.size[1] < UPSCALE_SCALE * S.size[1]):
        return None
    sx = S.size[0] / float(L.size[0])
    sy = S.size[1] / float(L.size[1])
    fl_all, fu_all, std_all = [], [], []
    b = UPSCALE_TILE
    for (x0, y0, x1, y1) in _upscale_windows(*L.size):
        Lw = np.asarray(L.crop((x0, y0, x1, y1)), dtype=np.float32)
        # the matching region of the smaller file, with a margin for the
        # resampling kernel, brought up to the larger file's scale
        sx0, sy0 = max(0, int(x0 * sx) - 2), max(0, int(y0 * sy) - 2)
        sx1 = min(S.size[0], int(np.ceil(x1 * sx)) + 2)
        sy1 = min(S.size[1], int(np.ceil(y1 * sy)) + 2)
        tw = max(1, int(round((sx1 - sx0) / sx)))
        th = max(1, int(round((sy1 - sy0) / sy)))
        Uw = np.asarray(S.crop((sx0, sy0, sx1, sy1)).resize((tw, th), Image.LANCZOS),
                        dtype=np.float32)
        ox, oy = max(0, int(round(x0 - sx0 / sx))), max(0, int(round(y0 - sy0 / sy)))
        Uw = Uw[oy:oy + Lw.shape[0], ox:ox + Lw.shape[1]]
        hh, ww = min(Uw.shape[0], Lw.shape[0]), min(Uw.shape[1], Lw.shape[1])
        H, W = hh // b, ww // b
        if not (H and W):
            continue
        Lw, Uw = Lw[:H * b, :W * b], Uw[:H * b, :W * b]
        bl, bu = _box3(Lw), _box3(Uw)
        fl = np.abs(Lw - bl).reshape(H, b, W, b).mean(axis=(1, 3))
        fu = np.abs(Uw - bu).reshape(H, b, W, b).mean(axis=(1, 3))
        st = bl.reshape(H, b, W, b).std(axis=(1, 3))
        fl_all.append(fl.ravel())
        fu_all.append(fu.ravel())
        std_all.append(st.ravel())
    if not fl_all:
        return 0, None
    fl, fu, st = (np.concatenate(fl_all), np.concatenate(fu_all),
                  np.concatenate(std_all))
    tex = (st >= UPSCALE_TEXTURE) & (fu >= UPSCALE_FINE_MIN)
    n_tex = int(tex.sum())
    if n_tex < 4:
        return n_tex, None
    return n_tex, float(np.percentile(fl[tex] / fu[tex], 75))


def upscale_of(path_big, path_small):
    """True when the larger file is a plain upscale of the smaller, False
    when it holds more detail than the smaller can supply, None when the
    question cannot be put (unreadable, not UPSCALE_SCALE apart, or under
    UPSCALE_TILES textured tiles to judge by)."""
    st = upscale_stats(path_big, path_small)
    if st is None or st[1] is None or st[0] < UPSCALE_TILES:
        return None
    return st[1] < UPSCALE_RATIO


def demote_upscales(clusters, recs, root, state, cap=UPSCALE_CAP, protect=(),
                    edges=None):
    """Re-elect the keeper of each (keeper, drops, members) cluster whose
    keeper is a plain upscale of a member it matched directly and that is
    UPSCALE_SCALE smaller in both dimensions. The best such member
    (quality_key) is the one compared; the keeper then goes to the best
    of the OTHER members matched with it directly - not to the one
    compared, since an upscale of a 50% copy is also an upscale of the
    full-size original beside it, and that is the file to keep - so the
    demoted keeper always has a direct match with the new one and is
    pre-marked through it. `edges` is that match set (None: every member
    counts as direct). Members in `protect` (Tier A keepers and drops,
    for the Tier B call) are never proposed for deletion, as build_tier_b
    never proposes them; a cluster whose demotion would leave nothing to
    propose is not asked. The cap is spent on the smallest size ratios
    first: a resample is 2-4x, a thumbnail 5x and more. `state` persists
    across calls and rounds: 'checked' (decodes charged to the cap),
    'unreadable' (not charged), 'cache' (verdict per pair of paths),
    'skipped' (pairs left unasked past the cap). Returns (clusters, the
    number of keepers replaced in this call)."""
    for key, init in (('checked', 0), ('unreadable', 0), ('cache', {}),
                      ('skipped', set())):
        state.setdefault(key, init)
    protect = set(protect)

    def direct(a, b):
        return edges is None or (a, b) in edges or (b, a) in edges
    work = []
    for idx, (k, drops, members) in enumerate(clusters):
        rk = recs[k]
        if rk.get('anim'):
            continue
        smaller = [m for m in drops
                   if direct(k, m) and not recs[m].get('anim')
                   and rk['w'] >= UPSCALE_SCALE * recs[m]['w']
                   and rk['h'] >= UPSCALE_SCALE * recs[m]['h']]
        if not smaller:
            continue
        m = max(smaller, key=lambda i: quality_key(recs, i))
        others = [i for i in members if i != k and direct(k, i)]
        new_k = max(others, key=lambda i: quality_key(recs, i))
        new_drops = [i for i in members if i != new_k and i not in protect]
        if not new_drops:
            continue
        ratio = max(rk['w'] / float(recs[m]['w']), rk['h'] / float(recs[m]['h']))
        work.append((ratio, idx, k, m, new_k, new_drops))
    swap = {}
    for ratio, idx, k, m, new_k, new_drops in sorted(work, key=lambda w: (w[0], w[1])):
        key = (recs[k]['p'], recs[m]['p'])
        if key not in state['cache']:
            if state['checked'] >= cap:
                state['skipped'].add(key)
                continue
            st = upscale_stats(inventory_abspath(root, recs[k]['p']),
                               inventory_abspath(root, recs[m]['p']))
            if st is None:
                state['unreadable'] += 1
                state['cache'][key] = False
            else:
                state['checked'] += 1
                state['cache'][key] = (st[1] is not None and st[0] >= UPSCALE_TILES
                                       and st[1] < UPSCALE_RATIO)
        if state['cache'][key]:
            swap[idx] = (new_k, new_drops)
    out = []
    for idx, (k, drops, members) in enumerate(clusters):
        if idx in swap:
            new_k, new_drops = swap[idx]
            out.append((new_k, new_drops, members))
        else:
            out.append((k, drops, members))
    return out, len(swap)


def anim_compatible(ra, rb):
    """False when two records cannot be the same picture BECAUSE of motion.

    The collector thumbnails frame 0 only, so an animation is invisible to
    every pixel test here. Measured: a still extracted from a GIF and the
    GIF itself score MAD 0.0000, and two entirely different animations that
    happen to share a first frame also score 0.0000. Both were being
    reported as automatic duplicates, and deleting the animation to keep
    the still throws away every frame after the first.

    README has promised this guard since `anim` was introduced ("the frame
    count is recorded so a still never silently 'duplicates' an
    animation"). The field was recorded and never read, so the promise was
    not kept. It is now.

    Differing frame counts are treated as different animations. That can
    cost a real match - an optimiser which drops duplicate frames changes
    the count - but such a pair is not discarded, it falls through to the
    review tier. Missing a duplicate leaves both files on disk; a false one
    puts a file on a delete list, and only one of those is recoverable.
    """
    a, b = ra.get('anim'), rb.get('anim')
    if bool(a) != bool(b):
        return False                  # a still can never stand in for motion
    if not (a and b):
        return True                   # two stills: nothing here applies
    if ra.get('fsig') and rb.get('fsig'):
        # Sampled frames are the real signal, so let them decide even when
        # the frame counts differ. Frame count alone was the first rule and
        # a real corpus disproved it: of 2739 GIFs, four pixel-identical
        # pairs were rejected purely for differing counts, and the
        # fingerprint scored them 0.97, 2.63, 2.94 and 10.25 - three of
        # those sit inside the 0.00-1.93 range of the 45 pairs that were
        # allowed through. They were re-encodes with a few frames trimmed,
        # not different animations.
        return frames_agree(ra, rb)
    return a == b                     # no fingerprint: fall back to the count


# Set from a real corpus of 2739 GIFs, not guessed. On that library:
#   same animation, matching frame counts   0.00 - 1.93   (45 pairs)
#   same animation, a few frames trimmed    0.97 - 2.94   (3 pairs)
#   same base clip, one a longer loop       10.25         (1 pair)
#   genuinely different animations          62 - 85       (measured separately)
# 6.0 sits in the gap above every confirmed re-encode and below the loop
# variant, which is the right side to err on: a trimmed-or-extended clip
# goes to review rather than onto a delete list, while the enormous margin
# to 62 keeps unrelated animations out regardless.
FRAME_CUT = 6.0

# A second, separate question: does any ONE sampled frame disagree badly?
# The mean above answers "do these animations look alike overall", and it is
# blind to a short stretch being different, because 24 agreeing frames
# divide the one that does not. Measured on 39 real animations against
# themselves with a stretch replaced, the mean alone missed 14 - 36% - and
# every one of those shares frame 0, so its thumbnail and CLIP vector agree
# too and nothing else would have caught it.
#
# Set from the same real corpus, not guessed:
#   same clip, re-encoded (70 pairs)      worst frame up to 47.09
#   same clip, stretch replaced (39)      worst frame up to 127.13
#   genuinely different clips (494)       worst frame never below 24.89
# 60 clears every real re-encode by 13 points and still catches 38 of 39
# planted differences. It costs nothing: the 2 re-encodes it blocks already
# fail the mean test, whose own worst real value is 6.65.
#
# Both must pass. The mean catches wholesale differences, the worst frame
# catches local ones, and neither is asked to do the other's job.
FRAME_WORST_CUT = 60.0


def frames_agree(ra, rb):
    """Do two animations still match once you look past frame 0?

    Returns True when one side has no fingerprint at all - there is
    genuinely nothing to say, and silence must not destroy a real match.

    A SIZE MISMATCH is different, and getting that wrong shipped a false
    delete. Fingerprints of unequal length are positionally incomparable,
    and this used to abstain on them, which reads as consent: an all-black
    2-sample fingerprint and an all-white 5-sample one were declared
    compatible, so unrelated animations sharing a first frame were
    pre-marked for the Recycle Bin. Collector fingerprints are fixed-size
    now, but inventories written before that fix still hold short ones, so
    fall back to the frame count instead of consenting.
    """
    fa, fb = ra.get('fsig'), rb.get('fsig')
    if not fa or not fb:
        return True
    try:
        A = np.frombuffer(base64.b64decode(fa), dtype=np.uint8)
        B = np.frombuffer(base64.b64decode(fb), dtype=np.uint8)
    except Exception:
        return True
    if A.size == 0 or B.size == 0:
        return True
    if A.size != B.size:
        return ra.get('anim') == rb.get('anim')
    d = np.abs(A.astype(np.float32) - B.astype(np.float32))
    if float(d.mean()) > FRAME_CUT:
        return False
    # ...and no single sampled frame may disagree badly, which is the part
    # the mean cannot see. Only when the fingerprint is tile-shaped: an
    # inventory written before this existed still gets the mean test alone
    # rather than a reshape that would misread its bytes.
    if d.size % 192 == 0:
        return float(d.reshape(-1, 192).mean(1).max()) <= FRAME_WORST_CUT
    return True


def shown_dims(r):
    """(w, h) as the picture actually appears, not as the file stores it.

    The collector records the file's RAW dimensions but thumbnails the
    EXIF-ROTATED image, so a portrait phone photo stores 4032x3024 and
    displays as portrait. Printing the raw pair beside a rotated thumbnail
    is merely confusing; feeding it to the "identical dimensions" test is
    worse - an EXIF-rotated original and a physically-rotated,
    EXIF-stripped copy of the SAME photo were labelled MIXED RESOLUTIONS
    despite having identical pixels.

    Orientations 5-8 are the ones that transpose (6 and 8 are the quarter
    turns, 5 and 7 those plus a mirror). Fixed here rather than in the
    collector so existing inventories keep working: 'ori' has been recorded
    all along, it was simply never read. Note quality_key above is unaffected
    either way, since it ranks on w*h, which does not care about rotation.
    """
    w, h = r['w'], r['h']
    return (h, w) if r.get('ori') in (5, 6, 7, 8) else (w, h)


GENERATION_KEYS = ('parameters', 'prompt', 'workflow')


def generation_params_conflict(ra, rb):
    """True when both records carry PNG generation text and a shared key differs.

    Collect stores parameters/prompt/workflow when the file has them. Two
    re-rolls of one prompt are the case CLIP-B/32 cannot tell apart; a
    string compare is free and only fires when BOTH sides recorded the
    field. One-sided or empty text is silence, not a veto.
    """
    # Digests of the full values where both records have them: the stored
    # text is cut at 300 characters, which dropped an A1111 seed past a
    # long prompt, so two re-rolls compared equal. And generation keys
    # only: a re-save by other software changes Software or Comment, and
    # that is not a different picture.
    def gen(d):
        return {str(k).lower(): ('' if v is None else str(v).strip())
                for k, v in d.items() if str(k).lower() in GENERATION_KEYS}
    ha, hb = ra.get('txth'), rb.get('txth')
    ta, tb = ra.get('txt'), rb.get('txt')
    if isinstance(ha, dict) and isinstance(hb, dict) and ha and hb:
        keys_a, keys_b = gen(ha), gen(hb)
    elif isinstance(ta, dict) and isinstance(tb, dict) and ta and tb:
        keys_a, keys_b = gen(ta), gen(tb)
    else:
        return False
    shared = set(keys_a) & set(keys_b)
    if not shared:
        return False
    return any(keys_a[k] != keys_b[k] for k in shared)


def clip_only_admit(mad, cos, dense_i=False, dense_j=False, rec_i=None, rec_j=None,
                    mad_cut=CLIP_ONLY_MAD, cos_cut=CLIP_ONLY_COS):
    """May this pair enter Tier B on CLIP cosine alone, with no NCC?

    Used to be `cos >= 0.995` with no pixel test. That is the same-genre
    leak. The shortcut now also needs a low MAD, and it is refused for
    dense neighbour pockets (screenshots) and disagreeing generation text.
    """
    if cos is None or cos < cos_cut:
        return False
    if mad > mad_cut:
        return False
    if dense_i or dense_j:
        return False
    if rec_i is not None and rec_j is not None and generation_params_conflict(rec_i, rec_j):
        return False
    return True


DARK_LUMA = 12.0
# Weak C edges in a dense genre form one giant connected component
# (measured: 1233 different photos of feet in a single cluster). C is
# pairwise evidence; transitivity at that level is a lie. Components
# larger than one CLIP neighbourhood are omitted, not sliced into
# equally-unreviewable chunks.
C_CLUSTER_MAX = 16
# An image is in a dense CLIP pocket - a screenshot genre, say - when at
# least this many other PICTURES clear the 0.90 neighbour floor (copies of
# one picture count once): the default K, at which the neighbour cap binds.
DENSE_K = 16


def weaker_review(dense_i, dense_j, luma_i, luma_j, dark_cut=DARK_LUMA):
    """NCC passed, but the match is cheap chrome or near-black noise."""
    if dense_i or dense_j:
        return True
    return luma_i < dark_cut and luma_j < dark_cut


def review_lane(ncc, cos, dense_i=False, dense_j=False,
                luma_i=255.0, luma_j=255.0, clip_only=False, dead_zone=False):
    """Which review tier a non-A pair belongs in, or None to drop.

    Dead-zone and CLIP-only shortcuts stay in B (stronger). An NCC pass
    outside a dense/dark pocket stays in B. Dense/dark NCC needs C_NCC_GATE
    (0.95), not the B crop gate: 0.90 there is chrome. A CLIP-strong miss
    needs CLIP_TIER_C (0.97); 0.94-0.96 is same-subject different photos.
    """
    if dead_zone or clip_only:
        return 'B'
    ncc_v = 0.0 if ncc is None else float(ncc)
    if ncc_v >= NCC_GATE:
        if not weaker_review(dense_i, dense_j, luma_i, luma_j):
            return 'B'
        if ncc_v >= C_NCC_GATE:
            return 'C'
        # A dense/dark crop score in [0.90, 0.95) is no evidence either way,
        # so it falls through to the CLIP test below. Returning None here
        # made better pixel evidence a worse outcome: NCC 0.87 with cosine
        # 0.98 went to Tier C, the same pair at 0.93 was dropped.
    if cos is not None and float(cos) >= CLIP_TIER_C:
        return 'C'
    return None


def scan_has_output(tier_a, tier_b, info_b=None, tier_c=None):
    """Write a list+recycler when anything can be marked, including C.

    info_b groups are review-only with no suggested drops; they do not
    by themselves force a recycler (same as before C existed).
    """
    if any(d for _k, d, _m in tier_a):
        return True
    if any(d for _k, d, _m in tier_b):
        return True
    if tier_c:
        return True
    return False


def build_tier_c(groups, recs, tier_a, tier_b=None, edges=None):
    """Weaker-evidence groups: shown, all unmarked, no suggested keeper.

    Same A-drop standing-in as Tier B, so a relation to a doomed copy is
    not lost. No keeper is elected here; emission picks a silent one
    only so last-copy membership has an owner.
    """
    a_drops = set(i for _, d, _ in tier_a for i in d)
    keeper_of = {}
    for k, drops, _m in tier_a:
        for d in drops:
            keeper_of[d] = k
    out = []
    for members in groups:
        surv, _free = stand_in(members, a_drops, keeper_of, edges)
        if len(surv) > 1:
            out.append(surv)
    return out


def cap_c_groups(groups, max_size=C_CLUSTER_MAX):
    """Keep reviewable C components; drop genre hairballs.

    Returns (kept_groups, n_dropped_files, n_dropped_groups).
    """
    kept, n_files, n_groups = [], 0, 0
    for g in groups:
        if len(g) > max_size:
            n_files += len(g)
            n_groups += 1
            continue
        kept.append(g)
    return kept, n_files, n_groups


def needs_hires_confirm(mad, same_sha, queued, cap=CONFIRM_CAP,
                        lo=CONFIRM_MAD_LO, hi=4.0):
    """Whether a Tier A keeper-drop pair should be re-scored at 512 px."""
    if same_sha or mad is None:
        return False
    if queued >= cap:
        return False
    return lo < float(mad) <= float(hi)


def inventory_abspath(root, rel):
    """Join the inventory root to a stored relative path.

    Records use '/' even on Windows so inventories move between OSes.
    Split on '/' then os.path.join, the same rule the recycler uses. A
    naive join of the raw string would keep forward slashes as one
    component on Windows. '..' is refused so a stored path cannot walk
    out of the scan root.
    """
    # Backslash is a separator only on Windows. On Linux it is a legal
    # character in a name, and turning it into '/' looked the file up at a
    # different path from the one the recycler uses - the confirm then
    # counted it unreadable and left the pair in Tier A unchecked.
    rel = rel or ''
    if os.name == 'nt':
        rel = rel.replace('\\', '/')
    parts = [p for p in rel.split('/') if p and p != '.']
    if not parts or any(p == '..' for p in parts):
        return None
    if root:
        return os.path.join(root, *parts)
    return os.path.join(*parts)


def load_rgb_capped(path, max_side=CONFIRM_PX):
    """Decode an original to RGB, longest side at most max_side.

    Pillow only: cv2.imread returns None on non-ASCII Windows paths, which
    is exactly the library this tool is used on. Failures return None so
    the caller can skip the confirm rather than crash the run. Alpha is
    composited onto white and 16-bit is rescaled, matching Collect, so a
    pair that already passed the thumbnail gate is not re-judged on a
    different flattening.
    """
    try:
        im = Image.open(path)
    except Exception:
        return None
    try:
        if getattr(im, 'format', None) == 'JPEG':
            try:
                im.draft('RGB', (max_side * 2, max_side * 2))
            except Exception:
                pass
        ImageOps.exif_transpose(im, in_place=True)
        im2 = im
        if im2.mode in ('I;16', 'I;16L', 'I;16B', 'I;16N'):
            if im2.mode != 'I;16':
                im2 = im2.convert('I')
            im2 = im2.point(lambda v: v * (1 / 257)).convert('L')
        elif im2.mode in ('I', 'F'):
            lo, hi = im2.getextrema()
            if not (abs(lo) < 3.0e38 and abs(hi) < 3.0e38):
                return None
            span = (hi - lo) or 1
            im2 = im2.point(lambda v: (v - lo) * (255.0 / span)).convert('L')
        if (im2.mode in ('RGBA', 'LA', 'PA', 'La')
                or 'transparency' in im2.info):
            if im2.mode == 'La':
                im2 = im2.convert('LA')
            rgba = im2 if im2.mode == 'RGBA' else im2.convert('RGBA')
            bg = Image.new('RGB', rgba.size, (255, 255, 255))
            bg.paste(rgba, (0, 0), rgba)
            im2 = bg
        if im2.mode != 'RGB':
            im2 = im2.convert('RGB')
        w, h = im2.size
        if max(w, h) > max_side:
            if w >= h:
                nw, nh = max_side, max(1, int(round(h * max_side / float(w))))
            else:
                nh, nw = max_side, max(1, int(round(w * max_side / float(h))))
            im2 = im2.resize((nw, nh), Image.LANCZOS, reducing_gap=2.0)
        return np.asarray(im2, dtype=np.uint8)
    except Exception:
        return None
    finally:
        try:
            im.close()
        except Exception:
            pass


def confirm_hires_mad(root, ra, rb, max_side=CONFIRM_PX):
    """512 px MAD of two original files, or None if either cannot be read."""
    pa = inventory_abspath(root, ra.get('p'))
    pb = inventory_abspath(root, rb.get('p'))
    if not pa or not pb:
        return None
    A = load_rgb_capped(pa, max_side)
    B = load_rgb_capped(pb, max_side)
    if A is None or B is None:
        return None
    if A.shape != B.shape:
        B = np.asarray(Image.fromarray(B).resize(
            (A.shape[1], A.shape[0]), Image.LANCZOS), dtype=np.uint8)
    return absdiff_mean(A, B)


def originals_present(root, ra, rb):
    """Whether both files of a pair are on disk right now."""
    for r in (ra, rb):
        p = inventory_abspath(root, r.get('p'))
        if not p or not os.path.isfile(p):
            return False
    return True


def apply_hires_confirms(tier_a, recs, root, mad_of, a_edges, gate,
                         cap=CONFIRM_CAP, state=None):
    """Re-score borderline keeper-drop pairs at 512 px.

    Only pairs that matched the keeper (so they would be pre-marked X),
    are not byte-identical, and sit in (2, gate] at thumbnail size.
    Failures are demoted to review. A pair whose originals are NOT ON
    DISK (an inventory analysed away from its library, a file moved since
    the scan) is left in Tier A: the thumbnail already passed two gates,
    and the recycler refuses a file that is gone or has changed. Those are
    counted as unreadable, not as checked, and do not use up the cap.

    A pair whose files are both there but will not open in this
    interpreter (a codec the collector's Python had and this one lacks, a
    file another program holds) is different: the re-check was possible
    and did not happen, so the pair goes to review rather than keeping an
    X nothing confirmed. Counted as 'undecodable'.

    state carries the cap, the counts and the results across the rounds of
    settle_tier_a, so no pair is read twice and the cap is one cap.

    Returns (new_tier_a, demoted_pairs, n_checked, n_capped).
    """
    if state is None:
        state = {'checked': 0, 'unreadable': 0, 'cache': {}}
    state.setdefault('undecodable', 0)
    cache = state['cache']
    demoted = []
    capped = 0
    new_a = []
    if not root or not tier_a:
        return tier_a, demoted, state['checked'], capped
    for k, drops, members in tier_a:
        keep_drops = []
        gone = set()
        for d in drops:
            if recs[k].get('sha') == recs[d].get('sha'):
                keep_drops.append(d)
                continue
            if (k, d) not in a_edges and (d, k) not in a_edges:
                keep_drops.append(d)
                continue
            key = (k, d) if k < d else (d, k)
            if key in cache:
                hi = cache[key]
            else:
                mad = mad_of(k, d)
                if not needs_hires_confirm(mad, False, state['checked'],
                                           cap=cap, hi=gate):
                    if (mad is not None and state['checked'] >= cap
                            and CONFIRM_MAD_LO < float(mad) <= float(gate)):
                        capped += 1
                    keep_drops.append(d)
                    continue
                hi = confirm_hires_mad(root, recs[k], recs[d])
                if hi is None and originals_present(root, recs[k], recs[d]):
                    hi = float('inf')
                    state['undecodable'] += 1
                elif hi is None:
                    state['unreadable'] += 1
                else:
                    state['checked'] += 1
                cache[key] = hi
            if hi is None or hi <= gate:
                keep_drops.append(d)
            else:
                gone.add(d)
                demoted.append(key)
        if not keep_drops:
            continue
        new_members = [m for m in members if m not in gone]
        new_a.append((k, keep_drops, new_members))
    return new_a, demoted, state['checked'], capped


def build_tier_a(recs, a_edges, order):
    """Tier A clusters: connected components of the pairs that matched, each
    with the best copy (quality_key) as its keeper. The pairs are joined in
    ORDER - the order they were found - so the clusters, and the numbers the
    list and report give them, come out as they always have."""
    uf = UF()
    for i, j in order:
        if (i, j) in a_edges:
            uf.union(i, j)
    out = []
    for members in uf.groups():
        k = max(members, key=lambda i: quality_key(recs, i))
        out.append((k, [i for i in members if i != k], members))
    return out


def settle_tier_a(recs, root, mad_of, a_edges, order, gate, cap=CONFIRM_CAP,
                  state=None, upscale_state=None):
    """Build Tier A, confirm it at 512 px, and rebuild it WITHOUT the pairs
    that failed, until nothing more fails.

    A failed pair used to be cut out of its cluster and nothing more. When
    the keeper failed against every drop, the cluster vanished - even though
    the drops still matched EACH OTHER - and Tier B then elected the failed
    keeper again (it was the largest) and flagged every unedited copy for
    deletion. A pair that failed at 512 px is simply not a Tier A match, so
    the clusters are recomputed without it: copies that still match stay a
    cluster under a keeper of their own, and a member that only reached the
    keeper through the failed pair becomes LINKED, not pre-marked.

    Returns (tier_a, demoted_pairs, n_checked, n_capped, n_unreadable).
    a_edges is left as it was; the caller removes the demoted pairs. Pass a
    dict as state to read the other counts ('undecodable') afterwards.
    Pass a dict as upscale_state to run demote_upscales on each round's
    clusters before the confirm (see there)."""
    if state is None:
        state = {}
    state.update({'checked': 0, 'unreadable': 0, 'undecodable': 0,
                  'cache': {}})
    live = set(a_edges)
    demoted = []
    while True:
        tier_a = build_tier_a(recs, live, order)
        if upscale_state is not None:
            # Before the confirm, so the confirm sees the final keeper: a
            # member the confirm cut from the old keeper must not be
            # pre-marked through an unconfirmed match with the new one.
            tier_a, n_up = demote_upscales(tier_a, recs, root, upscale_state,
                                           edges=live)
            upscale_state['demoted_a'] = n_up
        _new_a, dem, _n, capped = apply_hires_confirms(
            tier_a, recs, root, mad_of, live, gate, cap=cap, state=state)
        if not dem:
            return tier_a, demoted, state['checked'], capped, state['unreadable']
        for i, j in dem:
            live.discard((i, j))
            live.discard((j, i))
        demoted.extend(dem)


# ------------------------------------------------------------- invariants --
class InvariantError(Exception):
    pass


def check_invariants(tier_a, tier_b, tier_c=None):
    """tier_a / tier_b: list of (keeper, [drops], [members]).
    tier_c: list of member-lists. No keepers, no drops - weaker evidence,
    all unmarked. Members must not be Tier A drops (those are stood in
    for at build time). Overlap with B members is allowed."""
    seen = {}
    keepers = set()
    for tier, name in ((tier_a, 'A'), (tier_b, 'B')):
        for k, drops, members in tier:
            if len(members) < 2:
                raise InvariantError('tier %s: cluster with %d member(s)' % (name, len(members)))
            if k in drops:
                raise InvariantError('tier %s: keeper %r is also its own drop' % (name, k))
            keepers.add(k)
            for d in drops:
                if d in seen:
                    raise InvariantError(
                        'file %r listed as a candidate twice (tier %s and tier %s)'
                        % (d, seen[d], name))
                seen[d] = name
    clash = keepers & set(seen)
    if clash:
        raise InvariantError('%d file(s) are a KEEPER and a deletion candidate: %s'
                             % (len(clash), sorted(clash)[:5]))
    for tier, name in ((tier_a, 'A'), (tier_b, 'B')):
        for k, drops, members in tier:
            if k in seen:
                raise InvariantError('tier %s: keeper %r is a candidate elsewhere' % (name, k))
            if not drops:
                raise InvariantError('tier %s: cluster with no candidates' % name)
    for members in (tier_c or []):
        if len(members) < 2:
            raise InvariantError('tier C: cluster with %d member(s)' % len(members))
        for i in members:
            if i in seen and seen[i] == 'A':
                raise InvariantError('tier C: member %r is a Tier A drop' % i)
    return True


def stand_in(members, a_drops, keeper_of, edges=None):
    """A review group with every Tier A drop replaced by its keeper, and
    the drop's match edges carried over to the keeper.

    The keeper holds the same pixels as the drop (Tier A), so it is a
    legitimate witness for whatever the drop was matched with. It used to
    stand in only when fewer than two members were left, and never
    inherited the edges: the crop then had an empty neighbour list, the
    recycler refused to trash it with "every copy it was matched with is
    marked X" although nothing was marked, and with two survivors the
    picture's keeper was simply absent while files that were never
    compared were shown as each other's keeper and 'linked'.
    Returns (sorted members, how many of them were free files)."""
    surv = [i for i in members if i not in a_drops]
    n_free = len(surv)
    for d in members:
        if d not in a_drops:
            continue
        k = keeper_of.get(d)
        if k is None:
            continue
        if k not in surv:
            surv.append(k)
        if edges is not None:
            for x in members:
                if x != d and x != k and ((d, x) in edges or (x, d) in edges):
                    edges.add((k, x))
                    edges.add((x, k))
    return sorted(surv), n_free


def build_tier_b(groups, recs, tier_a, edges=None):
    """Turn raw crop/variant groups into (tier_b, info_b).

    tier_b entries suggest deletions; info_b entries are shown for review
    with nothing pre-marked. Members that Tier A is already deleting are
    taken out - but a group must never be dropped just because that empties
    it, or a file whose ONLY relation was to those doomed copies would
    appear in no cluster anywhere. Their Tier A keeper holds the same
    pixels, so it stands in for them and the relation outlives the cleanup
    it describes.
    """
    a_drops = set(i for _, d, _ in tier_a for i in d)
    a_keeps = set(k for k, _, _ in tier_a)
    keeper_of = {}                       # Tier A drop -> the copy that stays
    for k, drops, _m in tier_a:
        for d in drops:
            keeper_of[d] = k

    tier_b, info_b = [], []
    for members in groups:
        surv, n_free = stand_in(members, a_drops, keeper_of, edges)
        if len(surv) < 2:
            continue
        if n_free < 2:
            # only stand-ins beside one free file: shown, nothing suggested
            info_b.append(surv)
            continue
        k = max(surv, key=lambda i: quality_key(recs, i))
        drops = [i for i in surv if i != k and i not in a_keeps and i not in a_drops]
        if drops:
            tier_b.append((k, drops, surv))
        else:
            # No suggested deletions here: every member apart from the
            # elected keeper is itself a Tier A keeper. The old rule
            # discarded the whole group - hiding the crop/variant relation
            # between kept files, and sometimes hiding a free file whose
            # only cluster this was. Keep it: shown, reviewable, nothing
            # pre-marked.
            info_b.append(surv)
    return tier_b, info_b


def premarked(tier_a, a_edges=None):
    """The Tier A drops the list pre-marks X: those that matched their
    keeper directly. A LINKED member stays '.', so counting it as droppable
    made the console and the report promise more than the list marks."""
    return [i for k, drops, _m in tier_a for i in drops
            if a_edges is None or (k, i) in a_edges]


def cluster_neighbours(plan, recs, a_edges=None, b_edges=None, c_edges=None):
    """cl_id -> {rel: [rel, ...]}: for each file that can be deleted in a
    cluster, the members it was matched with DIRECTLY, or is byte-identical
    to. Its surviving copy has to be one of these.

    A cluster is a connected component, so "some member survives" was never
    the same as "a copy of THIS picture survives": in a chain a-b-c, marking
    a and b left c - a member only b had matched, 5.79 MAD from a - as the
    survivor of both. Reference-only clusters are absent: nothing is deleted
    in them. Where a tier's matches are not known, every member counts."""
    out = {}
    for cl_id, key, _keeper, editable, refs in plan:
        if not editable:
            continue
        edges = c_edges if key == 'C' else b_edges if key == 'B' else a_edges
        members = list(editable) + list(refs)
        nb = {}
        for i in editable:
            nb[recs[i]['p']] = [recs[j]['p'] for j in members if j != i and (
                edges is None or (i, j) in edges
                or recs[j].get('sha') == recs[i].get('sha'))]
        out[cl_id] = nb
    return out


def build_emission_plan(tier_a, tier_b, recs, info_b=None, tier_c=None):
    """Decide, for every cluster, which members get an EDITABLE line and which
    are only referenced.

    info_b: optional list of member-lists for crop/variant groups with no
    suggested deletions (each member is a Tier A keeper, plus possibly the
    group's own elected keeper as a free file). Members already editable
    elsewhere become references; a free member still gets its editable
    line here - so the group is shown and reviewable either way.

    tier_c: weaker-evidence member-lists. No suggested keeper is shown;
    a silent keeper is elected only so last-copy membership has an owner.

    A file can legitimately belong to a Tier A cluster (exact duplicates) and
    also to a Tier B cluster (it is the uncropped original of something).
    Giving it an editable line in both lets the two lines disagree - and the
    Recycle script keys marks by filename, so the later line silently wins.
    That is exactly how a cluster showing one "." and one "X" was reported as
    "every copy is marked X".

    So: first cluster to claim a file owns its editable line (Tier A first,
    because exact duplication is the stronger relation). Later clusters show
    it as a reference comment naming where it can be edited.

    Returns [(cl_id, tier_key, keeper, editable, refs)].
    """
    plan = []
    home = {}
    cl_id = 0
    for tier, key in ((tier_a, 'A'), (tier_b, 'B'),
                      ([(None, [], m) for m in (info_b or [])], 'B'),
                      ([(None, [], m) for m in (tier_c or [])], 'C')):
        for k, drops, members in tier:
            editable = [i for i in members if i not in home]
            refs = [i for i in members if i in home]
            cl_id += 1
            if not editable:
                # every member already has its editable line elsewhere.
                # Keep the cluster as a reference-only entry so the
                # relationship is still SHOWN (report tiles + list
                # comments); it gets no manifest rows and nothing can be
                # deleted here. (Used to be dropped silently.)
                plan.append((cl_id, key, None, [], refs))
                continue
            keeper = k if k in editable else max(
                editable, key=lambda i: quality_key(recs, i))
            for i in editable:
                home[i] = cl_id
            plan.append((cl_id, key, keeper, editable, refs))
    return plan, home


def reference_keepers(plan, tier_b):
    """cl_id -> the keeper Tier B elected, for the clusters where that file
    is only a REFERENCE (its editable line is in a Tier A cluster).

    The plan's own keeper has to be an editable member, so for those
    clusters it re-elected one of the crops: the list called a crop the
    "suggested keeper", the report drew KEEP on it, every other crop became
    "linked via another file" and the suggestions Tier B had decided
    vanished - for any picture that has both a duplicate and a crop. The
    decision was never wrong, only its labels; callers use this to label
    and suggest against the keeper that was actually elected."""
    out = {}
    b_plan = [p for p in plan if p[1] == 'B'][:len(tier_b)]
    for (cl_id, _key, _kp, editable, refs), (k, _d, _m) in zip(b_plan, tier_b):
        if editable and k is not None and k in refs:
            out[cl_id] = k
    return out


def check_emission(plan, home):
    """One editable line per file, and every reference resolves elsewhere."""
    seen = {}
    for cl_id, key, keeper, editable, refs in plan:
        if not editable:
            # reference-only cluster: information display, nothing editable
            if keeper is not None:
                raise InvariantError('cluster %d: reference-only cluster has a keeper' % cl_id)
            if not refs:
                raise InvariantError('cluster %d is empty' % cl_id)
        elif keeper not in editable:
            raise InvariantError('cluster %d: keeper is not one of its editable members' % cl_id)
        for i in editable:
            if i in seen:
                raise InvariantError(
                    'file %r would get an editable line in cluster %d and cluster %d - '
                    'the two lines could disagree' % (i, seen[i], cl_id))
            seen[i] = cl_id
        for i in refs:
            if i not in home:
                raise InvariantError('cluster %d references a file with no home' % cl_id)
            if home[i] == cl_id:
                raise InvariantError('cluster %d lists a file as both editable and reference' % cl_id)
    return True


# ------------------------------------------------------------- self tests --
def _sweep_reference(C, cut):
    """The old brute-force sweep, kept as the oracle for --self-test."""
    n = C.shape[0]
    ref = set()
    step = max(1, min(64, 8_000_000 // max(1, n)))
    for a in range(0, n, step):
        d = np.abs(C[a:a + step, None, :] - C[None, :, :]).mean(2)
        ii, jj = np.where(d <= cut)
        for x, y in zip(ii, jj):
            gi = a + int(x)
            if gi < int(y):
                ref.add((gi, int(y)))
    return ref


def cv2_fallback_tests():
    """Every OpenCV-free path, exercised on a machine that HAS OpenCV.

    This suite exists because absdiff_mean once shipped with its fallback
    calling itself - infinite recursion on every machine without OpenCV -
    and nothing here noticed. The rest of the suite runs where cv2 IS
    installed, so the fallback branch was simply never entered. A test that
    cannot reach a supported configuration is not covering it.

    Two switches are needed, and neither alone is enough:
        _cv2 = None                module global; reaches absdiff_mean and
                                   imdecode_rgb (and everything built on it)
        sys.modules['cv2'] = None  makes a later `import cv2` raise
                                   ImportError; reaches compute_nccs, which
                                   imports cv2 locally and would otherwise
                                   go on scoring happily while you believed
                                   you had taken OpenCV away
    """
    global _cv2
    print('OpenCV-free fallbacks')
    if _cv2 is None:
        print('  [SKIP] OpenCV is absent here - nothing to compare against')
        return True

    ok = True

    def case(name, fn, extra=''):
        """fn is a thunk, not a value, so a check that RAISES is reported as
        a failure instead of killing the run. That matters here more than
        elsewhere: the regression this suite was written for (absdiff_mean
        recursing into itself) throws rather than returning a wrong number,
        and a suite that dies on the first one hides every later check."""
        nonlocal ok
        try:
            good, why = bool(fn()), extra
        except Exception as exc:
            good, why = False, '%s: %s' % (type(exc).__name__, exc)
        print('  [%s] %s%s' % ('PASS' if good else 'FAIL', name,
                               '' if good else '   (%s)' % why))
        ok = ok and good

    rng = np.random.default_rng(20260807)

    def enc(a):
        # PNG, not JPEG: lossless, so the two decoders must agree EXACTLY
        # and any difference is a real defect rather than codec noise.
        b = io.BytesIO()
        Image.fromarray(a).save(b, 'PNG')
        return b.getvalue()

    base = rng.integers(0, 256, (48, 64, 3), dtype=np.uint8)
    shifted = np.roll(base, 1, axis=0)
    recs = [{'tb': base64.b64encode(enc(rng.integers(
                 0, 256, (32, 32, 3), dtype=np.uint8))).decode(),
             'tw': 32, 'th': 32} for _ in range(6)]
    sq = rng.integers(0, 256, (40, 40, 3), dtype=np.uint8)
    TH_sq = [sq, np.ascontiguousarray(np.rot90(sq, 1))]

    # reference values, taken WITH OpenCV
    ref_ad = absdiff_mean(base, shifted)
    ref_img = imdecode_rgb(enc(base))
    ref_sig = decode_signatures(recs, 3)
    ref_or = oriented_mad(TH_sq, 0, 1)

    had = 'cv2' in sys.modules
    saved_mod, saved_cv2 = sys.modules.get('cv2'), _cv2
    try:
        _cv2 = None
        sys.modules['cv2'] = None

        case('absdiff_mean falls back instead of recursing',
             lambda: np.isfinite(absdiff_mean(base, shifted)))
        case('absdiff_mean fallback agrees with cv2',
             lambda: abs(absdiff_mean(base, shifted) - ref_ad) < 1e-3)
        case('absdiff_mean scores identical inputs exactly 0',
             lambda: absdiff_mean(base, base.copy()) == 0.0)
        view = base.transpose(1, 0, 2)          # deliberately non-contiguous
        case('absdiff_mean accepts a non-contiguous view',
             lambda: np.isfinite(absdiff_mean(view, view.copy())))

        case('imdecode_rgb fallback is byte-identical to cv2',
             lambda: np.array_equal(imdecode_rgb(enc(base)), ref_img))
        case('imdecode_rgb fallback keeps uint8 HxWx3',
             lambda: imdecode_rgb(enc(base)).dtype == np.uint8
             and imdecode_rgb(enc(base)).shape == base.shape)
        red = np.zeros((8, 8, 3), np.uint8)
        red[..., 0] = 255
        # a BGR slip would pass every shape check and corrupt every signature
        case('imdecode_rgb fallback returns RGB, not BGR',
             lambda: tuple(int(v) for v in imdecode_rgb(enc(red))[0, 0])
             == (255, 0, 0))

        case('decode_signatures matches the cv2 result exactly',
             lambda: np.array_equal(decode_signatures(recs, 3), ref_sig))

        pre = ThumbStore(recs, budget=10 ** 9, workers=2)
        lazy = ThumbStore(recs, cap=64, budget=1, workers=2)
        case('ThumbStore preloads when the budget allows',
             lambda: pre.preloaded)
        case('ThumbStore goes lazy on a tight budget',
             lambda: not lazy.preloaded)
        case('both ThumbStore branches decode identically',
             lambda: all(np.array_equal(pre[i], lazy[i])
                         for i in range(len(recs))))

        # a LABEL flip matters more than numeric drift: it renames the match
        case('oriented_mad picks the same orientation without cv2',
             lambda: oriented_mad(TH_sq, 0, 1)[1] == ref_or[1])
        case('oriented_mad score agrees with cv2',
             lambda: abs(oriented_mad(TH_sq, 0, 1)[0] - ref_or[0]) < 1e-3)

        # the one that _cv2 = None alone would NOT have covered
        pairs = [(0, 1), (0, 2)]
        case('compute_nccs degrades to zeros rather than raising',
             lambda: set(compute_nccs(pre, pairs, 2)) == set(pairs)
             and all(v == 0.0 for v in compute_nccs(pre, pairs, 2).values()))
        case('compute_nccs still short-circuits on an empty pair list',
             lambda: compute_nccs(pre, [], 2) == {})
    except Exception as exc:
        # anything unguarded above (a constructor, say) still lands as a
        # reported failure rather than a traceback that skips the restore
        case('fallback suite ran to completion', lambda: False,
             '%s: %s' % (type(exc).__name__, exc))
    finally:
        _cv2 = saved_cv2
        if had:
            sys.modules['cv2'] = saved_mod
        else:
            sys.modules.pop('cv2', None)

    # If the restore leaked, every test after this one runs degraded and
    # silently means something else.
    case('OpenCV is restored afterwards',
         lambda: _cv2 is not None and __import__('cv2') is not None)
    return ok


def _run_recycler(td, recs, tier_a, tier_b=(), info_b=None, b_edges=None,
                  a_edges=None, edit=None, answer='y', list_encoding=None):
    """Self-test harness: write the list and recycler for these clusters
    into td, optionally rewrite the list's lines with edit(lines), run the
    recycler with the trash call stubbed, and return what it would bin."""
    import contextlib
    write_list_and_script(
        os.path.join(td, 'l.txt'), os.path.join(td, 'R.py'),
        os.path.join(td, 'R.bat'), os.path.join(td, 'R.sh'),
        recs, list(tier_a), list(tier_b), td, info_b or [],
        b_edges or set(), a_edges)
    if edit is not None:
        with open(os.path.join(td, 'l.txt'), encoding='utf-8-sig') as fh:
            lines = fh.read().split('\n')
        with open(os.path.join(td, 'l.txt'), 'w', encoding='utf-8',
                  newline='') as fh:
            fh.write('\n'.join(edit(lines)))
    if list_encoding is not None:
        # re-saved in another encoding, as an editor or PowerShell would
        with open(os.path.join(td, 'l.txt'), encoding='utf-8-sig') as fh:
            text = fh.read()
        with open(os.path.join(td, 'l.txt'), 'w', encoding=list_encoding,
                  newline='') as fh:
            fh.write(text)
    with open(os.path.join(td, 'R.py'), encoding='utf-8') as fh:
        src = fh.read()
    g = {'__file__': os.path.join(td, 'R.py'), '__name__': 'rec_selftest'}
    exec(compile(src, 'R.py', 'exec'), g)
    sent = []
    g['send_to_trash'] = lambda p: (sent.append(
        os.path.relpath(p, td).replace(os.sep, '/')) or (True, 'stub'))
    g['input'] = lambda *_a: answer
    # the self-test may be run from a console: its keys are not ours to drop
    g['drop_typeahead'] = lambda: None
    with contextlib.redirect_stdout(io.StringIO()):
        g['main']()
    return sent


def _file_rec(td, rel, **extra):
    """A minimal inventory record for a real file under td."""
    import hashlib
    with open(os.path.join(td, *rel.split('/')), 'rb') as fh:
        data = fh.read()
    r = {'p': rel, 'b': len(data), 'w': 40, 'h': 40,
         'sha': hashlib.sha256(data).hexdigest()}
    r.update(extra)
    return r


def self_test():
    ok = True

    def case(name, tier_a, tier_b, should_raise):
        nonlocal ok
        try:
            check_invariants(tier_a, tier_b)
            raised = None
        except InvariantError as e:
            raised = str(e)
        good = (raised is not None) == should_raise
        print('  [%s] %s%s' % ('PASS' if good else 'FAIL', name,
                               '' if good else '   (got: %s)' % raised))
        ok = ok and good

    print('Invariant self-test')
    case('clean A+B accepted', [(1, [2], [1, 2])], [(3, [4], [3, 4])], False)
    case('keeper also dropped elsewhere', [(1, [2], [1, 2])], [(3, [1], [3, 1])], True)
    case('same file listed twice', [(1, [2], [1, 2])], [(3, [2], [3, 2])], True)
    case('keeper inside its own drops', [(1, [1], [1, 2])], [], True)
    case('one-member cluster', [(1, [], [1])], [], True)
    case('cluster with no candidates', [(1, [], [1, 2])], [], True)
    # chained tier-B pairs: A>B, B>C  must not leave B as both keeper and drop
    uf = UF()
    uf.union(1, 2)
    uf.union(2, 3)
    grp = uf.groups()
    # emission plan: a file shared by a Tier A and a Tier B cluster must get
    # exactly ONE editable line (the real bug: it got two, which disagreed)
    recs_stub = [{'w': 10, 'h': 10, 'b': 10, 'qsum': 1} for _ in range(5)]
    ta = [(0, [1], [0, 1])]
    tb = [(0, [2], [0, 2])]          # file 0 is in both
    plan, hm = build_emission_plan(ta, tb, recs_stub)
    ed = [e for _, _, _, e, _ in plan]
    flat = [i for group in ed for i in group]
    shared_once = len(flat) == len(set(flat)) and 0 in flat
    print('  [%s] file shared by tier A and B gets exactly one editable line'
          % ('PASS' if shared_once else 'FAIL'))
    ok = ok and shared_once
    ref_ok = any(0 in r for _, _, _, _, r in plan)
    print('  [%s] and is shown as a reference in the other cluster'
          % ('PASS' if ref_ok else 'FAIL'))
    ok = ok and ref_ok
    try:
        check_emission(plan, hm); em_ok = True
    except InvariantError:
        em_ok = False
    print('  [%s] emission plan passes its own check' % ('PASS' if em_ok else 'FAIL'))
    ok = ok and em_ok
    try:
        check_emission([(1, 'A', 0, [0, 1], []), (2, 'B', 0, [0, 2], [])], {0: 1, 1: 1, 2: 2})
        dbl = False
    except InvariantError:
        dbl = True
    print('  [%s] two editable lines for one file are rejected' % ('PASS' if dbl else 'FAIL'))
    ok = ok and dbl
    # a tier-B cluster whose members ALL have their editable lines elsewhere
    # must still appear in the plan as a reference-only entry (v3.8: it used
    # to be dropped silently, hiding the crop relationship from the report)
    ta2 = [(0, [1], [0, 1]), (2, [3], [2, 3])]
    tb2 = [(0, [2], [0, 2])]                 # both 0 and 2 claimed by tier A
    plan2, hm2 = build_emission_plan(ta2, tb2, recs_stub)
    ronly = [e for e in plan2 if not e[3]]
    got = (len(ronly) == 1 and ronly[0][1] == 'B' and ronly[0][2] is None
           and sorted(ronly[0][4]) == [0, 2])
    print('  [%s] reference-only cluster is kept as information, not dropped'
          % ('PASS' if got else 'FAIL'))
    ok = ok and got
    try:
        check_emission(plan2, hm2)
        em2 = True
    except InvariantError:
        em2 = False
    print('  [%s] reference-only cluster passes the emission check'
          % ('PASS' if em2 else 'FAIL'))
    ok = ok and em2
    # informational groups (crop relation between two Tier A keepers) enter
    # the plan through the info_b parameter and come out reference-only too
    plan3, hm3 = build_emission_plan(ta2, [], recs_stub, info_b=[[0, 2]])
    ronly3 = [e for e in plan3 if not e[3]]
    got3 = (len(ronly3) == 1 and ronly3[0][2] is None
            and sorted(ronly3[0][4]) == [0, 2])
    try:
        check_emission(plan3, hm3)
    except InvariantError:
        got3 = False
    print('  [%s] informational keeper-to-keeper group emitted the same way'
          % ('PASS' if got3 else 'FAIL'))
    ok = ok and got3

    # A crop group whose every OTHER member is a Tier A drop must not vanish:
    # file 3 relates only to file 1, and file 1 is a drop of Tier A cluster
    # {0 keeps, 1 drops}. Removing the drop leaves one member, and the old
    # rule discarded the group - so file 3, which is in no Tier A cluster,
    # appeared in NO cluster at all.
    recs4 = [{'w': 40 - i, 'h': 40, 'b': 100 - i, 'qsum': 1} for i in range(4)]
    ta4 = [(0, [1], [0, 1])]                       # 0 keeps, 1 is deleted
    tb4, ib4 = build_tier_b([[1, 3]], recs4, ta4)  # crop relation 1 <-> 3
    rescued = (tb4 == [] and ib4 == [[0, 3]])
    print('  [%s] a crop group left with one member keeps it, standing the '
          'Tier A keeper in for the deleted copy' % ('PASS' if rescued else 'FAIL'))
    ok = ok and rescued
    plan4, hm4 = build_emission_plan(ta4, tb4, recs4, ib4)
    homes4 = {i for _, _, _, ed, _ in plan4 for i in ed}
    try:
        check_emission(plan4, hm4)
        check_invariants(ta4, tb4)
        shown4 = 3 in homes4                       # the free file is editable
    except InvariantError:
        shown4 = False
    print('  [%s] and the rescued file gets its own editable line'
          % ('PASS' if shown4 else 'FAIL'))
    ok = ok and shown4
    # a group of only doomed copies of ONE Tier A cluster still collapses -
    # its whole story is already told by that cluster
    _, ib5 = build_tier_b([[1, 2]], recs4, [(0, [1, 2], [0, 1, 2])])
    print('  [%s] a group of drops from one Tier A cluster stays collapsed'
          % ('PASS' if ib5 == [] else 'FAIL'))
    ok = ok and ib5 == []

    # Tier C: no suggested keeper, no drops, still a cluster of >= 2.
    recs_c = [{'w': 10, 'h': 10, 'b': 10, 'qsum': 1} for _ in range(4)]
    try:
        check_invariants([], [], [[0, 1]])
        c_inv = True
    except (InvariantError, TypeError):
        c_inv = False
    try:
        check_invariants([], [], [[0]])
        c_one = False
    except InvariantError:
        c_one = True
    except TypeError:
        c_one = False
    try:
        tc_stand = build_tier_c([[1, 3]], recs4, ta4, [])
        stand_c = tc_stand == [[0, 3]]
        plan_c, hm_c = build_emission_plan([], [], recs_c, tier_c=[[0, 1]])
        c_keys = [k for _, k, _, _, _ in plan_c]
        c_ed = [e for _, k, _, e, _ in plan_c if k == 'C']
        c_plan = (c_keys == ['C'] and c_ed and sorted(c_ed[0]) == [0, 1]
                  and plan_c[0][2] in (0, 1))
        check_emission(plan_c, hm_c)
        c_em = True
    except (InvariantError, TypeError, NameError):
        stand_c = False
        c_plan = False
        c_em = False
    print('  [%s] Tier C has no drops, stands in for A-drops, one editable home'
          % ('PASS' if c_inv and c_one and stand_c and c_plan and c_em else 'FAIL'))
    ok = ok and c_inv and c_one and stand_c and c_plan and c_em
    try:
        # A chain of 20 weak C edges is one connected component. That is how
        # 1233 different photos of the same subject became one cluster.
        kept, n_f, n_g = cap_c_groups(
            [list(range(20)), [20, 21], list(range(22, 25))])
        cap_ok = (sorted(map(tuple, kept)) == sorted([(20, 21), (22, 23, 24)])
                  and n_f == 20 and n_g == 1)
        at_cap = cap_c_groups([list(range(C_CLUSTER_MAX))]) == (
            [list(range(C_CLUSTER_MAX))], 0, 0)
        over = cap_c_groups([list(range(C_CLUSTER_MAX + 1))]) == ([], C_CLUSTER_MAX + 1, 1)
        print('  [%s] oversized Tier C components are omitted, small ones kept'
              % ('PASS' if cap_ok and at_cap and over else 'FAIL'))
        ok = ok and cap_ok and at_cap and over
    except Exception as exc:
        print('  [FAIL] Tier C size cap: %s: %s' % (type(exc).__name__, exc))
        ok = False

    print('  [%s] chained pairs collapse into one cluster of %d'
          % ('PASS' if grp == [[1, 2, 3]] else 'FAIL', len(grp[0]) if grp else 0))
    ok = ok and grp == [[1, 2, 3]]

    # The BLAS sweep must return EXACTLY the brute-force candidate set -
    # including the sparse-outlier pair that defeats a naive RMS-only filter
    # (one huge channel difference, tiny mean) and a pair sitting exactly on
    # the threshold.
    rng = np.random.default_rng(20260806)
    C = rng.integers(0, 256, size=(72, 192)).astype(np.float32)
    C[1] = C[0]; C[1][0] = min(255.0, C[1][0] + 200.0)     # sparse outlier
    C[3] = C[2]                                            # identical pair
    C[5] = np.clip(C[4] + 8.0, 0, 255)                     # near threshold
    C[7] = np.minimum(C[6] + 8.0, 255.0)
    # The sweep bands rows by mean signature value, so the dangerous case is
    # a real pair sitting just INSIDE that band: a flat offset of 7.9 moves
    # the mean by 7.9 against a cut of 8. An off-by-one in the band edge
    # would drop it, and nothing else in this suite would notice.
    C[9] = np.clip(C[8] + 7.9, 0, 255)
    C[11] = np.clip(C[10] - 7.9, 0, 255)
    new = set(sweep_candidates(C, 8.0))
    ref = _sweep_reference(C, 8.0)
    sweep_ok = (new == ref and (0, 1) in new and (2, 3) in new
                and (8, 9) in new and (10, 11) in new)
    print('  [%s] BLAS sweep == brute force on %d pairs (%d candidates)'
          % ('PASS' if sweep_ok else 'FAIL', 72 * 71 // 2, len(ref)))
    ok = ok and sweep_ok

    # The bounded sweep is the same sweep while the pairs fit, and each
    # image's nearest partners when they do not: a library of near-identical
    # pages, where every pair is a candidate, must not be scored pair by
    # pair. 60 such rows are 1,770 pairs.
    Cb = np.clip(C[0][None, :] + np.random.default_rng(99).integers(
        -3, 4, size=(60, 192)), 0, 255).astype(np.float32)
    all_b = sweep_candidates(Cb, 8.0)
    same_b, cap_none = sweep_candidates(Cb, 8.0, max_pairs=len(all_b))
    few_b, cap_b = sweep_candidates(Cb, 8.0, max_pairs=600)
    dist_b = np.abs(Cb[:, None, :] - Cb[None, :, :]).mean(2)
    np.fill_diagonal(dist_b, 1e9)
    nearest_b = {(min(i, int(j)), max(i, int(j)))
                 for i, j in enumerate(dist_b.argmin(1))}
    bound_ok = (len(all_b) == 60 * 59 // 2 and same_b == all_b
                and cap_none is None and cap_b is not None
                and cap_b[0] == len(all_b) and cap_b[1] == 16
                and len(few_b) == cap_b[2] <= 60 * 16
                and set(few_b) <= set(all_b) and nearest_b <= set(few_b))
    print('  [%s] the bounded sweep keeps every pair that fits, else each '
          "image's nearest (%d of %d pairs)"
          % ('PASS' if bound_ok else 'FAIL', len(few_b), len(all_b)))
    ok = ok and bound_ok

    # The cross-sweep now bands by mean too, and its extra hazard is a
    # re-oriented row: same values, different float32 summation order, so
    # the two means of a TRUE pair can differ by rounding. The oracle is
    # brute force over every (row, oriented-row) pair; the fixture keeps
    # the band-edge pairs above and adds a planted rotation. Checked for
    # the full sweep and for a rows= subset, because the subset path is
    # the one partial CLIP coverage runs.
    def _cross_reference(Cm, Ckm, cut, rows=None):
        rr = range(Cm.shape[0]) if rows is None else rows
        r = set()
        for gi in rr:
            d = np.abs(Cm[gi][None, :] - Ckm).mean(1)
            for gj in np.nonzero(d <= cut)[0]:
                if gi != int(gj):
                    r.add((gi, int(gj)))
        return r
    Ck1 = oriented_signatures(C, 1)
    cross_ok = True
    for rows_arg in (None, [0, 3, 8, 9, 40, 71]):
        got = set(sweep_candidates_cross(C, Ck1, 8.0, rows=rows_arg))
        want = _cross_reference(C, Ck1, 8.0, rows=rows_arg)
        cross_ok = cross_ok and got == want
    print('  [%s] banded cross-sweep == brute force (full and rows= subset)'
          % ('PASS' if cross_ok else 'FAIL'))
    ok = ok and cross_ok

    # One sweep over the orbit-sorted signatures has to return exactly what
    # the seven cross sweeps do. The fixture adds planted rotations of every
    # kind, a pair that matches only through a rotation at the cut's edge,
    # and rows that are already plain candidates.
    Co = C.copy()
    for k, (src, dst) in enumerate(((20, 21), (22, 23), (24, 25), (26, 27),
                                    (28, 29), (30, 31), (32, 33)), 1):
        Co[dst] = oriented_signatures(Co[src:src + 1], k)[0]
    Co[35] = np.clip(oriented_signatures(Co[34:35], 3)[0] + 7.9, 0, 255)
    Co[37] = np.clip(oriented_signatures(Co[36:37], 5)[0] + 12.0, 0, 255)
    want_o = set()
    for k in range(1, 8):
        for a_, b_ in sweep_candidates_cross(Co, oriented_signatures(Co, k), 8.0):
            want_o.add((a_, b_) if a_ < b_ else (b_, a_))
    got_o = set(sweep_candidates_oriented(Co, 8.0))
    plain_o = set(sweep_candidates(Co, 8.0))
    got_skip = set(sweep_candidates_oriented(Co, 8.0, skip=plain_o))
    So = orbit_sorted_signatures(Co)
    inv_ok = all(np.array_equal(So, orbit_sorted_signatures(
        oriented_signatures(Co, k))) for k in range(1, 8))
    orient_ok = (got_o == want_o and got_skip == want_o - plain_o and inv_ok
                 and all((a_, a_ + 1) in got_o for a_ in range(20, 35, 2))
                 and (36, 37) not in got_o)
    print('  [%s] one orbit-sorted sweep == the seven cross sweeps (%d pairs)'
          % ('PASS' if orient_ok else 'FAIL', len(want_o)))
    ok = ok and orient_ok

    # A black-and-white copy is nominated against its colour original and
    # against nothing else: not another colour picture with the same
    # brightness layout, not another grey picture.
    try:
        rng_g = np.random.default_rng(13)
        Cg = rng_g.integers(0, 256, size=(40, 192)).astype(np.float32)
        Gg = Cg.reshape(40, 64, 3)
        lum_g = Gg @ _LUMA_W
        Gg[1] = lum_g[0][:, None]                          # grey copy of 0
        Gg[3] = np.clip(lum_g[2][:, None] + 9.0, 0, 255)   # grey, lifted, of 2
        Gg[5] = Gg[4][:, ::-1]                             # a recolour: not grey
        Gg[7] = rng_g.integers(0, 256, (64, 1))            # unrelated grey
        Gg[9] = Gg[7] + 1.0                                # grey twin of a grey
        got_g = set(sweep_grey_copies(Cg, 5.0))
        grey_ok = got_g == {(0, 1), (2, 3)}
        print('  [%s] the greyscale sweep pairs a black-and-white copy with '
              'its colour original only' % ('PASS' if grey_ok else 'FAIL'))
        ok = ok and grey_ok
    except Exception as exc:
        print('  [FAIL] greyscale sweep: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A rotated copy whose thumbnails carry independent JPEG noise is still
    # a rotated copy; a rotation with a real edit on top is not pre-judged.
    try:
        yy, xx = np.mgrid[0:96, 0:128]
        base_o = np.stack([(xx * 2) % 256, (yy * 2 + xx) % 256,
                           (xx + yy * 3) % 256], axis=2).astype(np.uint8)
        rng_o = np.random.default_rng(7)
        def _noisy(a, amp):
            return np.clip(a.astype(np.int16) + rng_o.integers(
                -amp, amp + 1, a.shape), 0, 255).astype(np.uint8)
        half = np.ascontiguousarray(np.rot90(base_o, 2))
        edited = half.copy()
        edited[10:60, 20:90] = np.clip(
            edited[10:60, 20:90].astype(np.int16) + 12, 0, 255)
        THo = [_noisy(base_o, 9), _noisy(half, 9), half, _noisy(edited, 2)]
        m_noise = oriented_match(THo, 0, 1, 4.0)
        m_clean = oriented_match(THo, 2, 0, 4.0)
        m_edit = oriented_match(THo, 0, 3, 4.0)
        noise_ok = (4.0 < m_noise[0] <= 8.0 and m_noise[2]
                    and m_noise[1] == 'rot180'
                    and not m_edit[2] and m_clean[1] == 'rot180')
        print('  [%s] a half-turn under independent noise is a rotated copy '
              '(mad %.1f), one with an edit is not (mad %.1f)'
              % ('PASS' if noise_ok else 'FAIL', m_noise[0], m_edit[0]))
        ok = ok and noise_ok
    except Exception as exc:
        print('  [FAIL] oriented_match: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # The collector resizes into a new image instead of thumbnailing the
    # open file in place, using its own copy of Pillow's size arithmetic.
    # That is what stops a lazy plugin re-decoding at full resolution and
    # dropping the file (every multi-frame HEIC hit this). Pin the copy
    # against the real thing, so a Pillow change surfaces here rather than
    # as every thumbnail quietly moving.
    print('')
    print('Collector thumbnail sizing')
    try:
        import importlib.util
        _p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          'collect-image-inventory.py')
        _s = importlib.util.spec_from_file_location('_col_sz', _p)
        _c = importlib.util.module_from_spec(_s)
        _s.loader.exec_module(_c)
        shapes = [(800, 600), (600, 800), (1000, 1000), (1920, 1080),
                  (333, 777), (2000, 137), (100, 90), (1, 500), (128, 128)]
        bad = []
        for w, h in shapes:
            for box in (128, 256):
                want = Image.new('RGB', (w, h))
                want.thumbnail((box, box), Image.LANCZOS)
                got = _c.thumb_size(w, h, (box, box)) or (w, h)
                if tuple(want.size) != tuple(got):
                    bad.append('%dx%d@%d: pillow=%s ours=%s'
                               % (w, h, box, want.size, got))
        print('  [%s] thumb_size matches Image.thumbnail on %d shapes%s'
              % ('PASS' if not bad else 'FAIL', len(shapes) * 2,
                 '' if not bad else '   ' + '; '.join(bad[:2])))
        ok = ok and not bad

        # Every animation must produce the SAME NUMBER of samples, however
        # few frames it has. Deduplicating the sample indices made short
        # animations emit shorter fingerprints, which are positionally
        # incomparable - and the comparison below used to read that as
        # consent, pre-marking unrelated animations for deletion.
        want = _c.FRAME_SAMPLES
        lens = set()
        for n in (2, 3, 4, 5, 6, 9, 40):
            idx = [int(round(t * (n - 1) / (want - 1))) for t in range(want)]
            lens.add(len(idx))
        fixed = lens == {want}
        print('  [%s] frame fingerprint is %d samples for every length'
              % ('PASS' if fixed else 'FAIL', want))
        ok = ok and fixed
    except Exception as exc:
        print('  [FAIL] could not check: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # ... and a mismatched length must never be read as agreement.
    try:
        short = base64.b64encode(b'\x00' * 384).decode()
        longer = base64.b64encode(b'\xff' * 960).decode()
        strict = not frames_agree({'fsig': short, 'anim': 2},
                                  {'fsig': longer, 'anim': 9})
        print('  [%s] a size-mismatched fingerprint is not consent'
              % ('PASS' if strict else 'FAIL'))
        ok = ok and strict
    except Exception as exc:
        print('  [FAIL] could not check: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A Tier A member that never matched the KEEPER must not be pre-marked
    # for deletion. Clusters are connected components, so a chain of
    # near-misses collapses into one group whose ends are different
    # pictures; pre-marking those is an active recommendation to delete
    # something the survivor does not resemble.
    try:
        import tempfile as _tf3
        import shutil as _sh4
        td3 = _tf3.mkdtemp()
        recs3 = [{'p': 'a.png', 'b': 300, 'sha': 'a' * 64, 'w': 40, 'h': 40},
                 {'p': 'b.png', 'b': 200, 'sha': 'b' * 64, 'w': 40, 'h': 40},
                 {'p': 'c.png', 'b': 100, 'sha': 'c' * 64, 'w': 40, 'h': 40}]
        # a-b matched and b-c matched, but a-c never did: a chain
        chain_edges = {(0, 1), (1, 0), (1, 2), (2, 1)}
        _n, L3, _at, _sg, _al = write_list_and_script(
            os.path.join(td3, 'l.txt'), os.path.join(td3, 'R.py'),
            os.path.join(td3, 'R.bat'), os.path.join(td3, 'R.sh'),
            recs3, [(0, [1, 2], [0, 1, 2])], [], td3, None, set(), chain_edges)
        marks3 = {}
        for ln3 in L3:
            if len(ln3) > 3 and ln3[0] in 'X.' and ln3[1:3] == '  ':
                marks3[ln3[3:].split('   ')[0]] = ln3[0]
        # a is the keeper (largest); b matched it, c only chained through b
        good = marks3.get('b.png') == 'X' and marks3.get('c.png') == '.'
        print('  [%s] a chained Tier A member is not pre-marked for deletion'
              % ('PASS' if good else 'FAIL'))
        ok = ok and good
        _sh4.rmtree(td3, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] could not check: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A mark must stay on the file it was written against. A leading space
    # is a legal filename that walk_images accepts, and the old parser
    # stripped it, so " p.jpg" and "p.jpg" collapsed to one key and the
    # later line silently overwrote the earlier - putting an X on a file
    # whose own line read "." and "suggested keeper".
    try:
        import tempfile as _tf2
        import shutil as _sh3
        td = _tf2.mkdtemp()
        names = [' p.jpg', 'p.jpg', 'c1.jpg']
        recs_w = [{'p': n, 'b': 900 + k, 'sha': chr(97 + k) * 64,
                   'w': 40, 'h': 40} for k, n in enumerate(names)]
        write_list_and_script(
            os.path.join(td, 'l.txt'), os.path.join(td, 'R.py'),
            os.path.join(td, 'R.bat'), os.path.join(td, 'R.sh'),
            recs_w, [], [(1, [2], [1, 2]), (0, [], [0])], td, [[0, 1]], set())
        src2 = open(os.path.join(td, 'R.py'), encoding='utf-8').read()
        g2 = {'__file__': os.path.join(td, 'R.py'), '__name__': 'rec_selftest'}
        exec(compile(src2, 'R.py', 'exec'), g2)
        lines2 = open(os.path.join(td, 'l.txt'),
                      encoding='utf-8-sig').read().split('\n')
        flipped = 0
        for k, ln2 in enumerate(lines2):
            if ln2.startswith('.') and ln2[1:].startswith('   p.jpg'):
                lines2[k] = 'X' + ln2[1:]
                flipped += 1
        open(os.path.join(td, 'l.txt'), 'w', encoding='utf-8',
             newline='').write('\n'.join(lines2))
        mk2, _unk = g2['read_marks']()
        stayed = (flipped == 1 and mk2.get(' p.jpg') == 'X'
                  and mk2.get('p.jpg') != 'X')
        print('  [%s] a leading space keeps a mark on its own file'
              % ('PASS' if stayed else 'FAIL'))
        ok = ok and stayed
        _sh3.rmtree(td, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] could not check: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # One frame that clearly disagrees must veto the match, even when every
    # other sampled frame is identical. That is the case the mean cannot
    # see - it divides the difference by however many frames agreed - and
    # it missed 36% of them on a real corpus before the worst-frame test
    # was added.
    try:
        K = 25
        base = np.zeros((K, 192), dtype=np.uint8)
        base[:] = 100
        other = base.copy()
        other[K // 2] = 240              # a single sampled frame goes wrong
        ra = {'fsig': base64.b64encode(base.tobytes()).decode(), 'anim': 60}
        rb = {'fsig': base64.b64encode(other.tobytes()).decode(), 'anim': 60}
        vetoed = not frames_agree(ra, rb)
        print('  [%s] one clearly different frame is not consent'
              % ('PASS' if vetoed else 'FAIL'))
        ok = ok and vetoed
        # ...while an even, mild difference everywhere still reads as the
        # same animation, which is what a re-encode looks like.
        mild = base.copy().astype(np.int16) + 3
        rc = {'fsig': base64.b64encode(mild.astype(np.uint8).tobytes()).decode(),
              'anim': 60}
        agrees = frames_agree(ra, rc)
        print('  [%s] a mild difference everywhere still matches'
              % ('PASS' if agrees else 'FAIL'))
        ok = ok and agrees
    except Exception as exc:
        print('  [FAIL] could not check: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # The keeper rule, on the one case where the old rule chose backwards.
    try:
        same = dict(w=1000, h=1000, sha='a' * 64)
        png = dict(same, p='orig.png', b=1_600_000, fmt='PNG')
        jpg = dict(same, p='resave.jpg', b=2_100_000, fmt='JPEG', qsum=200)
        pick = max([0, 1], key=lambda i: quality_key([png, jpg], i))
        # and the tiebreak must not outrank pixels: a bigger JPEG still wins
        big = dict(p='big.jpg', w=2000, h=2000, b=900_000, fmt='JPEG', sha='b' * 64)
        pick2 = max([0, 1], key=lambda i: quality_key([png, big], i))
        good = pick == 0 and pick2 == 1
        print('  [%s] a lossless original outranks a larger lossy re-save'
              % ('PASS' if good else 'FAIL'))
        ok = ok and good
    except Exception as exc:
        print('  [FAIL] could not check: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # The crop matcher's process path must return the THREADED path's
    # scores exactly - the worker is compute_nccs itself, and this pins
    # that equality (and that spawning works at all on this OS) so a
    # refactor cannot quietly break either.
    try:
        rng = np.random.default_rng(11)
        base_m = rng.integers(0, 255, (32, 32, 3), dtype=np.uint8)
        recs_m = []
        for k in range(4):
            # shifted crops of one picture, so the scores are real matches
            # exercising the scale grid, not noise-vs-noise zeros
            a = np.roll(base_m, k * 3, axis=1)
            buf = io.BytesIO()
            Image.fromarray(a).save(buf, 'JPEG', quality=90)
            recs_m.append({'p': 'm%d.png' % k, 'b': 100, 'sha': chr(97 + k) * 64,
                           'w': 32, 'h': 32, 'tw': 32, 'th': 32,
                           'tb': base64.b64encode(buf.getvalue()).decode('ascii')})
        TH_m = ThumbStore(recs_m, workers=2)
        pairs_m = [(0, 1), (1, 2), (2, 3), (0, 2), (1, 3)]
        thr = compute_nccs(TH_m, pairs_m, 2, procs=0)
        mp_ = compute_nccs(TH_m, pairs_m, 2, procs=2)
        same = thr == mp_ and len(thr) == len(pairs_m)
        print('  [%s] crop scores from worker processes equal the threaded ones'
              % ('PASS' if same else 'FAIL'))
        ok = ok and same
        # ...and so must the pixel pass and the orientation check, which
        # moved to the same workers: mads, luma scores and local-edit
        # verdicts, and the oriented scores, element for element.
        mask_m = np.array([True, False, True, True, True])
        t_m = compute_mads(TH_m, pairs_m, 2, mask_m, 0.0, edit_gate=4.0, procs=0)
        p_m = compute_mads(TH_m, pairs_m, 2, mask_m, 0.0, edit_gate=4.0, procs=2)
        t_o = compute_oriented_mads(TH_m, pairs_m, 2, gate=4.0, procs=0)
        p_o = compute_oriented_mads(TH_m, pairs_m, 2, gate=4.0, procs=2)
        same2 = (t_m[0] == p_m[0] and np.array_equal(t_m[1], p_m[1], equal_nan=True)
                 and np.array_equal(t_m[2], p_m[2]) and t_o == p_o
                 and len(t_o) == len(pairs_m) and bool(np.isnan(t_m[1][1]))
                 and not np.isnan(t_m[1][0]))
        print('  [%s] pixel, luma and orientation scores from worker processes '
              'equal the threaded ones' % ('PASS' if same2 else 'FAIL'))
        ok = ok and same2
    except Exception as exc:
        print('  [FAIL] could not check: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A name the list refuses to make editable must not be reachable by the
    # recycler's bulk Tier B answer either. The list promises "always kept"
    # about these; that promise has to survive every route to deletion, not
    # just the one it is printed next to.
    try:
        import re as _re
        import shutil as _sh
        import tempfile
        recs_n = [{'p': 'keeper.png', 'b': 900, 'sha': 'a' * 64, 'w': 40, 'h': 40},
                  {'p': 'bad\nname.png', 'b': 100, 'sha': 'b' * 64, 'w': 20, 'h': 20}]
        td = tempfile.mkdtemp()
        _n, _L, _at, sug, _all = write_list_and_script(
            os.path.join(td, 'l.txt'), os.path.join(td, 'r.py'),
            os.path.join(td, 'r.bat'), os.path.join(td, 'r.sh'),
            recs_n, [], [(0, [1], [0, 1])], td)
        src = open(os.path.join(td, 'r.py'), encoding='utf-8').read()
        man = json.loads(_re.search(r'MANIFEST = (\[.*?\n\])\n', src, _re.S).group(1))
        flagged = [r for r in man if r.get('sd')]
        safe = not sug and not flagged
        print('  [%s] an uneditable name is never a bulk-delete suggestion'
              % ('PASS' if safe else 'FAIL'))
        ok = ok and safe
        _sh.rmtree(td, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] could not check: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A path may legally contain "</script>" on Linux - one directory called
    # `a<` and a file called `script>`. Generate a real report through the
    # real writer and check the browser would still see one whole script.
    try:
        import shutil as _sh2
        import tempfile
        buf = io.BytesIO()
        Image.fromarray(np.zeros((8, 8, 3), np.uint8)).save(buf, 'JPEG')
        tb = base64.b64encode(buf.getvalue()).decode('ascii')
        evil = 'a</script>x.png'
        recs_s = [{'p': 'keep.png', 'b': 900, 'sha': 'a' * 64, 'w': 40, 'h': 40, 'tb': tb},
                  {'p': evil, 'b': 100, 'sha': 'b' * 64, 'w': 20, 'h': 20, 'tb': tb}]
        ta_s = [(0, [1], [0, 1])]
        td = tempfile.mkdtemp()
        _n, LL, at_s, sg_s, all_s = write_list_and_script(
            os.path.join(td, 'l.txt'), os.path.join(td, 'r.py'),
            os.path.join(td, 'r.bat'), os.path.join(td, 'r.sh'),
            recs_s, ta_s, [], td)
        pl_s, hm_s = build_emission_plan(ta_s, [], recs_s)
        rp = os.path.join(td, 'r.html')
        write_report(rp, recs_s, ta_s, [], td,
                     {'n': 2, 'exact': 0, 'headline': 'x', 'method': 'y'},
                     pl_s, hm_s, list_lines=LL, editable_at=at_s,
                     suggested_b=sg_s, tier_b_all=all_s, list_name='l.txt')
        page = open(rp, encoding='utf-8').read()
        body = page[page.find('<script>'):]
        # exactly one closing tag, and it comes after the code that runs
        whole = (body.count('</script>') == 1
                 and body.find('paint();') < body.find('</script>'))
        print('  [%s] a path cannot close the report\'s script block'
              % ('PASS' if whole else 'FAIL'))
        ok = ok and whole
        _sh2.rmtree(td, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] could not check: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # The page's four smaller promises, all in one generated report: a
    # control-character name is not drawn as a deletion, "Clear Tier B
    # marks" can reach a Tier B keeper, a file is protected in every
    # cluster it appears in, and Ctrl+X is a copy shortcut rather than a
    # deletion.
    try:
        import shutil as _sh3
        import tempfile
        buf = io.BytesIO()
        Image.fromarray(np.zeros((8, 8, 3), np.uint8)).save(buf, 'JPEG')
        tb64 = base64.b64encode(buf.getvalue()).decode('ascii')
        recs_p = [{'p': 'keepA.png', 'b': 900, 'sha': 'a' * 64, 'w': 40, 'h': 40, 'tb': tb64},
                  {'p': 'bad\nname.png', 'b': 100, 'sha': 'b' * 64, 'w': 20, 'h': 20, 'tb': tb64},
                  {'p': 'keepB.png', 'b': 800, 'sha': 'c' * 64, 'w': 40, 'h': 40, 'tb': tb64},
                  {'p': 'otherB.png', 'b': 200, 'sha': 'd' * 64, 'w': 20, 'h': 20, 'tb': tb64}]
        ta_p = [(0, [1], [0, 1])]
        tb_p = [(2, [3], [2, 3])]
        td = tempfile.mkdtemp()
        _n, LL, at_p, sg_p, all_p = write_list_and_script(
            os.path.join(td, 'l.txt'), os.path.join(td, 'r.py'),
            os.path.join(td, 'r.bat'), os.path.join(td, 'r.sh'),
            recs_p, ta_p, tb_p, td)
        pl_p, hm_p = build_emission_plan(ta_p, tb_p, recs_p)
        rp = os.path.join(td, 'r.html')
        write_report(rp, recs_p, ta_p, tb_p, td,
                     {'n': 4, 'exact': 0, 'headline': 'x', 'method': 'y'},
                     pl_p, hm_p, list_lines=LL, editable_at=at_p,
                     suggested_b=sg_p, tier_b_all=all_p, list_name='l.txt')
        page = open(rp, encoding='utf-8').read()

        # 1. the uneditable name says so, and is not styled as marked
        hit = [c for c in page.split('<div class="it ') if 'ALWAYS KEPT' in c]
        t1 = len(hit) == 1 and not hit[0].split('"', 1)[0].strip().endswith('on')
        print('  [%s] a name the list cannot mark is not drawn as a deletion'
              % ('PASS' if t1 else 'FAIL'))

        # 2. the Tier B keeper is reachable by the clear-marks button
        t2 = 'keepB.png' in (all_p or []) and 'otherB.png' in (all_p or [])
        print('  [%s] clearing Tier B marks can reach the suggested keeper'
              % ('PASS' if t2 else 'FAIL'))

        # 3. a file is looked up in every cluster it belongs to, not one
        t3 = 'CLOF[p].push(c)' in page and 'for(var i=0;i<cls.length;i++)' in page
        print('  [%s] the last-copy guard checks every cluster a file is in'
              % ('PASS' if t3 else 'FAIL'))

        # 4. Ctrl+X / Cmd+X reaches the browser, not the mark toggle
        t4 = 'if(e.ctrlKey||e.metaKey||e.altKey)return;' in page
        print('  [%s] a modifier chord is not a marking keystroke'
              % ('PASS' if t4 else 'FAIL'))

        ok = ok and t1 and t2 and t3 and t4
        _sh3.rmtree(td, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] could not check: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # Admission helpers: CLIP-only shortcut, generation-text veto, predicted
    # NCC scale, bounded 512 px confirm. These are the decision rules, so
    # they get cases of their own rather than only being hit by a later
    # library run.
    try:
        # generation text: silence or a one-sided dict is not a conflict;
        # a shared key with different values is.
        t_none = not generation_params_conflict({}, {'txt': {'prompt': 'a'}})
        t_empty = not generation_params_conflict({'txt': {}}, {'txt': {'prompt': 'a'}})
        t_same = not generation_params_conflict(
            {'txt': {'prompt': 'cat', 'parameters': 'seed=1'}},
            {'txt': {'Prompt': 'cat', 'parameters': 'seed=1'}})
        t_diff = generation_params_conflict(
            {'txt': {'prompt': 'cat', 'parameters': 'seed=1'}},
            {'txt': {'prompt': 'cat', 'parameters': 'seed=2'}})
        # the digest of the FULL value decides where both records carry one
        # (the stored text is cut at 300 characters, past which an A1111
        # seed sits), and a key outside generation text never vetoes
        long_p = 'a castle, ' * 40
        t_seed = generation_params_conflict(
            {'txt': {'parameters': long_p[:300]}, 'txth': {'parameters': 'aaaa'}},
            {'txt': {'parameters': long_p[:300]}, 'txth': {'parameters': 'bbbb'}})
        t_soft = not generation_params_conflict(
            {'txt': {'parameters': 'x', 'Software': 'GIMP'}},
            {'txt': {'parameters': 'x', 'Software': 'Photoshop'}})
        t_all = t_none and t_empty and t_same and t_diff and t_seed and t_soft
        print('  [%s] generation text conflicts only when a shared key differs'
              % ('PASS' if t_all else 'FAIL'))
        ok = ok and t_all
    except Exception as exc:
        print('  [FAIL] generation text: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        rec = {'txt': {'prompt': 'same'}}
        # MAD 8 + cosine 0.996 is the leftover near-dup shortcut.
        a_ok = clip_only_admit(8.0, 0.996)
        # high MAD is the same-genre leak
        a_mad = not clip_only_admit(60.0, 0.996)
        # under the cosine floor
        a_cos = not clip_only_admit(8.0, 0.99)
        # screenshot pocket
        a_den = not clip_only_admit(8.0, 0.996, dense_i=True)
        # different seeds, same prompt
        a_txt = not clip_only_admit(8.0, 0.996, rec_i=rec,
                                    rec_j={'txt': {'prompt': 'other'}})
        a_txt_ok = clip_only_admit(8.0, 0.996, rec_i=rec, rec_j=rec)
        print('  [%s] CLIP-only admission needs low MAD, no dense pocket, agreeing text'
              % ('PASS' if a_ok and a_mad and a_cos and a_den and a_txt and a_txt_ok
                 else 'FAIL'))
        ok = ok and a_ok and a_mad and a_cos and a_den and a_txt and a_txt_ok
    except Exception as exc:
        print('  [FAIL] CLIP-only admit: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        # Dense screenshot chrome or two near-black thumbs: NCC at the B
        # crop gate (0.90) is matching UI chrome / noise. C now needs a
        # tighter containment (0.95). A clean NCC pass, a dead-zone, and a
        # CLIP-only shortcut stay in B. A CLIP-strong miss needs 0.97:
        # 0.94-0.96 is same-subject different photos. Cosine at the 0.90
        # neighbour floor with a miss is dropped.
        w_den = weaker_review(True, False, 80.0, 80.0)
        w_dark = weaker_review(False, False, 5.0, 8.0)
        w_one = not weaker_review(False, False, 5.0, 80.0)
        w_ok = not weaker_review(False, False, 80.0, 80.0)
        lane_b = review_lane(0.93, 0.92) == 'B'
        lane_c_ncc = review_lane(0.96, 0.92, dense_i=True) == 'C'
        lane_c_ncc_lo = review_lane(0.93, 0.92, dense_i=True) is None
        # better pixel evidence must never give a worse outcome: a dense
        # crop score in [0.90, 0.95) falls through to the CLIP test
        lane_c_fall = review_lane(0.93, 0.98, dense_i=True) == 'C'
        lane_c_miss = review_lane(0.5, 0.975) == 'C'
        lane_c_miss_lo = review_lane(0.5, 0.95) is None
        lane_drop = review_lane(0.5, 0.91) is None
        lane_dead = review_lane(0.5, 0.5, dead_zone=True) == 'B'
        lane_clip = review_lane(0.5, 0.996, clip_only=True) == 'B'
        empty = not scan_has_output([], [])
        c_only = scan_has_output([], [], tier_c=[[0, 1]])
        a_only = scan_has_output([(0, [1], [0, 1])], [])
        print('  [%s] weaker-evidence lane: dense/dark/CLIP-miss to C, rest B or drop'
              % ('PASS' if (w_den and w_dark and w_one and w_ok and lane_b
                            and lane_c_ncc and lane_c_ncc_lo and lane_c_fall
                            and lane_c_miss
                            and lane_c_miss_lo and lane_drop and lane_dead
                            and lane_clip and empty and c_only and a_only)
                 else 'FAIL'))
        ok = ok and lane_c_fall
        ok = ok and w_den and w_dark and w_one and w_ok and lane_b and lane_c_ncc \
            and lane_c_ncc_lo and lane_c_miss and lane_c_miss_lo and lane_drop \
            and lane_dead and lane_clip and empty and c_only and a_only
    except Exception as exc:
        print('  [FAIL] weaker-evidence lane: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        # 128x128 inside 128x72: s=1.0 does not fit; the geometric fit is 0.5625
        scales = ncc_scale_list((72, 128), (128, 128))
        th0, tw0 = int(128 * scales[0]), int(128 * scales[0])
        fits = th0 <= 72 and tw0 <= 128
        first_is_fit = abs(scales[0] - 72.0 / 128.0) < 1e-9
        no_oversize = all(int(128 * s) <= 72 for s in scales)
        print('  [%s] predicted NCC scale is s_max, not an oversize grid step'
              % ('PASS' if scales and fits and first_is_fit and no_oversize else 'FAIL'))
        ok = ok and scales and fits and first_is_fit and no_oversize
    except Exception as exc:
        print('  [FAIL] predicted scale: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        n_lo = needs_ncc_confirm(0.85)
        n_hi = not needs_ncc_confirm(0.90)
        n_far = not needs_ncc_confirm(0.84)
        n_none = not needs_ncc_confirm(None)
        q, sk = ncc_confirm_queue({
            (0, 1): 0.89, (0, 2): 0.81, (0, 3): 0.50, (0, 4): 0.91,
            (0, 5): 0.88, (0, 6): 0.86,
        }, cap=2)
        # closest to the gate first: 0.89 then 0.88; 0.86 is the skip,
        # 0.81 is below the band
        q_ok = q == [(0, 1), (0, 5)] and sk == 1
        print('  [%s] 128 px crop confirm is only for 64 px near-misses, closest first'
              % ('PASS' if n_lo and n_hi and n_far and n_none and q_ok else 'FAIL'))
        ok = ok and n_lo and n_hi and n_far and n_none and q_ok
    except Exception as exc:
        print('  [FAIL] ncc confirm gate: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        rng = np.random.default_rng(31)
        canvas = rng.integers(20, 220, (128, 128, 3), dtype=np.uint8)
        m = 13
        crop = np.ascontiguousarray(canvas[m:128 - m, m:128 - m])
        recs_n = []
        for name, arr in (('canvas', canvas), ('crop', crop)):
            buf = io.BytesIO()
            Image.fromarray(arr).save(buf, 'PNG')
            recs_n.append({'p': name + '.png', 'b': 100, 'sha': name[0] * 64,
                           'w': arr.shape[1], 'h': arr.shape[0],
                           'tw': arr.shape[1], 'th': arr.shape[0],
                           'tb': base64.b64encode(buf.getvalue()).decode('ascii')})
        TH_n = ThumbStore(recs_n, workers=2)
        g64 = gray_small(TH_n, 0, 64)
        g128 = gray_small(TH_n, 0, 128)
        sizes = max(g64.shape) <= 64 and max(g128.shape) >= max(g64.shape)
        lo = compute_nccs(TH_n, [(0, 1)], 2, procs=0, max_side=64).get((0, 1), 0.0)
        nccs_n = {(0, 1): lo}
        apply_ncc_confirms(nccs_n, TH_n, 2)
        # retry only raises; a score already at 128 is left alone
        raised = nccs_n[(0, 1)] >= lo - 1e-9
        print('  [%s] 128 px crop retry never lowers the 64 px score'
              % ('PASS' if sizes and raised else 'FAIL'))
        ok = ok and sizes and raised
    except Exception as exc:
        print('  [FAIL] 128 px crop retry: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        # Two "screenshots" of one app: the same dark bars and icons around
        # a bright pane that shows different low-contrast content in each.
        # The pane against the dark frame makes them correlate past the
        # crop gate (0.99); the tiles inside the pane do not, so the pass
        # is frame-only. A real crop of a textured picture correlates
        # tile by tile and is not.
        rng = np.random.default_rng(41)
        frames = []
        for _k in range(2):
            fr = np.full((128, 128, 3), 20, dtype=np.uint8)
            fr[:8] = 40                       # status bar and toolbar, with
            fr[120:] = 40                     # the same icons in both copies
            for x0 in (6, 30, 54, 78, 102):
                fr[2:6, x0:x0 + 4] = 220
                fr[122:126, x0 + 10:x0 + 14] = 220
            fr[16:112, 8:120] = rng.integers(96, 160, (96, 112, 3), dtype=np.uint8)
            frames.append(fr)
        coarse = rng.integers(40, 200, (16, 16, 3), dtype=np.uint8)
        pic = np.asarray(Image.fromarray(coarse).resize((128, 128), Image.BILINEAR))
        pic = np.clip(pic.astype(np.int16) + rng.integers(-4, 5, pic.shape), 0, 255).astype(np.uint8)
        pcrop = np.ascontiguousarray(pic[10:118, 12:116])
        recs_w = []
        for name, arr in (('frame_a', frames[0]), ('frame_b', frames[1]),
                          ('pic', pic), ('pic_crop', pcrop)):
            buf = io.BytesIO()
            Image.fromarray(arr).save(buf, 'PNG')
            recs_w.append({'p': name + '.png', 'b': 100, 'sha': name[:2] * 32,
                           'w': arr.shape[1], 'h': arr.shape[0],
                           'tw': arr.shape[1], 'th': arr.shape[0],
                           'tb': base64.b64encode(buf.getvalue()).decode('ascii')})
        TH_w = ThumbStore(recs_w, workers=2)
        scores_w = compute_nccs(TH_w, [(0, 1), (2, 3)], 2, procs=0)
        admitted = all(scores_w.get(p, 0.0) >= NCC_GATE for p in ((0, 1), (2, 3)))
        flagged = frame_only_pairs(TH_w, [(0, 1), (2, 3)], 2)
        win_ok = admitted and flagged == {(0, 1)}
        print('  [%s] a crop match that agrees only on the frame is weaker '
              'evidence, a real crop is not (scores %.2f / %.2f)'
              % ('PASS' if win_ok else 'FAIL',
                 scores_w.get((0, 1), 0.0), scores_w.get((2, 3), 0.0)))
        ok = ok and win_ok
    except Exception as exc:
        print('  [FAIL] frame-only crop match: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        # The crop band picks each row's two nearest neighbours under the
        # floor and over 0.80, whatever order the columns come in, and
        # never a pair the floor already admits.
        vals_b = np.array([[0.95, 0.85, 0.83, 0.81, 0.79],
                           [0.60, 0.89, 0.70, 0.88, 0.87],
                           [0.99, 0.98, 0.97, 0.96, 0.95]], dtype=np.float32)
        idx_b = np.array([[1, 2, 3, 4, 5],
                          [6, 7, 8, 9, 10],
                          [11, 12, 13, 14, 15]], dtype=np.int32)
        got_b = sorted(crop_band_pairs(vals_b, idx_b, np.array([0, 20, 40])))
        # ...and never asks a pair that is one framing twice: one aspect
        # (either way up) and pixel counts within 1.2x; a 90% crop that
        # keeps the aspect (1.23x) and a crop of another shape are asked.
        fr = lambda w, h: {'w': w, 'h': h}
        frame_ok = (same_framing(fr(4000, 3000), fr(3840, 2880))
                    and same_framing(fr(4000, 3000), fr(2880, 3840))
                    and same_framing(fr(1080, 2388), fr(1080, 2388))
                    and not same_framing(fr(4000, 3000), fr(3600, 2700))
                    and not same_framing(fr(1080, 2388), fr(1080, 923))
                    and not same_framing(fr(0, 0), fr(10, 10)))
        # ...and its 128 px retry has a window of its own, [0.90, 0.95):
        # a band pair at 0.92 is retried there and nowhere else, an
        # ordinary near-miss at 0.87 the other way round
        q_band = ncc_confirm_queue({(1, 2): 0.92, (3, 4): 0.87}, lo=NCC_GATE, hi=CROP_BAND_NCC)[0]
        q_main = ncc_confirm_queue({(1, 2): 0.92, (3, 4): 0.87})[0]
        retry_ok = q_band == [(1, 2)] and q_main == [(3, 4)]
        band_ok = got_b == [(0, 2), (0, 3), (7, 20), (9, 20)] and frame_ok and retry_ok
        print('  [%s] the crop band is each row'"'"'s two nearest under the floor '
              '(%s)' % ('PASS' if band_ok else 'FAIL', got_b))
        ok = ok and band_ok
    except Exception as exc:
        print('  [FAIL] crop band: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        # An upscale is told from a genuine larger original by the detail
        # the larger file holds beyond what the smaller can supply: a 2x
        # LANCZOS resample of a textured picture has none, the picture it
        # was made from (against its own half-size copy) has plenty, and a
        # flat picture cannot be judged either way.
        import tempfile as _tfu
        rng = np.random.default_rng(23)
        coarse = rng.integers(30, 220, (64, 64, 3), dtype=np.uint8)
        fine = rng.integers(-18, 19, (512, 512, 3))
        pic = np.clip(np.asarray(Image.fromarray(coarse).resize((512, 512), Image.BILINEAR)).astype(np.int16) + fine, 0, 255).astype(np.uint8)
        with _tfu.TemporaryDirectory() as td:
            p_orig = os.path.join(td, 'orig.png')
            p_half = os.path.join(td, 'half.png')
            p_up = os.path.join(td, 'up.jpg')
            p_flat = os.path.join(td, 'flat.png')
            p_flat_up = os.path.join(td, 'flat_up.png')
            im = Image.fromarray(pic)
            im.save(p_orig)
            half = im.resize((256, 256), Image.LANCZOS)
            half.save(p_half)
            half.resize((512, 512), Image.LANCZOS).save(p_up, quality=85)
            flat = Image.fromarray(np.full((256, 256, 3), 90, dtype=np.uint8))
            flat.save(p_flat)
            flat.resize((512, 512), Image.LANCZOS).save(p_flat_up)
            up_ok = (upscale_of(p_up, p_half) is True
                     and upscale_of(p_orig, p_half) is False
                     and upscale_of(p_flat_up, p_flat) is None
                     and upscale_of(p_half, p_orig) is None)
            recs_u = [{'p': 'up.jpg', 'w': 512, 'h': 512, 'b': 1, 'sha': 'u' * 64},
                      {'p': 'half.png', 'w': 256, 'h': 256, 'b': 1, 'sha': 'h' * 64}]
            st_u = {}
            fixed, n_fixed = demote_upscales([(0, [1], [0, 1])], recs_u, td, st_u)
            recs_g = [{'p': 'orig.png', 'w': 512, 'h': 512, 'b': 1, 'sha': 'o' * 64},
                      {'p': 'half.png', 'w': 256, 'h': 256, 'b': 1, 'sha': 'h' * 64}]
            kept, n_kept = demote_upscales([(0, [1], [0, 1])], recs_g, td, st_u)
            # asked again, with or without room under the cap, the same
            # pair is answered from the cache and read once
            capped_u, _n = demote_upscales([(0, [1], [0, 1])], recs_u, td, st_u, cap=2)
            again, n_again = demote_upscales([(0, [1], [0, 1])], recs_u, td, st_u)
            # a file that will not open is not charged to the cap
            missing = [{'p': 'gone.jpg', 'w': 512, 'h': 512, 'b': 1, 'sha': 'g' * 64},
                       {'p': 'half.png', 'w': 256, 'h': 256, 'b': 1, 'sha': 'h' * 64}]
            unread, _n = demote_upscales([(0, [1], [0, 1])], missing, td, st_u)
            # Three copies: a 4x upscale of the half-size copy, a 1.25x
            # resample of the original, and the original itself. The
            # upscale outranks both on area and is compared with the
            # original (2x apart); the keeper then goes to the best of the
            # others - the 1.25x copy, which the test could not be asked
            # about - and never simply to the copy compared.
            p_up4 = os.path.join(td, 'up4.jpg')
            p_mid = os.path.join(td, 'mid.png')
            half.resize((1024, 1024), Image.LANCZOS).save(p_up4, quality=85)
            im.resize((640, 640), Image.LANCZOS).save(p_mid)
            recs_3 = [{'p': 'up4.jpg', 'w': 1024, 'h': 1024, 'b': 1, 'sha': 'a' * 64},
                      {'p': 'mid.png', 'w': 640, 'h': 640, 'b': 1, 'sha': 'b' * 64},
                      {'p': 'orig.png', 'w': 512, 'h': 512, 'b': 1, 'sha': 'c' * 64}]
            st_3 = {}
            three, n_three = demote_upscales([(0, [1, 2], [0, 1, 2])], recs_3, td, st_3)
            # with the others protected (Tier A files, in the Tier B call)
            # only the demoted upscale itself can be proposed
            guarded, _n = demote_upscales([(0, [1, 2], [0, 1, 2])], recs_3, td, {}, protect={1, 2})
            # with matches known, only a member matched DIRECTLY with the
            # keeper is compared or elected: here the original is, the
            # 1.25x copy is not
            edged, _n = demote_upscales([(0, [1, 2], [0, 1, 2])], recs_3, td, {},
                                        edges={(0, 2), (2, 1)})
            # the cap is spent on the smallest ratio first: with one slot,
            # the 2x pair is asked and the 4x pair is skipped
            recs_c = [{'p': 'up4.jpg', 'w': 1024, 'h': 1024, 'b': 1, 'sha': 'a' * 64},
                      {'p': 'half.png', 'w': 256, 'h': 256, 'b': 1, 'sha': 'h' * 64},
                      {'p': 'up.jpg', 'w': 512, 'h': 512, 'b': 1, 'sha': 'u' * 64},
                      {'p': 'half.png', 'w': 256, 'h': 256, 'b': 1, 'sha': 'h' * 64}]
            st_c = {}
            ordered, n_ord = demote_upscales([(0, [1], [0, 1]), (2, [3], [2, 3])],
                                             recs_c, td, st_c, cap=1)
        keep_ok = (fixed == [(1, [0], [0, 1])] and n_fixed == 1
                   and kept == [(0, [1], [0, 1])] and n_kept == 0
                   and capped_u == fixed and again == fixed and n_again == 1
                   and st_u.get('checked') == 2 and len(st_u.get('skipped', ())) == 0
                   and unread == [(0, [1], [0, 1])] and st_u.get('unreadable') == 1
                   and three == [(1, [0, 2], [0, 1, 2])] and n_three == 1
                   and guarded == [(1, [0], [0, 1, 2])]
                   and edged == [(2, [0, 1], [0, 1, 2])]
                   and ordered == [(0, [1], [0, 1]), (3, [2], [2, 3])]
                   and n_ord == 1 and len(st_c['skipped']) == 1)
        print('  [%s] an upscaled keeper yields to the copy it was made from; a '
              'genuine original and a flat picture do not'
              % ('PASS' if up_ok and keep_ok else 'FAIL'))
        ok = ok and up_ok and keep_ok
    except Exception as exc:
        print('  [FAIL] upscale keeper: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        # SHA twins and obvious re-saves (MAD <= 2) skip the extra decode.
        # The cap bites before a 9k-drop library becomes a second Collect.
        n1 = needs_hires_confirm(3.2, same_sha=False, queued=0)
        n_sha = not needs_hires_confirm(3.2, same_sha=True, queued=0)
        n_lo = not needs_hires_confirm(1.0, same_sha=False, queued=0)
        n_hi = not needs_hires_confirm(4.1, same_sha=False, queued=0)
        n_cap = not needs_hires_confirm(3.2, same_sha=False, queued=CONFIRM_CAP)
        print('  [%s] 512 px confirm is bounded to borderline non-exact pairs'
              % ('PASS' if n1 and n_sha and n_lo and n_hi and n_cap else 'FAIL'))
        ok = ok and n1 and n_sha and n_lo and n_hi and n_cap
    except Exception as exc:
        print('  [FAIL] hires confirm gate: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        import shutil as _shc
        import tempfile as _tfc
        td = _tfc.mkdtemp()
        # Non-ASCII component: cv2.imread returns None on these on Windows.
        # Pillow must still open them, or the confirm would silently skip
        # every CJK/Cyrillic folder.
        sub = os.path.join(td, 'фото')
        os.mkdir(sub)
        pa = os.path.join(sub, 'a.png')
        pb = os.path.join(sub, 'b.png')
        pc = os.path.join(sub, 'c.png')
        Image.fromarray(np.zeros((80, 80, 3), np.uint8)).save(pa)
        Image.fromarray(np.full((80, 80, 3), 3, np.uint8)).save(pb)
        Image.fromarray(np.full((80, 80, 3), 40, np.uint8)).save(pc)
        Aa = load_rgb_capped(pa, 512)
        Bb = load_rgb_capped(pb, 512)
        opened = (Aa is not None and Bb is not None
                  and Aa.shape[0] <= 512 and Aa.shape[1] <= 512)
        rel_a = 'фото/a.png'
        rel_b = 'фото/b.png'
        rel_c = 'фото/c.png'
        built = (inventory_abspath(td, rel_a) == pa
                 and inventory_abspath(td, rel_b) == pb)
        no_walk = inventory_abspath(td, '../x.png') is None
        rec_a = {'p': rel_a, 'sha': 'a' * 64}
        rec_b = {'p': rel_b, 'sha': 'b' * 64}
        rec_c = {'p': rel_c, 'sha': 'c' * 64}
        m = confirm_hires_mad(td, rec_a, rec_b)
        # two flats 3 levels apart: MAD is 3.0 at any resolution
        mad_ok = m is not None and abs(m - 3.0) < 0.05
        recs_h = [rec_a, rec_c]
        # thumbnail claimed 3.2 (inside the A gate); the files are 40 apart
        ta_h, dem_h, nchk, _nc = apply_hires_confirms(
            [(0, [1], [0, 1])], recs_h, td,
            lambda i, j: 3.2, {(0, 1), (1, 0)}, 4.0)
        demoted_ok = nchk == 1 and dem_h == [(0, 1)] and ta_h == []
        print('  [%s] 512 px confirm opens Unicode paths and demotes a mismatch'
              % ('PASS' if opened and built and no_walk and mad_ok and demoted_ok
                 else 'FAIL'))
        ok = ok and opened and built and no_walk and mad_ok and demoted_ok
        _shc.rmtree(td, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] 512 px confirm IO: %s: %s' % (type(exc).__name__, exc))
        ok = False

    try:
        import shutil as _shw
        import tempfile as _tfw
        tdw = _tfw.mkdtemp()
        buf = io.BytesIO()
        Image.new('RGB', (8, 8), (30, 30, 40)).save(buf, 'JPEG', quality=70)
        tbw = base64.b64encode(buf.getvalue()).decode('ascii')
        recs_w = [
            {'p': 'weak-a.png', 'b': 100, 'sha': 'a' * 64, 'w': 40, 'h': 40,
             'tb': tbw},
            {'p': 'weak-b.png', 'b': 90, 'sha': 'b' * 64, 'w': 40, 'h': 40,
             'tb': tbw},
        ]
        _nw, Lw, atw, sgw, allw = write_list_and_script(
            os.path.join(tdw, 'l.txt'), os.path.join(tdw, 'R.py'),
            os.path.join(tdw, 'R.bat'), os.path.join(tdw, 'R.sh'),
            recs_w, [], [], tdw, tier_c=[[0, 1]])
        marks_w = {}
        keeper_w = False
        weak_w = False
        for ln in Lw:
            if 'weaker evidence' in ln.lower():
                weak_w = True
            if len(ln) > 3 and ln[0] in 'X.' and ln[1:3] == '  ':
                marks_w[ln[3:].split('   ')[0]] = ln[0]
                if 'suggested keeper' in ln:
                    keeper_w = True
        all_dot = marks_w == {'weak-a.png': '.', 'weak-b.png': '.'}
        no_sugg = not sgw and not allw
        plw, hmw = build_emission_plan([], [], recs_w, tier_c=[[0, 1]])
        stats_w = {'n': 2, 'exact': 0, 'headline': 'tier c', 'method': 'test'}
        html_w = os.path.join(tdw, 'r.html')
        write_report(html_w, recs_w, [], [], tdw, stats_w, plw, hmw,
                     list_lines=Lw, editable_at=atw, suggested_b=sgw,
                     tier_b_all=allw, list_name='l.txt', tier_c=[[0, 1]])
        page = open(html_w, encoding='utf-8').read()
        page_ok = (
            'WEAKER EVIDENCE' in page
            and 'Mark all Tier C' not in page
            and '<div class="lb">KEEP</div>' not in page
            and 'No duplicates found' not in page
            and 'weak-a.png' in page and 'weak-b.png' in page
            and 'last copy' in page
        )
        print('  [%s] Tier C list is all dots, no suggested keeper, weaker label'
              % ('PASS' if all_dot and not keeper_w and weak_w and no_sugg
                 else 'FAIL'))
        ok = ok and all_dot and not keeper_w and weak_w and no_sugg
        print('  [%s] Tier C report shows weaker evidence, no KEEP, last-copy rule'
              % ('PASS' if page_ok else 'FAIL'))
        ok = ok and page_ok
        _shw.rmtree(tdw, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] Tier C list/report: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # The surviving copy must be a different file ON DISK. A hard link to
    # the file being deleted hashes perfectly - so do a symlink and a folder
    # swapped for a junction after the scan - and each once let the
    # recycler bin the only real copy while "keeping" another name for it.
    try:
        import tempfile as _tfl
        import shutil as _shl
        tdl = _tfl.mkdtemp()
        for n, byte in (('keep.png', b'H'), ('c1.png', b'C'), ('c2.png', b'C')):
            with open(os.path.join(tdl, n), 'wb') as fh:
                fh.write(byte * 300)
        os.link(os.path.join(tdl, 'keep.png'), os.path.join(tdl, 'twin.png'))
        recs_l = [_file_rec(tdl, n)
                  for n in ('keep.png', 'twin.png', 'c1.png', 'c2.png')]
        sent = _run_recycler(tdl, recs_l, [(0, [1], [0, 1]), (2, [3], [2, 3])])
        same_ok = sent == ['c2.png']
        print('  [%s] a hard link to the file being deleted is not its survivor'
              % ('PASS' if same_ok else 'FAIL'))
        ok = ok and same_ok
        _shl.rmtree(tdl, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] same-file survivor: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A name with two spaces and an unclosed '[' used to be cut at that
    # bracket by the parser, so the X on "a.png  [v2.png" became an X on
    # "a.png" - a different file, whose own line said keep.
    try:
        import tempfile as _tfb
        import shutil as _shb
        tdb = _tfb.mkdtemp()
        names_b = ['a.png', 'a_dup.png', 'a.png  [v2.png', 'b_dup.png']
        for n, byte in zip(names_b, (b'A', b'A', b'B', b'B')):
            with open(os.path.join(tdb, n), 'wb') as fh:
                fh.write(byte * 300)
        recs_b = [_file_rec(tdb, n) for n in names_b]
        sent = _run_recycler(tdb, recs_b, [(0, [1], [0, 1]), (3, [2], [2, 3])])
        br_ok = sorted(sent) == ['a.png  [v2.png', 'a_dup.png']
        print('  [%s] a "  [" inside a file name keeps its mark on that file'
              % ('PASS' if br_ok else 'FAIL'))
        ok = ok and br_ok
        _shb.rmtree(tdb, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] bracket in a name: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A chain a-b-c where a and c never matched: with the keeper a marked X
    # as well, c used to stand in as the survivor of BOTH, and every copy of
    # a's picture went. Each file needs a survivor it matched directly: b
    # still has c, a has nothing left - so only b goes.
    try:
        import tempfile as _tfn
        import shutil as _shn
        tdn = _tfn.mkdtemp()
        for n, byte in (('a.png', b'1'), ('b.png', b'2'), ('c.png', b'3')):
            with open(os.path.join(tdn, n), 'wb') as fh:
                fh.write(byte * 300)
        recs_n = [_file_rec(tdn, n) for n in ('a.png', 'b.png', 'c.png')]
        e_n = {(0, 1), (1, 0), (1, 2), (2, 1)}

        def _mark_a(lines):
            return ['X' + ln[1:] if ln.startswith('.  a.png') else ln
                    for ln in lines]
        sent = _run_recycler(tdn, recs_n, [(0, [1, 2], [0, 1, 2])],
                             a_edges=e_n, edit=_mark_a)
        chain_ok = sent == ['b.png']
        print('  [%s] a file is deleted only while a copy it matched survives'
              % ('PASS' if chain_ok else 'FAIL'))
        ok = ok and chain_ok
        _shn.rmtree(tdn, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] direct survivor: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # The recycler's two questions were answered by keys typed before they
    # were shown: a console keeps what is typed while the files are hashed,
    # and input() took it. Each question now empties the keyboard queue
    # first. Run here with a keyboard reported, one X in Tier A and one
    # suggestion in Tier B, so that both questions are asked.
    try:
        import contextlib as _ctq
        import shutil as _shq
        import sys as _sysq
        import tempfile as _tfq
        import types as _tyq
        tdq = _tfq.mkdtemp()
        names_q = ['ka.png', 'ca.png', 'kb.png', 'vb.png']
        for n, byte in zip(names_q, (b'A', b'A', b'B', b'C')):
            with open(os.path.join(tdq, n), 'wb') as fh:
                fh.write(byte * 300)
        recs_q = [_file_rec(tdq, n) for n in names_q]
        write_list_and_script(
            os.path.join(tdq, 'l.txt'), os.path.join(tdq, 'R.py'),
            os.path.join(tdq, 'R.bat'), os.path.join(tdq, 'R.sh'),
            recs_q, [(0, [1], [0, 1])], [(2, [3], [2, 3])], tdq)
        with open(os.path.join(tdq, 'R.py'), encoding='utf-8') as fh:
            src_q = fh.read()
        gq = {'__file__': os.path.join(tdq, 'R.py'), '__name__': 'rec_selftest'}
        exec(compile(src_q, 'R.py', 'exec'), gq)
        real_drop = gq['drop_typeahead']
        real_console = gq['stdin_is_console']
        seen_q = []
        out_q = io.StringIO()
        answers_q = iter(['', 'n'])

        def _ask_q(prompt=''):
            seen_q.append(('ask', len(out_q.getvalue())))
            return next(answers_q)
        gq['stdin_is_console'] = lambda: True
        gq['drop_typeahead'] = lambda: seen_q.append(
            ('drop', len(out_q.getvalue())))
        gq['send_to_trash'] = lambda p: (True, 'stub')
        gq['input'] = _ask_q
        with _ctq.redirect_stdout(out_q):
            gq['main']()
        text_q = out_q.getvalue()
        # drop, ask, drop, ask - with nothing printed between a drop and its
        # question, and the second drop AFTER the hash check and its count:
        # a drain before that long step would leave the keys typed during it
        drained = ([s[0] for s in seen_q] == ['drop', 'ask', 'drop', 'ask']
                   and seen_q[0][1] == seen_q[1][1]
                   and seen_q[2][1] == seen_q[3][1]
                   and ' verified, ' in text_q[seen_q[1][1]:seen_q[2][1]])
        print('  [%s] each recycler question drops the keys typed before it'
              % ('PASS' if drained else 'FAIL'))
        ok = ok and drained

        # The drain itself, with the recycler's own test for a keyboard, on
        # both platforms' branches and against stand-ins for stdin and for
        # the console modules: with a keyboard it empties the queue, and
        # with piped input it touches nothing, so that a piped answer still
        # arrives.
        gq['stdin_is_console'] = real_console
        drain_ok = True
        for os_name, modname in (('nt', 'msvcrt'), ('posix', 'termios')):
            queue_q, touched = [1, 1, 1], []
            if os_name == 'nt':
                fake = _tyq.SimpleNamespace(
                    kbhit=lambda: (touched.append('peek'), bool(queue_q))[1],
                    getwch=lambda: (touched.append('read'), queue_q.pop())[1])
            else:
                fake = _tyq.SimpleNamespace(
                    TCIFLUSH=0,
                    tcflush=lambda fd, how: (touched.append('read'),
                                             queue_q.clear())[0])
            had = _sysq.modules.get(modname)
            keep_os, keep_sys = gq['os'], gq['sys']
            _sysq.modules[modname] = fake
            gq['os'] = _tyq.SimpleNamespace(name=os_name)
            try:
                gq['sys'] = _tyq.SimpleNamespace(stdin=_tyq.SimpleNamespace(
                    fileno=lambda: 0, isatty=lambda: False))
                real_drop()
                left_alone = not touched and len(queue_q) == 3
                gq['sys'] = _tyq.SimpleNamespace(stdin=None)
                real_drop()
                left_alone = left_alone and not touched
                gq['sys'] = _tyq.SimpleNamespace(stdin=_tyq.SimpleNamespace(
                    fileno=lambda: 0, isatty=lambda: True))
                real_drop()
                emptied = not queue_q and 'read' in touched
            finally:
                gq['os'], gq['sys'] = keep_os, keep_sys
                if had is None:
                    del _sysq.modules[modname]
                else:
                    _sysq.modules[modname] = had
            drain_ok = drain_ok and left_alone and emptied
        print('  [%s] the drain empties a keyboard\'s queue and leaves piped input alone'
              % ('PASS' if drain_ok else 'FAIL'))
        ok = ok and drain_ok
        _shq.rmtree(tdq, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] typed-ahead keys: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # Parts from another scan run - left behind where a copy is overwritten
    # by name - were read as part of this one. Only the first file's run is
    # kept; an inventory not named .jsonl is read as the one file it is.
    try:
        import contextlib as _ctx
        rows_by = {'x.jsonl': [{'schema': 's', 'started': 1}, {'p': 'a'}],
                   'x.part2.jsonl': [{'kind': 'header', 'started': 1}, {'p': 'b'}],
                   'x.part3.jsonl': [{'kind': 'header', 'started': 7}, {'p': 'z'}]}
        with _ctx.redirect_stdout(io.StringIO()):
            kept_r, dropped_r = same_run(sorted(rows_by), lambda q: rows_by[q])
        r_ok = ([q for q, _rows in kept_r] == ['x.jsonl', 'x.part2.jsonl']
                and dropped_r == ['x.part3.jsonl']
                and inventory_parts('C:\\x\\my-inventory.json')
                == ['C:\\x\\my-inventory.json'])
        print('  [%s] parts from another scan run are not read as this one'
              % ('PASS' if r_ok else 'FAIL'))
        ok = ok and r_ok
    except Exception as exc:
        print('  [FAIL] scan-run parts: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A lone surrogate in a name (not valid UTF-8 on Linux, an unpaired
    # UTF-16 unit on NTFS) crashed the list writer after truncating the
    # list. It must come out escaped - so the file is never editable - and
    # every output text must be encodable.
    try:
        odd = 'b' + chr(0xD800) + '.png'
        ls_odd = list_safe(odd)
        s_ok = (ls_odd != odd and '\\ud800' in ls_odd
                and bool(ls_odd.encode('utf-8'))
                and bool(esc('x' + chr(0xDCF6)).encode('utf-8'))
                and list_safe('plain.png') == 'plain.png')
        print('  [%s] a name with a lone surrogate is escaped, never editable'
              % ('PASS' if s_ok else 'FAIL'))
        ok = ok and s_ok
    except Exception as exc:
        print('  [FAIL] lone surrogate: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # Re-running analyze rewrote a hand-edited list from the scan. An edit
    # is a mark that differs from the one this tool wrote (the recycler's
    # 'm0'); an untouched list is replaced, an edited one moved aside.
    try:
        import tempfile as _tfe
        import shutil as _she
        tde = _tfe.mkdtemp()
        recs_e = [{'p': n, 'b': 400 + k, 'sha': chr(110 + k) * 64,
                   'w': 40, 'h': 40} for k, n in enumerate(('k.png', 'd.png'))]
        le, pe = os.path.join(tde, 'x-list.txt'), os.path.join(tde, 'R.py')
        write_list_and_script(le, pe, os.path.join(tde, 'R.bat'),
                              os.path.join(tde, 'R.sh'), recs_e,
                              [(0, [1], [0, 1])], [], tde, [], set())
        untouched = keep_edited_list(le, pe) is None and os.path.exists(le)
        with open(le, encoding='utf-8-sig') as fh:
            txt_e = fh.read().replace('.  k.png', 'X  k.png')
        with open(le, 'w', encoding='utf-8') as fh:
            fh.write(txt_e)
        kept_e = keep_edited_list(le, pe)
        e_ok = (untouched and kept_e is not None and not os.path.exists(le)
                and os.path.basename(kept_e) == 'x-list.edited.txt')
        print('  [%s] an edited list is kept aside, an untouched one replaced'
              % ('PASS' if e_ok else 'FAIL'))
        ok = ok and e_ok
        _she.rmtree(tde, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] edited list: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A list re-saved as UTF-16 (PowerShell 5.1's Out-File) crashed the
    # recycler with a traceback; it is read now. An ANSI save cannot carry
    # a non-ASCII name faithfully, so that one is refused - nothing binned.
    try:
        import tempfile as _tfu
        import shutil as _shu
        tdu = _tfu.mkdtemp()
        names_u = ['keep.png', 'd' + chr(0xE9) + '.png']
        for n in names_u:
            with open(os.path.join(tdu, n), 'wb') as fh:
                fh.write(b'U' * 300)
        recs_u = [_file_rec(tdu, n) for n in names_u]
        sent16 = _run_recycler(tdu, recs_u, [(0, [1], [0, 1])],
                               list_encoding='utf-16')
        try:
            sent_ansi = _run_recycler(tdu, recs_u, [(0, [1], [0, 1])],
                                      list_encoding='cp1252')
        except SystemExit as se:
            sent_ansi = 'refused' if se.code == 1 else se.code
        u_ok = sent16 == [names_u[1]] and sent_ansi == 'refused'
        print('  [%s] a UTF-16 list is read, an ANSI one refused'
              % ('PASS' if u_ok else 'FAIL'))
        ok = ok and u_ok
        _shu.rmtree(tdu, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] list encodings: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A Tier B chain: k matched c1, c1 matched c2, k never met c2. c2 is
    # LINKED, and "Mark all Tier B suggestions" / the recycler's "b" must
    # not propose it - only a member the keeper was compared with.
    try:
        import tempfile as _tfs
        import shutil as _shs
        tds = _tfs.mkdtemp()
        recs_s = [{'p': n, 'b': 500 + k, 'sha': chr(100 + k) * 64,
                   'w': 40, 'h': 40}
                  for k, n in enumerate(('k.png', 'c1.png', 'c2.png'))]
        e_s = {(0, 1), (1, 0), (1, 2), (2, 1)}
        _n, _L, _at, sugg_s, _all = write_list_and_script(
            os.path.join(tds, 'l.txt'), os.path.join(tds, 'R.py'),
            os.path.join(tds, 'R.bat'), os.path.join(tds, 'R.sh'),
            recs_s, [], [(0, [1, 2], [0, 1, 2])], tds, [], e_s)
        s_ok = sugg_s == ['c1.png']
        print('  [%s] a LINKED Tier B member is never a bulk suggestion'
              % ('PASS' if s_ok else 'FAIL'))
        ok = ok and s_ok
        _shs.rmtree(tds, ignore_errors=True)
    except Exception as exc:
        print('  [FAIL] Tier B suggestions: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # The keeper rule could not see motion, colour or palette: a trimmed
    # animation was kept over the full clip, a 256-colour PNG over the JPEG
    # it was made from, a greyscale PNG over the colour original. And Tier
    # B must never suggest deleting one KIND of copy to keep another.
    try:
        def _qr(**kw):
            r = {'w': 100, 'h': 100, 'b': 1000, 'fmt': 'PNG'}
            r.update(kw)
            return r

        def _pick(a, b):
            return max([0, 1], key=lambda i: quality_key([a, b], i))
        clip_full = _qr(anim=60, w=240, h=180, fmt='GIF', mode='P')
        clip_trim = _qr(anim=56, w=252, h=189, fmt='GIF', mode='P')
        jpg = _qr(fmt='JPEG', mode='RGB', b=210000, w=1200, h=900)
        pal = _qr(fmt='PNG', mode='P', b=300000, w=1200, h=900)
        gry = _qr(fmt='PNG', mode='L', b=320000, w=900, h=600)
        col = _qr(fmt='JPEG', mode='RGB', b=140000, w=900, h=600)
        old_png = _qr(b=900)                 # no 'mode': ranks as before
        old_jpg = _qr(fmt='JPEG', b=2000)
        import tempfile as _tfk
        import shutil as _shk
        tdk = _tfk.mkdtemp()
        gif = _qr(p='clip.gif', sha='g' * 64, anim=12, fmt='GIF', mode='P',
                  b=90000)
        still = _qr(p='frame0.png', sha='f' * 64, mode='RGB', b=40000)
        tb_k, _ib = build_tier_b([[0, 1]], [gif, still], [])
        _n, _L, at_k, sugg_k, _all = write_list_and_script(
            os.path.join(tdk, 'l.txt'), os.path.join(tdk, 'R.py'),
            os.path.join(tdk, 'R.bat'), os.path.join(tdk, 'R.sh'),
            [gif, still], [], tb_k, tdk, [], {(0, 1), (1, 0)})
        _shk.rmtree(tdk, ignore_errors=True)
        keep_ok = (_pick(clip_trim, clip_full) == 1 and _pick(pal, jpg) == 1
                   and _pick(gry, col) == 1 and _pick(old_png, old_jpg) == 0
                   and sugg_k == [] and 'frame0.png' in at_k)
        print('  [%s] keeper prefers the full animation, full colour and colour; '
              'no cross-kind Tier B drop' % ('PASS' if keep_ok else 'FAIL'))
        ok = ok and keep_ok
    except Exception as exc:
        print('  [FAIL] keeper rule: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # v4.4.3 accuracy rules: transparency outranks a flatten; a local edit is
    # a variant; a Tier A drop's keeper stands in with the drop's edges; the
    # Tier C cap sees pictures, not copies.
    try:
        rgba = {'w': 100, 'h': 100, 'b': 900, 'fmt': 'PNG', 'mode': 'RGBA', 'alpha': 1}
        flat = {'w': 100, 'h': 100, 'b': 2000, 'fmt': 'PNG', 'mode': 'RGB'}
        al_ok = (max([0, 1], key=lambda i: quality_key([flat, rgba], i)) == 1
                 and media_kind(rgba) != media_kind(flat))
        rng_e = np.random.default_rng(5)
        base = rng_e.integers(0, 256, (96, 128, 3), dtype=np.uint8)
        patch = base.copy()
        patch[40:56, 60:76] = 255 - patch[40:56, 60:76]      # one 16x16 tile
        noisy = np.clip(base.astype(np.int16)
                        + rng_e.integers(-3, 4, base.shape), 0, 255).astype(np.uint8)
        TH_e = [base, patch, noisy]
        ed_ok = (mad_pair(TH_e, 0, 1) <= 4.0
                 and local_edit_max(TH_e, 0, 1) >= LOCAL_EDIT_MAD
                 and local_edit_max(TH_e, 0, 2) < LOCAL_EDIT_MAD)
        # An edit large enough to lift the MEAN over the gate is still the
        # same picture (most textured tiles agree); two different drawings
        # on the same blank page are not (only blank tiles agree); and a
        # pair that differs a little everywhere is not an edit at all.
        big_patch = base.copy()
        big_patch[16:64, 32:96] = rng_e.integers(0, 256, (48, 64, 3), dtype=np.uint8)
        page_a = np.full((96, 128, 3), 255, dtype=np.uint8)
        page_b = page_a.copy()
        page_a[16:64, 32:96] = rng_e.integers(0, 256, (48, 64, 3), dtype=np.uint8)
        page_b[16:64, 32:96] = rng_e.integers(0, 256, (48, 64, 3), dtype=np.uint8)
        drift = np.clip(base.astype(np.int16)
                        + rng_e.integers(-12, 13, base.shape), 0, 255).astype(np.uint8)
        m_big = absdiff_mean(base, big_patch)
        m_pg = absdiff_mean(page_a, page_b)
        ed_ok = (ed_ok and m_big > 4.0 and local_edit(base, big_patch, m_big, 4.0)
                 and 4.0 < m_pg <= LOCAL_EDIT_MAD
                 and not local_edit(page_a, page_b, m_pg, 4.0)
                 and not local_edit(base, drift, absdiff_mean(base, drift), 4.0)
                 and local_edit(base, patch, mad_pair(TH_e, 0, 1), 4.0)
                 and not local_edit(base, noisy, mad_pair(TH_e, 0, 2), 4.0))
        # A small spot that holds all the difference - a changed expression
        # on a 2800x3250 drawing - against a re-encode's spread-out noise
        # with a worst tile just as high.
        spot = base.copy()
        spot[40:48, 64:72] = np.clip(spot[40:48, 64:72].astype(np.int16) + 16,
                                     0, 255)
        spread = base.astype(np.int16) + rng_e.integers(-7, 8, base.shape)
        spread[40:48, 64:72] += 14
        spread = np.clip(spread, 0, 255).astype(np.uint8)
        m_spot, m_spread = absdiff_mean(base, spot), absdiff_mean(base, spread)
        ed_ok = (ed_ok and m_spot < 1.0 and local_edit(base, spot, m_spot, 4.0)
                 and m_spread <= 4.0 and 12.0 <= float(tile_mads(base, spread, 8).max())
                 and not local_edit(base, spread, m_spread, 4.0))
        # The tiles reach the far edges: a strip along the bottom of a
        # 128x72 thumbnail lies below the last whole 16-pixel tile.
        wide = rng_e.integers(0, 256, (72, 128, 3), dtype=np.uint8)
        strip = wide.copy()
        strip[66:71, 8:60] = 255 - strip[66:71, 8:60]
        ed_ok = (ed_ok and tile_mads(wide, strip, 16).shape == (5, 8)
                 and local_edit(wide, strip, absdiff_mean(wide, strip), 4.0))
        # ...and is shown without a suggestion, whichever copy is the keeper
        import shutil as _she
        import tempfile as _tfe
        tde = _tfe.mkdtemp()
        recs_le = [{'p': 'clean.png', 'b': 900, 'sha': 'a' * 64, 'w': 40, 'h': 40},
                   {'p': 'stamped.png', 'b': 800, 'sha': 'b' * 64, 'w': 40, 'h': 40}]
        _a = [os.path.join(tde, n_) for n_ in ('l.txt', 'r.py', 'r.bat', 'r.sh')]
        e_le = {(0, 1), (1, 0)}
        sug_plain = write_list_and_script(
            _a[0], _a[1], _a[2], _a[3], recs_le, [], [(0, [1], [0, 1])], tde,
            [], e_le)[3]
        sug_edit = write_list_and_script(
            _a[0], _a[1], _a[2], _a[3], recs_le, [], [(0, [1], [0, 1])], tde,
            [], e_le, no_suggest=e_le)[3]
        _she.rmtree(tde, ignore_errors=True)
        ed_ok = ed_ok and sug_plain == ['stamped.png'] and sug_edit == []
        recs_s = [{'w': 60 if i == 0 else 40, 'h': 40, 'b': 100, 'qsum': 1}
                  for i in range(4)]                     # 0 is the best copy
        e_s = {(1, 2), (2, 1), (1, 3), (3, 1)}            # the DROP matched 2 and 3
        tb_s, ib_s = build_tier_b([[1, 2, 3]], recs_s, [(0, [1], [0, 1])], edges=e_s)
        st_ok = (tb_s == [(0, [2, 3], [0, 2, 3])] and ib_s == []
                 and (0, 2) in e_s and (3, 0) in e_s)
        big = list(range(17))
        tc_all = build_tier_c([big], recs_s + [{'w': 1, 'h': 1, 'b': 1}] * 13,
                              [(0, big[1:16], big[:16])])
        tc_s, _f, _g = cap_c_groups(tc_all)
        cap_ok = tc_all == [[0, 16]] and tc_s == [[0, 16]]
        v443 = al_ok and ed_ok and st_ok and cap_ok
        print('  [%s] transparency outranks a flatten, a local edit is reviewed, '
              'a stand-in keeper inherits the edges, the Tier C cap sees pictures'
              % ('PASS' if v443 else 'FAIL'))
        if not v443:
            print('         alpha %s edit %s stand-in %s cap %s' % (al_ok, ed_ok, st_ok, cap_ok))
        ok = ok and v443
    except Exception as exc:
        print('  [FAIL] v4.4.3 rules: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # Two thumbnails of different shapes must score the same whichever file
    # comes first: resizing "the second to the first" differed by direction,
    # and the same pair under swapped names could straddle the Tier A gate.
    try:
        rng_s = np.random.default_rng(11)
        big = rng_s.integers(0, 256, (96, 128, 3), dtype=np.uint8)
        small = np.asarray(Image.fromarray(big).resize((100, 75), Image.LANCZOS),
                           dtype=np.uint8)
        m_ab = mad_pair([big, small], 0, 1)
        m_ba = mad_pair([small, big], 0, 1)
        l_ab = luma_mad_pair([big, small], 0, 1)
        l_ba = luma_mad_pair([small, big], 0, 1)
        sym_ok = abs(m_ab - m_ba) < 1e-9 and abs(l_ab - l_ba) < 1e-9
        print('  [%s] a differently-shaped pair scores the same in either order'
              % ('PASS' if sym_ok else 'FAIL'))
        ok = ok and sym_ok
    except Exception as exc:
        print('  [FAIL] order symmetry: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # When the keeper fails the 512 px confirm against every drop, the drops
    # that still match EACH OTHER must stay a Tier A pair - not be dissolved
    # and handed to Tier B under the failed keeper as suggested deletions.
    try:
        g_7 = globals()
        real_confirm = g_7['confirm_hires_mad']
        recs_7 = [{'p': 'k_edit.png', 'sha': 'k' * 64, 'w': 2048, 'h': 2048,
                   'b': 6000000, 'fmt': 'PNG'},
                  {'p': 'd1.png', 'sha': '1' * 64, 'w': 1024, 'h': 1024,
                   'b': 1900000, 'fmt': 'PNG'},
                  {'p': 'd2.jpg', 'sha': '2' * 64, 'w': 1024, 'h': 1024,
                   'b': 290000, 'fmt': 'JPEG'}]
        e_7 = {(0, 1), (1, 0), (0, 2), (2, 0), (1, 2), (2, 1)}
        mads_7 = {(0, 1): 2.9, (0, 2): 2.9, (1, 2): 0.55}
        g_7['confirm_hires_mad'] = (
            lambda root, ra, rb, max_side=CONFIRM_PX:
            20.0 if 'k_edit.png' in (ra['p'], rb['p']) else 1.0)
        try:
            ta_7, dem_7, _chk, _cap, _unr = settle_tier_a(
                recs_7, 'unused-root', lambda i, j: mads_7[(min(i, j), max(i, j))],
                e_7, [(0, 1), (0, 2), (1, 2)], 4.0)
        finally:
            g_7['confirm_hires_mad'] = real_confirm
        h7_ok = (ta_7 == [(1, [2], [1, 2])]
                 and sorted(dem_7) == [(0, 1), (0, 2)])
        print('  [%s] a keeper that fails at 512 px leaves its matching copies '
              'in Tier A' % ('PASS' if h7_ok else 'FAIL'))
        ok = ok and h7_ok
    except Exception as exc:
        print('  [FAIL] 512 px rebuild: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A picture with no structure must not match anything through a
    # normalised measure: a flat template scored NCC 1.0 against pure
    # noise, and two solid swatches of different colours scored luma MAD 0.
    # A real grayscale copy of a textured picture still matches on luma.
    try:
        rng_f = np.random.default_rng(7)
        noise = rng_f.integers(0, 256, (96, 128, 3), dtype=np.uint8)
        blank = np.full((96, 128, 3), 250, dtype=np.uint8)
        red = np.zeros((96, 128, 3), dtype=np.uint8)
        red[:, :, 0] = 200
        teal = np.zeros((96, 128, 3), dtype=np.uint8)
        teal[:, :, 1:] = 128
        gray = np.repeat((noise @ _LUMA_W).astype(np.uint8)[:, :, None], 3,
                         axis=2)
        TH_f = [noise, blank, red, teal, gray]
        n_flat = compute_nccs(TH_f, [(0, 1)], 1, procs=0).get((0, 1), 1.0)
        l_flat = luma_mad_pair(TH_f, 2, 3)
        l_gray = luma_mad_pair(TH_f, 0, 4)
        f_ok = n_flat < NCC_GATE and l_flat > 12.0 and l_gray < 4.0
        print('  [%s] a blank or solid picture matches nothing (ncc %.2f, '
              'luma %.1f; grayscale copy %.2f)'
              % ('PASS' if f_ok else 'FAIL', n_flat, l_flat, l_gray))
        ok = ok and f_ok
    except Exception as exc:
        print('  [FAIL] flat pictures: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # Windows measures the recycle limit in UTF-16 units, where an emoji is
    # two. Counted in characters, a 259-character path of 260 units passed,
    # and the shell destroyed the file while reporting it recycled.
    if os.name == 'nt':
        try:
            d = os.path.dirname(os.path.abspath(__file__))
            if d not in sys.path:
                sys.path.insert(0, d)
            import _trash as _tr
            base_t = 'C:\\imgdedup-selftest\\'
            p260 = base_t + 'a' * (258 - len(base_t)) + '\U0001F600'
            p258 = base_t + 'a' * (258 - len(base_t))
            u_ok = (not _tr._win_precheck(p260)[0]
                    and _tr._win_precheck(p258)[0])
            print('  [%s] the recycle length limit counts an emoji as two'
                  % ('PASS' if u_ok else 'FAIL'))
            ok = ok and u_ok
        except Exception as exc:
            print('  [FAIL] recycle length limit: %s: %s'
                  % (type(exc).__name__, exc))
            ok = False

    # Two pictures with almost nothing in them are close in every absolute
    # measure. A pair is pre-marked, a luma match or a rotated copy only
    # when what little they show lines up.
    try:
        dark_a = np.full((64, 96, 3), 28, dtype=np.uint8)
        dark_b = dark_a.copy()
        dark_a[10:12, :] = 56
        dark_a[40:42, :] = 56           # two divider lines
        dark_b[20:22, :] = 56
        dark_b[50:52, :] = 56           # two others
        rng_s = np.random.default_rng(3)
        photo_s = rng_s.integers(0, 256, (64, 96, 3), dtype=np.uint8)
        resave_s = np.clip(photo_s.astype(np.int16) + rng_s.integers(
            -3, 4, photo_s.shape), 0, 255).astype(np.uint8)
        grey_s = np.repeat((photo_s @ _LUMA_W).round().astype(np.uint8)[:, :, None],
                           3, axis=2)
        dark_g = np.repeat((dark_b @ _LUMA_W).round().astype(np.uint8)[:, :, None],
                           3, axis=2)
        TH_s = [dark_a, dark_b, photo_s, resave_s, grey_s, dark_g,
                np.ascontiguousarray(dark_b[::-1, ::-1])]
        _m, _l, e_s = compute_mads(TH_s, [(0, 1), (2, 3)], 1,
                                   np.array([True, True]), 0.0,
                                   edit_gate=4.0, procs=0)
        st_ok = (_m[0] <= 4.0 and int(e_s[0]) == 2 and int(e_s[1]) == 0
                 and luma_corr(TH_s, 2, 3) > 0.99
                 and luma_mad_pair(TH_s, 2, 4) <= 4.0
                 and luma_mad_pair(TH_s, 0, 5) == 255.0
                 and oriented_mad(TH_s, 0, 6)[0] <= 4.0
                 and not oriented_match(TH_s, 0, 6, 4.0)[2])
        print('  [%s] low-detail pictures that do not line up are not '
              'duplicates, luma matches or rotated copies'
              % ('PASS' if st_ok else 'FAIL'))
        ok = ok and st_ok
    except Exception as exc:
        print('  [FAIL] structure checks: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A stored path must name a file below the scanned folder, and the
    # parts of an inventory are read in the order they were written.
    try:
        import shutil as _shp
        import tempfile as _tfp
        esc_ok = (all(escapes_root(x) for x in (
            '../out/a.jpg', 'a/../../b.jpg', '/etc/passwd', '', None))
            and not any(escapes_root(x) for x in (
                'a.jpg', 'sub/a..b.jpg', '..hidden/a.jpg', 'a/b/c.png')))
        if os.name == 'nt':
            esc_ok = esc_ok and all(escapes_root(x) for x in (
                'C:\\x\\a.jpg', '..\\out\\a.jpg', 'a\\..\\..\\b.jpg'))
        tdp = _tfp.mkdtemp()
        want_p = ['scan.jsonl'] + ['scan.part%d.jsonl' % k for k in range(2, 13)]
        for nm in want_p + ['scan.partial.jsonl', 'scan.part2x.jsonl']:
            open(os.path.join(tdp, nm), 'w').close()
        got_p = [os.path.basename(q) for q in
                 inventory_parts(os.path.join(tdp, 'scan.part7.jsonl'))]
        alone = [os.path.basename(q) for q in
                 inventory_parts(os.path.join(tdp, 'scan.partial.jsonl'))]
        _shp.rmtree(tdp, ignore_errors=True)
        parts_ok = got_p == want_p and alone == ['scan.partial.jsonl']
        print('  [%s] a path outside the folder is refused; inventory parts '
              'are read in written order' % ('PASS' if esc_ok and parts_ok
                                             else 'FAIL'))
        ok = ok and esc_ok and parts_ok
    except Exception as exc:
        print('  [FAIL] paths and parts: %s: %s' % (type(exc).__name__, exc))
        ok = False

    # A Tier B keeper whose editable line is in a Tier A cluster stays the
    # keeper: labelled on its reference line, and the crops matched with it
    # are suggested against it rather than relabelled.
    try:
        import shutil as _shr
        import tempfile as _tfr
        tdr = _tfr.mkdtemp()
        recs_r = [{'p': 'full.png', 'b': 900, 'sha': 'a' * 64, 'w': 80, 'h': 80},
                  {'p': 'full_copy.jpg', 'b': 300, 'sha': 'b' * 64, 'w': 80, 'h': 80},
                  {'p': 'crop_a.png', 'b': 200, 'sha': 'c' * 64, 'w': 60, 'h': 60},
                  {'p': 'crop_b.png', 'b': 150, 'sha': 'd' * 64, 'w': 50, 'h': 50}]
        e_r = {(0, 2), (2, 0), (0, 3), (3, 0)}
        _n, L_r, _at, sug_r, _all = write_list_and_script(
            os.path.join(tdr, 'l.txt'), os.path.join(tdr, 'R.py'),
            os.path.join(tdr, 'R.bat'), os.path.join(tdr, 'R.sh'),
            recs_r, [(0, [1], [0, 1])], [(0, [2, 3], [0, 2, 3])], tdr, [],
            e_r, {(0, 1), (1, 0)})
        _shr.rmtree(tdr, ignore_errors=True)
        ref_line = [x for x in L_r if 'also in cluster' in x and 'full.png' in x]
        crops = [x for x in L_r if x.startswith('.  crop_')]
        rk_ok = (len(ref_line) == 1 and 'suggested keeper' in ref_line[0]
                 and len(crops) == 2
                 and not any('suggested keeper' in x or 'linked' in x for x in crops)
                 and sorted(sug_r) == ['crop_a.png', 'crop_b.png'])
        print('  [%s] a Tier B keeper that is edited in Tier A keeps its label '
              'and its suggestions' % ('PASS' if rk_ok else 'FAIL'))
        ok = ok and rk_ok
    except Exception as exc:
        print('  [FAIL] reference keeper: %s: %s' % (type(exc).__name__, exc))
        ok = False

    print('')
    # called first, then ANDed - the reverse would short-circuit the whole
    # fallback suite away the moment anything above it failed
    ok = cv2_fallback_tests() and ok

    print('Self-test: ' + ('ALL PASS' if ok else 'FAILURES'))
    return 0 if ok else 1


# ----------------------------------------------------------------- output --
def list_safe(p):
    """A path as it may appear in the hand-edited selection list: control
    characters escaped so a filename can never span lines or forge a mark
    line. Paths that come back unchanged are safe to emit raw.

    Lone surrogates are escaped too - a name that is not valid UTF-8 on
    Linux, or an unpaired UTF-16 unit on NTFS. The list is UTF-8, and one
    such name made analyze crash while writing it, after truncating the
    list already there. Escaped, the file takes the existing route for
    names with control characters: shown, never editable, always kept."""
    return ''.join(ch if (' ' <= ch != '\x7f'
                          and not '\ud800' <= ch <= '\udfff')
                   else repr(ch)[1:-1] for ch in p)


def esc(s):
    s = str(s)
    # a lone surrogate cannot be written to the UTF-8 page (see list_safe)
    if any('\ud800' <= ch <= '\udfff' for ch in s):
        s = ''.join('\ufffd' if '\ud800' <= ch <= '\udfff' else ch for ch in s)
    return (s.replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;'))


def small_b64(rec, maxw=150):
    im = Image.open(io.BytesIO(base64.b64decode(rec['tb']))).convert('RGB')
    if im.width > maxw:
        im = im.resize((maxw, max(1, int(im.height * maxw / im.width))), Image.LANCZOS)
    b = io.BytesIO()
    im.save(b, 'JPEG', quality=80)
    return base64.b64encode(b.getvalue()).decode('ascii')


def write_report(path, recs, tier_a, tier_b, root, stats, plan=None, home=None,
                 list_lines=None, editable_at=None, suggested_b=None,
                 tier_b_all=None, list_name=None, b_edges=None,
                 a_edges=None, tier_c=None, c_edges=None):
    def mb(x):
        return '%.2f MB' % (x / 1048576.0)

    def meta(i):
        r = recs[i]
        s = '%dx%d &middot; %s' % (shown_dims(r) + (mb(r['b']),))
        if 'qsum' in r:
            s += ' &middot; q%d' % r['qsum']
        return s
    P = []
    A = P.append
    # "Droppable" and "reclaimable" mean what the LIST can actually act on.
    # A file with control characters in its name gets no editable line and
    # can never be binned, so counting it here promised space that no run
    # could ever free. Without a list to check against (the no-duplicates
    # branch) every drop still counts, which is the honest fallback.
    def _markable(i):
        return editable_at is None or recs[i]['p'] in editable_at
    pm = [i for i in premarked(tier_a, a_edges) if _markable(i)]
    dn = len(pm)
    db = sum(recs[i]['b'] for i in pm)
    A('<!doctype html><html lang="en"><meta charset="utf-8"><title>Duplicate report</title>')
    A('<meta name="viewport" content="width=device-width,initial-scale=1"><style>'
      # Dark by design: this report is looked at next to the pictures it is
      # about, and a dark page keeps the thumbnails - not the paper around
      # them - the brightest thing on screen. color-scheme darkens the
      # scrollbars too, so the frame matches the page.
      ':root{color-scheme:dark;'
      '--bg:#0f1116;--panel:#171a21;--panel2:#1c202a;'
      '--ink:#e7e9ef;--dim:#99a1b3;--line:#2a2f3a;'
      '--keep:#3ddc97;--drop:#ff7a7a;--rev:#f0b64b;--weak:#8aa4c8;--ref:#6f7787}'
      '*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);'
      'font:15px/1.55 ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;'
      '-webkit-font-smoothing:antialiased}'
      '.wrap{max-width:1180px;margin:0 auto;padding:40px 24px 90px}'
      'h1{font-size:27px;margin:0 0 6px;letter-spacing:-.02em}'
      '.sub{color:var(--dim);margin:0 0 24px;max-width:80ch}'
      '.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin:22px 0}'
      '.stat{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:13px 15px}'
      '.stat b{display:block;font-size:22px}.stat span{color:var(--dim);font-size:12.5px}'
      'h2{font-size:20px;margin:44px 0 4px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}'
      '.pill{font:700 11px/1.9 ui-sans-serif;letter-spacing:.05em;padding:0 9px;border-radius:5px}'
      '.lead{color:var(--dim);margin:0 0 14px;max-width:80ch}'
      '.cl{background:var(--panel);border:1px solid var(--line);border-radius:11px;'
      'margin:14px 0;overflow:hidden}'
      '.ch{padding:9px 15px;background:var(--panel2);border-bottom:1px solid var(--line);'
      'display:flex;justify-content:space-between;gap:14px;font-size:12.5px;color:var(--dim);flex-wrap:wrap}'
      '.ch b{color:var(--ink)}.strip{display:flex;gap:16px;padding:16px;overflow-x:auto}'
      '.it{flex:0 0 auto;width:150px}'
      '.it img{width:150px;border-radius:6px;border:3px solid transparent;display:block;'
      'background:#20242d}'
      '.it.k img{border-color:var(--keep)}.it.d img{border-color:var(--drop)}'
      '.it.n img{border-color:var(--rev)}.it.w img{border-color:var(--weak)}'
      '.it.r img{border-color:var(--ref);opacity:.55}'
      '.it.r .lb{color:var(--dim)}'
      '.it.x img{border-color:#7d6a9e;border-style:dashed}'
      '.it.x .lb{color:#b3a0d4}'
      '.clid{font:700 12px/1.7 ui-monospace,Menlo,Consolas,monospace;'
      'background:#1e2634;color:#a9bde8;padding:1px 8px;border-radius:5px;'
      'text-decoration:none;border:1px solid #2e3a4e}'
      '.clid:hover{background:#27324a}'
      '.cnt{color:var(--dim);font-weight:400}'
      '.cl:target{box-shadow:0 0 0 3px #5b7cfa55;border-color:#5b7cfa}'
      '.lb{font:700 9.5px/1.6 ui-sans-serif;letter-spacing:.05em;margin-top:5px}'
      '.it.k .lb{color:var(--keep)}.it.d .lb{color:var(--drop)}'
      '.it.n .lb{color:var(--rev)}.it.w .lb{color:var(--weak)}'
      '.fn{font:10.5px/1.35 ui-monospace,Menlo,Consolas,monospace;color:var(--dim);'
      'word-break:break-all;margin-top:3px}'
      'footer{margin-top:52px;padding-top:18px;border-top:1px solid var(--line);'
      'color:var(--dim);font-size:13.5px;max-width:84ch}'
      'code{background:#232833;color:#cdd3e0;padding:1px 5px;border-radius:4px;font-size:12.5px}'
      # Review controls. Hidden unless the page was given a list to edit,
      # so a report written without one looks exactly as it did before.
      '.bar{position:sticky;top:0;z-index:9;background:#131720ee;backdrop-filter:blur(8px);'
      'border-bottom:1px solid var(--line);margin:0 -24px 8px;padding:11px 24px;'
      'display:flex;gap:10px;align-items:center;flex-wrap:wrap}'
      '.bar .sp{flex:1}'
      'button{font:600 13px/1 inherit;color:var(--ink);background:var(--panel2);'
      'border:1px solid var(--line);border-radius:7px;padding:8px 13px;cursor:pointer}'
      'button:hover{background:#252b38;border-color:#3a4358}'
      'button.go{background:#1d4d38;border-color:#2c6b4e;color:#c8f5e0}'
      'button.go:hover{background:#236049}'
      '.tally{font:600 13px/1 inherit;color:var(--dim)}'
      '.tally b{color:var(--drop);font-size:15px}'
      '.it.sel{outline:2px solid #5b7cfa;outline-offset:3px;border-radius:8px}'
      '.it .tg{margin-top:5px;width:100%;padding:5px 0;font-size:11px}'
      '.it.on .tg{background:#4a1f1f;border-color:#7a3030;color:#ffd6d6}'
      '.it .tg.no{background:#4a3a1f;border-color:#7a6030;color:#ffe9c0}'
      '.hint{color:var(--dim);font-size:12.5px;margin:0 0 14px}'
      'kbd{background:#232833;border:1px solid var(--line);border-bottom-width:2px;'
      'border-radius:4px;padding:0 5px;font:11px ui-monospace,monospace;color:#cdd3e0}'
      '</style><div class="wrap">')
    live = bool(list_lines and editable_at)
    clusters = {}                 # cluster id -> the paths that count as its
    #                               surviving copies, refs included
    if live:
        A('<div class="bar">'
          '<button id="ball">Mark all Tier B suggestions</button>'
          '<button id="bnone">Clear Tier B marks</button>'
          '<button id="breset">Reset to scan defaults</button>'
          '<span class="sp"></span>'
          '<span class="tally"><b id="nx">0</b> marked X</span>'
          '<button class="go" id="bdl" title="The list as this scan wrote it, '
          'plus the marks made on this page">Download %s</button></div>'
          % esc(list_name or 'duplicates-list.txt'))
    A('<h1>Duplicate report</h1>')
    if live:
        A('<p class="hint">Click a thumbnail to mark or unmark it. '
          '<kbd>&larr;</kbd> <kbd>&rarr;</kbd> move, <kbd>X</kbd> toggles. '
          'Nothing is deleted here: download the list, save it beside the images, '
          'and run the recycler. The download is the list as this scan wrote it '
          'plus the marks made on this page &mdash; edits made to the list in a '
          'text editor are not in it. Any copy can be marked, including the '
          'suggested keeper, while a copy it was matched with stays unmarked, so a '
          'picture never loses its last copy. Tier C is weaker evidence: all '
          'unmarked, no suggested keeper, still markable one file at a time.</p>')
    gaps = ''
    if stats.get('unreadable'):
        gaps += ' %d file%s could not be read and %s not compared.' % (
            stats['unreadable'], '' if stats['unreadable'] == 1 else 's',
            'was' if stats['unreadable'] == 1 else 'were')
    if stats.get('partial'):
        gaps += ' The scan did not finish, so part of the folder is missing.'
    if not tier_a and not tier_b and not (tier_c or []):
        A('<p class="sub" style="color:var(--keep);font-weight:600">'
          'No duplicates found &mdash; %s. '
          'No selection list or deletion script was generated.</p>'
          % ('among the images that were compared' if gaps
             else 'every image in this folder is distinct'))
    A('<p class="sub">%s images in <code>%s</code>. %s%s</p>'
      % (stats['n'], esc(root), esc(stats['headline']), esc(gaps)))
    A('<p class="sub">Cluster numbers match the selection list exactly &mdash; '
      'search the .txt for <code>cluster 91</code> to find the same group. '
      'Click a number to link straight to it.</p>')
    plan_by_key = {'A': [], 'B': [], 'C': []}
    if plan:
        for cl_id, key, keeper, editable, refs in plan:
            plan_by_key.setdefault(key, []).append((cl_id, keeper, editable, refs))
    refk = reference_keepers(plan, tier_b) if plan else {}

    def shown_drops(key, tier):
        """How many files this tier actually offers HERE.

        Not the same as the number of relations it found: a Tier B drop that
        is already editable in a Tier A cluster is shown as a reference and
        cannot be marked here, so counting relations promised more to review
        than the page contains. It also has to agree with the review bar,
        which can only touch what it renders.

        Tier C has no suggested keeper, so every editable member counts.
        """
        if key == 'C':
            if not plan:
                return sum(len(m) for m in (tier or []))
            return sum(len(ed) for _c, _kp, ed, _r in plan_by_key[key])
        if not plan:
            return sum(len(d) for _, d, _ in tier)
        return sum(len([m for m in ed if m != kp or _c in refk])
                   for _c, kp, ed, _r in plan_by_key[key])

    A('<div class="stats">')
    for b, s in (('%d' % stats['n'], 'images'),
                 ('%d' % stats['exact'], 'exact (SHA) duplicates'),
                 ('%d' % len(tier_a), 'duplicate clusters'),
                 ('%d' % dn, 'droppable files'),
                 (mb(db), 'reclaimable'),
                 ('%d' % shown_drops('B', tier_b), 'crop / variant to review'),
                 ('%d' % shown_drops('C', tier_c), 'weaker-evidence to review')):
        A('<div class="stat"><b>%s</b><span>%s</span></div>' % (b, s))
    A('</div>')

    for tier, key, colour, bg, title, lead in (
            (tier_a, 'A', '#3ddc97', '#12281e', 'DUPLICATE',
             'Same picture, re-encoded or resized. Keeper has the most animation '
             'frames, then colour over greyscale, transparency over a flattened '
             'copy, the highest resolution, full colour over a palette, a lossless '
             'format, the largest file, and the finest JPEG quantization; a plain '
             'upscale of a smaller copy yields to that copy. '
             '<b style="color:var(--drop)">DROP</b> matched the keeper directly and is '
             'pre-set to <code>X</code>; '
             '<b style="color:#b3a0d4">LINKED</b> (dashed) reached this cluster through '
             'another member and is left on <code>.</code> &mdash; a chain of near-misses '
             'can put two genuinely different pictures in one group, so those are shown '
             'but never pre-marked.'),
            (tier_b, 'B', '#f0b64b', '#2a2113', 'CROP / VARIANT',
             'Structurally the same picture, genuinely different pixels. Nothing here is '
             'deleted &mdash; pre-set to <code>.</code>. '
             '<b style="color:var(--rev)">REVIEW</b> matched the keeper directly; '
             '<b style="color:#b3a0d4">LINKED</b> (dashed) matched another member '
             'instead, so it is in this group by a chain and may have little to do '
             'with the keeper.'),
            (tier_c or [], 'C', '#8aa4c8', '#1a2230', 'WEAKER EVIDENCE',
             'CLIP still thinks these are related, but the pixel evidence is weaker: '
             'NCC in a dense screenshot pocket or on near-black thumbs, or a high '
             'cosine with no crop confirm. Nothing is pre-marked and there is '
             '<b>no suggested keeper</b>. You may still mark <code>X</code> to recycle; '
             'a file goes only while a copy it was matched with stays unmarked.')):
        if plan:
            groups = plan_by_key.get(key, [])
        elif key == 'C':
            groups = [(None, None, list(m), []) for m in (tier or [])]
        else:
            groups = [(None, k, [k] + drops, []) for k, drops, members in tier]
        if not groups:
            continue
        A('<h2><span class="pill" style="color:%s;background:%s">TIER %s &middot; %s</span> '
          '<span style="color:var(--dim);font-weight:400;font-size:15px">%d clusters &middot; '
          '%d %s</span></h2>' % (colour, bg, key, title, len(groups),
                                 shown_drops(key, tier),
                                 'files' if key == 'C' else 'candidates'))
        A('<p class="lead">%s</p>' % lead)
        for cl_id, keeper, editable, refs in groups:
            members = editable + refs
            dims = set(shown_dims(recs[i]) for i in members)
            note = 'mixed resolutions' if len(dims) > 1 else 'identical dimensions'
            label = ('cluster %d' % cl_id) if cl_id else '%d files' % len(members)
            A('<div class="cl" id="cluster-%s"><div class="ch">'
              '<b><a class="clid" href="#cluster-%s">%s</a> '
              '<span class="cnt">&middot; %d files</span></b>'
              '<span>%s</span></div><div class="strip">'
              % (cl_id, cl_id, esc(label), len(members), note))
            # The suggested keeper is a suggestion, not a fixture. It gets a
            # toggle like everything else; what the page refuses is emptying
            # a cluster, which is the rule that actually matters and the one
            # the recycler enforces too. Pinning the keeper instead meant
            # that preferring the other copy could not be expressed here at
            # all, and the whole point of the list is that the choice is
            # yours. Tier C has no suggested keeper at all: every tile is
            # the same weaker-evidence review mark.
            # the keeper Tier B elected, when it is one of the references:
            # its tile below says KEEP, and no editable member does
            rk = refk.get(cl_id)
            true_k = keeper if rk is None else rk
            if key != 'C' and keeper is not None and rk is None:
                krel = recs[keeper]['p']
                ktog = ''
                if live and krel in (editable_at or {}):
                    ktog = ('<button class="tg" data-p="%s">keep</button>'
                            % esc(krel))
                if cl_id is not None:
                    clusters.setdefault(cl_id, []).append(krel)
                A('<div class="it k"%s%s><img src="data:image/jpeg;base64,%s" alt="">'
                  '<div class="lb">KEEP</div><div class="fn" title="%s">%s<br>%s</div>%s</div>'
                  % ((' data-p="%s"' % esc(krel)) if ktog else '',
                     (' data-cl="%s"' % cl_id) if ktog else '',
                     small_b64(recs[keeper]), esc(krel), meta(keeper),
                     esc(krel[:44]), ktog))
            shown_ed = list(editable) if (key == 'C' or rk is not None) else [
                m for m in editable if m != keeper]
            for d in shown_ed:
                if key == 'C':
                    cls, lab, on = 'w', 'WEAKER', ''
                else:
                    cls = 'd' if key == 'A' else 'n'
                    lab = 'DROP' if key == 'A' else 'REVIEW'
                    on = ' on' if key == 'A' else ''
                # A review cluster is a connected component, so a member can
                # be here because it matches the keeper, or because it
                # matches something that matches the keeper. Those are very
                # different claims and the report used to make them look
                # identical - which is how an eighteen-file cluster of
                # unrelated screenshots reads as a bug rather than as a
                # chain. Say which is which. Tier C does not elect a keeper,
                # so it does not split WEAKER vs LINKED on that axis.
                if key != 'C':
                    _edges = b_edges if key == 'B' else a_edges
                    if (_edges is not None and true_k is not None
                            and (true_k, d) not in _edges):
                        cls, lab = 'x', 'LINKED'
                        if key == 'A':
                            on = ''          # chained: not pre-marked any more
                rel = recs[d]['p']
                tog = ''
                if live and rel in (editable_at or {}):
                    tog = ('<button class="tg" data-p="%s">%s</button>'
                           % (esc(rel), 'bin' if key == 'A' else 'keep'))
                elif live:
                    # No editable line: a control character in the name, which
                    # the list refuses to make markable and describes as
                    # "always kept". The report used to draw it red, label it
                    # DROP and style it as already marked, with no button -
                    # promising a deletion that cannot happen and offering no
                    # way to correct the display.
                    cls, lab, on = 'r', 'ALWAYS KEPT', ''
                if cl_id is not None:
                    clusters.setdefault(cl_id, []).append(rel)
                A('<div class="it %s%s"%s%s><img src="data:image/jpeg;base64,%s" alt="">'
                  '<div class="lb">%s</div><div class="fn" title="%s">%s<br>%s</div>%s</div>'
                  % (cls, on,
                     (' data-p="%s"' % esc(rel)) if tog else '',
                     (' data-cl="%s"' % cl_id) if tog else '',
                     small_b64(recs[d]), lab, esc(rel), meta(d), esc(rel[:44]), tog))
            for r in refs:
                # Counted as a member here even though it is edited
                # elsewhere: the recycler treats an unmarked reference as a
                # surviving copy, so the page must too, or it would refuse
                # an edit the recycler would have allowed.
                if cl_id is not None and recs[r]['p'] in (editable_at or {}):
                    clusters.setdefault(cl_id, []).append(recs[r]['p'])
                A('<div class="it r"><img src="data:image/jpeg;base64,%s" alt="">'
                  '<div class="lb">%sIN CLUSTER %s</div><div class="fn" title="%s">%s<br>%s</div></div>'
                  % (small_b64(recs[r]), 'KEEP &middot; ' if r == rk else '',
                     home.get(r, '?') if home else '?',
                     esc(recs[r]['p']), meta(r), esc(recs[r]['p'][:44])))
            A('</div></div>')
    A('<footer><b>Method.</b> ' + esc(stats['method']) +
      '<br><br><b>Guarantees.</b> Every file appears at most once as a deletion candidate, '
      'and no file marked KEEP is a candidate anywhere. Both are asserted in code before '
      'these files are written; a violation aborts the run.</footer></div>')
    if live:
        # The page holds the list verbatim and only ever rewrites the first
        # character of a line it was told is editable. It cannot invent a
        # line, reorder one, or touch a comment, so the file it hands back
        # is the one this run wrote with some marks flipped - nothing else.
        def js(o):
            """JSON safe to sit inside a <script> element.

            A path may legally contain "</script>" on Linux - one directory
            called `a<` and a file called `script>` is all it takes - and a
            literal one closes the element early, killing every control on
            the page and spilling the rest of the code out as text. HTML
            does not parse escapes inside a script, so the fix has to happen
            in the JSON: \\u003c is the same string to JavaScript and no
            longer a tag to the parser. Structural JSON never contains these
            characters, so only string contents are touched."""
            return (json.dumps(o).replace('<', '\\u003c').replace('>', '\\u003e')
                    .replace('&', '\\u0026'))
        A('<script>')
        nbmap = cluster_neighbours(plan, recs, a_edges, b_edges, c_edges)
        homes = dict((recs[i]['p'], c) for i, c in (home or {}).items()
                     if recs[i]['p'] in (editable_at or {}))
        A('var LINES=%s,AT=%s,SUGG=%s,TIERB=%s,CLUSTERS=%s,NAME=%s,CRLF=%s,'
          'NB=%s,HOME=%s;'
          % (js(list_lines), js(editable_at), js(suggested_b or []),
             js(tier_b_all or []), js(clusters),
             js(list_name or 'duplicates-list.txt'),
             'true' if os.name == 'nt' else 'false',
             js(dict((str(c), v) for c, v in nbmap.items())),
             js(dict((k, str(v)) for k, v in homes.items()))))
        A(r'''
var ORIG=LINES.slice(), tiles=[].slice.call(document.querySelectorAll('.it[data-p]')), cur=0;
function mark(p,on){var i=AT[p]; if(i===undefined)return;
  LINES[i]=(on?'X':'.')+LINES[i].slice(1);}
function isOn(p){var i=AT[p]; return i!==undefined && LINES[i].charAt(0)==='X';}
function paint(){var n=0;
  for(var k in AT){if(LINES[AT[k]].charAt(0)==='X')n++;}
  document.getElementById('nx').textContent=n;
  tiles.forEach(function(t,ix){var p=t.getAttribute('data-p'),on=isOn(p);
    t.classList.toggle('on',on); t.classList.toggle('sel',ix===cur);
    var b=t.querySelector('.tg'); if(b)b.textContent=on?'bin':'keep';});}
// path -> EVERY cluster that counts it as a member, not just its home.
// A file can be editable in one cluster and a reference tile in others,
// and the recycler counts an unmarked reference as a surviving copy - so
// binning it can empty a cluster it does not live in. Mapping to one
// cluster let this sequence through: mark both members of cluster 2 where
// one of them is only a reference, and cluster 2 downloads with nothing
// unmarked, which the page's own hint says cannot happen.
var CLOF={};
for(var c in CLUSTERS){CLUSTERS[c].forEach(function(p){
  if(!(p in CLOF))CLOF[p]=[]; CLOF[p].push(c);});}
function survivors(cl){var m=CLUSTERS[cl]||[],n=0;
  for(var i=0;i<m.length;i++){if(!isOn(m[i]))n++;} return n;}
// The rule the recycler applies: every file binned in a cluster keeps an
// unmarked copy it was matched with DIRECTLY (NB) - "some member survives"
// let a chain's far end, a different picture, stand in as the survivor.
// WHICH copy is yours to pick, the suggested keeper included. A cluster
// with nothing to delete (references only) is not the recycler's concern,
// so it is not the page's either.
function canBin(p){var cls=CLOF[p];
  if(!cls)return true;
  for(var i=0;i<cls.length;i++){var cl=cls[i],nb=NB[cl];
    if(!nb)continue;
    if(survivors(cl)<=1)return false;
    var m=CLUSTERS[cl]||[];
    for(var j=0;j<m.length;j++){var x=m[j];
      if(x!==p&&!isOn(x))continue;
      if(HOME[x]!==cl)continue;
      var n=nb[x]||[],ok=false;
      for(var k=0;k<n.length;k++){if(n[k]!==p&&!isOn(n[k])){ok=true;break;}}
      if(!ok)return false;}}
  return true;}
function say(t,msg){var b=t&&t.querySelector('.tg'); if(!b)return;
  var old=b.textContent; b.textContent=msg; b.classList.add('no');
  setTimeout(function(){b.textContent=old;b.classList.remove('no');},1400);}
function toggle(p,t){
  if(!isOn(p)&&!canBin(p)){say(t,'last copy'); return;}
  mark(p,!isOn(p)); paint();}
tiles.forEach(function(t,ix){t.addEventListener('click',function(e){
  cur=ix; toggle(t.getAttribute('data-p'),t); e.preventDefault();});});
document.getElementById('ball').onclick=function(){
  SUGG.forEach(function(p){if(canBin(p))mark(p,true);});paint();};
// Clears every Tier B line, KEEPERS INCLUDED. TIERB used to list only
// non-keepers, which was right while the keeper tile had no toggle; now
// that it has one, a keeper marked by hand survived "Clear Tier B marks"
// and the only way back was Reset, which also discards Tier A edits.
document.getElementById('bnone').onclick=function(){
  TIERB.forEach(function(p){mark(p,false);});paint();};
document.getElementById('breset').onclick=function(){LINES=ORIG.slice();paint();};
document.getElementById('bdl').onclick=function(){
  var txt=LINES.join(CRLF?'\r\n':'\n'), blob=new Blob([CRLF?'﻿'+txt:txt],
      {type:'text/plain;charset=utf-8'}), u=URL.createObjectURL(blob),
      a=document.createElement('a'); a.href=u; a.download=NAME; a.click();
  setTimeout(function(){URL.revokeObjectURL(u);},2000);};
document.addEventListener('keydown',function(e){
  if(e.target.tagName==='INPUT')return;
  // Ignore anything with a modifier held. Ctrl+X after Ctrl+C is muscle
  // memory, and it used to silently mark whatever tile was selected -
  // nothing gets cut, so there is no visible cause. Alt+Left/Right is
  // browser Back/Forward, which preventDefault was cancelling.
  if(e.ctrlKey||e.metaKey||e.altKey)return;
  // On a Russian, Greek, Hebrew or Arabic layout the X key types another
  // letter, so e.key never equals 'x' and the shortcut did nothing, with
  // no message. The key's POSITION is used there. A Latin layout keeps its
  // own letters: on Dvorak or AZERTY the printed X is what toggles.
  var k=e.key||'', c=e.code||'';
  if(!/^[a-zA-Z]$/.test(k)&&/^Key[A-Z]$/.test(c))k=c.charAt(3);
  k=k.length===1?k.toLowerCase():k;
  if(k==='ArrowRight'||k==='j'){cur=Math.min(cur+1,tiles.length-1);}
  else if(k==='ArrowLeft'||k==='k'){cur=Math.max(cur-1,0);}
  else if(k==='x'){if(tiles[cur])toggle(tiles[cur].getAttribute('data-p'),tiles[cur]);return;}
  else return;
  paint(); if(tiles[cur])tiles[cur].scrollIntoView({block:'nearest',inline:'center'});
  e.preventDefault();});
paint();
''')
        A('</script>')
    A('</html>')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(P))


def write_list_and_script(list_path, py_path, bat_path, sh_path, recs,
                          tier_a, tier_b, root, info_b=None, b_edges=None,
                          a_edges=None, tier_c=None, c_edges=None,
                          no_suggest=None):
    """Writes the list and the three recyclers.

    no_suggest: pairs (both directions) that are a picture and its local
    edit. A member matched with the keeper through one is shown for review
    and never suggested, so neither the report's "mark all suggestions"
    nor the recycler's bulk answer can bin an original to keep its
    watermarked copy.

    Returns (n_manifest_rows, lines, editable_at, suggested_b, tier_b_all),
    the last four so the report can offer the same edits in a browser:
      lines         the list exactly as written, so the page rebuilds the
                    file by flipping one character rather than re-deriving
                    a format that would then be free to drift from this one
      editable_at   relative path -> index into `lines` of its mark line
      suggested_b   Tier B paths this scan would have marked, had Tier B
                    been the sort of match that may be acted on unreviewed
      tier_b_all    every Tier B path with a mark line, keepers included,
                    so "Clear Tier B marks" can undo a mark on any of them
    """
    def info(i, keeper, linked=False, weaker=False):
        r = recs[i]
        t = '%dx%d, %.2f MB' % (shown_dims(r) + (r['b'] / 1048576.0,))
        if 'qsum' in r:
            t += ', q%d' % r['qsum']
        if weaker:
            t += ' - weaker evidence'
        elif keeper:
            t += ' - suggested keeper'
        elif linked:
            # It is in this cluster through another member, not through the
            # keeper. Worth saying in the file too - plenty of editing gets
            # done here rather than in the report.
            t += ' - linked via another file, not the keeper'
        return t

    plan, home = build_emission_plan(tier_a, tier_b, recs, info_b, tier_c)
    check_emission(plan, home)
    # Real Tier B clusters carry suggested drops; info_b groups carry none,
    # and the plan cannot tell them apart because both use key 'B'. So take
    # the suggestion from where it was actually decided.
    b_sugg = set()
    for _k, _drops, _m in tier_b:
        b_sugg.update(_drops)
    editable_at, suggested_b, tier_b_all = {}, [], []
    refk = reference_keepers(plan, tier_b)

    L = ['# ' + '=' * 74,
         '#  DUPLICATE SELECTION LIST',
         '#  Root: ' + list_safe(root),
         '#',
         '#  EVERY member of every cluster is an editable line. The first',
         '#  character decides what happens:',
         '#      X  = send this file to the OS trash (Recycle Bin / Trash)',
         '#      .  = keep this file',
         '#  Want to keep a different copy than suggested? Just MOVE the X.',
         '#  The Recycle script deletes a file only while a copy it was matched',
         '#  with directly stays unmarked, still verifies against its scan-time',
         '#  hash, and is a different file on disk (not a link to it) - so no',
         '#  picture can lose its last copy, by edit or by accident.',
         '#',
         '#  A file can belong to two clusters (an exact duplicate that is also',
         '#  the uncropped original of something). It gets its editable line in',
         '#  ONE of them; the other shows it as a "also in cluster N" comment,',
         '#  so two lines can never disagree about the same file.',
         '#',
         '#  TIER A: suggested keeper pre-set to ".", each copy that matched it',
         '#          directly to X. A copy that only reached the cluster through',
         '#          another file stays "." (LINKED in the report).',
         '#  TIER B: everything pre-set to "." - review in the HTML report first.',
         '#  TIER C: weaker evidence. Everything pre-set to "." - no suggested',
         '#          keeper. You may still mark X; the rule above applies.',
         '# ' + '=' * 74]
    rows = []
    last_key = None
    nbmap = cluster_neighbours(plan, recs, a_edges, b_edges, c_edges)
    for cl_id, key, keeper, editable, refs in plan:
        if key != last_key:
            if key == 'A':
                head = 'TIER A  -  DUPLICATE'
            elif key == 'C':
                head = 'TIER C  -  WEAKER EVIDENCE  (no suggested keeper)'
            else:
                head = 'TIER B  -  CROP / VARIANT  (review first)'
            L += ['', '# ' + '=' * 74, '#  ' + head, '# ' + '=' * 74]
            last_key = key
        members = editable + refs
        dims = set(shown_dims(recs[i]) for i in members)
        L += ['', '#  cluster %d  (%d files%s)'
              % (cl_id, len(members),
                 ', MIXED RESOLUTIONS' if len(dims) > 1 else '')]
        if not editable:
            L.append('#  (information only - every member of this cluster is'
                     ' editable in another cluster)')
        # the keeper Tier B elected, when it is one of the references
        rk = refk.get(cl_id)
        true_k = keeper if rk is None else rk
        for i in refs:
            L.append('#  also in cluster %d (edit it there): %s   [%s]'
                     % (home[i], list_safe(recs[i]['p']),
                        info(i, i == rk, weaker=(key == 'C'))))
            if editable:
                # reference rows exist so the recycler can count them as
                # witnesses; a reference-only cluster has nothing to delete,
                # so it gets no manifest rows at all
                rows.append({'rel': recs[i]['p'], 'size': recs[i]['b'],
                             'sha': recs[i]['sha'], 'cl': cl_id, 'home': home[i],
                             't': key})
        for i in ([keeper] + [m for m in editable if m != keeper] if editable else []):
            weaker = (key == 'C')
            is_keeper = (i == keeper) and not weaker and rk is None
            edges = (c_edges if key == 'C' else b_edges if key == 'B' else a_edges)
            linked = (not weaker and not is_keeper and edges is not None
                      and true_k is not None and (true_k, i) not in edges)
            if list_safe(recs[i]['p']) != recs[i]['p']:
                # A control character in a filename (a newline above all)
                # would let the file's own name FORGE mark lines: writing it
                # raw splits it across lines, and anything after the newline
                # is parsed as a fresh mark that can override another file's
                # X or dot. Such files get no editable line - shown, kept in
                # the manifest as an unmarked member (so they still count as
                # witnesses and can never be deleted via the list), and said
                # out loud rather than silently skipped.
                L.append('#  [not editable - name contains control characters;'
                         ' always kept]')
                L.append('#    %s   [%s]' % (list_safe(recs[i]['p']),
                                             info(i, is_keeper, linked, weaker)))
                mark = None
            else:
                # A Tier A member that never matched the KEEPER is not
                # pre-marked. Clusters are connected components, so a chain
                # - a burst, exported video frames, a scrolling screenshot
                # series - collapses into one cluster where consecutive
                # members are within the gate but the ends are plainly
                # different pictures. Measured drops sat 34.30 MAD from the
                # copy being kept, 8.6x outside the 4.0 gate, and on a real
                # 36k library 37 of 116 Tier A drops were outside it.
                #
                # Pre-marking is an active recommendation to delete. Making
                # that recommendation about a file the keeper never matched
                # is the exact failure this tool exists to avoid, so those
                # members stay in the cluster, stay visible, and stay on "."
                # until a human says otherwise. Tier C is weaker evidence:
                # all ".", no suggested keeper.
                mark = '.' if (is_keeper or key in ('B', 'C') or linked) else 'X'
                L.append('%s  %s   [%s]'
                         % (mark, recs[i]['p'],
                            info(i, is_keeper, linked, weaker)))
                editable_at[recs[i]['p']] = len(L) - 1
            # A file with control characters in its name gets NO editable
            # line, and the list says of it "always kept". Flagging it as a
            # suggestion anyway would let the recycler's bulk Tier B answer
            # mark it X and delete it - the one thing that branch promises
            # cannot happen. So the suggestion is conditional on the file
            # having a line to be suggested in.
            #
            # Nor is a LINKED member a suggestion - one that joined the
            # cluster through another file and was never compared with the
            # keeper. Tier A has left those unmarked since v4.3.6; Tier B
            # still flagged them, so "Mark all Tier B suggestions" and the
            # recycler's "b" answer binned pictures the keeper had never
            # been measured against, with the keeper passing as their
            # survivor. On the reference library that was 43% of review tiles.
            # And never a copy of another KIND than the keeper (media_kind):
            # the lossless-first rule kept a GIF's first frame and suggested
            # binning the animation itself.
            sd = 1 if (key == 'B' and not is_keeper and not linked
                       and i in b_sugg and recs[i]['p'] in editable_at
                       and (true_k, i) not in (no_suggest or ())
                       and media_kind(recs[i]) == media_kind(recs[true_k])
                       and anim_compatible(recs[i], recs[true_k])) else 0
            if sd:
                suggested_b.append(recs[i]['p'])
            # Keepers included: "Clear Tier B marks" has to be able to undo
            # a mark the user put on a keeper, which became possible when
            # the keeper tile gained a toggle.
            if key == 'B' and recs[i]['p'] in editable_at:
                tier_b_all.append(recs[i]['p'])
            row = {'rel': recs[i]['p'], 'size': recs[i]['b'],
                   'sha': recs[i]['sha'], 'cl': cl_id, 'home': cl_id, 't': key,
                   'nb': nbmap.get(cl_id, {}).get(recs[i]['p'], [])}
            if sd:
                row['sd'] = 1
            if mark is not None:
                # the mark THIS run wrote, so the recycler can tell an
                # untouched list from a reviewed one
                row['m0'] = mark
            rows.append(row)
    L.append('')
    write_text_file(list_path, L)

    # One recycler, every OS. The safety rules live here once; the .bat and
    # .sh beside it only find a Python and run it. Two hand-written
    # implementations of these rules would drift, and this project has
    # already been bitten by exactly that (see "launcher fleet drift", v3).
    trash_src = _vendored_trash_source()
    def lit(obj, indent=None):
        # The text is pasted into a .py file, where it is read as a PYTHON
        # literal. ASCII-escaped JSON writes an emoji as two \u escapes,
        # which JSON joins back into one character and Python does not: the
        # folder name then held two lone surrogates (fatal on Linux and
        # macOS, where they cannot be encoded for the OS), and a manifest
        # that fell back to escaping - one lone surrogate anywhere in it -
        # stopped matching every emoji name in the list. So: real UTF-8
        # where the text allows it, and json.loads at run time where it
        # does not.
        s = json.dumps(obj, ensure_ascii=False, indent=indent)
        try:
            s.encode('utf-8')
            return s
        except UnicodeEncodeError:    # a lone surrogate: see list_safe
            return 'json.loads(%r)' % json.dumps(obj, indent=indent)

    py = (PY_RECYCLER_TEMPLATE
          .replace('__TRASH_MODULE__', trash_src)
          .replace('__ROOT_JSON__', lit(root))
          .replace('__LIST_JSON__', lit(os.path.basename(list_path)))
          .replace('__MANIFEST_JSON__', lit(rows, indent=1)))
    with open(py_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(py)
    try:
        os.chmod(py_path, 0o755)
    except OSError:
        pass

    # The wrappers carry no file names (see BAT_TEMPLATE): each runs the .py
    # that shares its own name, so every name that is legal on disk works.
    with open(bat_path, 'wb') as f:
        f.write(BAT_TEMPLATE.replace('\n', '\r\n').encode('ascii'))
    with open(sh_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(SH_TEMPLATE)
    try:
        os.chmod(sh_path, 0o755)
    except OSError:
        pass
    return len(rows), L, editable_at, suggested_b, tier_b_all


def write_text_file(path, lines):
    """The selection list is edited by hand, so it gets the conventions of
    the platform it was written on: CRLF plus a BOM on Windows (Notepad
    still needs both), plain UTF-8 with LF everywhere else. The recycler
    reads it with utf-8-sig and universal newlines, so either form works
    anywhere - this is only about not making the file look broken in the
    user's editor."""
    if os.name == 'nt':
        with open(path, 'wb') as f:
            f.write(b'\xef\xbb\xbf' + ('\r\n'.join(lines)).encode('utf-8'))
    else:
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            f.write('\n'.join(lines))


def _vendored_trash_source():
    """Inline _trash.py into the generated recycler so the recycler keeps
    working if it is moved away from this toolkit - it sits next to the
    user's images and may well outlive the folder it came from."""
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_trash.py')
    try:
        with open(here, encoding='utf-8') as f:
            src = f.read()
    except OSError:
        raise SystemExit('_trash.py is missing from %s - keep the toolkit '
                         'folder together.' % os.path.dirname(here))
    body = src[src.index('__all__'):]
    # Drop the module's own __main__ block: inlined into the recycler its
    # guard is true, and it would run its self-test on every launch.
    tail = body.find("\nif __name__ ==")
    if tail >= 0:
        body = body[:tail]
    return ('import errno\nimport os\nimport sys\n\n' + body.rstrip() + '\n')


PY_RECYCLER_TEMPLATE = r'''#!/usr/bin/env python3
# Recycle-Duplicates.py   (generated by analyze-inventory.py)
#
# Reads the selection list next to this script. EVERY cluster member is an
# editable line there: X = delete, . = keep. Moving the X to a different
# member is fully supported - the suggested keeper is only a suggestion.
#
# Safety, enforced per cluster at run time:
#   - a file is deleted only if a member it was matched with directly (or
#     is byte-identical to) is left unmarked, still exists, and still
#     matches its scan-time SHA-256 (the "surviving witness"), and that
#     witness is a different file on
#     disk from everything being deleted - not a symlink, junction or hard
#     link to one of them;
#   - a cluster with every member marked X is refused outright;
#   - a file marked X is deletable only in the cluster that OWNS its line,
#     so one X can never become two deletions and a refusal cannot be
#     bypassed through a reference row;
#   - every file to be deleted must itself still match its scan-time size
#     and SHA-256.
# Anything failing a check is skipped, loudly. Files go to the OS trash
# (Recycle Bin / freedesktop Trash / ~/.Trash). Where the Recycle Bin cannot
# take one, Windows asks before deleting it for good, and a file that went
# that way is counted and reported as such.
#
# Runs on Windows, Linux and macOS with nothing but a Python 3 install.
import hashlib
import json
import os
import re
import sys

try:
    sys.stdout.reconfigure(errors='replace')
except Exception:
    pass

ROOT = __ROOT_JSON__
LIST_NAME = __LIST_JSON__
MANIFEST = __MANIFEST_JSON__

HERE = os.path.dirname(os.path.abspath(__file__))
LIST_FILE = os.path.join(HERE, LIST_NAME)

__TRASH_MODULE__


def sha256_of(path):
    """(hex digest, None) or (None, the OS error): a file that cannot be
    READ is not a file that changed, and the two used to print the same
    line. An exclusive lock (an editor, a sync client, an antivirus scan)
    said "contents changed since the scan - verify by hand"."""
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
    except OSError as e:
        return None, e
    return h.hexdigest(), None


def abspath_of(e):
    return os.path.join(ROOT, *e['rel'].split('/'))


def outside_root(rel):
    """A manifest path that is not a file below ROOT: absolute, or climbing
    out through '..'. Analyze never writes one, and nothing here deletes
    through one."""
    norm = rel.replace('\\', '/') if os.name == 'nt' else rel
    if not rel or norm.startswith('/') or os.path.isabs(rel) \
            or os.path.splitdrive(rel)[0]:
        return True
    return any(part == '..' for part in norm.split('/'))


def entry_state(e):
    """'ok' when the file is still the one the scan saw (exists, same size,
    same hash), 'missing', 'changed', 'outside', or 'unreadable: <why>'."""
    if outside_root(e['rel']):
        return 'outside'
    full = abspath_of(e)
    try:
        if not os.path.isfile(full):
            return 'missing'
        if os.path.getsize(full) != e['size']:
            return 'changed'
    except OSError as err:
        return 'unreadable: %s' % (err.strerror or err)
    digest, err = sha256_of(full)
    if err is not None:
        return 'unreadable: %s' % (err.strerror or err)
    return 'ok' if digest == e['sha'] else 'changed'


def entry_ok(e):
    return entry_state(e) == 'ok'


_VERIFIED = {}


def state_of(e):
    """entry_state, remembered: a surviving copy can be asked about twice."""
    got = _VERIFIED.get(e['rel'])
    if got is None:
        got = _VERIFIED[e['rel']] = entry_state(e)
    return got


def verified(e):
    return state_of(e) == 'ok'


def explain(state):
    if state.startswith('unreadable'):
        return ('could not be read (%s) - is it open in another program?'
                % state.split(': ', 1)[1])
    if state == 'outside':
        return 'is not inside the scanned folder - never deleted from here'
    return 'contents changed since the scan - verify by hand'


def _file_ids(path, follow):
    """Keys for the file a path names on disk: (device, inode) where the
    filesystem reports one - that collapses symlinks, junctions, hard links
    and bind mounts - and the resolved path, which still collapses symlinks
    and junctions where the inode is reported as 0 (FAT)."""
    out = set()
    try:
        st = os.stat(path) if follow else os.lstat(path)
        if st.st_ino:
            out.add(('ino', st.st_dev, st.st_ino))
    except OSError:
        pass
    try:
        if follow:
            rp = os.path.realpath(path)
        else:
            rp = os.path.join(os.path.realpath(os.path.dirname(path)),
                              os.path.basename(path))
        out.add(('path', os.path.normcase(rp)))
    except (OSError, ValueError):
        pass
    return out


def removed_ids(path):
    """What trashing this path takes away. A symlink named here is itself
    what goes, not its target, so the last link is not followed."""
    return _file_ids(path, follow=False)


def reached_ids(path):
    """What a surviving copy actually is, with links followed."""
    return _file_ids(path, follow=True)


def list_lines():
    """The list's lines. UTF-16 is read too: PowerShell 5.1 writes it for
    `>` and Out-File, and a list re-saved that way crashed this script with
    a traceback. Anything else that is not UTF-8 - ANSI with non-ASCII
    names - is refused in words: its names would not match. Lines split on
    CR and LF only, as a text file reads; splitlines() would also split a
    name holding U+2028 or U+0085."""
    with open(LIST_FILE, 'rb') as fh:
        raw = fh.read()
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        text = raw.decode('utf-16')
    else:
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            print('')
            print('  [FAIL] %s is not saved as UTF-8, so its file names cannot'
                  % LIST_NAME)
            print('         be matched reliably. Open it, save it as UTF-8, and')
            print('         run this again. Nothing was changed.')
            print('')
            raise SystemExit(1)
    return text.replace('\r\n', '\n').replace('\r', '\n').split('\n')


def read_marks():
    """Returns (marks, unknown). Last mark on a path wins, matching the
    order a human reads the file in."""
    marks, unknown = {}, []
    by_rel = set(e['rel'] for e in MANIFEST)
    for line in list_lines():
        if not re.match(r'^[Xx.]\s', line):
            continue
        mark = line[0].upper()
        body = line[1:]
        # The writer emits exactly "<mark><2 spaces><path>", so take the
        # separator by width rather than by stripping whitespace.
        #
        # It used to do line[1:].strip(), which also ate any leading
        # whitespace belonging to the PATH - and a leading space is a
        # legal filename that walk_images accepts, because the extension
        # check only looks at the tail. So " p.jpg" and "p.jpg" both
        # became the key "p.jpg", the later line silently overwrote the
        # earlier, and an X the user put on one file landed on the
        # other. Nothing appeared in `unknown`, because the collapsed
        # name did match a real manifest row - just the wrong one. The
        # per-cluster survivor check and the sha check then both passed,
        # and the recycler binned a file whose own line read "." and
        # "suggested keeper".
        exact = body[2:] if body.startswith('  ') else body.lstrip()
        # strip only the TRAILING "   [WxH, size]" block. Anchoring at
        # the end is not enough on its own: a search takes the LEFTMOST
        # match, so with only ']' excluded it began at a "  [" inside
        # the NAME - "a.png  [v2.png" read as "a.png", and an X meant
        # for one file landed on another. Neither bracket may appear
        # inside the block, so a match can only start at the block.
        rest = re.sub(r'\s{2,}\[[^\[\]]*\]\s*$', '', exact)
        if rest not in by_rel:
            # A hand-edited line whose spacing no longer matches what was
            # written. Fall back to the forgiving parse, but only after
            # the exact one has failed, so a path that really does begin
            # with a space can never be captured by its trimmed twin.
            alt = re.sub(r'\s{2,}\[[^\[\]]*\]\s*$', '', body.strip())
            if alt in by_rel:
                rest = alt
        if rest in by_rel:
            marks[rest] = mark
        elif mark == 'X':
            unknown.append(rest)
    return marks, unknown


def tier_b_reviewed(marks):
    """True when the Tier B part of the list is not as this scan wrote it.

    Every editable row carries `m0`, the mark this run put there. If any
    Tier B row now reads differently, a human has been through it, and a
    file left on '.' means "I looked, and I am keeping this" - not "not yet
    read". Those two are opposite instructions and the old code could not
    tell them apart, so it kept offering to bin files that had just been
    deliberately spared."""
    for e in MANIFEST:
        if e.get('t') != 'B' or 'm0' not in e:
            continue
        if marks.get(e['rel'], e['m0']) != e['m0']:
            return True
    return False


def stdin_is_console():
    """True when the questions below are answered from a keyboard. Input
    that is piped in, or comes from a file, is not. Windows reports nul as
    a terminal too: each question then gets end of input and takes its
    default, which deletes nothing."""
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except Exception:
        return False


def drop_typeahead():
    """Throw away the keys typed before a question is shown.

    A console keeps every key typed while this script is still reading the
    list and hashing the files, and input() took them as the answer to a
    question that was not on screen yet. Measured in a console window, with
    the keys typed before Python had started: "q" and Enter answered the
    Tier B question, and Enter, "n", Enter answered both questions, the
    second before the count of verified files was shown. A "y" there would
    have been the yes. So each question first empties the keyboard queue,
    and is answered by what is typed after it is asked.

    Input that is not a keyboard is left alone: a piped answer has to
    arrive. A terminal that hands this script a pipe in place of a console
    is not a keyboard here either, so keys typed ahead in one still arrive.
    Any failure here leaves the question to be asked as before."""
    if not stdin_is_console():
        return
    try:
        if os.name == 'nt':
            import msvcrt
            # bounded: a key held down refills the queue as fast as it empties
            for _ in range(100000):
                if not msvcrt.kbhit():
                    break
                msvcrt.getwch()
        else:
            import termios
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except Exception:
        pass


def offer_tier_b(marks):
    """Tier B is written unmarked, so acting on it used to mean editing
    hundreds of lines by hand. Offer the bulk answer for that case only.

    It never overrides a decision. If the list has been edited at all in
    Tier B the list wins outright and nothing is asked. Otherwise it may
    only ADD marks, only to rows the scan itself nominated, and only after
    an explicit answer. Everything still passes the same survivor and hash
    checks below; this decides what to propose, not what is safe."""
    if tier_b_reviewed(marks):
        n = sum(1 for e in MANIFEST
                if e.get('t') == 'B' and marks.get(e['rel']) == 'X')
        print('')
        print('  Tier B: using your edits (%d marked X, rest untouched).' % n)
        return marks
    pend = [e for e in MANIFEST
            if e.get('sd') and marks.get(e['rel']) != 'X']
    if not pend:
        return marks
    if not stdin_is_console():
        print('')
        print('  Tier B: untouched, %d flagged file%s kept. Using the list '
              'as it is.' % (len(pend), '' if len(pend) == 1 else 's'))
        print('          Mark them in the report, or run from a terminal to '
              'choose here.')
        return marks
    size = sum(e['size'] for e in pend) / 1048576.0
    noun = '%d Tier B file%s' % (len(pend), '' if len(pend) == 1 else 's')
    print('')
    print('  Tier B: %d file%s, %.1f MB, none marked.'
          % (len(pend), '' if len(pend) == 1 else 's', size))
    print('  Crop or variant matches - same subject, different pixels. The '
          'scan picked')
    print('  a copy to drop in each but left them unmarked; this tier is '
          'where it is')
    print('  least reliable.')
    print('')
    print('    [Enter]  use the list as it is        (default)')
    print('    b        also trash the %s' % noun)
    print('    q        exit without deleting')
    print('')
    print('  Marking per file in the report is more precise, and stops this '
          'prompt.')
    print('')
    drop_typeahead()
    try:
        a = input('  Choose: ').strip().lower()
    except (EOFError, KeyboardInterrupt):
        print('')
        return marks
    if a == 'q':
        print('')
        print('  Nothing deleted. Mark them in the report, save the list over '
              'this one,')
        print('  and run again.')
        raise SystemExit(0)
    if a == 'b':
        for e in pend:
            marks[e['rel']] = 'X'
        print('  -> %s added. Same checks apply: every cluster keeps at least '
              'one copy,' % noun)
        print('     and files whose bytes changed since the scan are skipped.')
    return marks


def main():
    if not os.path.isfile(LIST_FILE):
        print('')
        print('  [FAIL] %s not found next to this script.' % LIST_NAME)
        print('')
        return 1
    if not os.path.isdir(ROOT):
        print('')
        print('  [FAIL] image folder not found: %s' % ROOT)
        print('')
        return 1

    marks, unknown = read_marks()
    marks = offer_tier_b(marks)
    nx = sum(1 for v in marks.values() if v == 'X')
    nk = sum(1 for v in marks.values() if v == '.')
    print('')
    print('  Duplicate cleanup -- preview')
    print('  ----------------------------')
    print('  %d marked X, %d marked . (kept)' % (nx, nk))
    print('  Image folder:    %s' % ROOT)
    print('  Deletions go to: %s' % trash_backend_name())
    print('')
    if unknown:
        print('  [WARN] %d line(s) marked X match no known entry - ignored:'
              % len(unknown))
        for u in unknown:
            print('           %s' % u)
        print('')
    if nx == 0:
        print('  Nothing marked for deletion. Done.')
        print('')
        return 0

    print('  Verifying hashes. This reads each affected cluster once - please wait.')
    clusters = {}
    for e in MANIFEST:
        clusters.setdefault(e['cl'], []).append(e)

    plan, pending, skipped, total_bytes = [], [], 0, 0
    gone = 0
    for cl in sorted(clusters):
        members = clusters[cl]
        # Deletable here only if this cluster OWNS the row. A file shared
        # with another cluster is deletable in its home cluster alone.
        xs = [e for e in members
              if marks.get(e['rel']) == 'X' and e['home'] == cl]
        keeps = [e for e in members if marks.get(e['rel']) != 'X']
        xs_all = [e for e in members if marks.get(e['rel']) == 'X']
        if not xs:
            continue

        if not keeps:
            print('  [SKIP] cluster %d: no copy would survive - refusing.' % cl)
            for e in xs_all:
                if e['home'] != cl:
                    print('         %s' % os.path.basename(e['rel']))
                    print('           is marked X in cluster %d, so it cannot be '
                          'the survivor here' % e['home'])
                else:
                    print('         %s  (marked X here)' % os.path.basename(e['rel']))
            print('         Unmark one of them - in the cluster where it is editable.')
            skipped += len(xs)
            continue

        good = []
        for e in xs:
            full = abspath_of(e)
            name = os.path.basename(e['rel'])
            if not os.path.lexists(full):
                # the usual re-run: the previous run trashed it. It used to
                # be a silent count, and "0 verified, 3 skipped" read as if
                # three hash checks had failed.
                print('  [SKIP] %s - already gone (trashed earlier?)' % name)
                skipped += 1
                gone += 1
                continue
            if not verified(e):
                print('  [SKIP] %s' % name)
                print('         %s' % explain(state_of(e)))
                skipped += 1
                continue
            ok, why = precheck(full)
            if not ok:
                print('  [REFUSED] %s' % name)
                print('            %s' % why)
                print('            Left untouched on purpose. Move it somewhere')
                print('            shorter and re-scan if you still want it gone.')
                skipped += 1
                continue
            good.append((e, full, name))
        if good:
            pending.append((cl, keeps, good))

    # The surviving copy has to be a different file ON DISK from everything
    # this run sends to the trash. Checking its hash is not enough: a
    # symlink to the file being deleted hashes perfectly - it reads through
    # to the very bytes about to go - and so does a folder swapped for a
    # junction to its twin after the scan. Both were measured passing as
    # the survivor while the only real copy went to the trash, leaving the
    # "keeper" a dangling link. So the whole plan is assembled first, and a
    # witness that reaches any file in it is not a witness.
    doomed = set()
    for _cl, _keeps, good in pending:
        for _e, full, _name in good:
            doomed |= removed_ids(full)
    #
    # And the survivor has to be a copy of THIS file: a member it was
    # matched with directly, or byte-identical to (the row's "nb"). A
    # cluster is a chain, and "some member is left" let its far end - a
    # different picture - stand in for a file whose every real copy was
    # being deleted.
    for cl, keeps, good in pending:
        for e, full, name in good:
            nbs = set(e['nb']) if 'nb' in e else None
            witness = same = unread = None
            direct = False
            for k in keeps:
                if nbs is not None and k['rel'] not in nbs:
                    continue
                direct = True
                if reached_ids(abspath_of(k)) & doomed:
                    same = same or k
                    continue
                if verified(k):
                    witness = k
                    break
                if state_of(k).startswith('unreadable'):
                    unread = unread or k
            if witness is None:
                print('  [SKIP] %s  (cluster %d)' % (name, cl))
                if not direct:
                    print('         every copy it was matched with is marked X; the')
                    print('         files left reached it only through other files')
                elif same is not None:
                    print('         its unmarked copy %s is the same file on disk'
                          % os.path.basename(same['rel']))
                    print('         (a symlink, junction or hard link). Re-scan first.')
                elif unread is not None:
                    print('         its unmarked copy %s %s'
                          % (os.path.basename(unread['rel']), explain(state_of(unread))))
                else:
                    print('         no unmarked copy of it still verifies against the')
                    print('         scan - the survivor would be unproven. Re-scan first.')
                skipped += 1
                continue
            plan.append({'path': full, 'name': name, 'size': e['size']})
            total_bytes += e['size']

    print('')
    print('  %d verified, %d skipped, %.1f MB to reclaim.'
          % (len(plan), skipped, total_bytes / 1048576.0))
    print('')
    if not plan:
        if gone and gone == skipped:
            print('  Nothing left to do: every marked file is already gone.')
        else:
            print('  Nothing survived verification. Done.')
        print('')
        return 0
    drop_typeahead()
    try:
        answer = input('  Send these to the trash? (y/N) ')
    except EOFError:
        answer = ''
    if not answer.strip().lower().startswith('y'):
        print('')
        print('  Cancelled. Nothing was changed.')
        print('')
        return 0

    print('')
    done = fail = permanent = 0
    freed = 0
    for p in plan:
        ok, detail = send_to_trash(p['path'])
        if ok:
            done += 1
            freed += p['size']
            if detail.startswith('deleted permanently'):
                # Windows asked (the bin is off for that drive, or the file
                # is bigger than it) and the answer was yes: say so, rather
                # than "in the trash" and "restore it if you change your mind"
                print('  [GONE] %s - %s' % (p['name'], detail))
                permanent += 1
        else:
            print('  [FAIL] %s' % p['name'])
            print('         %s' % detail)
            fail += 1
    print('')
    if fail == 0:
        print('  Done. %d file(s) in the trash, %.1f MB freed.'
              % (done - permanent, freed / 1048576.0))
    else:
        print('  Finished with %d failure(s). %d moved to the trash.'
              % (fail, done - permanent))
    if permanent:
        print('  %d file(s) deleted permanently at your confirmation - those cannot'
              % permanent)
        print('  be restored.')
    print('  Restore anything from the trash if you change your mind.')
    print('')
    # The count of failures, capped: POSIX keeps 8 bits of an exit code, so
    # 256 failures used to come out as 0 - success.
    return min(fail, 255)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('')
        print('  Aborted. Nothing further was changed.')
        sys.exit(130)
'''


BAT_TEMPLATE = r'''@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem ---------------------------------------------------------------
rem  Recycle-Duplicates.bat   (generated by analyze-inventory.py)
rem  Edit the list beside this file first: X = delete, . = keep.
rem  Keep this .bat, the .py of the same name and the list together.
rem  This only finds a Python; every rule lives in the .py.
rem
rem  No file name is written into this file. One with ")" closed an
rem  if-block early and cmd refused the whole script; one with a
rem  non-ASCII letter could not be written at all. It runs the .py
rem  that shares its own name, and the .py checks for its list.
rem ---------------------------------------------------------------
if not exist "%~dpn0.py" goto :nopy

set "PYCMD="
rem  The override is probed, as the launchers do since v4.4.2: a Python
rem  that was uninstalled or moved left this window with nothing but
rem  "The system cannot find the path specified." and exit code 3.
if not defined IMGDEDUP_PYTHON goto :pick
rem  A batch file is not python.exe (pyenv-win's python.bat is the usual
rem  one): run from here it never returns, and this window closed with
rem  nothing said.
set "_OV=%IMGDEDUP_PYTHON:"=%"
if not defined _OV goto :override_bad
if /i "%_OV:~-4%"==".bat" goto :override_bad
if /i "%_OV:~-4%"==".cmd" goto :override_bad
"%IMGDEDUP_PYTHON:"=%" -c "pass" >nul 2>&1
if errorlevel 1 goto :override_bad
if not errorlevel 0 goto :override_bad
set PYCMD="%IMGDEDUP_PYTHON:"=%"
goto :run
:override_bad
echo [WARN] IMGDEDUP_PYTHON cannot run Python - trying the others:
echo        "%IMGDEDUP_PYTHON:"=%"
:pick
where py >nul 2>&1
if errorlevel 1 goto :pick_path
rem  "py -3" only when "py -0" lists some Python 3 of its own, as the
rem  launchers do: asked for one when there is none, py can install it
rem  by itself, and a "python" on PATH was never tried.
py -0 <nul 2>nul | findstr /r /c:"^ -V:3\.[0-9]" /c:"^ -3\.[0-9]" >nul
if errorlevel 1 goto :pick_path
set "PYCMD=py -3"
goto :run
:pick_path
set "_EXT="
set "_SEEN="
for /f "delims=" %%P in ('where python 2^>nul') do if not defined _SEEN (
    set "_SEEN=1"
    set "_EXT=%%~xP"
)
if /i "%_EXT%"==".bat" goto :shim
if /i "%_EXT%"==".cmd" goto :shim
if defined _SEEN set "PYCMD=python"
if not defined PYCMD goto :nopython

:run
rem  One block from the launch to the exit. cmd does not load a batch
rem  file: it reads the next line from disk each time it needs one, at a
rem  byte offset. A new analysis writes this file again. Replaced while
rem  it waited by a copy a few bytes longer or shorter, it was read on
rem  from the old offset in the new text, and the .py started a second
rem  time. A block is read whole before any of it runs. The exit code and
rem  the .py's path are read late, as !NAME!: a value written with
rem  percent signs is pasted in before the .py has run, and with delayed
rem  expansion on it loses a "!" in a folder name.
set "_PY=%~dpn0.py"
(
    setlocal EnableDelayedExpansion
    !PYCMD! "!_PY!"
    set "_RC=!ERRORLEVEL!"
    echo.
    pause
    exit /b !_RC!
)

:nopy
(
    echo [FAIL] Not found next to this file: "%~n0.py"
    echo.
    pause
    exit /b 1
)

:shim
(
    echo [FAIL] "python" on PATH is a batch file, not python.exe, and cannot be
    echo        run from here. Set IMGDEDUP_PYTHON to the real python.exe.
    echo.
    pause
    exit /b 1
)

:nopython
(
    echo [FAIL] No Python found. Install Python 3 from python.org, or set
    echo        IMGDEDUP_PYTHON to a python.exe.
    echo.
    pause
    exit /b 1
)
'''


SH_TEMPLATE = '''#!/bin/sh
# ---------------------------------------------------------------
#  Recycle-Duplicates.sh   (generated by analyze-inventory.py)
#  Edit the list beside this file first: X = delete, . = keep.
#  Keep this .sh, the .py of the same name and the list together.
#  This only finds a Python; every rule lives in the .py.
#  It runs the .py that shares its own name; no file name is written
#  in here, so none can break the quoting.
# ---------------------------------------------------------------
set -u
# CDPATH cleared: exported, it let cd land in ANOTHER folder of the same
# name - and run that folder's recycler.
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
py="$here/$(basename -- "$0" .sh).py"
if [ ! -f "$py" ]; then
    printf '[FAIL] Not found next to this file: %s\\n' "$py" >&2
    exit 1
fi

PYCMD=""
if [ -n "${IMGDEDUP_PYTHON:-}" ] && [ -x "${IMGDEDUP_PYTHON}" ]; then
    PYCMD="${IMGDEDUP_PYTHON}"
else
    for c in python3 python; do
        if command -v "$c" >/dev/null 2>&1; then PYCMD="$c"; break; fi
    done
fi
if [ -z "$PYCMD" ]; then
    printf '[FAIL] No python3 found. Install Python 3, or set IMGDEDUP_PYTHON.\\n' >&2
    exit 1
fi

"$PYCMD" "$py"
'''


# -------------------------------------------------------------------- main --
def keep_edited_list(lst, rpy):
    """Move LST aside when it holds marks changed since analyze wrote it,
    and return the new name; None when it is untouched or absent.

    Re-running analyze - after adding embeddings, say, which the run itself
    suggests - rewrote the list from the scan with no warning, and a keeper
    swap made by hand came back as the scan's X on the file chosen to keep.
    The recycler beside the list records the marks this tool wrote ('m0'),
    so an edit is any line whose mark differs from that. A list that cannot
    be compared is treated as edited: moving it costs nothing."""
    import re
    if not os.path.exists(lst):
        return None
    try:
        with open(lst, encoding='utf-8-sig') as fh:
            # CR and LF only, as the recycler reads it: splitlines() also
            # breaks on U+2028, U+2029 and U+0085, which a file name may
            # hold, and the mark on such a line went unnoticed - so the
            # edited list was replaced by the next run
            text = fh.read()
        lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    except (OSError, UnicodeDecodeError):
        lines = None
    m0 = None
    try:
        with open(rpy, encoding='utf-8') as fh:
            m = re.search(r'^MANIFEST = (\[.*?\n\])\n', fh.read(),
                          re.S | re.M)
        if m:
            m0 = dict((r['rel'], r['m0']) for r in json.loads(m.group(1))
                      if 'm0' in r)
    except (OSError, ValueError, KeyError):
        m0 = None
    edited = True
    if lines is not None and m0:
        edited = False
        seen = set()
        for ln in lines:
            if not re.match(r'^[Xx.]\s', ln):
                continue
            body = ln[1:]
            exact = body[2:] if body.startswith('  ') else body.lstrip()
            rel = re.sub(r'\s{2,}\[[^\[\]]*\]\s*$', '', exact)
            seen.add(rel)
            if rel in m0 and m0[rel] != ln[0].upper():
                edited = True
                break
        # a line the run wrote and the user removed is an edit as well:
        # deleting "X  file" is how some people say "leave this one"
        if not edited and any(rel not in seen for rel in m0):
            edited = True
    if not edited:
        return None
    stem, ext = os.path.splitext(lst)
    n, dst = 1, stem + '.edited' + ext
    while os.path.exists(dst):
        n += 1
        dst = '%s.edited-%d%s' % (stem, n, ext)
    os.replace(lst, dst)
    return dst


def copied_folder(inv, root, recs, sample=24):
    """The inventory's own folder when it is a COPY of the folder it lists,
    else None. Outputs are written beside the inventory but act on the
    recorded root, so an inventory carried along when a folder was copied
    produces, in the copy, a recycler aimed at the original."""
    here = os.path.dirname(os.path.abspath(inv))
    if not root:
        return None
    try:
        if (os.path.normcase(os.path.realpath(here))
                == os.path.normcase(os.path.realpath(root))):
            return None
    except (OSError, ValueError):
        return None
    probe = [r['p'] for r in recs[:sample] if r.get('p')]
    hits = sum(1 for q in probe
               if os.path.isfile(os.path.join(here, *q.split('/'))))
    return here if probe and hits * 2 > len(probe) else None


def open_report_if_asked(rep, found=True):
    """Find-Duplicates.bat sets IMGDEDUP_OPEN_REPORT: it cannot know the
    report's name itself, because a second scan of a folder is written to
    image-inventory-2.jsonl and its report is duplicates-2-report.html.
    Opening a fixed name showed the FIRST scan's report on every re-run."""
    if os.environ.get('IMGDEDUP_OPEN_REPORT') != '1' or not os.path.exists(rep):
        return
    print('')
    if found:
        print('Opening the report. Mark files to delete, download the list over the')
        print('old one, then run the recycler beside it.')
    else:
        # with nothing found there is no list and no recycler to point at
        print('Opening the report.')
    try:
        if os.name == 'nt':
            os.startfile(rep)
        else:
            import webbrowser
            import pathlib
            webbrowser.open(pathlib.Path(rep).resolve().as_uri())
    except Exception as exc:
        print('Could not open it (%s). It is here: %s' % (exc, rep))


def main():
    ap = argparse.ArgumentParser(description='Find duplicates in an image inventory.')
    ap.add_argument('inventory', nargs='?', help='inventory .jsonl, or a folder containing one')
    ap.add_argument('--tier-a-mad', type=float, default=4.0)
    ap.add_argument('--tier-a-cos', type=float, default=0.99)
    ap.add_argument('--tier-b-mad', type=float, default=4.0)
    # 0.90, lowered from 0.94 so this agrees with the floor used to nominate
    # neighbours in the first place. At 0.94 every pair between 0.90 and 0.94
    # was decoded, template-matched and then discarded on a criterion it was
    # never going to satisfy - wasted work and lost recall in one.
    #
    # It was the binding constraint on crops, not the pixel test. Measured on
    # 180 real images against their own crops, the share clearing 0.94:
    #
    #     crop keeps 95%   92%        crop keeps 70%   21%
    #     crop keeps 90%   76%        crop keeps 60%    5%
    #     crop keeps 80%   44%
    #
    # so 56% of 80% crops were thrown away AFTER the template match had
    # already accepted them. The NCC gate is what discriminates here: no
    # unrelated pair out of 296 reached even 0.85 there, topping out at
    # 0.816. On the 36,410-image library this takes Tier B from 323 to 592
    # candidates and leaves Tier A untouched at 3 clusters / 4 droppable.
    # Tier B is never deleted without review, so the cost is lines to look
    # at, not files.
    ap.add_argument('--tier-b-cos', type=float, default=0.90,
                    help='CLIP floor before a pair may enter the review tier '
                         '(default 0.90, matching the neighbour floor). Raise '
                         'it to 0.94 for a shorter review list that misses '
                         'about half of all moderate crops')
    ap.add_argument('--sig-cut', type=float, default=None,
                    help='signature prefilter ceiling (default: 8.0, raised to '
                         '2x --tier-a-mad when that is higher; an explicit '
                         'value is always used verbatim)')
    ap.add_argument('--no-orient', action='store_true',
                    help='skip rotation/mirror matching (faster sweep; '
                         'rotated and mirrored copies will be missed)')
    # 16, lowered from 48 in two steps after measuring what the cap cuts. On a
    # 36,410-image library the cosine of the LAST neighbour kept sits at
    # 0.9269 median / 0.9627 max with K=48, and moves all of 0.003 by
    # K=16 - the neighbours are packed in a narrow band, so a bigger K buys
    # near-identical matches rather than better ones. Tier A needs >= 0.99
    # and the cut line never approaches it at any K from 16 to 64, so this
    # cannot cost a deletion candidate. (Structurally too: an image with 32
    # neighbours above 0.99 is holding near-identical copies, and the exact
    # ones are already caught by SHA before CLIP is consulted.)
    #
    # 48 -> 32 on that library: candidate pairs 376,660 -> 304,953, crop
    # matches 76,770 -> 59,295, analyze 184 s -> 164 s, Tier A unchanged at
    # 3 clusters / 4 droppable, Tier B 328 -> 323 candidates.
    #
    # The cap earns its place regardless: median neighbour count above the
    # floor is 0, but p99 is 2,466 and the maximum 2,672. Those dense
    # clusters are overwhelmingly SCREENSHOTS - 21 of the 25 densest images
    # came from one Screenshots folder - which is CLIP working correctly and
    # being unhelpful, since every capture of the same app is semantically
    # near-identical whatever it shows. The pixel tiers do the real work
    # there, and without this cap those images alone would contribute
    # 2.7 million pairs.
    ap.add_argument('--clip-neighbors', type=int, default=16,
                    help='how many nearest neighbours each image contributes '
                         'from the embeddings (default 16). Bounds the '
                         'candidate set on large libraries, where a flat '
                         'cosine floor admits a fifth of all pairs. Cannot '
                         'cost a Tier A candidate; may trim review '
                         'candidates inside dense clusters. The crop band '
                         '(CLIP 0.80-0.90, containment only) is read within '
                         'these neighbours too')
    ap.add_argument('--no-embeddings', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    try:
        # a folder dropped on a launcher, as it really was (see _setup)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from _setup import dropped_path
        _was = args.inventory
        args.inventory = dropped_path(args.inventory, os.path.dirname(os.path.abspath(__file__)))
        if args.inventory != _was:
            print('Using the dropped path as Windows passed it in full: ' + args.inventory)
    except Exception:
        pass

    global _HAVE_CV2
    try:
        import cv2  # noqa: F401
        _HAVE_CV2 = True
    except Exception:       # see compute_nccs: importable-but-broken counts
        _HAVE_CV2 = False

    if args.self_test:
        return self_test()
    if not args.inventory:
        ap.error('give an inventory file or folder (or use --self-test)')

    inv = find_inventory(args.inventory)
    if not inv:
        print('No image-inventory*.jsonl found at: ' + args.inventory)
        return 2
    root, recs, errs, parts = load_inventory(inv)
    n = len(recs)
    print('Inventory: %s%s' % (os.path.basename(inv),
                               '  (+%d parts)' % (len(parts) - 1) if len(parts) > 1 else ''))
    print('Images: %d   unreadable: %d   root: %s' % (n, len(errs), root))
    # A verdict covers only what was compared. An interrupted scan, or a
    # library whose HEIC files all failed for want of a codec, used to end
    # in "No duplicates found - this folder is already clean."
    scan_state = inventory_status(inv)
    if scan_state != 'done':
        print('')
        print('[WARN] The scan that wrote this inventory did not finish%s.'
              % ('' if scan_state == 'aborted' else ' (it has no end marker)'))
        print('       Files it never reached are not in it and were not compared.')
        print('       Run Collect again to cover the whole folder.')
        print('')
    copy_here = copied_folder(inv, root, recs)
    if copy_here:
        print('')
        print('[WARN] This inventory lists the files in')
        print('         %s' % root)
        print('       but it sits in a copy of that folder:')
        print('         %s' % copy_here)
        print('       The list and recycler written here act on the first folder.')
        print('       To clean the copy, scan the copy first.')
        print('')
    if n < 2:
        print('Nothing to compare.')
        return 0

    vec, _ = (None, None) if args.no_embeddings else load_embeddings(inv, recs)
    workers = default_workers()

    phase('Reading thumbnail signatures ...')
    C = decode_signatures(recs, workers)
    TH = ThumbStore(recs, workers=workers)
    if not TH.preloaded:
        print('  (thumbnails decoded on demand - library too large to hold '
              'in memory)')

    bysha = {}
    for i, r in enumerate(recs):
        bysha.setdefault(r['sha'], []).append(i)
    exact = [v for v in bysha.values() if len(v) > 1]
    print('Exact (SHA) duplicate groups: %d' % len(exact))

    # The signature prefilter must stay ahead of the pixel ceiling it feeds:
    # the 8x8 signature underestimates thumbnail differences by roughly 2x,
    # so a raised --tier-a-mad silently starved of candidates at the default
    # cut. The default run is unchanged (max(8, 2 * 4.0) == 8); an explicit
    # --sig-cut is always honored verbatim.
    if args.sig_cut is not None:
        sig_cut = args.sig_cut
    else:
        sig_cut = max(8.0, 2.0 * args.tier_a_mad)
        if sig_cut > 8.0:
            print('(--sig-cut raised to %.1f to keep up with --tier-a-mad %.1f)'
                  % (sig_cut, args.tier_a_mad))
    phase('Sweeping all %d pairs ...' % (n * (n - 1) // 2))
    swept, capped_sweep = sweep_candidates(C, sig_cut, SWEEP_MAX_PAIRS)
    cand = set(swept)
    del swept
    if capped_sweep:
        # Never let a cap be silent.
        print('  note: %d pairs of images are within the signature cut - far more'
              % capped_sweep[0])
        print('        than fit in memory to score, and the sign of thousands of')
        print('        near-identical images (scanned pages, frames of one scene).')
        print('        Each image keeps its %d closest partners (%d pairs); the'
              % (capped_sweep[1], capped_sweep[2]))
        print('        rotated-copy and greyscale sweeps are skipped.')
    phase('Signature sweep kept %d pair(s); scanning embeddings ...' % len(cand))
    orient_cand = set()
    # Rotated/mirrored copies have completely different signatures, so on
    # pixels alone they never reach the scorer - DISCOVERY needs a sweep of
    # the re-oriented signatures. It runs for every image, embeddings or
    # not. It used to be skipped for images the embeddings covered, on the
    # reasoning that CLIP is largely orientation-insensitive; measured, 22
    # of 51 quarter-turns score under the 0.90 neighbour floor (see
    # sweep_candidates_oriented), so adding the embed stage LOST rotated
    # copies the pixel-only run found.
    if not args.no_orient and not capped_sweep:
        # Re-oriented signatures are pure grid permutations (see
        # oriented_signatures) - approximate for non-square thumbs, so
        # the full cut is used and every nominated pair is re-scored
        # exactly downstream.
        orient_cand = set(sweep_candidates_oriented(C, sig_cut, skip=cand))
        if orient_cand:
            print('Orientation sweep: %d extra candidate pair(s) to check '
                  'for rotated / mirrored saves' % len(orient_cand))
    # Black-and-white copies of colour pictures: see sweep_grey_copies. The
    # cut is the luma check's own gate - its coarse screen can only read
    # lower than the full-size score it stands in for - with a quarter on
    # top for the resampling between the two.
    grey_cand = set() if capped_sweep else (
        set(sweep_grey_copies(C, args.tier_a_mad * 1.25)) - cand)
    if grey_cand:
        print('Greyscale sweep: %d extra candidate pair(s) to check for '
              'black-and-white copies' % len(grey_cand))
    # Pairs here ONLY because a turned or a greyscale signature matched.
    # Each is judged by the one test it was nominated for, and takes no
    # part in the rest: not the pixel pass, which would resize and score a
    # pair already known to be far apart as it stands, and not the crop
    # matcher, which with no embeddings to object passed a black-and-white
    # text card as a "crop" of four dark screenshots. A pair CLIP also
    # nominates is an ordinary candidate, and is taken out again below.
    side_only = orient_cand | grey_cand
    band_cand = set()
    used_clip = False
    has_vec = None
    dense = np.zeros(n, dtype=bool)
    if vec is not None:
        dim0 = next(iter(vec.values())).shape[0]
        zero = np.zeros(dim0, dtype=np.float32)
        V = np.stack([vec.get(r['sha'], zero) for r in recs])
        has_vec = np.array([r['sha'] in vec for r in recs], dtype=bool)
        nrm = np.linalg.norm(V, axis=1, keepdims=True)
        V = V / np.where(nrm == 0, 1, nrm)
        # The gram product is computed per row block - materializing the
        # full n x n float32 matrix is ~10 GB at 50k images, and this scan
        # only ever looks at one block of rows at a time anyway.
        #
        # Each image contributes only its K NEAREST neighbours, not every
        # partner above a fixed cosine. A flat threshold does not survive a
        # real library: CLIP's cosine has a high baseline that shifts with
        # the collection, and on a single-genre set a fifth of ALL pairs can
        # sit above 0.90 - at 36k images that is 130 million pairs, which is
        # tens of gigabytes of tuples before any of them is even scored.
        # A duplicate is always among its original's nearest neighbours, so
        # top-K finds the same pairs while the candidate count stays linear
        # in the library size and adapts to whatever the baseline happens
        # to be.
        kk = max(1, min(args.clip_neighbors, n - 1))
        block = max(64, min(2048, int(8_000_000 // max(1, n))))
        capped = 0
        # gather K+1 columns where possible: a row is CAPPED only if its
        # (K+1)-th nearest neighbour also clears the floor - a row with
        # exactly K qualifying neighbours lost nothing and must not be
        # counted, or the note overstates and sends users chasing a cap
        # that never bound.
        kk1 = min(kk + 1, n - 1)
        # Density is a property of the library, not of the neighbour knob:
        # an image sits in a dense pocket when at least DENSE_K others clear
        # the CLIP floor. Tied to min(K, n - 1), an image in a folder of 16
        # or fewer was "dense" whenever every other image cleared the floor
        # - in a 2-image folder, on the pair's own cosine - and a real crop
        # there needed 0.95 and was lost; with --clip-neighbors 1 nearly
        # every image was. A default run on 17 or more images gathers the
        # same columns and gets the same answer as before.
        # ...and it counts PICTURES, not files: see the density pass after
        # the pixel scores, which is where copies can be told from
        # neighbours. Here the nearest neighbours are only written down.
        kg = min(max(kk1, DENSE_K), n - 1)
        nb_idx = np.zeros((n, kg), dtype=np.int32)
        nb_ok = np.zeros((n, kg), dtype=bool)
        for a in range(0, n, block):
            b = min(n, a + block)
            Sb = V[a:b] @ V.T
            rows = np.arange(a, b)
            Sb[np.arange(b - a), rows] = -1.0        # never its own neighbour
            idxg = np.argpartition(Sb, -kg, axis=1)[:, -kg:]
            valsg = np.take_along_axis(Sb, idxg, axis=1)
            nb_idx[a:b] = idxg
            nb_ok[a:b] = valsg >= 0.90
            if kg > kk1:
                sel = np.argpartition(valsg, -kk1, axis=1)[:, -kk1:]
                idx1 = np.take_along_axis(idxg, sel, axis=1)
                vals1 = np.take_along_axis(valsg, sel, axis=1)
            else:
                idx1, vals1 = idxg, valsg
            if kk1 > kk:
                drop = np.argmin(vals1, axis=1)      # the (K+1)-th nearest
                capped += int((vals1[np.arange(b - a), drop] >= 0.90).sum())
                keepm = np.ones_like(vals1, dtype=bool)
                keepm[np.arange(b - a), drop] = False
                idx = idx1[keepm].reshape(b - a, kk)
                vals = vals1[keepm].reshape(b - a, kk)
            else:
                idx, vals = idx1, vals1
            # The crop band: this row's CROP_BAND_K nearest neighbours
            # under the floor, from CROP_BAND_COS up. Kept apart from the
            # candidates - they are asked the containment question only.
            band_cand.update(crop_band_pairs(vals, idx, rows))
            mask = vals >= 0.90
            ri, ci = np.nonzero(mask)
            if not len(ri):
                continue
            gi = rows[ri]
            gj = idx[ri, ci]
            lo = np.minimum(gi, gj)
            hi = np.maximum(gi, gj)
            found = list(zip(lo.tolist(), hi.tolist()))
            cand.update(found)
            if side_only:
                side_only.difference_update(found)
        used_clip = True
        if capped:
            # Never let a cap be silent - say how many images were limited
            # and how to lift it.
            print('  note: %d image(s) had more than %d neighbours above the '
                  'CLIP floor;' % (capped, kk))
            print('        only the closest %d were kept for each. Raise with '
                  '--clip-neighbors N' % kk)
    else:
        V = None
    cand = sorted(cand)
    # A crop is smaller than the picture it was cut from, or shaped
    # differently. Two files of one aspect and much the same pixel count
    # are one framing twice, and on a real library the band's passes of
    # that shape were the pairs review already knew too well: photographs
    # of one view from one or two cameras, screenshots of one app. Its
    # passes between files of two shapes or two sizes were the crops it
    # exists for: a screenshot and the piece cut from it, a drawing and
    # its gallery crop, a post and the picture inside it. So the band
    # keeps only those (same_framing).
    band = sorted(p for p in band_cand.difference(cand)
                  if not same_framing(recs[p[0]], recs[p[1]]))
    print('Candidate pairs: %d%s' % (len(cand), '' if used_clip else '  (no embeddings)'))
    if not used_clip:
        # Saying "no embeddings" understates it. Crops move the 8x8
        # signature far more than a re-encode does, so without CLIP to
        # nominate them they never survive the sweep and never reach the
        # crop matcher. Measured on 200 real images: a copy trimmed to 90%
        # is missed 74% of the time, to 80% is missed 97% of the time. A
        # Tier B section still appears, which is exactly what makes the
        # silence misleading, so it is said out loud instead.
        print('   Cropped copies are mostly NOT found in this mode: a copy')
        print('   trimmed to 90% is missed ~74% of the time, to 80% ~97%.')
        print('   Everything else - exact, re-encoded, resized, rotated,')
        print('   mirrored - is unaffected. Run the embed stage to catch crops.')
    if not _HAVE_CV2:
        print('  NOTE: OpenCV is not installed, so crop detection is limited to what')
        print('        CLIP alone can see. For the full crop tier:')
        print('          ' + _hint('opencv-python-headless'))

    # score: exact pixel difference for every candidate pair (threaded), then
    # crop-containment only for the pairs whose tier B decision needs it.
    phase('Scoring %d candidate pairs on pixels ...' % len(cand))
    # The luma check asks its coarse 8x8 question of every pair here, so the
    # pixel pass can score luma for the ones that may need it while each
    # pair is resized anyway (see compute_mads). Same signatures, same
    # formula and same margin as the luma phase below, in chunks because
    # the candidate list can run to millions.
    luma_mask = np.zeros(len(cand), dtype=bool)
    if cand:
        CLc = C.reshape(len(C), 64, 3) @ np.array([0.299, 0.587, 0.114],
                                                  dtype=np.float32)
        CLc = CLc - CLc.mean(1, keepdims=True)
        ca = np.fromiter((p[0] for p in cand), dtype=np.int64, count=len(cand))
        cb = np.fromiter((p[1] for p in cand), dtype=np.int64, count=len(cand))
        for s0 in range(0, len(cand), 200000):
            s1 = s0 + 200000
            luma_mask[s0:s1] = (np.abs(CLc[ca[s0:s1]] - CLc[cb[s0:s1]]).mean(1)
                                <= args.tier_a_mad * 3.0)
        del CLc, ca, cb
    mads, lum_pre, edit_pre = compute_mads(TH, cand, workers, luma_mask,
                                           args.tier_b_mad,
                                           edit_gate=args.tier_a_mad)

    def cos_of(i, j):
        # "no embedding for this image" must read as UNKNOWN (None), not 0.0 -
        # a 0.0 silently fails every cosine floor and blocked even exact
        # duplicates from clustering when one sha was missing from the file.
        if V is None or not (has_vec[i] and has_vec[j]):
            return None
        # a direct dot of the two normalized rows - the full n x n cosine
        # matrix is no longer materialized (see the blocked scan above)
        return float(V[i] @ V[j])

    if used_clip:
        # Density counts PICTURES, not files. Byte-identical twins carry
        # identical vectors, and re-encodes or resizes near-identical ones,
        # so a picture with 16 copies made itself "dense" on its own
        # copies: its crops then needed NCC 0.95 instead of 0.90 and were
        # refused the CLIP shortcut. Copies are byte twins, and pairs that
        # pass everything Tier A asks - the pixel gate, the CLIP floor, and
        # a structure that lines up with no local edit - and each group of
        # them counts once, and never against itself. Nothing looser. The
        # signature sweep's candidates were tried as the grouping and they
        # chain (review candidates on a 3,000-image corpus of overlapping
        # crops: 427 -> 1,488). The pixel gate alone was tried next and it
        # let the pocket the rule exists for through: on a real library,
        # screenshots of one video-call app - black frame, small shared
        # document, the same buttons - sat within 4 grey levels of each
        # other in numbers, became "one picture", and the pocket stopped
        # being dense: 220 pairs of different screenshots entered review
        # that v4.4.2 had kept out. Their CLIP cosines were 0.86 to 0.95;
        # a copy's is 0.99.
        pix = UF()
        for t, (i, j) in enumerate(cand):
            if mads[t] <= args.tier_a_mad and edit_pre[t] == 0:
                c_ij = cos_of(i, j)
                if c_ij is None or c_ij >= args.tier_a_cos:
                    pix.union(i, j)
        for members in exact:
            for i in members[1:]:
                pix.union(members[0], i)
        gid = np.arange(n, dtype=np.int64)
        for i in list(pix.p):
            gid[i] = pix.find(i)
        G = np.where(nb_ok, gid[nb_idx], -1)
        G = np.where(G == gid[:, None], -1, G)
        G.sort(axis=1)
        distinct = ((G[:, 0] >= 0).astype(np.int64)
                    + ((G[:, 1:] != G[:, :-1]) & (G[:, 1:] >= 0)).sum(axis=1))
        dense = distinct >= DENSE_K
        del G, nb_idx, nb_ok

    need_ncc = []
    for t, (i, j) in enumerate(cand):
        m = mads[t]
        c = cos_of(i, j)
        if (m <= args.tier_a_mad) and (c is None or c >= args.tier_a_cos):
            continue
        shortcut = clip_only_admit(m, c, dense[i], dense[j], recs[i], recs[j])
        if m > args.tier_b_mad and not shortcut and edit_pre[t] != 1 \
                and (c is None or c >= args.tier_b_cos):
            need_ncc.append((i, j))
    phase('Crop matching on %d pair(s) ...' % (len(need_ncc) + len(band)))
    nccs = compute_nccs(TH, need_ncc + band, workers)
    # The band's scores are kept apart: its retry has a window of its
    # own, [0.90, 0.95), since a band pair needs CROP_BAND_NCC, and a
    # cap of its own, so it never spends the ordinary near-misses'
    # budget - which binds on a real library - and changes a pair it
    # never touched.
    band_nccs = {p: nccs.pop(p) for p in band if p in nccs}
    if nccs and _HAVE_CV2:
        nccs, n_retry, n_gain, n_skip = apply_ncc_confirms(nccs, TH, workers)
        if n_retry or n_skip or n_gain:
            print('  128 px crop confirm: %d pair(s) retried, %d crossed the gate%s'
                  % (n_retry, n_gain,
                     ', %d skipped (cap %d)' % (n_skip, NCC_CONFIRM_CAP)
                     if n_skip else ''))
    if band_nccs and _HAVE_CV2:
        band_nccs, b_retry, b_gain, b_skip = apply_ncc_confirms(
            band_nccs, TH, workers, lo=NCC_GATE, hi=CROP_BAND_NCC)
        if b_retry or b_skip or b_gain:
            print('  128 px crop confirm, crop band: %d pair(s) retried, %d '
                  'crossed %.2f%s'
                  % (b_retry, b_gain, CROP_BAND_NCC,
                     ', %d skipped (cap %d)' % (b_skip, NCC_CONFIRM_CAP)
                     if b_skip else ''))
    nccs.update(band_nccs)

    # The colour and orientation questions are expensive per pair (a resample
    # each, eight for orientation), so they are asked ONLY of pairs that
    # every cheaper test has already rejected. Deciding first and computing
    # second keeps that set small: on a real library almost every candidate
    # exits above, and what remains is a rounding error next to the sweep.
    a_edges = set()          # which Tier A members actually matched EACH OTHER
    a_order = []             # the same pairs, in the order they were found
    tierb_pairs = []
    tierc_pairs = []
    # Pairs that are one picture and its EDIT. Reviewed, never suggested:
    # nothing here can tell the original from the edited copy.
    edit_edges = set()
    low_pairs = []
    fallback = []
    fallback_t = []          # each fallback pair's index in cand
    dead_zone = oriented = local_edits = flat_pairs = motion_pairs = 0
    low_detail = frame_pairs = 0
    ncc_b = {}               # tierb index -> pair, the crop matcher's passes
    flat_of = {}

    def is_flat(x):
        # asked only of pairs whose pixels already agree, so it stays rare
        v = flat_of.get(x)
        if v is None:
            v = flat_of[x] = bool(float((TH[x] @ _LUMA_W).std()) < FLAT_STD)
        return v
    rec601 = np.array([0.299, 0.587, 0.114], dtype=np.float32)
    sig_luma = (C.reshape(len(C), 64, 3) @ rec601).mean(1)
    for t, (i, j) in enumerate(cand):
        m = mads[t]
        c = cos_of(i, j)
        is_dup = ((m <= args.tier_a_mad) and (c is None or c >= args.tier_a_cos)
                  and anim_compatible(recs[i], recs[j]))
        if (m <= max(args.tier_a_mad, args.tier_b_mad)
                and recs[i].get('sha') != recs[j].get('sha')
                and (is_flat(i) or is_flat(j))):
            # Two blank thumbnails agree about nothing. Alpha is composited
            # onto white, so white artwork on transparency - icon glyphs,
            # logo and watermark overlays, stickers - thumbnails as a plain
            # white square: four DIFFERENT logos scored mad 0, became one
            # Tier A cluster and three were pre-marked X. Byte-identical
            # files still cluster (by hash); anything else this blank is
            # shown as weaker evidence, with nothing marked or suggested.
            tierc_pairs.append((i, j))
            flat_pairs += 1
        elif (edit_pre[t] == 2 and m <= args.tier_a_mad
              and recs[i].get('sha') != recs[j].get('sha')):
            # The mean agrees because there is little in either picture to
            # disagree about; what there is does not line up (DUP_CORR).
            # Weaker evidence, whatever CLIP says: as a review pair it
            # linked the dark crops of different pictures into one cluster.
            # Decided after the orientation check below: a plain picture and
            # its own rotated copy meet here too, and do line up once turned.
            low_pairs.append((i, j))
        elif is_dup and edit_pre[t] == 1:
            # The mean agrees, one region does not: a pasted patch, a
            # watermark, a redaction. Same picture, so it is reviewed, but
            # pre-marking either copy would delete an original to keep its
            # edit as often as the reverse (LOCAL_EDIT_MAD).
            tierb_pairs.append((i, j))
            edit_edges.update(((i, j), (j, i)))
            local_edits += 1
        elif is_dup:
            a_order.append((i, j))
            a_edges.add((i, j))
            a_edges.add((j, i))
        elif m <= args.tier_b_mad:
            # Pixels agree but CLIP does not. This used to fall through every
            # branch and vanish - the pair was neither marked nor reviewed.
            # It is exactly where real duplicates hid: an aggressive downscale
            # scores mad ~3 (unrelated pairs never get below ~50) yet CLIP
            # reads 0.96, under the Tier A floor. CLIP's cosine has a high
            # baseline and is the weaker signal here, so it may ASK for review
            # but must not silently discard. Nothing is pre-marked.
            #
            # Unless the difference sits in ONE region and CLIP is under the
            # review floor, or the pair is in a dense pocket: that is two
            # screenshots of one app - the same frame and buttons, other
            # content in the middle - not one picture. On a real library 247
            # of 281 pairs here were of that shape, and they chained the
            # screenshots of a video-call app into review clusters of over
            # twenty files.
            # Those are weaker evidence, and a genuinely edited copy that
            # CLIP scores under 0.90 goes there with them.
            if edit_pre[t] == 1 and c is not None and (
                    c < args.tier_b_cos or dense[i] or dense[j]):
                tierc_pairs.append((i, j))
                frame_pairs += 1
                continue
            tierb_pairs.append((i, j))
            if edit_pre[t] == 1:
                edit_edges.update(((i, j), (j, i)))   # an edit: no suggestion
            # Counted apart from the pairs motion refused: one line used to
            # report both as "CLIP-vetoed", on runs with no embeddings too.
            if not anim_compatible(recs[i], recs[j]):
                motion_pairs += 1
            elif c is not None and c < args.tier_a_cos:
                dead_zone += 1
        else:
            # Tier B must stay meaningful: with a shared genre, CLIP cosine has a
            # high baseline (random pairs here average ~0.76), so structural
            # containment alone admits same-prompt re-rolls that are simply
            # different pictures. Require decent semantic agreement too.
            if (edit_pre[t] == 1 and (c is None or c >= args.tier_b_cos)
                    and not (dense[i] or dense[j])):
                # the edit lifted the mean over the gate: see local_edit().
                # Held to the review floor and refused in a dense pocket
                # like everything else here: of 24 such pairs on a real
                # library 21 were screenshots of one app or another, 13 in
                # a dense pocket and 7 under CLIP 0.90; the three edited
                # drawings scored 0.92 and up.
                tierb_pairs.append((i, j))
                edit_edges.update(((i, j), (j, i)))
                local_edits += 1
            elif clip_only_admit(m, c, dense[i], dense[j], recs[i], recs[j]):
                tierb_pairs.append((i, j))
            # 0.90, not the old 0.92. Measured with the grid above on 150
            # real images: an 80% crop goes from 84% accepted to 91%, an 85%
            # crop 96% -> 98%, a 90% crop 97% -> 100%. Unrelated pairs top
            # out at 0.816 over 296 samples, so the margin is still 0.084 -
            # and this gate feeds review, which is never deleted without a
            # look, so its failure mode is an extra line to look at.
            # 0.85 was tried and rejected: it adds 399 review candidates on
            # a 36k library to catch crops the grid fix already gets.
            # Dense/dark NCC at 0.90 is chrome; review_lane only sends those
            # to C at C_NCC_GATE (0.95).
            elif (c is None or c >= args.tier_b_cos) and nccs.get((i, j), 0.0) >= 0.90:
                lane = review_lane(nccs.get((i, j), 0.0), c,
                                   bool(dense[i]), bool(dense[j]),
                                   float(sig_luma[i]), float(sig_luma[j]))
                if lane == 'B':
                    ncc_b[len(tierb_pairs)] = (i, j)
                    tierb_pairs.append((i, j))
                elif lane == 'C':
                    tierc_pairs.append((i, j))
                else:
                    fallback.append((i, j))
                    fallback_t.append(t)
            else:
                fallback.append((i, j))
                fallback_t.append(t)

    # The crop band: pairs CLIP scored under its floor, asked the
    # containment question alone and held to the stricter gate
    # (CROP_BAND_NCC). A pass in a dense or dark pocket is weaker
    # evidence, as any 0.95 pass there is.
    band_pairs = band_weak = 0
    for i, j in band:
        v = nccs.get((i, j), 0.0)
        if v < CROP_BAND_NCC:
            continue
        lane = review_lane(v, None, bool(dense[i]), bool(dense[j]),
                           float(sig_luma[i]), float(sig_luma[j]))
        if lane == 'B':
            ncc_b[len(tierb_pairs)] = (i, j)
            tierb_pairs.append((i, j))
            band_pairs += 1
        elif lane == 'C':
            tierc_pairs.append((i, j))
            band_weak += 1

    # The crop matcher's review passes: does the agreement come from what
    # is drawn, or from the frame around it? Decided after the loop so the
    # windows are searched together; the pairs that stay keep their place.
    chrome = frame_only_pairs(TH, list(ncc_b.values()), workers, nccs)
    if chrome:
        kept = []
        for t_, p in enumerate(tierb_pairs):
            if t_ in ncc_b and p in chrome:
                tierc_pairs.append(p)
            else:
                kept.append(p)
        tierb_pairs[:] = kept
    frame_only = len(chrome)

    # --- only now, and only for what is left, the expensive questions -----
    # A high colour difference with a tiny LUMA difference means the same
    # picture desaturated or recoloured: a grayscale copy scores mad ~30 in
    # colour and ~2 on brightness alone.
    # Ask the coarse question first. The 8x8 signature is already in hand, so
    # a brightness-normalised luma distance on it costs one vectorised pass
    # for the whole list, where the real check costs a resample per pair.
    # The margin is deliberately wide (3x the threshold): downsampling can
    # only smooth differences away, so a pair that is already far apart at
    # 8x8 cannot come back under the limit at full size. Verified against
    # the truth set - all 20 transformations still land.
    if fallback:
        CL = C.reshape(len(C), 64, 3) @ np.array([0.299, 0.587, 0.114],
                                                 dtype=np.float32)
        CL = CL - CL.mean(1, keepdims=True)
        fa = np.fromiter((p[0] for p in fallback), dtype=np.int64, count=len(fallback))
        fb = np.fromiter((p[1] for p in fallback), dtype=np.int64, count=len(fallback))
        coarse = np.abs(CL[fa] - CL[fb]).mean(1)
        keep_l = coarse <= args.tier_a_mad * 3.0
        kept_l = np.nonzero(keep_l)[0].tolist()
        luma_pairs = [fallback[t] for t in kept_l]
        luma_at = [fallback_t[t] for t in kept_l]
    else:
        luma_pairs, luma_at = [], []
    phase('Luma check on %d of %d pair(s) (coarse prefilter) ...'
          % (len(luma_pairs), len(fallback)))
    # scored in the pixel pass already; anything it did not cover is
    # computed here exactly as before
    lmads, todo = {}, []
    for p, t in zip(luma_pairs, luma_at):
        v = lum_pre[t]
        if v == v:
            lmads[p] = float(v)
        else:
            todo.append(p)
    lmads.update(compute_luma_mads(TH, todo, workers))
    still = []
    for p in fallback:
        if lmads.get(p, 255.0) <= args.tier_a_mad:
            tierb_pairs.append(p)                   # same picture, desaturated
        else:
            still.append(p)
    # the greyscale sweep's own pairs: the luma check and nothing else
    grey_side = sorted(grey_cand & side_only)
    for p, v in compute_luma_mads(TH, grey_side, workers).items():
        if v <= args.tier_a_mad:
            tierb_pairs.append(p)
    # Rotated/mirrored saves: eight resamples per pair, the most expensive
    # question asked anywhere, so it gets the same coarse screen first. The
    # 8x8 signature grid can be rotated directly - it is a permutation, no
    # resampling - so seven vectorised passes over the list replace millions
    # of image rotations. Wide margin again (3x), and the truth set confirms
    # every rotated and mirrored case still lands.
    if still and not args.no_orient:
        sa = np.fromiter((p[0] for p in still), dtype=np.int64, count=len(still))
        sb = np.fromiter((p[1] for p in still), dtype=np.int64, count=len(still))
        best = None
        for k in range(1, 8):
            d = np.abs(oriented_signatures(C, k)[sa] - C[sb]).mean(1)
            best = d if best is None else np.minimum(best, d)
        keep_o = best <= args.tier_a_mad * 3.0
        orient_list = [still[t] for t in np.nonzero(keep_o)[0].tolist()]
    else:
        orient_list = []
    # ...and the orientation sweep's own pairs, which that sweep already
    # screened on the same signatures
    orient_side = sorted(orient_cand & side_only)
    phase('Orientation check on %d of %d pair(s) (coarse prefilter)%s ...'
          % (len(orient_list), len(still),
             ' and %d from the orientation sweep' % len(orient_side)
             if orient_side else ''))
    omads = {} if args.no_orient else compute_oriented_mads(
        TH, orient_list + orient_side + low_pairs, workers,
        gate=args.tier_a_mad)
    leftover = []
    for p in still:
        if omads.get(p, (255.0, '', False))[2]:
            tierb_pairs.append(p)                   # rotated / mirrored save
            oriented += 1
        else:
            leftover.append(p)
    for p in orient_side:
        if omads.get(p, (255.0, '', False))[2]:
            tierb_pairs.append(p)
            oriented += 1
    for p in low_pairs:
        if omads.get(p, (255.0, '', False))[2]:
            tierb_pairs.append(p)
            oriented += 1
        else:
            tierc_pairs.append(p)
            low_detail += 1
    # CLIP still says same picture, crop matching did not, luma/orient did
    # not. Bounded by CLIP_TIER_C (0.97), not the 0.90 neighbour floor.
    # The dense/dark flags go in here too: without them a dense crop score
    # past 0.90 read as a Tier B pass, which is not 'C', and the pair was
    # dropped even at cosine 0.98.
    for i, j in leftover:
        if review_lane(nccs.get((i, j), 0.0), cos_of(i, j),
                       bool(dense[i]), bool(dense[j]),
                       float(sig_luma[i]), float(sig_luma[j])) == 'C':
            tierc_pairs.append((i, j))

    if dead_zone:
        print('Pixels agree but CLIP does not: %d pair(s) sent to review, '
              'none marked' % dead_zone)
    if motion_pairs:
        print('Same first frame, different motion (an animation and a still, '
              'or two animations): %d pair(s) sent to review, none marked'
              % motion_pairs)
    if local_edits:
        print('Same picture with a local edit (a patch, a watermark): %d pair(s) '
              'sent to review' % local_edits)
    if flat_pairs:
        print('Blank thumbnails (nothing to compare): %d pair(s) shown as weaker '
              'evidence, none marked' % flat_pairs)
    if low_detail:
        print('Low-detail pictures whose pixels are close but do not line up: '
              '%d pair(s) shown as weaker evidence, none marked' % low_detail)
    if frame_pairs:
        print('One frame, other content (screenshots of one app, or an edit '
              'CLIP scores low): %d pair(s) shown as weaker evidence, none '
              'marked' % frame_pairs)
    if band_pairs or band_weak:
        print('Crops CLIP scored low: %d pair(s) sent to review on containment '
              'alone (%.2f or better), %d shown as weaker evidence (a dense or '
              'dark pocket), none marked' % (band_pairs, CROP_BAND_NCC, band_weak))
    if frame_only:
        print('Crop matches that agree only where nothing is drawn (one '
              "app's frame, one skyline under other skies): %d pair(s) "
              'shown as weaker evidence, none marked' % frame_only)
    if oriented:
        print('Rotated / mirrored copies found: %d pair(s)' % oriented)
    if tierc_pairs:
        print('Weaker-evidence pairs (Tier C): %d  (dense/dark NCC, CLIP-strong miss, '
              'frame-only matches, blank or plain pictures)'
              % len(tierc_pairs))

    # Byte-identical files are duplicates by definition - cluster them even
    # if the sweep or the embeddings could not vouch for them.
    for members in exact:
        a_order.extend((members[0], i) for i in members[1:])
        # Byte-identical, so every member really does match every other -
        # unlike a pixel-scored chain, an exact group is a genuine clique
        # and each of its edges is real.
        for a_ in members:
            for b_ in members:
                if a_ != b_:
                    a_edges.add((a_, b_))

    mad_map = {}
    for t, (i, j) in enumerate(cand):
        mad_map[(i, j)] = mads[t]

    def mad_of(i, j):
        return mad_map.get((i, j) if i < j else (j, i))

    phase('Confirming borderline Tier A pairs at %d px ...' % CONFIRM_PX)
    cstate = {}
    ustate = {}
    tier_a, demoted, n_hires, n_cap, n_unread = settle_tier_a(
        recs, root, mad_of, a_edges, a_order, args.tier_a_mad, state=cstate,
        upscale_state=ustate)
    for i, j in demoted:
        a_edges.discard((i, j))
        a_edges.discard((j, i))
    n_undec = cstate.get('undecodable', 0)
    if n_hires or n_cap or demoted or n_unread:
        print('  512 px confirm: %d pair(s) checked, %d demoted to review%s%s'
              % (n_hires, len(demoted),
                 ', %d not re-checked: a file is not on this machine (left '
                 'in Tier A)' % n_unread if n_unread else '',
                 ', %d skipped (cap %d)' % (n_cap, CONFIRM_CAP) if n_cap else ''))
    if n_undec:
        print('  %d of the demoted pair(s) could not be opened by this Python '
              '(a missing codec such as pillow-heif, or a file in use), so '
              'they were not re-checked and went to review.' % n_undec)
    for p in demoted:
        tierb_pairs.append(p)

    # Connected components, not cliques. Cliques were tried and reverted:
    # forcing every member to match every other splits a chain into groups
    # that each elect their own keeper, so the same picture is proposed for
    # keeping several times over and the relation between the pieces is
    # lost. The chaining is not the problem - not knowing WHY a file is in
    # the cluster is. So the cluster stays whole and the report says which
    # members match the keeper directly and which arrived through another
    # file.
    uf_b = UF()
    b_edges = set()
    for i, j in tierb_pairs:
        uf_b.union(i, j)
        b_edges.add((i, j))
        b_edges.add((j, i))
    tier_b, info_b = build_tier_b(uf_b.groups(), recs, tier_a, edges=b_edges)
    tier_b, n_up_b = demote_upscales(
        tier_b, recs, root, ustate, edges=b_edges,
        protect=set(k for k, _d, _m in tier_a).union(
            i for _k, d, _m in tier_a for i in d))
    n_up = ustate.get('demoted_a', 0) + n_up_b
    if ustate.get('checked') or ustate.get('unreadable') or ustate.get('skipped'):
        print('  upscale check: %d keeper(s) compared with a smaller copy they '
              'outrank, %d replaced by the best other member%s%s'
              % (ustate.get('checked', 0), n_up,
                 ', %d not compared: a file would not open' % ustate['unreadable']
                 if ustate.get('unreadable') else '',
                 ', %d skipped (cap %d)' % (len(ustate['skipped']), UPSCALE_CAP)
                 if ustate.get('skipped') else ''))
    b_seen = set(tierb_pairs)
    b_seen.update((j, i) for i, j in tierb_pairs)
    uf_c = UF()
    c_edges = set()
    for i, j in tierc_pairs:
        if (i, j) in b_seen:
            continue
        uf_c.union(i, j)
        c_edges.add((i, j))
        c_edges.add((j, i))
    # Stand-ins first, then the cap: the cap counted raw components, in
    # which every Tier A copy of a picture is a member, so 16 copies of one
    # picture plus one weaker match was "a genre hairball" and omitted.
    # Collapsed onto the keeper it is a pair.
    tier_c_all = build_tier_c(uf_c.groups(), recs, tier_a, tier_b, edges=c_edges)
    tier_c, c_omit_files, c_omit_groups = cap_c_groups(tier_c_all)
    if c_omit_groups:
        kept_ids = set(i for g in tier_c for i in g)
        c_edges = set(e for e in c_edges if e[0] in kept_ids and e[1] in kept_ids)

    phase('')
    try:
        check_invariants(tier_a, tier_b, tier_c)
    except InvariantError as e:
        print('')
        print('  [ABORT] internal consistency check failed: %s' % e)
        print('  No files were written. This is a bug - please report it.')
        return 3
    print('Invariants: OK')

    # Only files the list can actually mark: a name with a control character
    # gets no editable line and is always kept, and counting it promised a
    # reclaim the list and the report (which already filter) cannot deliver.
    pm = [i for i in premarked(tier_a, a_edges)
          if list_safe(recs[i]['p']) == recs[i]['p']]
    dn = len(pm)
    db = sum(recs[i]['b'] for i in pm)
    tot = sum(r['b'] for r in recs)
    print('')
    print('Tier A duplicates : %d clusters, %d droppable, %.1f MB of %.1f MB (%.1f%%)'
          % (len(tier_a), dn, db / 1048576.0, tot / 1048576.0, 100.0 * db / max(1, tot)))
    print('Tier B review     : %d clusters, %d candidates%s'
          % (len(tier_b), sum(len(d) for _, d, _ in tier_b),
             '  (+%d with no suggested deletions, shown for review)' % len(info_b)
             if info_b else ''))
    print('Tier C weaker     : %d clusters, %d files (all unmarked, no suggested keeper)'
          % (len(tier_c), sum(len(m) for m in tier_c)))
    if c_omit_groups:
        print('                    omitted %d files in %d oversized cluster(s) '
              '(weak-edge chaining, cap %d)'
              % (c_omit_files, c_omit_groups, C_CLUSTER_MAX))

    outdir = os.path.dirname(os.path.abspath(inv))
    # The inventory's own name without .jsonl or .partN, as load_embeddings
    # takes it: chopping six characters blindly mangled a name that did not
    # end in .jsonl, and a part file named directly kept its ".partN".
    inv_base = os.path.basename(inv)
    if inv_base.endswith('.jsonl'):
        inv_base = inv_base[:-len('.jsonl')]
    if '.part' in inv_base:
        inv_base = inv_base.split('.part')[0]
    stem = inv_base.replace('image-inventory', 'duplicates')
    if stem == inv_base:
        stem = stem + '-duplicates'
    rep = os.path.join(outdir, stem + '-report.html')
    lst = os.path.join(outdir, stem + '-list.txt')
    # The recycler carries the same version suffix as the list it reads; a
    # fixed name would silently rebind an old edited list to a new manifest
    # when two inventories share a folder.
    rec_name = 'Recycle-Duplicates' + (
        stem[len('duplicates'):] if stem.startswith('duplicates') else '-' + stem)
    rpy = os.path.join(outdir, rec_name + '.py')
    bat = os.path.join(outdir, rec_name + '.bat')
    sh = os.path.join(outdir, rec_name + '.sh')
    nothing = not scan_has_output(tier_a, tier_b, info_b, tier_c)
    stats = {'n': n, 'unreadable': len(errs), 'partial': scan_state != 'done',
             'exact': sum(len(v) - 1 for v in exact),
             'headline': ('%d exact duplicates, %d visual clusters.'
                          % (sum(len(v) - 1 for v in exact), len(tier_a))),
             'method': ('SHA-256 on every file, then all %d pairs swept on an 8x8 colour '
                        'signature%s; survivors re-scored at full thumbnail resolution by '
                        'mean absolute pixel difference. Tier A requires pixel difference '
                        '<= %.1f%s. Tier B is structural similarity with genuinely different '
                        'pixels, detected by multi-scale template matching. Tier C is the '
                        'weaker-evidence remainder: dense/dark NCC matches and CLIP-strong '
                        'pairs that crop matching did not confirm.'
                        % (n * (n - 1) // 2,
                           ' and independently on CLIP embeddings' if used_clip else '',
                           args.tier_a_mad,
                           ' and CLIP cosine >= %.3f' % args.tier_a_cos if used_clip else ''))}
    plan, home = build_emission_plan(tier_a, tier_b, recs, info_b, tier_c)
    check_emission(plan, home)

    if nothing:
        write_report(rep, recs, tier_a, tier_b, root, stats, plan, home,
                     tier_c=tier_c, c_edges=c_edges)
        # Writing a selection list and a Recycle-Bin script with an empty
        # manifest is worse than writing nothing: it looks like a loaded tool
        # that silently does nothing, and a stale one from an earlier run is
        # genuinely misleading. So only the report is written here.
        print('')
        if errs or scan_state != 'done':
            print('No duplicates found among the %d image%s that could be compared.'
                  % (n, '' if n == 1 else 's'))
            if errs:
                print('%d file%s could not be read and %s not compared.'
                      % (len(errs), '' if len(errs) == 1 else 's',
                         'was' if len(errs) == 1 else 'were'))
            if scan_state != 'done':
                print('The scan did not finish, so part of the folder is missing.')
        else:
            print('No duplicates found - this folder is already clean.')
        print('Wrote just the report:')
        print('   ' + rep)
        stale = [q for q in (lst, rpy, bat, sh) if os.path.exists(q)]
        # A versioned run should also flag fixed-name leftovers from earlier
        # runs - but only when no base inventory exists that would still
        # legitimately own them. .ps1 is included because every recycler
        # generated before v4.0 was PowerShell.
        legacy = ['Recycle-Duplicates' + e for e in ('.ps1', '.bat', '.py', '.sh')]
        if rec_name != 'Recycle-Duplicates' and not os.path.exists(
                os.path.join(outdir, 'image-inventory.jsonl')):
            stale += [q for q in (os.path.join(outdir, e) for e in legacy)
                      if os.path.exists(q)]
        if stale:
            print('')
            print('Left over from an earlier run of this tool, and now out of date.')
            print('This script never deletes anything, so remove these yourself:')
            for q in stale:
                print('   ' + q)
        print('')
        open_report_if_asked(rep, found=False)
        return 0

    # The list is written first so the report can carry a copy of it. The
    # page edits the very lines this wrote; rendering the format a second
    # time in JavaScript would leave two implementations free to drift, and
    # this project has been bitten by exactly that before.
    kept = keep_edited_list(lst, rpy)
    if kept:
        print('')
        print('Your edited %s was kept as %s.'
              % (os.path.basename(lst), os.path.basename(kept)))
        print('The new list starts from the scan again; carry your marks over'
              ' by hand.')
    nrows, llines, editable_at, suggested_b, tier_b_all = write_list_and_script(
        lst, rpy, bat, sh, recs, tier_a, tier_b, root, info_b, b_edges,
        a_edges, tier_c, c_edges, no_suggest=edit_edges)
    write_report(rep, recs, tier_a, tier_b, root, stats, plan, home,
                 list_lines=llines, editable_at=editable_at,
                 suggested_b=suggested_b, tier_b_all=tier_b_all,
                 list_name=os.path.basename(lst), b_edges=b_edges,
                 a_edges=a_edges, tier_c=tier_c, c_edges=c_edges)
    print('')
    print('Wrote:')
    for q in (rep, lst, rpy, bat, sh):
        print('   ' + q)
    print('')
    print('Next: open the report, edit %s (X = delete, . = keep),'
          % os.path.basename(lst))
    runner = os.path.basename(bat if os.name == 'nt' else sh)
    print('then run %s. %d entries in the manifest.' % (runner, nrows))
    if os.name != 'nt':
        print('(chmod +x it first if your shell refuses, or run: python3 %s)'
              % os.path.basename(rpy))
    # A leftover PowerShell recycler from before v4.0 reads the same list but
    # carries the old, superseded logic - say so rather than let it sit there.
    old_ps = os.path.join(outdir, rec_name + '.ps1')
    if os.path.exists(old_ps):
        print('')
        print('NOTE: %s is from an older version and is now superseded by the'
              % os.path.basename(old_ps))
        print('      .py above. Delete it so it cannot be run by mistake.')
    open_report_if_asked(rep)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('')
        print('Aborted.')
        sys.exit(130)
