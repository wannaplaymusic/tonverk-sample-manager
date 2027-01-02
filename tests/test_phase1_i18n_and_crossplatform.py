"""Phase 1 tests: unified trilingual locales (en/zh-TW/ja), zero-config onboarding,
3-OS safe eject, and pre-write safety guardrails."""

from __future__ import annotations

import errno
import io
import os
import subprocess
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from tonverk_manager.cli import main as cli_main
from tonverk_manager.gui.strings import UI_STRINGS
from tonverk_manager.i18n import (
    SUPPORTED_LANGS,
    load_locale,
    next_lang,
    normalize_lang,
    resolve_lang,
    t,
    tr,
)
from tonverk_manager.onboarding import ensure_config_file, write_config_for_sd_root
from tonverk_manager.safety import (
    check_directory_writable,
    check_disk_space,
    format_friendly_os_error,
)
from tonverk_manager.validator import eject_volume


class TestPhase1I18nLocales(unittest.TestCase):
    def test_locales_have_exact_key_parity(self) -> None:
        """All three locale JSON files (en, zh-TW, ja) must have identical key sets and non-empty values."""
        en = load_locale("en")
        zh = load_locale("zh-TW")
        ja = load_locale("ja")

        self.assertGreater(len(en), 50)
        self.assertEqual(set(en.keys()), set(zh.keys()))
        self.assertEqual(set(en.keys()), set(ja.keys()))

        for lang, table in (("en", en), ("zh-TW", zh), ("ja", ja)):
            for k, v in table.items():
                self.assertTrue(v.strip(), f"Empty translation for {lang}.{k}")
            self.assertIn(lang, UI_STRINGS)
            self.assertEqual(set(UI_STRINGS[lang].keys()), set(en.keys()))

    def test_normalize_resolve_and_cycle_languages(self) -> None:
        self.assertEqual(normalize_lang(None), "en")
        self.assertEqual(normalize_lang("zh_TW"), "zh-TW")
        self.assertEqual(normalize_lang("ja_JP.UTF-8"), "ja")
        self.assertEqual(normalize_lang("jp"), "ja")
        self.assertEqual(normalize_lang("fr"), "en")

        self.assertEqual(next_lang("en"), "zh-TW")
        self.assertEqual(next_lang("zh-TW"), "ja")
        self.assertEqual(next_lang("ja"), "en")
        self.assertEqual(SUPPORTED_LANGS, ("en", "zh-TW", "ja"))

        self.assertEqual(tr("en", "EN", "ZH", "JA"), "EN")
        self.assertEqual(tr("zh-TW", "EN", "ZH", "JA"), "ZH")
        self.assertEqual(tr("ja", "EN", "ZH", "JA"), "JA")
        self.assertEqual(tr("ja", "EN", "ZH"), "EN")  # fallback when ja omitted

        with mock.patch.dict(os.environ, {"TONVERK_LANG": "ja"}, clear=False):
            self.assertEqual(resolve_lang(), "ja")
            self.assertEqual(resolve_lang("zh-TW"), "zh-TW")

    def test_cli_demo_supports_lang_ja(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["--lang", "ja", "demo", "--dir", str(Path(td) / "sb")])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("Dry-Run プレビューレポート", out)
            self.assertIn("USER_MANUAL.ja.md", out)


class TestPhase1ZeroConfigOnboarding(unittest.TestCase):
    def test_write_config_for_sd_root_generates_valid_toml_without_template(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_sd = root / "TONVERK SD"
            fake_sd.mkdir()
            cfg_path = root / "config.toml"

            written = write_config_for_sd_root(cfg_path, fake_sd, example_path=None)
            self.assertEqual(written, cfg_path)
            parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertTrue(parsed["paths"]["source_root"].endswith("/Samples"))
            self.assertNotIn("\\", parsed["paths"]["source_root"])

    def test_ensure_config_file_auto_detects_or_reports_not_detected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_path = root / "config.toml"
            fake_sd = root / "TONVERK"
            (fake_sd / "User").mkdir(parents=True)

            with mock.patch("tonverk_manager.onboarding.detect_tonverk_sd_card", return_value=None):
                res_path, created, status = ensure_config_file(cfg_path)
                self.assertIsNone(res_path)
                self.assertFalse(created)
                self.assertEqual(status, "not_detected")

            with mock.patch("tonverk_manager.onboarding.detect_tonverk_sd_card", return_value=fake_sd):
                res_path, created, status = ensure_config_file(cfg_path)
                self.assertEqual(res_path, cfg_path)
                self.assertTrue(created)
                self.assertEqual(status, "auto_detected")
                self.assertTrue(cfg_path.is_file())

            # Second call sees existing config
            res_path2, created2, status2 = ensure_config_file(cfg_path)
            self.assertEqual(res_path2, cfg_path)
            self.assertFalse(created2)
            self.assertEqual(status2, "existing")


class TestPhase1CrossPlatformEjectAndGuardrails(unittest.TestCase):
    def test_eject_volume_macos_windows_linux_branches(self) -> None:
        fake_ok = subprocess.CompletedProcess(args=[], returncode=0, stdout="Ejected OK", stderr="")

        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            # macOS branch
            with (
                mock.patch("tonverk_manager.validator.sys.platform", "darwin"),
                mock.patch("tonverk_manager.validator.shutil.which", return_value="/usr/sbin/diskutil"),
                mock.patch("tonverk_manager.validator.subprocess.run", return_value=fake_ok) as m_run,
            ):
                ok, msg = eject_volume(p)
                self.assertTrue(ok)
                self.assertIn("Ejected", msg)
                self.assertEqual(m_run.call_args[0][0][0], "/usr/sbin/diskutil")

            # Windows branch (simulate Path.drive == 'E:')
            fake_win_path = mock.MagicMock(spec=Path)
            fake_win_path.expanduser.return_value.resolve.return_value = fake_win_path
            fake_win_path.drive = "E:"
            fake_win_path.__str__.return_value = "E:\\"
            with (
                mock.patch("tonverk_manager.validator.sys.platform", "win32"),
                mock.patch("tonverk_manager.validator.shutil.which", return_value="powershell.exe"),
                mock.patch("tonverk_manager.validator.subprocess.run", return_value=fake_ok) as m_run,
            ):
                ok, msg = eject_volume(fake_win_path)
                self.assertTrue(ok)
                self.assertIn("E:", msg)
                self.assertIn("InvokeVerb('Eject')", m_run.call_args[0][0][-1])

            # Linux branch
            findmnt_ok = subprocess.CompletedProcess(args=[], returncode=0, stdout="/dev/sdb1\n", stderr="")
            with (
                mock.patch("tonverk_manager.validator.sys.platform", "linux"),
                mock.patch(
                    "tonverk_manager.validator.shutil.which",
                    side_effect=lambda name: f"/usr/bin/{name}",
                ),
                mock.patch(
                    "tonverk_manager.validator.subprocess.run",
                    side_effect=[findmnt_ok, fake_ok, fake_ok],
                ),
            ):
                ok, msg = eject_volume(p)
                self.assertTrue(ok)
                self.assertIn("/dev/sdb1", msg)

    def test_disk_space_and_writable_guardrails(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            ok_w, msg_w = check_directory_writable(p, lang="ja")
            self.assertTrue(ok_w)
            self.assertEqual(msg_w, "")

            ok_s, msg_s = check_disk_space(p, 1024, lang="en")
            self.assertTrue(ok_s)
            self.assertEqual(msg_s, "")

            # Simulate huge requirement exceeding available disk space
            ok_low, msg_low = check_disk_space(p, 10**18, lang="zh-TW")
            self.assertFalse(ok_low)
            self.assertIn("可用空間不足", msg_low)

    def test_friendly_os_error_formatting_all_languages(self) -> None:
        ro_err = OSError(errno.EROFS, "Read-only file system", "/Volumes/TONVERK")
        perm_err = PermissionError(errno.EACCES, "Permission denied", "/Volumes/TONVERK")
        nospc_err = OSError(errno.ENOSPC, "No space left", "/Volumes/TONVERK")

        self.assertIn("lock switch", format_friendly_os_error(ro_err, lang="en").lower())
        self.assertIn("防寫開關", format_friendly_os_error(ro_err, lang="zh-TW"))
        self.assertIn("物理ロックスイッチ", format_friendly_os_error(ro_err, lang="ja"))

        self.assertIn("Permission denied", format_friendly_os_error(perm_err, lang="en"))
        self.assertIn("空き容量", format_friendly_os_error(nospc_err, lang="ja"))
        self.assertTrue(t("ja", "err_no_space", path="/x"))

    def test_macos_volume_root_collapse_and_permission_safe_sd_detect(self) -> None:
        from tonverk_manager.onboarding import detect_tonverk_sd_card
        from tonverk_manager.validator import _resolve_macos_volume_root

        self.assertEqual(
            _resolve_macos_volume_root(Path("/Volumes/TONVERK/User/Drum Sets")),
            Path("/Volumes/TONVERK"),
        )
        self.assertEqual(
            _resolve_macos_volume_root(Path("/tmp/some/dir")),
            Path("/tmp/some/dir"),
        )

        # Simulate PermissionError when scanning /Volumes
        with (
            mock.patch("tonverk_manager.onboarding.sys.platform", "darwin"),
            mock.patch("pathlib.Path.iterdir", side_effect=PermissionError("denied")),
        ):
            self.assertIsNone(detect_tonverk_sd_card())


if __name__ == "__main__":
    unittest.main()
