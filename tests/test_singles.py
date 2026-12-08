"""Unit tests for Single Player & OS 1.5 Stretcher curation + Onboarding sandbox."""

from __future__ import annotations

import math
import struct
import tempfile
import unittest
from pathlib import Path

from tonverk_manager.multisample import parse_multi_wav_info
from tonverk_manager.onboarding import create_demo_sandbox
from tonverk_manager.singles import curate_single_player_library, format_loop_filename


def _write_pcm16_wav(path: Path, sr: int, channels: int, dur_sec: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    nframes = int(sr * dur_sec)
    vals: list[int] = []
    for i in range(nframes):
        s = int(0.4 * 32767 * math.sin(2.0 * math.pi * 220.0 * i / sr))
        for _ in range(channels):
            vals.append(s)
    data = struct.pack(f"<{len(vals)}h", *vals)
    ba = channels * 2
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, channels, sr, sr * ba, ba, 16)
    dc = struct.pack("<4sI", b"data", len(data)) + data
    riff = struct.pack("<4sI4s", b"RIFF", 4 + len(fmt) + len(dc), b"WAVE")
    path.write_bytes(riff + fmt + dc)


class TestSinglePlayerCurator(unittest.TestCase):
    def test_loop_filename_formatter_extracts_bpm_and_key(self) -> None:
        fn1 = format_loop_filename(Path("dub_kit01_128_Cm/dub_kit01_stab_loop_128_Cm.wav"))
        self.assertTrue(fn1.startswith("128_Cm"))
        fn2 = format_loop_filename(Path("loops/drum_breaks/Demo_100_drum_break_groove.wav"), fallback_prefix="Brk")
        self.assertTrue(fn2.startswith("100_"))

    def test_end_to_end_single_curate_and_generic_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            lib = root / "Samples"
            ss = root / "User/Single Samples"
            backups = root / "backups"
            manifest = root / "output/singles.json"

            # Existing Basses: 1 weird 22050Hz one-shot + 1 long 20s Acid loop
            _write_pcm16_wav(ss / "2-Tonal/Basses/1-Hit/sub_pulse_01.wav", 22050, 2, 0.8)
            _write_pcm16_wav(ss / "2-Tonal/Basses/Acid Bass Loops/Acid Long.wav", 44100, 1, 20.0)

            # Arbitrary user library (triggers generic auto-discovery fallback!)
            _write_pcm16_wav(lib / "MyDrums/Deep Kick 01.wav", 44100, 2, 0.4)
            _write_pcm16_wav(lib / "MySynths/Lead_Acid_C3.wav", 44100, 1, 1.5)
            _write_pcm16_wav(lib / "MyBreaks/165_Jungle_Break_01.wav", 44100, 2, 3.0)
            _write_pcm16_wav(lib / "MyLoops/128_Cm_Dub_Stab_Loop.wav", 44100, 2, 4.0)

            plan, res = curate_single_player_library(
                source_library_root=lib,
                single_samples_dir=ss,
                backup_root=backups,
                manifest_path=manifest,
                dry_run=False,
                clean_sd=False,
            )
            self.assertEqual(res.failed_count, 0)
            self.assertEqual(res.written_count, 6)
            self.assertEqual(res.relocated_basses_loops, 1)
            self.assertFalse((ss / "2-Tonal/Basses/Acid Bass Loops").exists())

            # Verify 22050Hz Bass hit upgraded to 48kHz Mono 16-bit
            bh = parse_multi_wav_info(ss / "2-Tonal/Basses/1-Hit/sub pulse 01.wav")
            assert bh is not None
            self.assertEqual((bh.channels, bh.sample_rate, bh.bits_per_sample), (1, 48000, 16))

            # Verify 20s Acid loop sliced to ~8s in 5-Loops/3-Bass-Acid
            al = parse_multi_wav_info(ss / "5-Loops/3-Bass-Acid/Acid Long.wav")
            assert al is not None
            self.assertEqual((al.channels, al.sample_rate, al.bits_per_sample), (1, 48000, 16))
            self.assertAlmostEqual(al.total_frames / 48000.0, 8.0, delta=0.1)

            # Verify generic C3 Lead landed with C_ prefix and 24-bit 48kHz
            lead_out = ss / "2-Tonal/Leads/C_Lead Acid C3.wav"
            self.assertTrue(lead_out.is_file())
            lh = parse_multi_wav_info(lead_out)
            assert lh is not None
            self.assertEqual((lh.sample_rate, lh.bits_per_sample), (48000, 24))

    def test_demo_sandbox_generator(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = create_demo_sandbox(Path(td) / "sandbox")
            self.assertTrue(cfg_path.is_file())
            self.assertTrue((cfg_path.parent / "User/Wavetables/Demo Pack/Analog/Warm Saw.wav").is_file())


if __name__ == "__main__":
    unittest.main()
