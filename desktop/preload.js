const { contextBridge, ipcRenderer, webUtils } = require('electron');

contextBridge.exposeInMainWorld('api', {
  chooseFpk: () => ipcRenderer.invoke('choose-fpk'),
  chooseOutput: () => ipcRenderer.invoke('choose-output'),
  defaultOutput: () => ipcRenderer.invoke('default-output'),
  convert: (fpkPath, outputDir) => ipcRenderer.invoke('convert', fpkPath, outputDir),
  openFolder: (dir) => ipcRenderer.invoke('open-folder', dir),
  pathForFile: (file) => webUtils.getPathForFile(file),
  onProgress: (cb) => ipcRenderer.on('progress', (_e, text) => cb(text)),
});
