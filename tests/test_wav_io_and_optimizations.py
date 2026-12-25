"""Regression & unit tests for shared wav_io, MIR autocorrelation, and dialectical audit fixes."""

from __future__ import annotations

import io
import math
import struct
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tonverk_manager import __version__
from tonverk_manager.audio_meta import _envelope_autocorr_peak, inspect_wav
from tonverk_manager.cli import main as cli_main
from tonverk_manager.multisample.fixer import (
    _rewrite_elmulti_references,
    organize_multisamples,
    rollback_multisample_moves,
)
from tonverk_manager.wav_io import (
    atomic_write_bytes,
    build_ffmpeg_resample_filter,
    clean_ascii_stem,
    decode_pcm_bytes,
    parse_wav_meta,
    resolve_unique_rel_path,
    safe_replace,
)


class TestWavIoAndOptimizations(unittest.TestCase):
    def test_version_synchronized_and_cli_version_flag(self) -> None:
        pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
        pyproject_version = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))["project"]["version"]
        self.assertEqual(__version__, pyproject_version)
        buf = io.StringIO()
        with redirect_stdout(buf):
            with self.assertRaises(SystemExit) as ctx:
                cli_main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn(__version__, buf.getvalue())

    def test_parse_wav_meta_handles_malformed_and_extensible_pcm(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # 1. Pathological WAV with zero-sized chunk loop must not hang
            bad = root / "bad.wav"
            bad.write_bytes(b"RIFF\x24\x00\x00\x00WAVE" + b"JUNK\x00\x00\x00\x00" * 5)
            self.assertIsNone(parse_wav_meta(bad))

            # 2. WAVE_FORMAT_EXTENSIBLE (65534) with PCM subformat (1) 24-bit mono
            ext_wav = root / "ext_pcm24.wav"
            n_frames = 100
            pcm_bytes = b"\x00\x00\x40" * n_frames  # positive 24-bit sample
            guid = struct.pack("<HHI8s", 1, 0, 0x00100000, b"\x80\x00\x00\xaa\x00\x38\x9b\x71")
            fmt_body = struct.pack("<HHIIHHHHI", 65534, 1, 48000, 48000 * 3, 3, 24, 22, 24, 4) + guid
            fmt_chunk = struct.pack("<4sI", b"fmt ", len(fmt_body)) + fmt_body
            data_chunk = struct.pack("<4sI", b"data", len(pcm_bytes)) + pcm_bytes
            riff = struct.pack("<4sI4s", b"RIFF", 4 + len(fmt_chunk) + len(data_chunk), b"WAVE")
            ext_wav.write_bytes(riff + fmt_chunk + data_chunk)

            meta = parse_wav_meta(ext_wav)
            assert meta is not None
            self.assertTrue(meta.is_pcm)
            self.assertFalse(meta.is_float32)
            self.assertEqual(meta.total_frames, n_frames)

            info = inspect_wav(ext_wav)
            self.assertTrue(info.is_pcm)
            self.assertEqual(info.bit_depth, 24)

            decoded = decode_pcm_bytes(pcm_bytes[:6], bits_per_sample=24, is_float=False)
            assert decoded is not None
            self.assertEqual(len(decoded), 2)
            self.assertAlmostEqual(decoded[0], 0.5, places=4)

    def test_envelope_autocorrelation_distinguishes_periodic_vs_decay(self) -> None:
        # Periodic 4-beat pattern across 32 windows
        periodic = [1.0 if i % 8 == 0 else (0.3 if i % 8 == 1 else 0.05) for i in range(32)]
        decay = [math.exp(-0.25 * i) for i in range(32)]
        self.assertGreater(_envelope_autocorr_peak(periodic), 0.5)
        self.assertLess(_envelope_autocorr_peak(decay), 0.35)

    def test_resolve_unique_rel_path_preserves_wt_suffix_and_case_insensitivity(self) -> None:
        used: set[str] = set()
        p1 = resolve_unique_rel_path("01-Analog", "Saw_wt512r.wav", used, preserve_wt_suffix=True, paren_style=True)
        p2 = resolve_unique_rel_path("01-Analog", "saw_wt512r.wav", used, preserve_wt_suffix=True, paren_style=True)
        self.assertEqual(p1, "01-Analog/Saw_wt512r.wav")
        self.assertEqual(p2, "01-Analog/saw (2)_wt512r.wav")
        self.assertEqual(clean_ascii_stem("!!!", default="Fallback"), "Fallback")

    def test_rewrite_elmulti_references_handles_quotes_and_backslashes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            em = Path(td) / "test.elmulti"
            em.write_text("version = 0\nname = 'old'\nsample = 'old.wav'\n", encoding="utf-8")
            _rewrite_elmulti_references(
                em,
                new_name=r"Joe's \1 Synth",
                new_wav_filename="Joes Synth.wav",
            )
            parsed = tomllib.loads(em.read_text(encoding="utf-8"))
            self.assertEqual(parsed["name"], r"Joe's \1 Synth")
            self.assertEqual(parsed["sample"], "Joes Synth.wav")

    def test_rollback_multisample_prunes_generic_4_instruments_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user_root = root / "User"
            ms_dir = user_root / "Multi-sampled Instruments"
            inst = ms_dir / "Warm Pad Synth"
            inst.mkdir(parents=True)
            (inst / "Warm Pad Synth.elmulti").write_text("version = 0\nname = 'Warm Pad Synth'\n", encoding="utf-8")
            manifest = root / "mig.json"

            _, ores = organize_multisamples(
                user_root, ms_dir, manifest_path=manifest, dry_run=False, clean_sd=False
            )
            self.assertEqual(ores.moved_count, 1)
            self.assertTrue((ms_dir / "4-Instruments/2-Pad-Atmos/Warm Pad Synth").is_dir())

            restored = rollback_multisample_moves(manifest)
            self.assertEqual(restored, 1)
            self.assertTrue((ms_dir / "Warm Pad Synth").is_dir())
            self.assertFalse((ms_dir / "4-Instruments").exists())

    def test_adaptive_ffmpeg_resample_filter(self) -> None:
        with patch("tonverk_manager.wav_io.ffmpeg_supports_soxr", return_value=True):
            f_soxr = build_ffmpeg_resample_filter(48000, codec="pcm_s16le")
            self.assertIn("resampler=soxr:precision=28", f_soxr)
            self.assertIn("dither_method=triangular_hp", f_soxr)
        with patch("tonverk_manager.wav_io.ffmpeg_supports_soxr", return_value=False):
            f_swr = build_ffmpeg_resample_filter(48000, codec="pcm_s24le")
            self.assertIn("filter_size=64", f_swr)
            self.assertNotIn("dither_method", f_swr)

    def test_atomic_write_and_safe_replace_retry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "nested" / "sample.bin"
            atomic_write_bytes(target, b"hello-tonverk")
            self.assertEqual(target.read_bytes(), b"hello-tonverk")

            src = root / "src.bin"
            dst = root / "dst.bin"
            src.write_bytes(b"v2")
            dst.write_bytes(b"v1")

            calls = {"n": 0}
            real_replace = __import__("os").replace

            def flaky_replace(a: Path, b: Path) -> None:
                calls["n"] += 1
                if calls["n"] < 2:
                    raise PermissionError("simulated antivirus lock")
                real_replace(a, b)

            with patch("tonverk_manager.wav_io.os.replace", side_effect=flaky_replace):
                safe_replace(src, dst, retries=3, base_delay=0.001)
            self.assertEqual(calls["n"], 2)
            self.assertEqual(dst.read_bytes(), b"v2")


if __name__ == "__main__":
    unittest.main()
