"""Unit tests for Tonverk Sample Manager Phase 1.5 pipeline."""

from __future__ import annotations

import math
import struct
import sys
import tempfile
import tomllib
import unittest
import wave
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from tonverk_manager.audio_meta import detect_loop, inspect_wav
from tonverk_manager.classifier import DrumClassifier, GenreClassifier, SampleClassifier
from tonverk_manager.config import (
    DEFAULT_SLOTS,
    AudioAnalysisConfig,
    DrumClassificationConfig,
    DrumRule,
    GenreConfig,
    PackingConfig,
    ScanConfig,
    TonverkConfig,
)
from tonverk_manager.exporters.tonverk import TonverkExporter
from tonverk_manager.packer import DrumKitPacker
from tonverk_manager.scanner import SampleScanner
from tonverk_manager.validator import validate_eldrum_directory


def _write_pcm_wav(path: Path, samples: list[int], sr: int = 48000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))


def _make_decay_oneshot(duration_sec: float, sr: int = 48000, freq: float = 120.0) -> list[int]:
    n = int(duration_sec * sr)
    return [
        int(28000 * math.exp(-6.0 * (i / max(1, n))) * math.sin(2 * math.pi * freq * i / sr))
        for i in range(n)
    ]


def _make_rhythmic_loop(duration_sec: float, hits: int = 6, sr: int = 48000) -> list[int]:
    n = int(duration_sec * sr)
    hit_len = n // hits
    out: list[int] = []
    for i in range(n):
        pos_in_hit = (i % hit_len) / max(1, hit_len)
        env = math.exp(-10.0 * pos_in_hit)
        out.append(int(26000 * env * math.sin(2 * math.pi * 150.0 * i / sr)))
    return out


class TestGenreClassifier(unittest.TestCase):
    def setUp(self) -> None:
        self.gc = GenreClassifier(
            GenreConfig(
                exclude_folders={"sfx", "vox"},
                container_folders={"drum sample"},
                overrides={"Drum N Bass": "Drum and Bass"},
                aliases={"dub techno": "Dub Techno", "nord bd": "NORD"},
            )
        )

    def test_strip_pack_kit_vol_suffixes(self) -> None:
        self.assertEqual(self.gc.extract_genre("Dub techno Kit 1"), "Dub Techno")
        self.assertEqual(self.gc.extract_genre("Drum and Bass Pack 1"), "Drum and Bass")
        self.assertEqual(self.gc.extract_genre("Drill kit 3"), "Drill")
        self.assertEqual(self.gc.extract_genre("IDM Pack 2"), "IDM")
        self.assertEqual(self.gc.extract_genre("LoFi Hiphop Pack 1"), "LoFi Hiphop")
        self.assertEqual(self.gc.extract_genre("House Vol. 4"), "House")

    def test_override_exclude_and_container(self) -> None:
        self.assertEqual(self.gc.extract_genre("Drum N Bass"), "Drum and Bass")
        self.assertTrue(self.gc.is_excluded("SFX"))
        self.assertTrue(self.gc.is_container("Drum Sample"))


class TestDrumClassifier(unittest.TestCase):
    def setUp(self) -> None:
        self.dc = DrumClassifier(
            DrumClassificationConfig(
                check_subfolders=True,
                word_boundary=True,
                rules=(
                    DrumRule("Kick", ("kick", "bd")),
                    DrumRule("Snare", ("snare", "sd")),
                    DrumRule("Hat", ("hihat", "hat", "hh", "ch")),
                    DrumRule("Cymbal", ("cymbal", "crash", "ride")),
                    DrumRule("Tom", ("tom",)),
                ),
            )
        )

    def test_keyword_matching_and_word_boundaries(self) -> None:
        self.assertEqual(self.dc.classify_text("1-Kick"), "Kick")
        self.assertEqual(self.dc.classify_text("BD_01_Analog"), "Kick")
        self.assertEqual(self.dc.classify_text("10-Hat"), "Hat")
        self.assertEqual(self.dc.classify_text("HH02_Open"), "Hat")
        self.assertIsNone(self.dc.classify_text("16-Bass"))
        self.assertIsNone(self.dc.classify_text("SM_chord_01"))
        self.assertIsNone(self.dc.classify_text("Bottom_Sub"))


class TestPrecisionLoopDetector(unittest.TestCase):
    def test_four_signal_loop_vs_oneshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. Short decaying kick one-shot (0.4s) -> One-Shot
            kick_p = root / "1-Kick.wav"
            _write_pcm_wav(kick_p, _make_decay_oneshot(0.4))
            info_k = inspect_wav(kick_p)
            is_loop, _ = detect_loop(kick_p, stem="1-Kick", subfolders=[], drum_type="Kick", info=info_k)
            self.assertFalse(is_loop)

            # 2. Long decaying reverb crash cymbal (4.2s) -> STILL One-Shot!
            crash_p = root / "Crash_01.wav"
            _write_pcm_wav(crash_p, _make_decay_oneshot(4.2, freq=800.0))
            info_c = inspect_wav(crash_p)
            is_loop, _ = detect_loop(crash_p, stem="Crash_01", subfolders=[], drum_type="Cymbal", info=info_c)
            self.assertFalse(is_loop)

            # 3. Short 1.5s multi-peak rhythmic DnB breakbeat -> Caught as LOOP via envelope!
            loop_p = root / "1-Kick_Break_Secret.wav"
            _write_pcm_wav(loop_p, _make_rhythmic_loop(1.5, hits=6))
            info_l = inspect_wav(loop_p)
            is_loop, reason = detect_loop(
                loop_p, stem="1-Kick_Pattern", subfolders=[], drum_type="Kick", info=info_l
            )
            self.assertTrue(is_loop)
            self.assertIn("envelope:multi_peak", reason)

            # 4. Explicit folder "loops" -> Caught as LOOP via folder signal
            is_loop, reason = detect_loop(
                kick_p, stem="1-Kick", subfolders=["loops"], drum_type="Kick", info=info_k
            )
            self.assertTrue(is_loop)
            self.assertEqual(reason, "folder:loops")

            # 5. Explicit BPM tag in filename -> Caught as LOOP via BPM signal
            is_loop, reason = detect_loop(
                kick_p, stem="Kick_170bpm_01", subfolders=[], drum_type="Kick", info=info_k
            )
            self.assertTrue(is_loop)
            self.assertIn("bpm_tag", reason)


class TestEndToEndPipeline(unittest.TestCase):
    def test_pack_dedup_container_export_and_validate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Uncler M"
            out_dir = Path(tmp) / "User" / "Drum Sets"

            # Create 9 unique kicks + 1 duplicate kick across Dub techno Kit 1 & 2
            for i in range(1, 6):
                _write_pcm_wav(
                    root / "Dub techno Kit 1" / f"{i}-Kick.wav",
                    _make_decay_oneshot(0.35, freq=80.0 + i * 10),
                )
            for i in range(1, 5):
                _write_pcm_wav(
                    root / "Dub techno Kit 2" / f"{i}-Kick.wav",
                    _make_decay_oneshot(0.35, freq=140.0 + i * 10),
                )
            # Duplicate of Kit 1's 1-Kick.wav
            _write_pcm_wav(
                root / "Dub techno Kit 2" / "5-Kick.wav",
                _make_decay_oneshot(0.35, freq=90.0),
            )
            # Container folder 2nd-level expansion test
            _write_pcm_wav(
                root / "Drum Sample" / "ER-1" / "ER1-Kick.wav",
                _make_decay_oneshot(0.3, freq=110.0),
            )

            scanner = SampleScanner(ScanConfig(extensions=(".wav",)))
            entries = scanner.scan(root)
            self.assertEqual(len(entries), 11)

            classifier = SampleClassifier(
                GenreConfig(
                    container_folders={"drum sample"},
                    aliases={"dub techno": "Dub Techno"},
                ),
                DrumClassificationConfig(rules=(DrumRule("Kick", ("kick",)),)),
                AudioAnalysisConfig(filter_loops=True, deduplicate=True),
            )
            classifier.classify_all(entries)

            packer = DrumKitPacker(
                PackingConfig(slots_per_kit=8, remainder_policy="include", min_samples_for_partial=1),
                DEFAULT_SLOTS,
                deduplicate=True,
            )
            report = packer.pack(entries)
            # 1 duplicate removed from Dub Techno -> 9 unique kicks -> 2 kits (8 + 1)
            # + 1 kit for ER-1 (1 kick) = 3 kits total
            self.assertEqual(len(report.duplicate_samples), 1)
            self.assertEqual(len(report.kits), 3)
            genres = {k.genre for k in report.kits}
            self.assertEqual(genres, {"Dub Techno", "ER-1"})

            exporter = TonverkExporter(
                TonverkConfig(
                    group_output_by_genre=True,
                    path_mode="relative_to_output",
                )
            )
            results = exporter.export_all(
                report.kits, out_dir, dry_run=False, overwrite_policy="backup"
            )
            self.assertEqual(len(results), 3)

            # Verify valid TOML and ../../../Uncler M relative path (since grouped by genre!)
            dub_kit = next(r for r in results if r.kit.name == "Dub Techno Kick-01")
            parsed = tomllib.loads(dub_kit.content)
            first_sample = parsed["key-zones"][0]["velocity-layers"][0]["sample-slots"][0]["sample"]
            self.assertEqual(first_sample, "../../../Uncler M/Dub techno Kit 1/1-Kick.wav")

            # Re-export with backup policy -> creates _backup/
            results2 = exporter.export_all(
                report.kits, out_dir, dry_run=False, overwrite_policy="backup"
            )
            self.assertTrue(all(r.status == "backed_up_and_written" for r in results2))

            # Validate all .eldrum links -> 0 broken links!
            val = validate_eldrum_directory(out_dir)
            self.assertTrue(val.is_healthy)
            self.assertEqual(len(val.broken_links), 0)


if __name__ == "__main__":
    unittest.main()
