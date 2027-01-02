"""Phase 2 integration tests: bundled FFmpeg discovery, zero-dependency Local Web Workbench
HTTP API, CSRF & audio path-traversal security, and Release packager dry-run."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from tonverk_manager.ffmpeg_bin import describe_ffmpeg_source, find_ffmpeg
from tonverk_manager.web import create_web_server


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    token: str | None = None,
) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers: dict[str, str] = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["X-Tonverk-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        with err:
            return err.code, json.loads(err.read().decode("utf-8"))


class TestPhase2BundledFfmpeg(unittest.TestCase):
    def test_find_ffmpeg_priority_explicit_env_and_meipass(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"

            fake_meipass = root / "meipass"
            bundled = fake_meipass / "bin" / exe_name
            bundled.parent.mkdir(parents=True)
            bundled.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            bundled.chmod(bundled.stat().st_mode | stat.S_IXUSR)

            with (
                mock.patch.object(sys, "_MEIPASS", str(fake_meipass), create=True),
                mock.patch.dict(os.environ, {}, clear=False),
            ):
                os.environ.pop("TONVERK_FFMPEG", None)
                found = find_ffmpeg()
                self.assertEqual(found, str(bundled))
                self.assertEqual(describe_ffmpeg_source(found), "bundled")

            custom = root / f"custom_{exe_name}"
            custom.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            custom.chmod(custom.stat().st_mode | stat.S_IXUSR)
            with mock.patch.dict(os.environ, {"TONVERK_FFMPEG": str(custom)}, clear=False):
                self.assertEqual(find_ffmpeg(), str(custom.resolve()))


class TestPhase2LocalWebWorkbench(unittest.TestCase):
    def test_end_to_end_web_api_security_and_demo_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "config.toml"
            server, state, base_url = create_web_server(cfg_path, port=0, lang="en")
            t_srv = threading.Thread(target=server.serve_forever, daemon=True)
            t_srv.start()
            try:
                # 1. HTML index serves offline page with injected token
                with urllib.request.urlopen(base_url, timeout=10) as resp:
                    html = resp.read().decode("utf-8")
                    self.assertEqual(resp.status, 200)
                    self.assertIn(state.csrf_token, html)
                    self.assertIn("TONVERK SAMPLE MANAGER", html)

                # 2. Status endpoint exposes all 3 locales & FFmpeg info
                code, status_data = _http_json(f"{base_url}api/status")
                self.assertEqual(code, 200)
                self.assertTrue(status_data["ok"])
                self.assertEqual(set(status_data["locales"].keys()), {"en", "zh-TW", "ja"})
                self.assertIn("ffmpeg", status_data)

                # 3. Security: POST without CSRF token must return 403
                code_no_tok, err_no_tok = _http_json(
                    f"{base_url}api/onboarding/demo", method="POST", body={}
                )
                self.assertEqual(code_no_tok, 403)
                self.assertFalse(err_no_tok["ok"])

                # 4. Security: Audio endpoint must block arbitrary files outside library roots
                try:
                    urllib.request.urlopen(
                        f"{base_url}api/audio?path={urllib.parse.quote('/etc/passwd')}",
                        timeout=10,
                    )
                    self.fail("Expected 403 for /etc/passwd")
                except urllib.error.HTTPError as err:
                    with err:
                        self.assertEqual(err.code, 403)

                # 5. Onboarding: Launch Demo Sandbox via API
                code, demo_res = _http_json(
                    f"{base_url}api/onboarding/demo",
                    method="POST",
                    body={},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertTrue(demo_res["ok"])
                self.assertTrue(Path(demo_res["config_path"]).is_file())

                # 6. Drums preview + audio streaming of a real WAV slot
                code, prev = _http_json(
                    f"{base_url}api/drums/preview",
                    method="POST",
                    body={},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertGreaterEqual(prev["kits_count"], 1)
                first_wav = prev["kits"][0]["slots"][0]["abs_path"]
                with urllib.request.urlopen(
                    f"{base_url}api/audio?path={urllib.parse.quote(first_wav)}",
                    timeout=10,
                ) as wav_resp:
                    self.assertEqual(wav_resp.status, 200)
                    self.assertEqual(wav_resp.headers.get("Content-Type"), "audio/wav")
                    wav_bytes = wav_resp.read()
                    self.assertTrue(wav_bytes.startswith(b"RIFF"))

                # 7. Drums build + validate
                code, bld = _http_json(
                    f"{base_url}api/drums/build",
                    method="POST",
                    body={"dry_run": False, "save_catalog": True},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertGreaterEqual(bld["written"], 1)

                code, val = _http_json(
                    f"{base_url}api/drums/validate",
                    method="POST",
                    body={},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertTrue(val["is_healthy"])

                # 7b. GradientKitPacker mode & axes via Web API
                code, g_prev = _http_json(
                    f"{base_url}api/drums/preview",
                    method="POST",
                    body={"mode": "gradient", "axes": "decay,bright"},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertEqual(g_prev["mode"], "gradient")
                self.assertEqual(g_prev["axes"], ["decay", "bright"])
                self.assertGreaterEqual(g_prev["kits_count"], 1)

                code, g_bld = _http_json(
                    f"{base_url}api/drums/build",
                    method="POST",
                    body={"mode": "gradient", "axes": "decay", "dry_run": False},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertEqual(g_bld["mode"], "gradient")
                self.assertGreaterEqual(g_bld["written"], 1)

                code, g_val = _http_json(
                    f"{base_url}api/drums/validate",
                    method="POST",
                    body={"mode": "gradient"},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertTrue(g_val["is_healthy"])

                # 8. Wavefinder audit/dry-run, Multi Player audit/dry-run, Grainer/Singles dry-run & Clean-SD
                code, wt = _http_json(
                    f"{base_url}api/wavetables/audit", method="POST", body={}, token=state.csrf_token
                )
                self.assertEqual(code, 200)
                self.assertGreaterEqual(wt["total_valid_wavetables"], 1)

                code, wt_dry = _http_json(
                    f"{base_url}api/wavetables/organize",
                    method="POST",
                    body={"dry_run": True},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertTrue(wt_dry["dry_run"])

                code, ms = _http_json(
                    f"{base_url}api/multisample/audit", method="POST", body={}, token=state.csrf_token
                )
                self.assertEqual(code, 200)
                self.assertGreaterEqual(ms["nfc_nfd_broken_count"], 1)

                code, ms_fix = _http_json(
                    f"{base_url}api/multisample/fix",
                    method="POST",
                    body={"dry_run": True},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertTrue(ms_fix["dry_run"])

                code, ms_org = _http_json(
                    f"{base_url}api/multisample/organize",
                    method="POST",
                    body={"dry_run": True},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertTrue(ms_org["dry_run"])

                code, gr_dry = _http_json(
                    f"{base_url}api/grainer/curate",
                    method="POST",
                    body={"dry_run": True},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertTrue(gr_dry["dry_run"])

                code, sg_dry = _http_json(
                    f"{base_url}api/singles/curate",
                    method="POST",
                    body={"dry_run": True},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertTrue(sg_dry["dry_run"])

                code, cl = _http_json(
                    f"{base_url}api/clean-sd",
                    method="POST",
                    body={"dry_run": True, "all": True},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertTrue(cl["dry_run"])

                # 9. Language switch to Japanese
                code, lg = _http_json(
                    f"{base_url}api/lang",
                    method="POST",
                    body={"lang": "ja"},
                    token=state.csrf_token,
                )
                self.assertEqual(code, 200)
                self.assertEqual(lg["lang"], "ja")
            finally:
                server.shutdown()
                server.server_close()


class TestPhase2ReleasePackager(unittest.TestCase):
    def test_build_release_dry_run_generates_valid_command(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        script = repo_root / "packaging" / "build_release.py"
        proc = subprocess.run(
            [sys.executable, str(script), "--dry-run"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(repo_root),
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--onedir", proc.stdout)
        self.assertIn("tonverk_manager/locales", proc.stdout)
        self.assertIn("tonverk_manager/web/static", proc.stdout)
        self.assertIn("--exclude-module PySide6", proc.stdout)


if __name__ == "__main__":
    unittest.main()
