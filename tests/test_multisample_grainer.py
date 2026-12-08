"""Unit tests for Multi Player repair/organization and Grainer curation."""

from __future__ import annotations

import math
import struct
import tempfile
import tomllib
import unittest
from pathlib import Path

from tonverk_manager.grainer import CurationBucket, curate_grainer_library, sanitize_grainer_filename
from tonverk_manager.multisample import (
    audit_multisamples,
    classify_multisample,
    compute_true_float32_peak,
    fix_multisamples,
    organize_multisamples,
    parse_multi_wav_info,
    rollback_multisample_moves,
    sanitize_ascii_instrument_name,
)


def _write_extensible_float32_stereo(path: Path, frames: int, peak: float = 0.5) -> None:
    """Write a Tonverk Auto-Sampler-identical WAVE_FORMAT_EXTENSIBLE 32-bit float stereo 48kHz WAV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    vals: list[float] = []
    for i in range(frames):
        s = peak * math.sin(2.0 * math.pi * 440.0 * i / 48000.0)
        vals.append(s)
        vals.append(s * 0.9)
    data = struct.pack(f"<{len(vals)}f", *vals)
    # 40-byte WAVE_FORMAT_EXTENSIBLE fmt chunk (subformat GUID = IEEE_FLOAT = 3)
    guid = struct.pack("<HHI8s", 3, 0, 0x00100000, b"\x80\x00\x00\xaa\x00\x38\x9b\x71")
    fmt_body = struct.pack("<HHIIHHHHHI", 65534, 2, 48000, 48000 * 8, 8, 32, 22, 32, 3, 0)[:24]
    # Exact 40 bytes: 16 standard + 2 cbSize(22) + 2 validBits(32) + 4 chMask(3) + 16 GUID
    fmt_body = struct.pack("<HHIIHHHHI", 65534, 2, 48000, 48000 * 8, 8, 32, 22, 32, 3) + guid
    fmt_chunk = struct.pack("<4sI", b"fmt ", len(fmt_body)) + fmt_body
    data_chunk = struct.pack("<4sI", b"data", len(data)) + data
    riff = struct.pack("<4sI4s", b"RIFF", 4 + len(fmt_chunk) + len(data_chunk), b"WAVE")
    path.write_bytes(riff + fmt_chunk + data_chunk)


def _write_elmulti(path: Path, name: str, wav_name: str, total_frames: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"# ELEKTRON MULTI-SAMPLE MAPPING FORMAT\n"
        f"version = 0\n"
        f"name = '{name}'\n\n"
        f"[[key-zones]]\n"
        f"pitch = 48\n"
        f"key-center = 48.0\n\n"
        f"[[key-zones.velocity-layers]]\n"
        f"velocity = 0.9960785\n"
        f"strategy = 'Forward'\n\n"
        f"[[key-zones.velocity-layers.sample-slots]]\n"
        f"sample = '{wav_name}'\n"
        f"trim-start = 0\n"
        f"trim-end = {total_frames - 10}\n",
        encoding="utf-8",
    )


class TestMultisampleAndGrainer(unittest.TestCase):
    def test_sanitizer_and_scheme_a_classifier(self) -> None:
        self.assertEqual(sanitize_ascii_instrument_name("DN MUTE GUITAR EA\u030a"), "DN MUTE GUITAR EA")
        self.assertEqual(sanitize_ascii_instrument_name("DN NES 50% SM"), "DN NES 50PCT SM")
        self.assertEqual(classify_multisample("DN BASS 1 DK").target_parent, "1-Digitone/1-Bass")
        self.assertEqual(classify_multisample("DN EPIANO VGS JM").target_parent, "1-Digitone/2-Keys-Bell")
        self.assertEqual(classify_multisample("DN RESOPAD JM").target_parent, "1-Digitone/3-Pad-Atmos")
        self.assertEqual(classify_multisample("DN PLUCKY EA").target_parent, "1-Digitone/4-Lead-Pluck")
        self.assertEqual(classify_multisample("MF AEONIUM").target_parent, "2-MiniFreak/4-Presets A-M")
        self.assertEqual(classify_multisample("MF TYLECODON").target_parent, "2-MiniFreak/5-Presets N-Z")
        self.assertEqual(classify_multisample("ST JAVA").target_parent, "3-Syntakt")
        self.assertEqual(classify_multisample("HANDY FIXTURE").target_parent, "4-Custom-Auto")
        self.assertEqual(classify_multisample("Warm Pad Synth").target_parent, "4-Instruments/2-Pad-Atmos")
        self.assertTrue(sanitize_ascii_instrument_name("日本語シンセ").startswith("Multi_"))
        self.assertEqual(sanitize_grainer_filename("My_Cool-Pad (100%)!"), "My Cool Pad 100.wav")

    def test_multisample_fix_ref_lock_organize_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user_root = root / "User"
            ms_dir = user_root / "Multi-sampled Instruments"
            backup_root = root / "backups"
            fix_manifest = root / "output/fix.json"
            mig_manifest = root / "output/mig.json"

            # 1. NFD/NFC broken EÅ instrument (unreferenced)
            nfd_name = "DN PLUCKY EA\u030a"
            nfc_name = "DN PLUCKY E\u00c5"
            d1 = ms_dir / nfd_name
            _write_extensible_float32_stereo(d1 / f"{nfd_name}.wav", 4000, peak=0.7)
            _write_elmulti(d1 / f"{nfd_name}.elmulti", nfc_name, f"{nfc_name}.wav", 4000)

            # 2. Clipped + special char unreferenced instrument
            d2 = ms_dir / "DN NES 50% SM"
            _write_extensible_float32_stereo(d2 / "DN NES 50% SM.wav", 4000, peak=2.5)
            _write_elmulti(d2 / "DN NES 50% SM.elmulti", "DN NES 50% SM", "DN NES 50% SM.wav", 4000)
            orig_size_d2 = (d2 / "DN NES 50% SM.wav").stat().st_size

            # 3. Clipped BUT Ref-Locked instrument (must NOT be modified or moved!)
            d3 = ms_dir / "DN ORG BASS SM"
            _write_extensible_float32_stereo(d3 / "DN ORG BASS SM.wav", 4000, peak=2.2)
            _write_elmulti(d3 / "DN ORG BASS SM.elmulti", "DN ORG BASS SM", "DN ORG BASS SM.wav", 4000)

            proj = user_root / "Projects/DUB 01/009484.sst"
            proj.parent.mkdir(parents=True, exist_ok=True)
            proj.write_bytes(b"Multi-sampled Instruments/DN ORG BASS SM/DN ORG BASS SM.elmulti")

            # Phase 1 fix
            _, fres = fix_multisamples(
                user_root,
                ms_dir,
                backup_root=backup_root,
                manifest_path=fix_manifest,
                dry_run=False,
                clean_sd=False,
            )
            self.assertEqual(fres.renamed_count, 2)
            self.assertEqual(fres.peak_fixed_count, 1)
            self.assertEqual(fres.skipped_ref_locked_clip, ["DN ORG BASS SM"])

            # Verify EÅ fixed to pure ASCII EA & TOML parses cleanly
            fixed1 = ms_dir / "DN PLUCKY EA"
            self.assertTrue((fixed1 / "DN PLUCKY EA.wav").is_file())
            t1 = tomllib.loads((fixed1 / "DN PLUCKY EA.elmulti").read_text(encoding="utf-8"))
            self.assertEqual(t1["name"], "DN PLUCKY EA")
            self.assertEqual(t1["key-zones"][0]["velocity-layers"][0]["sample-slots"][0]["sample"], "DN PLUCKY EA.wav")

            # Verify 50% renamed AND rescaled losslessly with exact same byte size & peak <= 0.892
            fixed2_wav = ms_dir / "DN NES 50PCT SM" / "DN NES 50PCT SM.wav"
            self.assertTrue(fixed2_wav.is_file())
            self.assertEqual(fixed2_wav.stat().st_size, orig_size_d2)
            winfo2 = parse_multi_wav_info(fixed2_wav)
            assert winfo2 is not None
            self.assertAlmostEqual(compute_true_float32_peak(fixed2_wav, winfo2), 10.0 ** (-1.0 / 20.0), places=3)

            # Verify Ref-Locked instrument untouched (still peak ~2.2)
            winfo3 = parse_multi_wav_info(d3 / "DN ORG BASS SM.wav")
            assert winfo3 is not None
            self.assertGreater(compute_true_float32_peak(d3 / "DN ORG BASS SM.wav", winfo3), 2.0)

            # Phase 2 organize
            _, ores = organize_multisamples(
                user_root,
                ms_dir,
                manifest_path=mig_manifest,
                dry_run=False,
                clean_sd=False,
            )
            self.assertEqual(ores.moved_count, 2)
            self.assertEqual(ores.ref_locked_kept, ["DN ORG BASS SM"])
            self.assertTrue((ms_dir / "DN ORG BASS SM" / "DN ORG BASS SM.elmulti").is_file())
            self.assertTrue((ms_dir / "1-Digitone/4-Lead-Pluck/DN PLUCKY EA/DN PLUCKY EA.elmulti").is_file())

            # Verify rollback restores flat paths
            restored = rollback_multisample_moves(mig_manifest)
            self.assertEqual(restored, 2)
            self.assertTrue((ms_dir / "DN PLUCKY EA/DN PLUCKY EA.elmulti").is_file())

    def test_grainer_curate_read_only_source(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user_root = root / "User"
            lib_root = root / "Samples"
            ss_dir = user_root / "Single Samples"
            manifest = root / "output/grainer.json"

            src = lib_root / "AMBIENCE" / "Warm Rain_01.wav"
            _write_extensible_float32_stereo(src, 48000 * 3, peak=0.4)
            orig_bytes = src.read_bytes()

            buckets = (
                CurationBucket(
                    target_rel_dir="3-Textures/1-Ambience",
                    source_root_key="library",
                    source_subfolders=("AMBIENCE",),
                    quota=0,
                    min_sec=1.0,
                ),
            )
            plan, res = curate_grainer_library(
                user_root=user_root,
                source_library_root=lib_root,
                single_samples_dir=ss_dir,
                manifest_path=manifest,
                dry_run=False,
                clean_sd=False,
                buckets=buckets,
            )
            self.assertEqual(len(plan.selected), 1)
            self.assertEqual(res.written_count, 1)
            self.assertEqual(res.failed_count, 0)
            # Source MUST remain completely untouched (read-only invariant)
            self.assertEqual(src.read_bytes(), orig_bytes)
            out_wav = ss_dir / "3-Textures/1-Ambience/Warm Rain 01.wav"
            self.assertTrue(out_wav.is_file())
            hdr = parse_multi_wav_info(out_wav)
            assert hdr is not None
            self.assertEqual(hdr.sample_rate, 48000)

    def test_grainer_generic_fallback_on_foreign_library(self) -> None:
        """Ensure users without author-specific folder names still get smart DSP curation."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            user_root = root / "User"
            lib_root = root / "MyGermanLibrary"
            ss_dir = user_root / "Single Samples"
            manifest = root / "output/grainer_generic.json"

            _write_extensible_float32_stereo(lib_root / "MyCustomPads/Lush Pad 01.wav", 48000 * 4, peak=0.5)
            _write_extensible_float32_stereo(lib_root / "BerlinField/Subway Texture.wav", 48000 * 4, peak=0.4)

            plan, _ = curate_grainer_library(
                user_root=user_root,
                source_library_root=lib_root,
                single_samples_dir=ss_dir,
                manifest_path=manifest,
                dry_run=True,
                clean_sd=False,
            )
            self.assertEqual(len(plan.selected), 2)
            targets = {c.target_rel_dir for c in plan.selected}
            self.assertIn("2-Tonal/Pads", targets)
            self.assertIn("3-Textures/2-Found Sounds", targets)


if __name__ == "__main__":
    unittest.main()
