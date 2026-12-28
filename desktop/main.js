const { app, BrowserWindow, dialog, ipcMain, shell } = require('electron');
const path = require('path');
const fs = require('fs');
const https = require('https');
const { spawn } = require('child_process');

const UGCLI_VERSION = '1.1.0.31';
const UGCLI_FILES = {
  'win32-x64': `ugcli-v${UGCLI_VERSION}-windows-amd64.exe`,
  'darwin-arm64': `ugcli-v${UGCLI_VERSION}-darwin-arm64`,
  'darwin-x64': `ugcli-v${UGCLI_VERSION}-darwin-amd64`,
  'linux-x64': `ugcli-v${UGCLI_VERSION}-linux-amd64`,
};

let win;
function send(channel, payload) {
  if (win && !win.isDestroyed()) win.webContents.send(channel, payload);
}
function progress(text) { send('progress', text); }

function resourcePath(...parts) {
  // Packaged: extraResources land in process.resourcesPath.
  // Dev: fall back to the repo layout.
  const packaged = path.join(process.resourcesPath || '', ...parts);
  if (app.isPackaged && fs.existsSync(packaged)) return packaged;
  if (parts[0] === 'fpk2upk.py') return path.join(__dirname, '..', 'fpk2upk.py');
  if (parts[0] === 'python') {
    return path.join(__dirname, 'vendor', 'current', 'python', ...parts.slice(1));
  }
  return packaged;
}

function bundledPython() {
  const candidates = process.platform === 'win32'
    ? [resourcePath('python', 'python.exe')]
    : [resourcePath('python', 'bin', 'python3')];
  for (const c of candidates) if (fs.existsSync(c)) return c;
  return process.platform === 'win32' ? 'python' : 'python3'; // dev fallback
}

function run(cmd, args, cwd) {
  return new Promise((resolve, reject) => {
    const child = spawn(cmd, args, { cwd, windowsHide: true });
    let out = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { out += d; });
    child.on('error', reject);
    child.on('close', (code) => {
      if (code === 0) resolve(out);
      else reject(new Error(out.trim() || `${cmd} 退出码 ${code}`));
    });
  });
}

function download(url, file) {
  return new Promise((resolve, reject) => {
    https.get(url, { headers: { 'User-Agent': 'fpk2upk-desktop' } }, (res) => {
      if ([301, 302, 307, 308].includes(res.statusCode)) {
        res.resume();
        return resolve(download(res.headers.location, file));
      }
      if (res.statusCode !== 200) {
        res.resume();
        return reject(new Error('HTTP ' + res.statusCode));
      }
      const total = parseInt(res.headers['content-length'] || '0', 10);
      let done = 0;
      const out = fs.createWriteStream(file);
      res.on('data', (chunk) => {
        done += chunk.length;
        if (total) {
          progress(`正在下载绿联打包工具 ugcli… ${Math.round(done / total * 100)}%`);
        }
      });
      res.pipe(out);
      out.on('finish', () => out.close(resolve));
      out.on('error', reject);
    }).on('error', reject);
  });
}

async function ensureUgcli() {
  const key = `${process.platform}-${process.arch}`;
  const fileName = UGCLI_FILES[key];
  if (!fileName) throw new Error(`这个平台（${key}）没有官方 ugcli，没法打包。`);
  const dir = path.join(app.getPath('userData'), 'tools');
  fs.mkdirSync(dir, { recursive: true });
  const exe = path.join(dir, process.platform === 'win32' ? 'ugcli.exe' : 'ugcli');
  const stamp = path.join(dir, '.ugcli-version');
  if (fs.existsSync(exe) && fs.existsSync(stamp) &&
      fs.readFileSync(stamp, 'utf8') === UGCLI_VERSION) return exe;
  progress('第一次打包需要从绿联官网下载打包工具 ugcli（约 20MB，只下一次）…');
  const tmp = exe + '.download';
  try {
    await download(`https://osswaf.ugnas.com/pro/ugcli/download/${fileName}`, tmp);
  } catch (e) {
    throw new Error('下载绿联打包工具失败，请检查网络后重试。\n' + e.message);
  }
  fs.renameSync(tmp, exe);
  if (process.platform !== 'win32') fs.chmodSync(exe, 0o755);
  fs.writeFileSync(stamp, UGCLI_VERSION);
  return exe;
}

function nextBuildNumber(outputDir, appId, version) {
  // Build numbers must increase for the same x.y.z. Keep a counter in
  // userData and also respect upk files already sitting in the output dir.
  const counterFile = path.join(app.getPath('userData'), 'build-counters.json');
  let counters = {};
  try { counters = JSON.parse(fs.readFileSync(counterFile, 'utf8')); } catch (_) {}
  const key = `${appId}@${version}`;
  let next = (counters[key] || 0) + 1;
  const rx = new RegExp(version.replace(/\./g, '\\.') + '\\.(\\d{4})\\.upk$');
  for (const name of fs.readdirSync(outputDir)) {
    const m = name.match(rx);
    if (m && name.includes(appId)) next = Math.max(next, parseInt(m[1], 10) + 1);
  }
  counters[key] = next;
  fs.writeFileSync(counterFile, JSON.stringify(counters, null, 2));
  return next;
}

async function convert(fpkPath, outputDir) {
  if (!fpkPath || !fs.existsSync(fpkPath)) throw new Error('请先选择一个 .fpk 文件。');
  if (!/\.fpk$/i.test(fpkPath)) throw new Error('这不是 .fpk 文件，请选择飞牛的应用安装包。');
  fs.mkdirSync(outputDir, { recursive: true });
  const base = path.basename(fpkPath).replace(/\.fpk$/i, '');
  const workDir = path.join(outputDir, base + '-转换工程');
  fs.rmSync(workDir, { recursive: true, force: true });

  progress('第 1 步：分析 fpk，按默认规则生成绿联工程…');
  await run(bundledPython(),
            [resourcePath('fpk2upk.py'), fpkPath, '-o', workDir], outputDir);

  const reportFile = path.join(workDir, 'conversion-report.md');
  const report = fs.existsSync(reportFile) ? fs.readFileSync(reportFile, 'utf8') : '';
  const projectYaml = fs.readFileSync(path.join(workDir, 'project.yaml'), 'utf8');
  const appId = (projectYaml.match(/^app_id:\s*(.+)$/m) || [])[1].trim();
  const version = (projectYaml.match(/^version:\s*(.+)$/m) || [])[1].trim();
  const arch = (projectYaml.match(/support_arch:\s*\n\s*-\s*(\w+)/) || [])[1] || 'amd64';
  const isDocker = /^is_docker_app:\s*true/m.test(projectYaml);

  if (isDocker) {
    return { ok: true, upk: null, outputDir, report,
             note: '这个应用走 Docker 路线：工程已生成，但镜像需要先构建成 tar 放进工程的 images 目录，才能打包成 upk。细节看报告。' };
  }

  const ugcli = await ensureUgcli();
  progress('第 2 步：用绿联官方工具校验工程…');
  await run(ugcli, ['check'], workDir);
  const build = nextBuildNumber(outputDir, appId, version);
  progress(`第 3 步：打包成 upk（build ${build}）…`);
  await run(ugcli, ['pack', '--arch', arch, '--build', String(build)], workDir);

  const upkDir = path.join(workDir, 'build_dir', 'pkgs', 'upk');
  const upks = fs.existsSync(upkDir)
    ? fs.readdirSync(upkDir).filter((n) => n.endsWith('.upk')) : [];
  if (!upks.length) throw new Error('打包没有生成 upk，请看报告或重试。');
  const upkDest = path.join(outputDir, upks[0]);
  fs.copyFileSync(path.join(upkDir, upks[0]), upkDest);
  fs.copyFileSync(reportFile, path.join(outputDir, base + '-转换报告.md'));
  progress('完成！');
  return { ok: true, upk: upkDest, outputDir, report, note: '' };
}

function createWindow() {
  win = new BrowserWindow({
    width: 760, height: 640, minWidth: 640, minHeight: 520,
    title: 'fpk 转 upk',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true, nodeIntegration: false,
    },
  });
  win.setMenuBarVisibility(false);
  win.loadFile(path.join(__dirname, 'renderer', 'index.html'));
}

app.whenReady().then(() => {
  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

ipcMain.handle('choose-fpk', async () => {
  const r = await dialog.showOpenDialog(win, {
    title: '选择飞牛 fpk 安装包',
    filters: [{ name: '飞牛应用包', extensions: ['fpk'] }],
    properties: ['openFile'],
  });
  return r.canceled ? null : r.filePaths[0];
});
ipcMain.handle('choose-output', async () => {
  const r = await dialog.showOpenDialog(win, {
    title: '选择输出文件夹', properties: ['openDirectory', 'createDirectory'],
  });
  return r.canceled ? null : r.filePaths[0];
});
ipcMain.handle('default-output', () =>
  path.join(app.getPath('downloads'), 'fpk2upk-输出'));
ipcMain.handle('convert', async (_e, fpkPath, outputDir) => {
  try {
    return await convert(fpkPath, outputDir);
  } catch (e) {
    return { ok: false, error: e.message };
  }
});
ipcMain.handle('open-folder', (_e, dir) => shell.openPath(dir));
