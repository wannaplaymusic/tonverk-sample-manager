"""Unit tests for the Elektron Tonverk Wavefinder wavetables module."""

from __future__ import annotations

import math
import struct
import tempfile
import unittest
from pathlib import Path

from tonverk_manager.wavetables import (
    audit_wavetables,
    classify_wavetable,
    inspect_wavetable,
    normalize_wavetable,
    organize_wavetables,
    parse_wav_header,
    rollback_wavetables,
    sanitize_wavetable_name,
    select_decimated_frame_indices,
)


def _write_test_wav(
    path: Path,
    samples: list[float],
    *,
    sample_rate: int = 44100,
    channels: int = 1,
    bits: int = 32,
    audio_fmt: int = 3,
    clm_text: str | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if audio_fmt == 3 and bits == 32:
        data_bytes = struct.pack(f"<{len(samples)}f", *samples)
        block_align = channels * 4
    elif audio_fmt == 1 and bits == 16:
        ints = [max(-32768, min(32767, int(round(s * 32767)))) for s in samples]
        data_bytes = struct.pack(f"<{len(ints)}h", *ints)
        block_align = channels * 2
    else:
        raise ValueError("Unsupported test format")

    fmt_chunk = struct.pack(
        "<4sIHHIIHH",
        b"fmt ",
        16,
        audio_fmt,
        channels,
        sample_rate,
        sample_rate * block_align,
        block_align,
        bits,
    )
    extra = b""
    if clm_text is not None:
        raw = clm_text.encode("latin1")
        pad = b"\x00" if len(raw) % 2 == 1 else b""
        extra = struct.pack("<4sI", b"clm ", len(raw)) + raw + pad

    data_chunk = struct.pack("<4sI", b"data", len(data_bytes)) + data_bytes
    riff_size = 4 + len(fmt_chunk) + len(extra) + len(data_chunk)
    riff = struct.pack("<4sI4s", b"RIFF", riff_size, b"WAVE")
    path.write_bytes(riff + fmt_chunk + extra + data_chunk)


def _make_sine_frames(num_frames: int, frame_size: int, dc_bias: float = 0.0) -> list[float]:
    out: list[float] = []
    for fr in range(num_frames):
        harm = 1 + (fr % 3)
        amp = 0.5 + 0.001 * fr
        for i in range(frame_size):
            out.append(dc_bias + amp * math.sin(2.0 * math.pi * harm * i / frame_size))
    return out


class TestWavetablesPipeline(unittest.TestCase):
    def test_decimation_preserves_endpoints_without_averaging(self) -> None:
        idx = select_decimated_frame_indices(256, 64)
        self.assertEqual(len(idx), 64)
        self.assertEqual(idx[0], 0)
        self.assertEqual(idx[-1], 255)
        self.assertEqual(idx, sorted(set(idx)))

        idx_short = select_decimated_frame_indices(16, 64)
        self.assertEqual(idx_short, list(range(16)))

    def test_normalize_no_src_48khz_dc_offset_and_clm_strip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "in.wav"
            dst = root / "out.wav"
            samples = _make_sine_frames(256, 2048, dc_bias=0.25)
            _write_test_wav(
                src,
                samples,
                sample_rate=44100,
                bits=32,
                audio_fmt=3,
                clm_text="<!>2048 00000000 wavetable",
            )

            res = normalize_wavetable(src, dst, frame_size=2048, max_frames=64)
            self.assertEqual(res.src_frames, 256)
            self.assertEqual(res.dst_frames, 64)

            hdr = parse_wav_header(dst)
            assert hdr is not None
            self.assertEqual(hdr.audio_fmt, 3)
            self.assertEqual(hdr.channels, 1)
            self.assertEqual(hdr.sample_rate, 48000)
            self.assertEqual(hdr.bits_per_sample, 32)
            # Exact 64 * 2048 samples — proves zero SRC resampling!
            self.assertEqual(hdr.total_samples, 64 * 2048)
            # Pure RIFF/fmt/data — clm chunk stripped
            self.assertEqual(hdr.chunks, ())
            self.assertIsNone(hdr.clm_text)

            # Verify DC offset was removed per frame
            with dst.open("rb") as f:
                f.seek(hdr.data_offset)
                out_vals = struct.unpack(f"<{hdr.total_samples}f", f.read(hdr.data_size))
            frame0_mean = sum(out_vals[:2048]) / 2048
            self.assertAlmostEqual(frame0_mean, 0.0, places=5)

    def test_shapeshifter_raw_missing_suffix_and_sanitizer(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            raw_p = root / "Intellijel Shapeshifter Wavetables/Raw/Chrp10.wav"
            _write_test_wav(
                raw_p,
                _make_sine_frames(8, 512),
                sample_rate=44100,
                bits=16,
                audio_fmt=1,
            )
            info = inspect_wavetable(
                raw_p, "Intellijel Shapeshifter Wavetables/Raw/Chrp10.wav"
            )
            self.assertEqual(info.tier, "missing_suffix")
            self.assertEqual(info.detected_frame_size, 512)
            self.assertEqual(info.frame_count, 8)
            self.assertTrue(info.is_raw_stepped)

            dec = classify_wavetable(info)
            self.assertEqual(dec.target_folder, "10-Raw-512/2-Digital-FX")
            self.assertEqual(dec.clean_filename, "Chirp10_wt512r.wav")

        self.assertEqual(
            sanitize_wavetable_name(
                "ESW Analog - Moog Square 01 ",
                source_tag="ESW",
                frame_size=2048,
                is_raw_stepped=False,
            ),
            "Moog Square 01.wav",
        )
        self.assertEqual(
            sanitize_wavetable_name(
                "ESW Digitial - Sqaure Pluse 80's",
                source_tag="ESW",
                frame_size=2048,
                is_raw_stepped=False,
            ),
            "Square Pulse 80s.wav",
        )
        self.assertEqual(
            sanitize_wavetable_name(
                "LFO1",
                source_tag="SS",
                frame_size=2048,
                is_raw_stepped=False,
            ),
            "LFO01_SS.wav",
        )

    def test_end_to_end_organize_ref_lock_dedup_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user_root = root / "User"
            wt_dir = user_root / "Wavetables"
            backup_root = root / "backups"
            manifest = root / "output/manifest.json"

            # 1. Valid ESW Analog (will be Ref-Locked by Project DUB 01)
            analog_file = wt_dir / "Echo Sound Works Core Tables/Analog/ESW Analog - Moog Saw.wav"
            _write_test_wav(analog_file, _make_sine_frames(2, 2048), clm_text="<!>2048 0000")

            # 2. Valid ESW FM + exact PCM duplicate with different clm chunk
            fm_samples = _make_sine_frames(128, 2048)
            fm1 = wt_dir / "Echo Sound Works Core Tables/FM/ESW FM - Bell A.wav"
            fm2 = wt_dir / "Echo Sound Works Core Tables/FM/ESW FM - Bell B.wav"
            _write_test_wav(fm1, fm_samples, clm_text="<!>2048 0000")
            _write_test_wav(fm2, fm_samples, clm_text="<!>2048 4000")

            # 3. Shapeshifter Raw (8x512 missing suffix)
            raw_ss = wt_dir / "Intellijel Shapeshifter Wavetables/Raw/LFO1.wav"
            _write_test_wav(raw_ss, _make_sine_frames(8, 512), bits=16, audio_fmt=1)

            # 4. Non-wavetable stereo Single Sample (must be filtered out)
            ss_file = user_root / "Single Samples/BassHit.wav"
            _write_test_wav(ss_file, [0.1] * 10000, channels=2, bits=16, audio_fmt=1)

            # 5. Simulated Tonverk project referencing Echo Sound Works Core Tables/Analog/
            proj = user_root / "Projects/DUB 01/009484.sst"
            proj.parent.mkdir(parents=True, exist_ok=True)
            proj.write_bytes(b"\x00\x01Echo Sound Works Core Tables\xff/Analog/ESW Analog\x00")

            # Audit default mode (scans ONLY wavetables_dir — Single Samples safely untouched!)
            rep_scoped = audit_wavetables(user_root, wt_dir)
            self.assertEqual(rep_scoped.total_audio_scanned, 4)
            self.assertEqual(rep_scoped.total_valid_wavetables, 4)

            # Audit opt-in entire User mode (scans Single Samples too, rejects non-wavetable stereo)
            rep = audit_wavetables(user_root, wt_dir, scan_entire_user=True)
            self.assertEqual(rep.total_audio_scanned, 5)
            self.assertEqual(rep.total_valid_wavetables, 4)
            self.assertEqual(len(rep.unique_planned), 3)
            self.assertEqual(len(rep.duplicates_skipped), 1)
            self.assertIn("Echo Sound Works Core Tables/Analog", rep.ref_audit.protected_rel_dirs)

            # Execute organize
            _, res = organize_wavetables(
                user_root,
                wt_dir,
                backup_root=backup_root,
                manifest_path=manifest,
                dry_run=False,
                normalize=True,
                clean_sd=False,
            )
            self.assertEqual(res.written_count, 3)
            self.assertEqual(res.skipped_duplicates, 1)
            # Ref-Locked Analog directory MUST still exist!
            self.assertTrue(analog_file.is_file())
            # Unprotected FM and Shapeshifter legacy dirs MUST be cleaned up!
            self.assertFalse((wt_dir / "Echo Sound Works Core Tables/FM").exists())
            self.assertFalse((wt_dir / "Intellijel Shapeshifter Wavetables").exists())
            # New organized files MUST exist with proper suffixes & 64-frame normalization!
            self.assertTrue((wt_dir / "00-User").is_dir())
            self.assertTrue((wt_dir / "01-Analog/Moog Saw.wav").is_file())
            fm_out = wt_dir / "03-FM-Metallic/Bell A.wav"
            self.assertTrue(fm_out.is_file())
            self.assertEqual(parse_wav_header(fm_out).total_samples, 64 * 2048)
            raw_out = wt_dir / "10-Raw-512/4-Utility-LFO/LFO01_wt512r.wav"
            self.assertTrue(raw_out.is_file())
            self.assertEqual(parse_wav_header(raw_out).total_samples, 8 * 512)

            # Verify rollback restores exact original state
            removed, restored = rollback_wavetables(manifest)
            self.assertEqual(removed, 3)
            self.assertEqual(restored, 4)
            self.assertTrue(fm2.is_file())
            self.assertTrue(raw_ss.is_file())
            self.assertFalse((wt_dir / "01-Analog").exists())


if __name__ == "__main__":
    unittest.main()
