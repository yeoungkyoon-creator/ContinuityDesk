const { contextBridge, ipcRenderer, webUtils } = require('electron');

contextBridge.exposeInMainWorld('dl', {
  invoke: (ch, ...args) => ipcRenderer.invoke(ch, ...args),
  send: (ch, ...args) => ipcRenderer.send(ch, ...args),
  on: (ch, fn) => {
    const h = (_e, ...args) => fn(...args);
    ipcRenderer.on(ch, h);
    return () => ipcRenderer.removeListener(ch, h);
  },
  // 끌어다 놓은 파일의 실제 경로
  filePath: (file) => { try { return webUtils.getPathForFile(file); } catch (_) { return ''; } },
  platform: process.platform
});
