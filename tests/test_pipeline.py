"""Unit tests for Tonverk Sample Manager Phase 1.5 pipeline."""

from __future__ import annotations

import math
import struct
import tempfile
import tomllib
import unittest
import wave
from pathlib import Path

from tonverk_manager.audio_meta import WavInfo, analyze_oneshot_features, detect_loop, inspect_wav
from tonverk_manager.classifier import DrumClassifier, GenreClassifier, SampleClassifier
from tonverk_manager.cli import main as cli_main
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
from tonverk_manager.packer import DrumKitPacker, GradientKitPacker
from tonverk_manager.scanner import SampleScanner
from tonverk_manager.validator import (
    clean_sd_ghost_files,
    scan_sd_ghost_files,
    validate_eldrum_directory,
)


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
            root = Path(tmp) / "Samples"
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

            # Verify valid TOML and ../../../Samples relative path (since grouped by genre!)
            dub_kit = next(r for r in results if r.kit.name == "Dub Techno Kick-01")
            parsed = tomllib.loads(dub_kit.content)
            first_sample = parsed["key-zones"][0]["velocity-layers"][0]["sample-slots"][0]["sample"]
            self.assertEqual(first_sample, "../../../Samples/Dub techno Kit 1/1-Kick.wav")

            # Re-export with backup policy -> creates _backup/
            results2 = exporter.export_all(
                report.kits, out_dir, dry_run=False, overwrite_policy="backup"
            )
            self.assertTrue(all(r.status == "backed_up_and_written" for r in results2))

            # Validate all .eldrum links -> 0 broken links!
            val = validate_eldrum_directory(out_dir)
            self.assertTrue(val.is_healthy)
            self.assertEqual(len(val.broken_links), 0)


class TestFullCardGhostCleaner(unittest.TestCase):
    def _build_fake_sd(self, sd_root: Path) -> None:
        # Legitimate Tonverk files & folders (must NEVER be removed)
        (sd_root / ".system").mkdir(parents=True)
        (sd_root / ".system" / "active_project").write_text("MyTrack\n", encoding="utf-8")
        (sd_root / "Tonverk-OS-1.5.0.swu").write_bytes(b"firmware")
        (sd_root / "User" / "Drum Sets").mkdir(parents=True)
        (sd_root / "User" / "Drum Sets" / "Kit.eldrum").write_text("version = 0\n", encoding="utf-8")
        (sd_root / "Elektron" / "Tonverk Factory Library").mkdir(parents=True)
        (sd_root / "Elektron" / "Tonverk Factory Library" / "Saw.wav").write_bytes(b"RIFF")
        (sd_root / "Samples" / "Synths").mkdir(parents=True)
        (sd_root / "Samples" / "Synths" / "Pad.wav").write_bytes(b"RIFF")

        # Root-level macOS volume metadata folders (must be skipped untouched)
        (sd_root / ".Spotlight-V100").mkdir()
        (sd_root / ".Spotlight-V100" / "._meta").write_bytes(b"meta")
        (sd_root / ".Trashes").mkdir()
        (sd_root / ".Trashes" / ".DS_Store").write_bytes(b"trash")

        # Ghost files across root, Elektron, User, Samples, and __MACOSX
        (sd_root / "._Tonverk-OS-1.5.0.swu").write_bytes(b"\x00" * 4096)
        (sd_root / "Elektron" / ".DS_Store").write_bytes(b"ds")
        (sd_root / "Elektron" / "Tonverk Factory Library" / "._Saw.wav").write_bytes(b"\x00" * 4096)
        (sd_root / "Samples" / "Synths" / "._Pad.wav").write_bytes(b"\x00" * 4096)
        (sd_root / "Samples" / "Synths" / ".DS_Store").write_bytes(b"ds")
        (sd_root / "Samples" / "__MACOSX").mkdir()
        (sd_root / "Samples" / "__MACOSX" / "._Pad.wav").write_bytes(b"\x00" * 4096)

    def test_scan_dry_run_and_full_clean_preserves_tonverk_system(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sd = Path(tmp) / "TONVERK"
            self._build_fake_sd(sd)

            # Dry-run must detect everything and delete nothing
            dry = clean_sd_ghost_files(sd, dry_run=True)
            self.assertEqual(len(dry.before.appledouble_files), 3)
            self.assertEqual(len(dry.before.ds_store_files), 2)
            self.assertEqual(len(dry.before.macosx_dirs), 1)
            self.assertFalse(dry.verified_clean)
            self.assertTrue((sd / "._Tonverk-OS-1.5.0.swu").exists())
            self.assertTrue((sd / "Samples" / "__MACOSX").is_dir())

            # Full clean must remove all ghosts and verify 0 remaining
            res = clean_sd_ghost_files(sd, dry_run=False, verify=True)
            self.assertTrue(res.verified_clean)
            self.assertEqual(res.removed_appledouble, 3)
            self.assertEqual(res.removed_ds_store, 2)
            self.assertEqual(res.removed_macosx_dirs, 1)
            self.assertEqual(res.errors, [])

            # Re-scan confirms clean
            after = scan_sd_ghost_files(sd)
            self.assertTrue(after.is_clean)

            # Tonverk system files, normal audio/firmware, and root macOS metadata dirs remain intact
            self.assertTrue((sd / ".system" / "active_project").is_file())
            self.assertTrue((sd / "Tonverk-OS-1.5.0.swu").is_file())
            self.assertTrue((sd / "User" / "Drum Sets" / "Kit.eldrum").is_file())
            self.assertTrue((sd / "Elektron" / "Tonverk Factory Library" / "Saw.wav").is_file())
            self.assertTrue((sd / "Samples" / "Synths" / "Pad.wav").is_file())
            self.assertTrue((sd / ".Spotlight-V100" / "._meta").is_file())
            self.assertTrue((sd / ".Trashes" / ".DS_Store").is_file())

    def test_cli_clean_sd_root_dry_run_and_keep_ds_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sd = Path(tmp) / "TONVERK"
            self._build_fake_sd(sd)

            # CLI --root --dry-run works even without config.toml
            rc = cli_main(["clean-sd", "--root", str(sd), "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertTrue((sd / "._Tonverk-OS-1.5.0.swu").exists())

            # CLI --root --keep-ds-store cleans ._* & __MACOSX while preserving .DS_Store
            rc = cli_main(["clean-sd", "--root", str(sd), "--keep-ds-store"])
            self.assertEqual(rc, 0)
            self.assertFalse((sd / "._Tonverk-OS-1.5.0.swu").exists())
            self.assertFalse((sd / "Samples" / "__MACOSX").exists())
            self.assertTrue((sd / "Elektron" / ".DS_Store").is_file())
            self.assertTrue((sd / ".system" / "active_project").is_file())

            # CLI --root cleans remaining .DS_Store too
            rc = cli_main(["clean-sd", "--root", str(sd)])
            self.assertEqual(rc, 0)
            self.assertFalse((sd / "Elektron" / ".DS_Store").exists())
            self.assertFalse((sd / "Samples" / "Synths" / ".DS_Store").exists())


class TestGradientSetsAndStrayFixes(unittest.TestCase):
    def test_effective_decay_immune_to_trailing_silence_and_brightness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Short 80ms hat padded with 1.0s of silence (total 1.08s)
            short_padded = _make_decay_oneshot(0.08, freq=6000.0) + [0] * 48000
            p_short = root / "CH_01.wav"
            _write_pcm_wav(p_short, short_padded)

            # True 0.7s open hat (shorter raw file than padded CH, but longer effective decay!)
            long_open = _make_decay_oneshot(0.70, freq=6000.0)
            p_open = root / "OH_01.wav"
            _write_pcm_wav(p_open, long_open)

            # Dark 120Hz kick vs Bright 4500Hz hat
            p_dark = root / "Kick_Dark.wav"
            _write_pcm_wav(p_dark, _make_decay_oneshot(0.25, freq=120.0))

            f_short = analyze_oneshot_features(p_short, inspect_wav(p_short), stem="CH_01", drum_type="Hat")
            f_open = analyze_oneshot_features(p_open, inspect_wav(p_open), stem="OH_01", drum_type="Hat")
            f_dark = analyze_oneshot_features(p_dark, inspect_wav(p_dark), stem="Kick_Dark", drum_type="Kick")

            self.assertIsNotNone(f_short.effective_decay_sec)
            self.assertIsNotNone(f_open.effective_decay_sec)
            assert f_short.effective_decay_sec is not None and f_open.effective_decay_sec is not None
            self.assertLess(f_short.effective_decay_sec, f_open.effective_decay_sec)
            self.assertEqual(f_short.hat_openness_hint, -1)
            self.assertEqual(f_open.hat_openness_hint, 1)

            assert f_dark.brightness_hz is not None and f_open.brightness_hz is not None
            self.assertLess(f_dark.brightness_hz, f_open.brightness_hz)

    def test_smpl_loop_rescues_decaying_oneshot_but_blocks_rhythmic_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_hit = root / "DNB_HIHAT_13.wav"
            _write_pcm_wav(p_hit, _make_decay_oneshot(1.5, freq=5000.0))
            base = inspect_wav(p_hit)
            fake_smpl_hit = WavInfo(**{**base.__dict__, "has_smpl_loop": True})
            is_loop, _ = detect_loop(
                p_hit, stem="DNB_HIHAT_13", subfolders=[], drum_type="Hat", info=fake_smpl_hit
            )
            self.assertFalse(is_loop)

            p_loop = root / "DNB_BREAK.wav"
            _write_pcm_wav(p_loop, _make_rhythmic_loop(1.5, hits=6))
            base_l = inspect_wav(p_loop)
            fake_smpl_loop = WavInfo(**{**base_l.__dict__, "has_smpl_loop": True})
            is_loop2, reason2 = detect_loop(
                p_loop, stem="DNB_RHYTHM_X", subfolders=[], drum_type="Hat", info=fake_smpl_loop
            )
            self.assertTrue(is_loop2)
            self.assertIn("smpl_loop", reason2)

    def test_subpath_genre_rerouting_for_generic_containers(self) -> None:
        from tonverk_manager.models import SampleEntry

        gc = GenreClassifier(
            GenreConfig(
                container_folders={"drum sample"},
                reroute_generic_genres={"kits", "individual hits", "shaker", "drum"},
                subpath_genre_rules={
                    "Funk": ("funky", "funk"),
                    "House": ("house",),
                    "Trap": ("trappy", "trap"),
                },
            )
        )
        e_funk = SampleEntry(
            abs_path=Path("/tmp/a.wav"),
            rel_path="Drum Sample/Kits/DMX/04. Funky Color/CH DMX.wav",
            top_folder="Drum Sample",
            subfolders=["Kits", "DMX", "04. Funky Color"],
            filename="CH DMX.wav",
            stem="CH DMX",
            extension=".wav",
            size_bytes=100,
        )
        e_metal = SampleEntry(
            abs_path=Path("/tmp/b.wav"),
            rel_path="Drum Sample/Individual Hits/02. Snare Drum/SD Modular Tight Metal.wav",
            top_folder="Drum Sample",
            subfolders=["Individual Hits", "02. Snare Drum"],
            filename="SD Modular Tight Metal.wav",
            stem="SD Modular Tight Metal",
            extension=".wav",
            size_bytes=100,
        )
        self.assertEqual(gc.extract_genre_for_entry(e_funk), "Funk")
        self.assertEqual(gc.extract_genre_for_entry(e_metal), "Individual Hits")

    def test_gradient_packer_stratified_dual_axis_and_partial(self) -> None:
        from tonverk_manager.models import SampleEntry

        entries = [
            SampleEntry(
                abs_path=Path(f"/tmp/hat_{i}.wav"),
                rel_path=f"Techno Pack/Hat_{i:02d}.wav",
                top_folder="Techno Pack",
                subfolders=[],
                filename=f"Hat_{i:02d}.wav",
                stem=f"Hat_{i:02d}",
                extension=".wav",
                size_bytes=100,
                genre="Techno",
                drum_type="Hat",
                effective_decay_sec=0.05 * (i + 1),
                brightness_hz=1000.0 * (15 - i),  # Opposite order to decay!
                content_hash=f"h{i}",
            )
            for i in range(15)
        ]

        packer = GradientKitPacker(
            PackingConfig(
                mode="gradient",
                slots_per_kit=8,
                remainder_policy="include",
                min_samples_for_partial=1,
                gradient_axes=("decay", "bright"),
            ),
            DEFAULT_SLOTS,
            deduplicate=True,
        )
        report = packer.pack(entries)
        # 15 samples -> 2 kits (8 + 7) per axis * 2 axes = 4 kits
        self.assertEqual(len(report.kits), 4)
        decay_kits = [k for k in report.kits if "-Decay-" in k.name]
        bright_kits = [k for k in report.kits if "-Bright-" in k.name]
        self.assertEqual(len(decay_kits), 2)
        self.assertEqual(len(bright_kits), 2)
        self.assertEqual([k.sample_count for k in decay_kits], [8, 7])

        # Every Decay kit must be strictly ascending in decay and span short -> long
        for k in decay_kits:
            vals = [s.sample.effective_decay_sec for s in k.slots]
            self.assertEqual(vals, sorted(vals))
            assert vals[0] is not None and vals[-1] is not None
            self.assertLessEqual(vals[0], 0.16)
            self.assertGreaterEqual(vals[-1], 0.65)

        # Every Bright kit must be strictly ascending in brightness (dark -> bright)
        for k in bright_kits:
            vals = [s.sample.brightness_hz for s in k.slots]
            self.assertEqual(vals, sorted(vals))
            assert vals[0] is not None and vals[-1] is not None
            self.assertLessEqual(vals[0], 3000.0)
            self.assertGreaterEqual(vals[-1], 13000.0)


if __name__ == "__main__":
    unittest.main()
