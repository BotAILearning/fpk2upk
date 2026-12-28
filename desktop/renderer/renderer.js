const $ = (id) => document.getElementById(id);
let fpkPath = null;
let outputDir = null;

window.api.defaultOutput().then((dir) => {
  outputDir = dir;
  $('outputDir').textContent = dir;
});

function setFpk(p) {
  if (!p) return;
  if (!/\.fpk$/i.test(p)) {
    $('status').textContent = '这不是 .fpk 文件，请选择飞牛的应用安装包。';
    return;
  }
  fpkPath = p;
  $('dropText').textContent = p.split(/[\\/]/).pop();
  $('drop').classList.add('ready');
  $('convert').disabled = false;
  $('status').textContent = '';
}

$('drop').addEventListener('click', async () => setFpk(await window.api.chooseFpk()));
$('drop').addEventListener('dragover', (e) => {
  e.preventDefault();
  $('drop').classList.add('over');
});
$('drop').addEventListener('dragleave', () => $('drop').classList.remove('over'));
$('drop').addEventListener('drop', (e) => {
  e.preventDefault();
  $('drop').classList.remove('over');
  const file = e.dataTransfer.files[0];
  if (file) setFpk(window.api.pathForFile(file));
});
document.addEventListener('dragover', (e) => e.preventDefault());
document.addEventListener('drop', (e) => e.preventDefault());

$('chooseOutput').addEventListener('click', async () => {
  const dir = await window.api.chooseOutput();
  if (dir) { outputDir = dir; $('outputDir').textContent = dir; }
});

window.api.onProgress((text) => { $('status').textContent = text; });

$('convert').addEventListener('click', async () => {
  $('convert').disabled = true;
  $('result').hidden = true;
  $('reportBox').hidden = true;
  $('status').textContent = '开始转换…';
  const r = await window.api.convert(fpkPath, outputDir);
  $('convert').disabled = false;
  if (!r.ok) {
    $('status').textContent = '转换失败：' + r.error;
    return;
  }
  $('status').textContent = '';
  $('result').hidden = false;
  $('resultText').textContent = r.upk
    ? '✅ 转好了：' + r.upk.split(/[\\/]/).pop() + '，在绿联应用中心手动安装这个文件。'
    : '工程已生成。' + (r.note || '');
  if (r.report) {
    $('reportBox').hidden = false;
    $('report').textContent = r.report;
  }
});

$('openFolder').addEventListener('click', () => window.api.openFolder(outputDir));
