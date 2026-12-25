"""First-time user onboarding: `init`, `doctor`, and zero-dependency `demo` sandbox."""

from __future__ import annotations

import math
import shutil
import string
import struct
import sys
from pathlib import Path

from . import __version__
from .config import load_config
from .wav_io import ffmpeg_supports_soxr


def detect_tonverk_sd_card() -> Path | None:
    """Attempt cross-platform auto-detection of a mounted Elektron Tonverk SD card."""
    candidates: list[Path] = []
    if sys.platform == "darwin":
        vols = Path("/Volumes")
        if vols.is_dir():
            candidates.extend(sorted(p for p in vols.iterdir() if p.is_dir()))
    elif sys.platform == "win32":
        for letter in string.ascii_uppercase[2:]:
            drive = Path(f"{letter}:/")
            if drive.is_dir():
                candidates.append(drive)
    else:
        for base in (Path("/media"), Path("/mnt"), Path("/run/media")):
            if not base.is_dir():
                continue
            for p in sorted(base.iterdir()):
                if p.is_dir():
                    candidates.append(p)
                    for sub in sorted(p.iterdir()):
                        if sub.is_dir():
                            candidates.append(sub)

    for cand in candidates:
        if cand.name.upper() == "TONVERK" and (cand / "User").is_dir():
            return cand
    for cand in candidates:
        if (cand / "User").is_dir() and (cand / "Elektron").is_dir():
            return cand
    return None


def run_init(config_path: Path, example_path: Path, *, force: bool = False) -> int:
    """Create `config.toml` from `config.example.toml`, auto-filling detected Tonverk SD path."""
    if config_path.is_file() and not force:
        print(f"[init] {config_path} already exists. Use `--force` to overwrite.")
        return 0
    if not example_path.is_file():
        print(f"[init] Template not found: {example_path}", file=sys.stderr)
        return 1

    text = example_path.read_text(encoding="utf-8")
    detected = detect_tonverk_sd_card()
    if detected is not None:
        sd_posix = detected.as_posix().rstrip("/")
        text = text.replace("/Volumes/TONVERK", sd_posix)
        print(f"[init] Detected Tonverk SD card at: {detected}")
    else:
        print("[init] No mounted Tonverk SD card detected (using template paths — edit config.toml later).")

    config_path.write_text(text, encoding="utf-8")
    print(f"[init] Created: {config_path}")
    print("\nNext steps (3-step quick start):")
    print("  1. python3 run.py doctor          # Check Python, config, SD card, and optional tools")
    print("  2. python3 run.py preview         # Read-only dry-run preview (touches nothing)")
    print("  3. python3 run.py multi-audit     # Read-only health check of Multi Player instruments")
    return 0


def run_doctor(config_path: Path) -> int:
    """Run an environment & configuration health check with actionable fix hints."""
    print("=" * 72)
    print(f"Tonverk Sample Manager v{__version__} — Environment Doctor")
    print("=" * 72)

    py_ok = sys.version_info >= (3, 11)
    print(f"  {'✅' if py_ok else '❌'} Python       : {sys.version.split()[0]} (requires >= 3.11)")

    cfg_ok = config_path.is_file()
    if cfg_ok:
        print(f"  ✅ Config       : {config_path}")
    else:
        print(f"  ❌ Config       : Missing ({config_path}) -> run `python3 run.py init`")

    ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path:
        soxr_label = "libsoxr VHQ enabled" if ffmpeg_supports_soxr(ffmpeg_path) else "swr high-tap fallback"
        print(f"  ✅ ffmpeg       : {ffmpeg_path} ({soxr_label}; ready for grainer-curate & single-curate)")
    else:
        print(
            "  ⚠️  ffmpeg       : Not found (optional; needed for grainer-curate & single-curate)\n"
            "                    Install: macOS `brew install ffmpeg` | Win `winget install Gyan.FFmpeg` | Linux `sudo apt install ffmpeg`"
        )

    try:
        import PySide6  # type: ignore[import-not-found]  # noqa: F401

        print("  ✅ PySide6 GUI  : Installed (launch with `python3 app.py`)")
    except ModuleNotFoundError:
        print("  ⚠️  PySide6 GUI  : Not installed (optional; CLI needs zero deps. Install: `pip install PySide6`)")

    if sys.platform == "darwin":
        dc = shutil.which("dot_clean")
        print(f"  {'✅' if dc else '⚠️ '} dot_clean    : {dc or 'Not found (fallback unlink will be used)'}")
    else:
        print(f"  ✅ OS Platform  : {sys.platform} (native AppleDouble cleanup fallback enabled)")

    if cfg_ok:
        try:
            cfg = load_config(config_path)
            checks = [
                ("Drum source_root", cfg.paths.source_root),
                ("User root", cfg.wavetables.user_root),
                ("Wavetables dir", cfg.wavetables.wavetables_dir),
                ("Multi-sampled dir", cfg.multisample.multi_dir),
                ("Single Samples dir", cfg.grainer.single_samples_dir),
            ]
            print("-" * 72)
            for label, path in checks:
                exists = path.is_dir()
                icon = "✅" if exists else "⚠️ "
                status = "Found" if exists else "Not found (is SD card mounted?)"
                print(f"  {icon} {label:<18}: {path} [{status}]")
        except Exception as exc:
            print(f"  ❌ Config parse : {exc}")
            return 1

    detected = detect_tonverk_sd_card()
    if detected:
        print("-" * 72)
        print(f"  💾 Mounted SD   : {detected}")
    print("=" * 72)
    return 0 if py_ok else 1


def _write_demo_pcm16(path: Path, sr: int, ch: int, dur: float, freq: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(sr * dur)
    vals: list[int] = []
    for i in range(n):
        env = max(0.0, 1.0 - (i / max(1, n)))
        s = int(0.6 * 32767 * env * math.sin(2.0 * math.pi * freq * i / sr))
        for _ in range(ch):
            vals.append(s)
    data = struct.pack(f"<{len(vals)}h", *vals)
    ba = ch * 2
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, ch, sr, sr * ba, ba, 16)
    dc = struct.pack("<4sI", b"data", len(data)) + data
    riff = struct.pack("<4sI4s", b"RIFF", 4 + len(fmt) + len(dc), b"WAVE")
    path.write_bytes(riff + fmt + dc)


def _write_demo_wavetable_f32(path: Path, frames: int, frame_size: int, sr: int = 44100) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    vals: list[float] = []
    for fr in range(frames):
        harm = 1 + (fr % 4)
        for i in range(frame_size):
            vals.append(0.7 * math.sin(2.0 * math.pi * harm * i / frame_size))
    data = struct.pack(f"<{len(vals)}f", *vals)
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 3, 1, sr, sr * 4, 4, 32)
    clm = b"<!>2048 00000000 demo"
    clm_pad = b"\x00" if len(clm) % 2 == 1 else b""
    clm_chunk = struct.pack("<4sI", b"clm ", len(clm)) + clm + clm_pad
    dc = struct.pack("<4sI", b"data", len(data)) + data
    riff = struct.pack("<4sI4s", b"RIFF", 4 + len(fmt) + len(clm_chunk) + len(dc), b"WAVE")
    path.write_bytes(riff + fmt + clm_chunk + dc)


def create_demo_sandbox(sandbox_dir: Path) -> Path:
    """Create a tiny zero-dependency virtual Tonverk SD card in `sandbox_dir` for safe testing."""
    root = sandbox_dir.expanduser().resolve()
    samples = root / "Samples"
    user = root / "User"
    (user / "Drum Sets").mkdir(parents=True, exist_ok=True)
    (user / "Single Samples").mkdir(parents=True, exist_ok=True)
    (user / "Projects").mkdir(parents=True, exist_ok=True)

    # 1. Synthetic Drum Hits + 1 Loop
    for idx in range(1, 5):
        _write_demo_pcm16(samples / "Dub Techno Pack 1" / f"Kick_0{idx}.wav", 48000, 1, 0.35, 55.0 + idx * 5)
        _write_demo_pcm16(samples / "Dub Techno Pack 1" / f"Snare_0{idx}.wav", 48000, 1, 0.25, 220.0 + idx * 15)
    _write_demo_pcm16(samples / "Dub Techno Pack 1" / "128bpm_Full_Loop.wav", 48000, 2, 3.75, 110.0)

    # 2. Synthetic 256-frame Serum-style Wavetable (needs 64-frame decimation + 48kHz header)
    _write_demo_wavetable_f32(user / "Wavetables/Demo Pack/Analog/Warm Saw.wav", frames=256, frame_size=2048)

    # 3. Synthetic Multi Player instrument with NFD/NFC mismatch to demonstrate `multi-audit`
    nfd_name = "Synth Pluck EA\u030a"
    nfc_name = "Synth Pluck E\u00c5"
    ms_dir = user / "Multi-sampled Instruments" / nfd_name
    _write_demo_pcm16(ms_dir / f"{nfd_name}.wav", 48000, 2, 0.5, 440.0)
    (ms_dir / f"{nfd_name}.elmulti").write_text(
        f"# ELEKTRON MULTI-SAMPLE MAPPING FORMAT\n"
        f"version = 0\n"
        f"name = '{nfc_name}'\n\n"
        f"[[key-zones]]\n"
        f"pitch = 60\n"
        f"key-center = 60.0\n\n"
        f"[[key-zones.velocity-layers]]\n"
        f"velocity = 1.0\n"
        f"strategy = 'Forward'\n\n"
        f"[[key-zones.velocity-layers.sample-slots]]\n"
        f"sample = '{nfc_name}.wav'\n"
        f"trim-start = 0\n"
        f"trim-end = 20000\n",
        encoding="utf-8",
    )

    # 4. Write sandbox_config.toml pointing strictly inside sandbox_dir
    cfg_path = root / "sandbox_config.toml"
    cfg_path.write_text(
        f"[paths]\n"
        f"source_root = '{samples.as_posix()}'\n"
        f"output_dir = '{(user / 'Drum Sets').as_posix()}'\n"
        f"catalog_file = '{(root / 'catalog.json').as_posix()}'\n\n"
        f"[audio]\nfilter_loops = true\ndeduplicate = true\n\n"
        f"[[drum_classification.rules]]\ncategory = 'Kick'\nkeywords = ['kick', 'bd']\n"
        f"[[drum_classification.rules]]\ncategory = 'Snare'\nkeywords = ['snare', 'sd']\n\n"
        f"[wavetables]\n"
        f"user_root = '{user.as_posix()}'\n"
        f"wavetables_dir = '{(user / 'Wavetables').as_posix()}'\n"
        f"backup_root = '{(root / 'backups').as_posix()}'\n"
        f"manifest_file = '{(root / 'wt_manifest.json').as_posix()}'\n\n"
        f"[multisample]\n"
        f"user_root = '{user.as_posix()}'\n"
        f"multi_dir = '{(user / 'Multi-sampled Instruments').as_posix()}'\n"
        f"backup_root = '{(root / 'backups').as_posix()}'\n"
        f"fix_manifest_file = '{(root / 'ms_fix.json').as_posix()}'\n"
        f"migration_manifest_file = '{(root / 'ms_mig.json').as_posix()}'\n\n"
        f"[grainer]\n"
        f"user_root = '{user.as_posix()}'\n"
        f"source_library_root = '{samples.as_posix()}'\n"
        f"single_samples_dir = '{(user / 'Single Samples').as_posix()}'\n"
        f"manifest_file = '{(root / 'grainer_manifest.json').as_posix()}'\n\n"
        f"[singles]\n"
        f"source_library_root = '{samples.as_posix()}'\n"
        f"single_samples_dir = '{(user / 'Single Samples').as_posix()}'\n"
        f"backup_root = '{(root / 'backups').as_posix()}'\n"
        f"manifest_file = '{(root / 'singles_manifest.json').as_posix()}'\n",
        encoding="utf-8",
    )
    return cfg_path
