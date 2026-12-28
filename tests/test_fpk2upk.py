#!/usr/bin/env python3
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import fpk2upk  # noqa: E402


def make_fpk(path, manifest, app_files, outer_extra=None):
    app_buf = io.BytesIO()
    with tarfile.open(fileobj=app_buf, mode="w:gz") as tf:
        for name, data in app_files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if name.endswith((".py", ".sh")) or "/" in name and "." not in Path(name).name else 0o644
            tf.addfile(info, io.BytesIO(data))
    with tarfile.open(path, "w:gz") as tf:
        files = {"manifest": manifest.encode(),
                 "config/privilege": b'{"defaults":{"run-as":"package"}}',
                 "config/resource": b"{}",
                 "ICON.PNG": b"\x89PNG",
                 "app.tgz": app_buf.getvalue()}
        files.update(outer_extra or {})
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


BACKEND = b'''#!/usr/bin/env python3
import json, os
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        body = json.dumps({"trim_user": self.headers.get("X-Trim-Username"),
                           "isadmin": self.headers.get("X-Trim-Isadmin"),
                           "data": os.environ.get("TRIM_PKGVAR")}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
HTTPServer(("127.0.0.1", 18099), H).serve_forever()
'''


class ConvertTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_native_shim_header_translation(self):
        fpk = self.dir / "demo.fpk"
        make_fpk(fpk,
                 "appname=demo\nversion=1.2\ndisplay_name=Demo\ndesc=d\n"
                 "arch=x86_64\ndesktop_uidir=ui\nservice_port=18099\n",
                 {"server/demo.py": BACKEND,
                  "ui/index.html": b"<html>hi</html>",
                  "ui/config": b'{"gatewaySocket":"app.sock"}'},
                 {"cmd/main": b'#!/bin/bash\nBIN="${TRIM_APPDEST}/server/demo.py"\n'
                              b'export DEMO_PORT=18099\nnohup "$BIN" &\n',
                  "wizard/install": json.dumps({"items": [
                      {"key": "admin_pass", "label": "管理员密码", "type": "password",
                       "required": True}]}).encode()})
        out = self.dir / "out"
        self.assertEqual(fpk2upk.main([str(fpk), "-o", str(out)]), 0)
        proj = (out / "project.yaml").read_text()
        self.assertIn("app_id: com.personal.demo", proj)
        self.assertIn("version: 1.2.0", proj)
        self.assertIn("open_type: inner", proj)
        self.assertIn("ADMIN_PASS", proj)
        self.assertTrue((out / "rootfs_common/www/index.html").exists())

        env = dict(os.environ, UGAPP_DATA_DIR=str(self.dir / "data"),
                   UGAPP_CACHE_DIR=str(self.dir / "cache"),
                   UGAPP_LOG_DIR=str(self.dir / "log"),
                   UGAPP_SHARED_DIR=str(self.dir / "shared"))
        proc = subprocess.Popen(
            [sys.executable, str(out / "rootfs_amd64/bin/fpk-shim.py")], env=env)
        try:
            deadline = time.time() + 10
            while True:
                try:
                    req = urllib.request.Request(
                        "http://127.0.0.1:28099/api/me",
                        headers={"Ugreen-User-ID": "7", "Ugreen-User-Name": "lin",
                                 "Ugreen-User-Type": "admin",
                                 "X-Trim-Username": "spoofed"})
                    with urllib.request.urlopen(req, timeout=2) as r:
                        got = json.loads(r.read())
                    break
                except Exception:
                    if time.time() > deadline:
                        raise
                    time.sleep(0.2)
            self.assertEqual(got["trim_user"], "lin")   # translated, not spoofed
            self.assertEqual(got["isadmin"], "true")
            self.assertTrue(got["data"].endswith("/data"))
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def test_docker_route(self):
        fpk = self.dir / "dock.fpk"
        make_fpk(fpk,
                 "appname=dock\nversion=0.1.0\ndisplay_name=Dock\narch=arm64\n"
                 "service_port=9090\ninstall_dep_apps=python312\n",
                 {"docker/docker-compose.yaml": b"services:\n  app:\n    image: x:1\n",
                  "main.py": b"print(1)\n"})
        out = self.dir / "out2"
        self.assertEqual(fpk2upk.main([str(fpk), "-o", str(out)]), 0)
        proj = (out / "project.yaml").read_text()
        self.assertIn("is_docker_app: true", proj)
        self.assertIn("arm64", proj)
        self.assertTrue((out / "rootfs_common/docker-compose.yaml").exists())
        self.assertIn("python:3.12-slim", (out / "Dockerfile.fpk2upk").read_text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
