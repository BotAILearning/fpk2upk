#!/usr/bin/env python3
"""fpk -> upk converter v1: generate a UGREEN (UGOS) project skeleton from a
fnOS .fpk using conservative default rules, for users who do not code.

It does NOT produce a signed .upk. It generates the ugcli project
(project.yaml + rootfs_*) plus a fnOS-compatibility shim and a plain-language
report. Packaging still needs:  ugcli check && ugcli pack --build 1

Usage:
  python3 fpk2upk.py <file.fpk> [-o OUTDIR] [--profile profile.json]
                     [--route auto|native|docker]
"""
import argparse
import io
import json
import re
import shutil
import sys
import tarfile
from pathlib import Path

TEXT_EXT = {".sh", ".js", ".ts", ".py", ".json", ".yaml", ".yml", ".toml",
            ".md", ".txt", ".html", ".css", ".ini", ".conf", ".cfg", ""}
MAX_TEXT = 2_000_000
DANGEROUS_CMD = re.compile(
    r"^\s*(sudo\s+)?(setfacl|chown|chmod\s+[0-7]*7|systemctl|service\s|apt(-get)?\s|"
    r"dpkg\s|mount\s|umount\s|modprobe|insmod|iptables|useradd|groupadd|usermod)\b")
RM_RISKY = re.compile(r"^\s*rm\s+-[a-z]*r[a-z]*f?\s+(/|\"?\$?\{?TRIM_|~)")


def safe_rel(name: str) -> Path | None:
    p = Path(name)
    if p.is_absolute() or ".." in p.parts:
        return None
    return p


def parse_manifest(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


class Fpk:
    def __init__(self, path: Path):
        self.path = path
        with tarfile.open(path, "r:*") as tf:
            self.outer_names = [m.name for m in tf.getmembers()]
            self.outer = {}
            for m in tf.getmembers():
                if m.isfile() and m.size <= MAX_TEXT:
                    try:
                        self.outer[m.name] = tf.extractfile(m).read()
                    except Exception:
                        pass
            app = next((m for m in tf.getmembers() if m.name == "app.tgz"), None)
            self.app_bytes = tf.extractfile(app).read() if app else None
        self.manifest = parse_manifest(
            self.outer.get("manifest", b"").decode("utf-8", "replace"))
        self.app_names, self.app_texts = [], {}
        if self.app_bytes:
            with tarfile.open(fileobj=io.BytesIO(self.app_bytes), mode="r:*") as tf:
                self.app_names = [m.name for m in tf.getmembers()]
                for m in tf.getmembers():
                    if m.isfile() and m.size <= MAX_TEXT and \
                            Path(m.name).suffix.lower() in TEXT_EXT:
                        try:
                            self.app_texts[m.name] = tf.extractfile(m).read().decode(
                                "utf-8", "replace")
                        except Exception:
                            pass
        self.texts = {k: v.decode("utf-8", "replace") for k, v in self.outer.items()
                      if Path(k).suffix.lower() in TEXT_EXT}
        self.texts.update({"app/" + k: v for k, v in self.app_texts.items()})
        self.all_text = "\n".join(self.texts.values())

    def has(self, rx: str) -> bool:
        return re.search(rx, self.all_text) is not None

    @property
    def is_docker(self) -> bool:
        return any(re.search(r"docker-compose\.ya?ml$", n)
                   for n in self.outer_names + self.app_names)

    @property
    def is_root(self) -> bool:
        return '"root"' in self.outer.get("config/privilege", b"").decode(
            "utf-8", "replace")

    @property
    def has_share(self) -> bool:
        return "data-share" in self.outer.get("config/resource", b"").decode(
            "utf-8", "replace")

    def extract_app(self, dest: Path):
        if not self.app_bytes:
            return
        with tarfile.open(fileobj=io.BytesIO(self.app_bytes), mode="r:*") as tf:
            for m in tf.getmembers():
                rel = safe_rel(m.name)
                if rel is None:
                    continue
                target = dest / rel
                if m.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif m.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    src = tf.extractfile(m)
                    if src:
                        target.write_bytes(src.read())
                        if m.mode & 0o111:
                            target.chmod(0o755)


def sanitize_app_id(appname: str) -> str:
    name = re.sub(r"[^a-z0-9_]", "_", appname.lower()).strip("_") or "app"
    if appname.count(".") >= 2 and re.fullmatch(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2,}", appname):
        return appname
    return f"com.personal.{name}"


def norm_version(v: str) -> str:
    nums = re.findall(r"\d+", v or "")[:3]
    while len(nums) < 3:
        nums.append("0")
    return ".".join(nums)


def norm_arch(manifest: dict) -> str:
    raw = (manifest.get("arch") or manifest.get("platform") or "x86_64").lower()
    return "arm64" if "arm" in raw or "aarch" in raw else "amd64"


def detect_backend(fpk: Fpk) -> dict:
    """Best-effort: parse cmd/main for BIN=, exports, port. Fall back to heuristics."""
    main = fpk.texts.get("cmd/main", "")
    backend = {"command": [], "env": {}, "port": None}
    m = re.search(r'BIN="?\$\{?TRIM_APPDEST\}?/([^"\s]+)"?', main)
    if m:
        backend["command"] = ["app/" + m.group(1)]
    for k, v in re.findall(r'export\s+([A-Z_][A-Z0-9_]*)=([^\n;]+)', main):
        v = v.strip().strip('"').strip("'")
        if "TRIM_" not in v and "$" not in v:
            backend["env"][k] = v
        if "PORT" in k and v.isdigit():
            backend["port"] = int(v)
    if not backend["command"]:
        cands = [n for n in fpk.app_names
                 if re.search(r"(^|/)(server|bin)/[^/]+$", n) and "." not in Path(n).name]
        if cands:
            backend["command"] = ["app/" + sorted(cands)[0]]
    if backend["port"] is None and fpk.manifest.get("service_port", "").isdigit():
        backend["port"] = int(fpk.manifest["service_port"])
    return backend


def wizard_parameters(fpk: Fpk) -> list:
    """Map fnOS wizard fields to UGREEN parameters, generically."""
    params, seen = [], set()
    type_map = {"password": "password", "number": "number", "port": "number",
                "path": "path", "dir": "path", "directory": "path",
                "file": "path"}
    for name in sorted(fpk.outer):
        if not name.startswith("wizard/") or name.endswith("/"):
            continue
        try:
            data = json.loads(fpk.outer[name].decode("utf-8", "replace"))
        except Exception:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                key = node.get("key") or node.get("field") or node.get("name")
                label = node.get("label") or node.get("title") or node.get("text")
                if key and isinstance(key, str) and label and key not in seen:
                    seen.add(key)
                    ptype = type_map.get(str(node.get("type", "")).lower(), "string")
                    params.append({
                        "key": re.sub(r"[^A-Z0-9_]", "_", key.upper()),
                        "type": ptype,
                        "required": bool(node.get("required", False)),
                        "changeable": True,
                        "i18n": {"zh-CN": {"name": str(label),
                                           "description": str(node.get("description", label))},
                                 "en-US": {"name": str(label),
                                           "description": str(node.get("description", label))}},
                    })
                stack.extend(node.values())
            elif isinstance(node, list):
                stack.extend(node)
    return params


def detect_permissions(fpk: Fpk) -> list:
    # scan code/scripts only, not docs (avoids over-declaring permissions)
    code = "\n".join(v for k, v in fpk.texts.items()
                      if Path(k).suffix.lower() not in (".md", ".txt"))
    def has(rx):
        return re.search(rx, code) is not None
    perms = []
    if has(r"https?://|curl|wget|requests\.|fetch\(|websocket"):
        perms.append("NETWORK.ACCESS_INTERNET")
    if has(r"\b(curl|wget|ffmpeg|ffprobe|rsync|ssh|scp|ping|dig|nslookup)\b|subprocess|os\.system|exec\.Command"):
        perms.append("SYSTEM.EXEC_SYSTEM_COMMAND")
    if has(r"/dev/dri|renderD|vaapi|qsv"):
        perms.append("SYSTEM.ADD_GROUP_RENDER")
    if has(r"/dev/shm"):
        perms.append("SYSTEM.ACCESS_DEV_SHM")
    return perms


def findings(fpk: Fpk) -> tuple[list, list]:
    red, yellow = [], []
    if fpk.is_root:
        red.append("原包以 root 运行：绿联默认非 root，已按降级处理（仅管理员可见、跳过改权限命令），需要 root 的功能可能不可用")
    if fpk.has(r"fnos-cli"):
        red.append("内置 fnos-cli / 飞牛系统 API：绿联没有对应物，相关功能在绿联上不可用（垫片已停用 fnos-cli 入口），其余功能保留")
    if fpk.has(r"docker\.sock"):
        red.append("依赖 Docker socket：绿联沙箱默认拿不到，相关功能不可用")
    if fpk.has(r"\bsystemctl\b"):
        red.append("调用 systemctl：绿联沙箱碰不到 systemd，相关逻辑已跳过")
    if fpk.has(r"\.sock\b"):
        yellow.append("飞牛网关 Unix Socket 入口：已改走绿联 proxy_path + 垫片代理，需真机验证登录")
    if fpk.has(r"X-Trim-"):
        yellow.append("飞牛网关身份头：垫片已做 Ugreen-User-* 到 X-Trim-* 的翻译，需真机验证")
    if fpk.has(r"(/vol\d+/|/var/apps/)"):
        yellow.append("写死飞牛路径：垫片已做目录映射，二进制内写死的改不了")
    if fpk.has_share:
        yellow.append("共享目录：已开用户授权，安装时需点一次授权文件夹")
    if fpk.manifest.get("install_dep_apps"):
        yellow.append(f"运行时依赖 {fpk.manifest['install_dep_apps']}：绿联不自动装运行时，已走 Docker 仿真或需自带运行时")
    return red, yellow


def decide_route(fpk: Fpk, override: str) -> str:
    if override != "auto":
        return override
    if fpk.is_docker:
        return "docker"
    if fpk.manifest.get("install_dep_apps"):
        return "docker"
    return "native"


SHIM = r'''#!/usr/bin/env python3
"""fnOS compatibility shim (generated by fpk2upk v1).

- Maps UGAPP_* dirs to TRIM_* env vars the fnOS app expects.
- Creates etc/home/var/shares layout under the data dir.
- Launches the backend, optionally fronting it with a header-translating
  proxy: Ugreen-User-ID/Name/Type -> X-Trim-Userid/Username/Isadmin.
  Inbound X-Trim-* headers are always stripped (anti-spoofing).
Stdlib only; no pip dependencies.
"""
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # install dir (bin/..)
CFG = json.loads((Path(__file__).parent / "shim-config.json").read_text())


def setup_env():
    data = Path(os.environ.get("UGAPP_DATA_DIR", ROOT / "data"))
    cache = Path(os.environ.get("UGAPP_CACHE_DIR", ROOT / "cache"))
    log = Path(os.environ.get("UGAPP_LOG_DIR", ROOT / "log"))
    shared = Path(os.environ.get("UGAPP_SHARED_DIR", ROOT / "shared"))
    for d in (data, cache, log, shared, data / "etc", data / "home"):
        d.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "TRIM_APPDEST": str(ROOT / "app"),
        "TRIM_PKGVAR": str(data),
        "TRIM_PKGETC": str(data / "etc"),
        "TRIM_PKGHOME": str(data / "home"),
        "TRIM_PKGTMP": str(cache),
        "TRIM_DATA_SHARE_PATHS": str(shared),
        "TRIM_DATA_ACCESSIBLE_PATHS": str(shared),
        "HOME": str(data / "home"),
    })
    env.update(CFG.get("env", {}))
    return env, data, log


def translate_headers(headers):
    out = {}
    for k, v in headers.items():
        lk = k.lower()
        if lk.startswith("x-trim-") or lk in ("host", "content-length", "connection"):
            continue
        out[k] = v
    uid = headers.get("Ugreen-User-ID")
    if uid:
        out["X-Trim-Userid"] = uid
        out["X-Trim-Username"] = headers.get("Ugreen-User-Name", "")
        out["X-Trim-Isadmin"] = "true" if headers.get("Ugreen-User-Type") == "admin" else "false"
    return out


def make_handler(backend_port):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _proxy(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else None
            if (self.headers.get("Upgrade") or "").lower() == "websocket":
                return self._tunnel(body)
            conn = http.client.HTTPConnection("127.0.0.1", backend_port, timeout=60)
            try:
                conn.request(self.command, self.path, body=body,
                             headers=translate_headers(self.headers))
                resp = conn.getresponse()
                data = resp.read()
                self.send_response(resp.status)
                for k, v in resp.getheaders():
                    if k.lower() not in ("content-length", "transfer-encoding", "connection"):
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception as e:
                msg = f"shim proxy error: {e}".encode()
                self.send_response(502)
                self.send_header("Content-Length", str(len(msg)))
                self.end_headers()
                self.wfile.write(msg)
            finally:
                conn.close()

        def _tunnel(self, body):
            upstream = socket.create_connection(("127.0.0.1", backend_port), timeout=10)
            lines = [f"{self.command} {self.path} HTTP/1.1"]
            for k, v in translate_headers(self.headers).items():
                lines.append(f"{k}: {v}")
            for k in ("Upgrade", "Connection", "Sec-WebSocket-Key",
                      "Sec-WebSocket-Version", "Sec-WebSocket-Protocol"):
                if self.headers.get(k):
                    lines.append(f"{k}: {self.headers[k]}")
            lines.append(f"Host: 127.0.0.1:{backend_port}")
            upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            if body:
                upstream.sendall(body)
            self.connection.settimeout(None)
            upstream.settimeout(None)

            def pump(src, dst):
                try:
                    while True:
                        chunk = src.recv(65536)
                        if not chunk:
                            break
                        dst.sendall(chunk)
                except Exception:
                    pass
                finally:
                    try:
                        dst.shutdown(socket.SHUT_RDWR)
                    except Exception:
                        pass
            t = threading.Thread(target=pump, args=(upstream, self.connection), daemon=True)
            t.start()
            pump(self.connection, upstream)

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _proxy
    return Handler


def main():
    env, data, log = setup_env()
    cmd = CFG["command"]
    if not cmd:
        print("fpk-shim: no backend command detected; edit shim-config.json", file=sys.stderr)
        return 2
    exe = ROOT / cmd[0]
    argv = [str(exe)] + cmd[1:]
    if exe.suffix == ".py":
        argv = [sys.executable, str(exe)] + cmd[1:]
    elif exe.suffix == ".sh":
        argv = ["/bin/sh", str(exe)] + cmd[1:]
    proc = subprocess.Popen(argv, cwd=str(ROOT / "app"), env=env)

    def forward(sig, _frame):
        if proc.poll() is None:
            proc.send_signal(sig)
    signal.signal(signal.SIGTERM, forward)
    signal.signal(signal.SIGINT, forward)

    proxy_port = CFG.get("proxy_port")
    if proxy_port:
        server = ThreadingHTTPServer(("127.0.0.1", proxy_port),
                                     make_handler(CFG["backend_port"]))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"fpk-shim: proxy :{proxy_port} -> backend :{CFG['backend_port']}", flush=True)
    return proc.wait()


if __name__ == "__main__":
    sys.exit(main())
'''


def yaml_dump(obj, indent=0) -> str:
    """Tiny YAML emitter for the subset we generate (no pyyaml dependency)."""
    pad = "  " * indent
    lines = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{k}:")
                lines.append(yaml_dump(v, indent + 1))
            elif isinstance(v, list) and not v:
                lines.append(f"{pad}{k}: []")
            else:
                lines.append(f"{pad}{k}: {yaml_scalar(v)}")
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                sub = yaml_dump(item, indent + 1).splitlines()
                lines.append(f"{pad}- " + sub[0].strip())
                lines.extend(sub[1:])
            else:
                lines.append(f"{pad}- {yaml_scalar(item)}")
    return "\n".join(lines)


def yaml_scalar(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    if re.search(r"[:#\[\]{}&*!|>'\"%@`]|^\s|\s$|^[-?:,]", s) or s == "":
        return json.dumps(s, ensure_ascii=False)
    return s


def sanitize_script(text: str, title: str) -> str:
    kept, skipped = [], []
    for line in text.splitlines():
        if DANGEROUS_CMD.search(line) or RM_RISKY.search(line):
            skipped.append(line.strip())
            kept.append(f"# [fpk2upk skipped] {line.strip()}")
        else:
            kept.append(line)
    head = ["#!/bin/sh", f"# {title} (generated by fpk2upk v1, sanitized)",
            "set -u", 'export TRIM_PKGVAR="${UGAPP_DATA_DIR:-./data}"',
            'export TRIM_PKGETC="${UGAPP_DATA_DIR:-./data}/etc"',
            'export TRIM_PKGTMP="${UGAPP_CACHE_DIR:-./cache}"', ""]
    return "\n".join(head + kept) + "\n", skipped


def base_project(fpk: Fpk, profile: dict) -> dict:
    m = fpk.manifest
    name = m.get("display_name") or m.get("appname") or "App"
    desc = (m.get("desc") or name)[:300]
    author = profile.get("author") or m.get("maintainer") or "personal"
    proj = {
        "spec_version": "2.1",
        "app_id": sanitize_app_id(m.get("appname", "app")),
        "version": norm_version(m.get("version", "0.1.0")),
        "support_arch": [norm_arch(m)],
        "product_series": ["nasync"],
        "tag_types": [profile.get("tag_type", "utility")],
        "depend_fw_version": "1.13.0.0000",
        "only_admin": bool(fpk.is_root or fpk.has_share),
        "allow_add_access_path": bool(fpk.has_share),
        "i18n": {
            "en-US": {"name": name, "description": desc, "author": author},
            "zh-CN": {"name": name, "description": desc, "author": author},
        },
    }
    for key in ("privacy_policy_link", "license_agreement_link",
                "source_code_link", "technical_support_link"):
        if profile.get(key):
            proj[key] = [profile[key]] if isinstance(profile[key], str) else profile[key]
    return proj


def gen_native(fpk: Fpk, out: Path, profile: dict) -> dict:
    m = fpk.manifest
    arch = norm_arch(m)
    backend = detect_backend(fpk)
    backend_port = backend["port"] or 8080
    use_inner = fpk.has(r"X-Trim-|gatewaySocket|\.sock\b")
    proxy_port = backend_port + 10000 if use_inner and backend_port < 55535 else None

    proj = base_project(fpk, profile)
    proj["start_cmd"] = "bin/fpk-shim"
    proj["port"] = proxy_port or backend_port
    proj["open_type"] = "inner" if use_inner else "tab"
    if use_inner:
        proj["proxy_path"] = "api"
    perms = detect_permissions(fpk)
    if perms:
        proj["permissions"] = perms
        proj["install_risk"] = {
            "zh-CN": "此应用由飞牛 fpk 自动转换，需要声明的系统权限才能正常工作。",
            "en-US": "Converted from a fnOS fpk; declared permissions are required.",
        }
        if "SYSTEM.ADD_GROUP_RENDER" in perms or "SYSTEM.ACCESS_DEV_SHM" in perms:
            proj["depend_fw_version"] = "1.20.0.0000"
    params = wizard_parameters(fpk)
    if params:
        proj["parameters"] = params

    common = out / "rootfs_common"
    archdir = out / f"rootfs_{arch}"
    (common / "www").mkdir(parents=True, exist_ok=True)
    (archdir / "bin").mkdir(parents=True, exist_ok=True)
    (archdir / "app").mkdir(parents=True, exist_ok=True)
    fpk.extract_app(archdir / "app")

    # frontend: ui/ -> www/ (drop fnOS entry config), inject token helper
    ui = archdir / "app" / (m.get("desktop_uidir") or "ui")
    if ui.is_dir():
        for item in ui.rglob("*"):
            if item.is_file() and item.name != "config":
                dest = common / "www" / item.relative_to(ui)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, dest)
    if not any((common / "www").rglob("*.html")):
        (common / "www" / "index.html").write_text(
            "<!doctype html><meta charset=utf-8><title>App</title>"
            "<p>应用后端已启动，如未自动跳转请刷新。</p>\n", encoding="utf-8")

    icon = fpk.outer.get("ICON_256.PNG") or fpk.outer.get("ICON.PNG")
    if icon:
        (common / "icon.png").write_bytes(icon)

    shim_cfg = {"command": backend["command"], "env": backend["env"],
                "backend_port": backend_port, "proxy_port": proxy_port}
    (archdir / "bin" / "fpk-shim.py").write_text(SHIM, encoding="utf-8")
    (archdir / "bin" / "fpk-shim.py").chmod(0o755)
    wrapper = archdir / "bin" / "fpk-shim"
    wrapper.write_text(
        '#!/bin/sh\n'
        '# UGOS Pro is Debian 12 based and ships python3.11 (see the\n'
        '# ugreen-opensource/ugospro-debian12 manifest docs), but the app\n'
        '# sandbox PATH is unverified: try PATH, then absolute locations.\n'
        'for py in python3 /usr/bin/python3 /usr/local/bin/python3 \\\n'
        '          /usr/bin/python3.11 /usr/bin/python3.12; do\n'
        '  if command -v "$py" >/dev/null 2>&1; then\n'
        '    exec "$py" "$(dirname "$0")/fpk-shim.py" "$@"\n'
        '  fi\n'
        'done\n'
        'echo "fpk-shim: no python3 found (tried PATH, /usr/bin, /usr/local/bin)" >&2\n'
        'exit 127\n',
        encoding="utf-8")
    wrapper.chmod(0o755)
    # degrade fnOS-only entry points so they cannot run on UGOS
    for cli in (archdir / "app").rglob("fnos-cli"):
        if cli.is_file():
            cli.rename(cli.with_name("fnos-cli.disabled"))
    (archdir / "bin" / "shim-config.json").write_text(
        json.dumps(shim_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    skipped_all = []
    for target, sources in (("install.sh", ["cmd/install_init", "cmd/install_callback"]),
                            ("update.sh", ["cmd/upgrade_init", "cmd/upgrade_callback"]),
                            ("uninstall.sh", ["cmd/uninstall_init", "cmd/uninstall_callback"])):
        body = "\n".join(fpk.texts.get(s, "") for s in sources).strip()
        if body:
            text, skipped = sanitize_script(body, target)
            skipped_all += skipped
            p = archdir / target
            p.write_text(text, encoding="utf-8")
            p.chmod(0o755)

    (out / "project.yaml").write_text(yaml_dump(proj) + "\n", encoding="utf-8")
    return {"route": "native", "project": proj, "backend": backend,
            "proxy_port": proxy_port, "skipped": skipped_all}


def gen_docker(fpk: Fpk, out: Path, profile: dict) -> dict:
    m = fpk.manifest
    arch = norm_arch(m)
    backend = detect_backend(fpk)
    port = backend["port"] or 8080
    proj = base_project(fpk, profile)
    proj.update({"is_docker_app": True, "only_admin": True, "port": port,
                 "open_type": "tab", "depend_docker_version": "1.7.0.0000"})
    params = wizard_parameters(fpk)
    if fpk.has_share and not any(p["key"] == "PATH" for p in params):
        params.insert(0, {"key": "PATH", "type": "path", "multi": True,
                          "required": False, "changeable": True,
                          "i18n": {"zh-CN": {"name": "资源访问路径",
                                             "description": "应用可访问的文件夹，可多选"},
                                   "en-US": {"name": "Resource Access Paths",
                                             "description": "Folders the app may access"}}})
    if params:
        proj["parameters"] = params

    common = out / "rootfs_common"
    images = out / f"rootfs_{arch}" / "images"
    common.mkdir(parents=True, exist_ok=True)
    images.mkdir(parents=True, exist_ok=True)
    icon = fpk.outer.get("ICON_256.PNG") or fpk.outer.get("ICON.PNG")
    if icon:
        (common / "icon.png").write_bytes(icon)
    (images / "README.txt").write_text(
        "把构建好的镜像 tar 放这里：docker save -o app.tar <image>:<version>\n",
        encoding="utf-8")

    appname = m.get("appname", "app")
    dep = m.get("install_dep_apps", "")
    base = ("python:3.12-slim" if "python" in dep else
            "node:22-slim" if "node" in dep else
            "eclipse-temurin:21-jre" if "java" in dep else "debian:12-slim")
    (out / "Dockerfile.fpk2upk").write_text(
        f"FROM {base}\n"
        f"# fnOS layout emulation inside the container\n"
        f"RUN mkdir -p /var/apps/{appname}/target /vol1/@appdata/{appname} "
        f"/vol1/@appconf/{appname} /vol1/@apphome/{appname}\n"
        f"COPY app/ /var/apps/{appname}/target/\n"
        f"ENV TRIM_APPDEST=/var/apps/{appname}/target "
        f"TRIM_PKGVAR=/vol1/@appdata/{appname} "
        f"TRIM_PKGETC=/vol1/@appconf/{appname} "
        f"TRIM_PKGHOME=/vol1/@apphome/{appname}\n"
        f"WORKDIR /var/apps/{appname}/target\n"
        f"# TODO: set the real start command\n"
        f"CMD [\"sh\", \"-c\", \"echo set CMD in Dockerfile.fpk2upk; sleep infinity\"]\n",
        encoding="utf-8")
    appdir = out / "app"
    appdir.mkdir(exist_ok=True)
    fpk.extract_app(appdir)

    vol_lines = [f"      - ./data:/vol1/@appdata/{appname}"]
    if fpk.has_share:
        vol_lines.append("      - ${PATH}")
    compose = (
        "services:\n  app:\n"
        f"    image: {proj['app_id']}:{proj['version']}\n"
        "    volumes:\n" + "\n".join(vol_lines) + "\n"
        "    ports:\n"
        f"      - \"{port}:{port}\"\n"
        "    environment:\n      - TZ=${TZ}\n"
        "    restart: always\n")
    (common / "docker-compose.yaml").write_text(compose, encoding="utf-8")
    (out / "project.yaml").write_text(yaml_dump(proj) + "\n", encoding="utf-8")
    return {"route": "docker", "project": proj, "backend": backend,
            "proxy_port": None, "skipped": []}


def report(fpk: Fpk, result: dict, out: Path) -> str:
    red, yellow = findings(fpk)
    proj = result["project"]
    lines = [
        f"# 转换报告：{fpk.manifest.get('display_name', fpk.path.name)}",
        "",
        f"- 路线：{'Docker 仿真' if result['route'] == 'docker' else '原生垫片'}（工具自动选）",
        f"- 应用 ID：{proj['app_id']}（发布后不能改，确认后再打包）",
        f"- 版本：{proj['version']}，架构：{proj['support_arch'][0]}",
        f"- 入口：{proj.get('open_type', 'tab')}，端口：{proj.get('port', '-')}",
        "",
        "## 你只需要做的事",
        "",
        "1. 在本目录运行 `ugcli check`，通过后 `ugcli pack --build 1` 生成 upk（需绿联开发者授权，一次性）。",
        "2. 安装时如果弹出文件夹授权，选应用要用的文件夹，点一次。",
        "3. 隐私政策等链接如未在 profile 里填，上架前补上；自用可先不管。",
        "",
    ]
    if red:
        lines += ["## 🔴 已降级或不可用（明说，不假装成功）", ""] + \
                 [f"- {r}" for r in red] + [""]
    if yellow:
        lines += ["## 🟡 已按默认规则处理，建议真机看一眼", ""] + \
                 [f"- {y}" for y in yellow] + [""]
    if result.get("skipped"):
        lines += ["## 已跳过的危险命令", ""] + \
                 [f"- `{s}`" for s in result["skipped"]] + [""]
    if not result["backend"]["command"]:
        lines += ["## ⚠️ 没识别出后端启动命令",
                  "", "请打开 `rootfs_*/bin/shim-config.json`，把 command 改成后端程序路径。", ""]
    if result["route"] == "native":
        lines += ["## ⚠️ 未验证项", "",
                  "- 垫片是 Python 脚本。UGOS Pro 基于 Debian 12，绿联开源合规仓"
                  "（ugreen-opensource/ugospro-debian12）的软件清单文档里有 python3 / "
                  "python3.11 包，系统层大概率有 python3；但应用沙箱的 PATH 未验证，"
                  "启动脚本已按 PATH → /usr/bin/python3 → python3.11 顺序逐个找，"
                  "真机装不上先看这一条的报错。", ""]
    lines += ["说明：本工具只生成工程骨架，不生成已签名 upk；垫片效果需在绿联真机验证"
              "（安装、启动、登录、数据保留、卸载）。"]
    text = "\n".join(lines) + "\n"
    (out / "conversion-report.md").write_text(text, encoding="utf-8")
    return text


def main(argv=None):
    ap = argparse.ArgumentParser(description="fpk -> upk project skeleton (default rules)")
    ap.add_argument("fpk")
    ap.add_argument("-o", "--out")
    ap.add_argument("--profile", help="JSON: author / privacy_policy_link / tag_type ...")
    ap.add_argument("--route", choices=["auto", "native", "docker"], default="auto")
    args = ap.parse_args(argv)

    fpk = Fpk(Path(args.fpk))
    profile = json.loads(Path(args.profile).read_text()) if args.profile else {}
    route = decide_route(fpk, args.route)
    app_id = sanitize_app_id(fpk.manifest.get("appname", "app"))
    out = Path(args.out) if args.out else Path("out") / app_id
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    result = gen_docker(fpk, out, profile) if route == "docker" else \
        gen_native(fpk, out, profile)
    print(report(fpk, result, out))
    print(f"工程骨架已生成：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
