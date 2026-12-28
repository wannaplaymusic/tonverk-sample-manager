"""Comprehensive regression & hardening tests for v0.3.0 audit fixes and new features."""

from __future__ import annotations

import io
import json
import math
import struct
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tonverk_manager.audio_meta import inspect_wav
from tonverk_manager.cli import main as cli_main
from tonverk_manager.config import load_config
from tonverk_manager.grainer import CurationBucket, curate_grainer_library
from tonverk_manager.gui.audio import SampleAuditionPlayer
from tonverk_manager.gui.strings import UI_STRINGS
from tonverk_manager.multisample import (
    audit_multisamples,
    classify_multisample,
    fix_multisamples,
)
from tonverk_manager.onboarding import create_demo_sandbox, run_doctor, run_init
from tonverk_manager.profiles import load_profiles_from_dir
from tonverk_manager.singles import curate_single_player_library, rollback_single_player_curation
from tonverk_manager.wavetables import (
    audit_wavetables,
    classify_wavetable,
    inspect_wavetable,
    normalize_wavetable,
)


def _write_pcm16_wav(path: Path, sr: int, channels: int, samples: list[int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = struct.pack(f"<{len(samples)}h", *samples)
    ba = channels * 2
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, channels, sr, sr * ba, ba, 16)
    dc = struct.pack("<4sI", b"data", len(data)) + data
    riff = struct.pack("<4sI4s", b"RIFF", 4 + len(fmt) + len(dc), b"WAVE")
    path.write_bytes(riff + fmt + dc)


def _write_extensible_mono_f32(path: Path, samples: list[float], sr: int = 44100) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = struct.pack(f"<{len(samples)}f", *samples)
    guid = struct.pack("<HHI8s", 3, 0, 0x00100000, b"\x80\x00\x00\xaa\x00\x38\x9b\x71")
    fmt_body = struct.pack("<HHIIHHHHI", 65534, 1, sr, sr * 4, 4, 32, 22, 32, 4) + guid
    fmt_chunk = struct.pack("<4sI", b"fmt ", len(fmt_body)) + fmt_body
    data_chunk = struct.pack("<4sI", b"data", len(data)) + data
    riff = struct.pack("<4sI4s", b"RIFF", 4 + len(fmt_chunk) + len(data_chunk), b"WAVE")
    path.write_bytes(riff + fmt_chunk + data_chunk)


class TestV030Hardening(unittest.TestCase):
    def test_multi_wav_elmulti_rename_preserves_all_zones(self) -> None:
        """P0-2: elmconv/SFZ multi-WAV .elmulti instruments must rename each WAV accurately without clobbering."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user = root / "User"
            ms_dir = user / "Multi-sampled Instruments"
            inst_nfd = "Lead 50% EA\u030a"
            inst_nfc = "Lead 50% E\u00c5"
            idir = ms_dir / inst_nfd

            w1_nfd = "Zone_C3_EA\u030a.wav"
            w2_nfd = "Zone_C4_50%.wav"
            w1_nfc = "Zone_C3_E\u00c5.wav"
            _write_pcm16_wav(idir / w1_nfd, 48000, 1, [1000] * 1000)
            _write_pcm16_wav(idir / w2_nfd, 48000, 1, [2000] * 1000)
            (idir / f"{inst_nfd}.elmulti").write_text(
                f"version = 0\nname = '{inst_nfc}'\n\n"
                f"[[key-zones]]\npitch = 60\nkey-center = 60.0\n"
                f"[[key-zones.velocity-layers]]\nvelocity = 1.0\nstrategy = 'Forward'\n"
                f"[[key-zones.velocity-layers.sample-slots]]\nsample = '{w1_nfc}'\n\n"
                f"[[key-zones]]\npitch = 72\nkey-center = 72.0\n"
                f"[[key-zones.velocity-layers]]\nvelocity = 1.0\nstrategy = 'Forward'\n"
                f"[[key-zones.velocity-layers.sample-slots]]\nsample = '{w2_nfd}'\n",
                encoding="utf-8",
            )

            _, fres = fix_multisamples(
                user,
                ms_dir,
                backup_root=root / "backups",
                manifest_path=root / "fix.json",
                dry_run=False,
                clean_sd=False,
            )
            self.assertEqual(fres.renamed_count, 1)

            fixed_dir = ms_dir / "Lead 50PCT EA"
            self.assertTrue(fixed_dir.is_dir())
            self.assertTrue((fixed_dir / "Zone_C3_EA.wav").is_file())
            self.assertTrue((fixed_dir / "Zone_C4_50PCT.wav").is_file())

            parsed = tomllib.loads((fixed_dir / "Lead 50PCT EA.elmulti").read_text(encoding="utf-8"))
            s0 = parsed["key-zones"][0]["velocity-layers"][0]["sample-slots"][0]["sample"]
            s1 = parsed["key-zones"][1]["velocity-layers"][0]["sample-slots"][0]["sample"]
            self.assertEqual(s0, "Zone_C3_EA.wav")
            self.assertEqual(s1, "Zone_C4_50PCT.wav")

            # Re-auditing must report 0 broken links / 0 NFD mismatches
            rep = audit_multisamples(user, ms_dir)
            self.assertEqual(len(rep.nfc_nfd_broken), 0)
            self.assertEqual(rep.instruments[0].issues, [])

    def test_directory_rename_collision_allocates_unique_sibling(self) -> None:
        """P0-3: Distinct colliding target dir must never crash or leave __tmp_rename_* behind."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user = root / "User"
            ms_dir = user / "Multi-sampled Instruments"

            # Existing clean dir already occupies `Synth 50PCT`
            d_clean = ms_dir / "Synth 50PCT"
            _write_pcm16_wav(d_clean / "Synth 50PCT.wav", 48000, 1, [500] * 500)
            (d_clean / "Synth 50PCT.elmulti").write_text(
                "version = 0\nname = 'Synth 50PCT'\n[[key-zones]]\npitch = 60\n"
                "[[key-zones.velocity-layers]]\nvelocity = 1.0\n"
                "[[key-zones.velocity-layers.sample-slots]]\nsample = 'Synth 50PCT.wav'\n",
                encoding="utf-8",
            )

            # Dirty sibling `Synth 50%` sanitizes to the same name `Synth 50PCT`
            d_dirty = ms_dir / "Synth 50%"
            _write_pcm16_wav(d_dirty / "Synth 50%.wav", 48000, 1, [900] * 500)
            (d_dirty / "Synth 50%.elmulti").write_text(
                "version = 0\nname = 'Synth 50%'\n[[key-zones]]\npitch = 60\n"
                "[[key-zones.velocity-layers]]\nvelocity = 1.0\n"
                "[[key-zones.velocity-layers.sample-slots]]\nsample = 'Synth 50%.wav'\n",
                encoding="utf-8",
            )

            _, fres = fix_multisamples(
                user,
                ms_dir,
                backup_root=root / "backups",
                manifest_path=root / "fix.json",
                dry_run=False,
                clean_sd=False,
            )
            self.assertEqual(fres.renamed_count, 1)
            self.assertTrue((ms_dir / "Synth 50PCT").is_dir())
            self.assertTrue((ms_dir / "Synth 50PCT (2)").is_dir())
            self.assertFalse(any("__tmp_rename_" in p.name for p in ms_dir.iterdir()))

    def test_ref_lock_precision_and_ram_ranking(self) -> None:
        """P1-4 & P2-4: Sibling instruments sharing 12-char prefix don't false-lock; RAM ranking accurate."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user = root / "User"
            ms_dir = user / "Multi-sampled Instruments"

            for name, n_samples in (("DN AMBIENT 1", 1000), ("DN AMBIENT 2", 50000)):
                d = ms_dir / name
                _write_pcm16_wav(d / f"{name}.wav", 48000, 1, [100] * n_samples)
                (d / f"{name}.elmulti").write_text(
                    f"version = 0\nname = '{name}'\n[[key-zones]]\npitch = 60\n"
                    f"[[key-zones.velocity-layers]]\nvelocity = 1.0\n"
                    f"[[key-zones.velocity-layers.sample-slots]]\nsample = '{name}.wav'\n",
                    encoding="utf-8",
                )

            proj = user / "Projects/Live01/001.sst"
            proj.parent.mkdir(parents=True, exist_ok=True)
            proj.write_bytes(b"Multi-sampled Instruments/DN AMBIENT 1/DN AMBIENT 1.elmulti")

            rep = audit_multisamples(user, ms_dir)
            self.assertIn("DN AMBIENT 1", rep.ref_locked_names)
            self.assertNotIn("DN AMBIENT 2", rep.ref_locked_names)
            top = rep.top_ram_instruments(2)
            self.assertEqual(top[0].name, "DN AMBIENT 2")
            self.assertGreater(rep.total_ram_bytes, 100000)

    def test_wavetable_extensible_float32_and_scoped_scan(self) -> None:
        """P0-5 & P1-1: Accept WAVE_FORMAT_EXTENSIBLE mono wavetables & ignore mono hits in Single Samples by default."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user = root / "User"
            wt_dir = user / "Wavetables"
            ext_wt = wt_dir / "Custom/Ext Saw.wav"
            samples = [0.6 * math.sin(2.0 * math.pi * i / 2048) for i in range(4 * 2048)]
            _write_extensible_mono_f32(ext_wt, samples, sr=44100)

            # Mono hit in Single Samples that happens to be 4*2048 samples long
            ss_hit = user / "Single Samples/MonoKick.wav"
            _write_extensible_mono_f32(ss_hit, samples, sr=48000)

            info = inspect_wavetable(ext_wt, "Custom/Ext Saw.wav")
            self.assertEqual(info.tier, "native")
            self.assertEqual(info.frame_count, 4)

            out_wt = root / "norm.wav"
            nres = normalize_wavetable(ext_wt, out_wt, frame_size=2048)
            self.assertEqual(nres.dst_frames, 4)
            self.assertEqual(nres.sample_rate, 48000)

            # Scoped default audit must ONLY see ext_wt (NOT ss_hit)
            rep = audit_wavetables(user, wt_dir)
            self.assertEqual(rep.total_valid_wavetables, 1)
            self.assertEqual(rep.unique_planned[0].info.rel_path, "Custom/Ext Saw.wav")

    def test_true_sha256_distinguishes_same_head_different_tail(self) -> None:
        """P1-3: Files with identical first 64 KB but different tails must produce distinct SHA-256 hashes."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            head = [1000] * 40000  # 80 KB > 64 KB
            p1 = root / "a.wav"
            p2 = root / "b.wav"
            _write_pcm16_wav(p1, 48000, 1, head + [111] * 2000)
            _write_pcm16_wav(p2, 48000, 1, head + [999] * 2000)
            h1 = inspect_wav(p1).content_hash
            h2 = inspect_wav(p2).content_hash
            self.assertEqual(len(h1), 24)
            self.assertNotEqual(h1, h2)

    def test_config_default_path_mode_matches_example(self) -> None:
        """P1-5: Minimal config.toml omitting path_mode must default to relative_to_output."""
        with tempfile.TemporaryDirectory() as td:
            cfg_p = Path(td) / "config.toml"
            cfg_p.write_text("[paths]\nsource_root = '.'\noutput_dir = './out'\n", encoding="utf-8")
            cfg = load_config(cfg_p)
            self.assertEqual(cfg.tonverk.path_mode, "relative_to_output")

    def test_single_rollback_and_grainer_incremental_dedup(self) -> None:
        """P1-7: single-rollback restores Basses & removes curated files; grainer skips existing WAVs."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user = root / "User"
            lib = root / "Samples"
            ss = user / "Single Samples"

            # Seed Basses hit + loop + library hit
            _write_pcm16_wav(ss / "2-Tonal/Basses/1-Hit/OrigBass.wav", 44100, 1, [3000] * 20000)
            _write_pcm16_wav(ss / "2-Tonal/Basses/4-Loops/OrigLoop.wav", 44100, 1, [3000] * 88200)
            _write_pcm16_wav(lib / "Drums/Kick_01.wav", 44100, 1, [4000] * 12000)
            manifest = root / "singles.json"

            _, sres = curate_single_player_library(
                source_library_root=lib,
                single_samples_dir=ss,
                backup_root=root / "backups",
                manifest_path=manifest,
                dry_run=False,
                clean_sd=False,
            )
            self.assertEqual(sres.failed_count, 0)
            self.assertFalse((ss / "2-Tonal/Basses/4-Loops").exists())

            removed, restored = rollback_single_player_curation(manifest, dry_run=False)
            self.assertGreaterEqual(removed, 2)
            self.assertEqual(restored, 2)
            self.assertTrue((ss / "2-Tonal/Basses/4-Loops/OrigLoop.wav").is_file())
            self.assertFalse((ss / "1-Drum hits/1-Kick-808/Kick 01.wav").exists())

            # Grainer incremental dedup
            amb = lib / "AMBIENCE" / "DronePad.wav"
            _write_pcm16_wav(amb, 48000, 2, [4000] * (48000 * 4))
            buckets = (
                CurationBucket(
                    target_rel_dir="3-Textures/1-Ambience",
                    source_root_key="library",
                    source_subfolders=("AMBIENCE",),
                    quota=0,
                    min_sec=1.0,
                ),
            )
            p1, r1 = curate_grainer_library(
                user_root=user,
                source_library_root=lib,
                single_samples_dir=ss,
                manifest_path=root / "grainer.json",
                dry_run=False,
                clean_sd=False,
                buckets=buckets,
            )
            self.assertEqual(r1.written_count, 1)
            # Second dry-run sees existing file and allocates non-clobbering or skips duplicate
            p2, _ = curate_grainer_library(
                user_root=user,
                source_library_root=lib,
                single_samples_dir=ss,
                manifest_path=root / "grainer.json",
                dry_run=True,
                clean_sd=False,
                buckets=buckets,
            )
            if p2.selected:
                # Re-encoded hash differs from raw PCM, so unique filename (2) must prevent clobber!
                self.assertNotEqual(p2.selected[0].clean_filename, p1.selected[0].clean_filename)

    def test_external_toml_profiles_loader(self) -> None:
        """P2-3: Custom profiles/*.toml rules override generic classification while ignoring example_*.toml."""
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            (pdir / "example_ignored.toml").write_text(
                "[profile]\nname='Ignored'\n[[multisamples.rules]]\ntarget_parent='9-Bad'\nkeywords=['hydra']\n",
                encoding="utf-8",
            )
            (pdir / "custom_synths.toml").write_text(
                "[profile]\nname='My Hardware'\n"
                "[[wavetables.rules]]\ntarget_folder='01-Analog'\nkeywords=['ob6']\nreason='OB-6 profile'\n"
                "[[multisamples.rules]]\ntarget_parent='4-Instruments/2-Pad-Atmos'\nsource_synth='Hydrasynth'\n"
                "keywords=['hydra ']\nreason='Hydra profile'\n",
                encoding="utf-8",
            )
            loaded = load_profiles_from_dir(pdir)
            self.assertEqual(len(loaded.source_files), 1)
            ms_dec = classify_multisample("Hydra Cosmic Pad", profiles=loaded)
            self.assertEqual(ms_dec.source_synth, "Hydrasynth")
            self.assertEqual(ms_dec.target_parent, "4-Instruments/2-Pad-Atmos")

            wt_file = pdir / "OB6_Sweep.wav"
            _write_extensible_mono_f32(wt_file, [0.5 * math.sin(2.0 * math.pi * i / 2048) for i in range(4096)])
            wt_info = inspect_wavetable(wt_file, "OB6_Sweep.wav")
            wt_dec = classify_wavetable(wt_info, profiles=loaded)
            self.assertEqual(wt_dec.target_folder, "01-Analog")
            self.assertEqual(wt_dec.reason, "OB-6 profile")

    def test_cli_json_inspect_genres_and_onboarding(self) -> None:
        """Verify --json outputs, inspect-genres container expansion, init/doctor, and GUI i18n parity."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sandbox = root / "sb"
            cfg_path = create_demo_sandbox(sandbox)

            # Add container folder to test inspect-genres expansion
            (sandbox / "Samples/Drum Sample/ER-1").mkdir(parents=True)
            cfg_txt = cfg_path.read_text(encoding="utf-8") + "\n[genre]\ncontainer_folders = ['Drum Sample']\n"
            cfg_path.write_text(cfg_txt, encoding="utf-8")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["inspect-genres", "-c", str(cfg_path)])
            self.assertEqual(rc, 0)
            self.assertIn("Drum Sample/ER-1", buf.getvalue())

            for cmd in (
                ["multi-audit", "-c", str(cfg_path), "--json"],
                ["wt-audit", "-c", str(cfg_path), "--json"],
                ["clean-sd", "--root", str(sandbox), "--dry-run", "--json"],
                ["validate", "-c", str(cfg_path), "--json"],
            ):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cli_main(cmd)
                self.assertEqual(rc, 0, f"Command failed: {cmd}")
                parsed = json.loads(buf.getvalue())
                self.assertIsInstance(parsed, dict)

            # Onboarding init & doctor
            init_cfg = root / "new_config.toml"
            example_cfg = Path(__file__).resolve().parents[1] / "config.example.toml"
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(run_init(init_cfg, example_cfg), 0)
                self.assertEqual(run_doctor(cfg_path), 0)
            self.assertTrue(init_cfg.is_file())

            # GUI strings parity & audio player safety
            self.assertEqual(set(UI_STRINGS["en"].keys()), set(UI_STRINGS["zh-TW"].keys()))
            player = SampleAuditionPlayer()
            self.assertFalse(player.play(root / "nonexistent.wav"))
            player.stop()


if __name__ == "__main__":
    unittest.main()
