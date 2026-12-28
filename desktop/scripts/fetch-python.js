#!/usr/bin/env node
// Download a standalone CPython (python-build-standalone) for the target
// platform into vendor/current/python, so the desktop app can run
// fpk2upk.py without the user installing Python.
// Usage: node scripts/fetch-python.js [win32-x64|darwin-arm64|darwin-x64|linux-x64]
const fs = require('fs');
const path = require('path');
const https = require('https');
const { execFileSync } = require('child_process');

const TAG = '20261215';
const ASSETS = {
  'win32-x64': 'cpython-3.12.16+20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz',
  'darwin-arm64': 'cpython-3.12.16+20261215-aarch64-apple-darwin-install_only_stripped.tar.gz',
  'darwin-x64': 'cpython-3.12.16+20261215-x86_64-apple-darwin-install_only_stripped.tar.gz',
  'linux-x64': 'cpython-3.12.16+20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz',
};

const target = process.argv[2] || `${process.platform}-${process.arch}`;
const asset = ASSETS[target];
if (!asset) { console.error('不支持的目标平台：' + target); process.exit(2); }

const root = path.join(__dirname, '..');
const vendor = path.join(root, 'vendor');
const dest = path.join(vendor, 'current', 'python');
const marker = path.join(vendor, 'current', '.target');
if (fs.existsSync(marker) && fs.readFileSync(marker, 'utf8') === target &&
    (fs.existsSync(path.join(dest, 'python.exe')) ||
     fs.existsSync(path.join(dest, 'bin', 'python3')))) {
  console.log('内置 Python 已就绪（' + target + '），跳过下载');
  process.exit(0);
}

const url = `https://github.com/astral-sh/python-build-standalone/releases/download/${TAG}/${asset}`;
const tarball = path.join(vendor, asset);
fs.mkdirSync(vendor, { recursive: true });

function download(u, file, redirects = 0) {
  return new Promise((resolve, reject) => {
    https.get(u, { headers: { 'User-Agent': 'fpk2upk-build' } }, (res) => {
      if ([301, 302, 307, 308].includes(res.statusCode) && redirects < 5) {
        res.resume();
        return resolve(download(res.headers.location, file, redirects + 1));
      }
      if (res.statusCode !== 200) {
        res.resume();
        return reject(new Error('下载失败，HTTP ' + res.statusCode));
      }
      const out = fs.createWriteStream(file);
      res.pipe(out);
      out.on('finish', () => out.close(resolve));
      out.on('error', reject);
    }).on('error', reject);
  });
}

(async () => {
  console.log('下载内置 Python：' + asset);
  await download(url, tarball);
  fs.rmSync(path.join(vendor, 'current'), { recursive: true, force: true });
  fs.mkdirSync(path.join(vendor, 'current'), { recursive: true });
  // tarball contains a top-level python/ directory
  execFileSync('tar', ['-xzf', tarball, '-C', path.join(vendor, 'current')],
               { stdio: 'inherit' });
  fs.writeFileSync(marker, target);
  console.log('内置 Python 已放入 vendor/current/python');
})().catch((e) => { console.error(e.message); process.exit(1); });
