const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('countdownAPI', {
  minimize: () => ipcRenderer.send('minimize-countdown'),
  close: () => ipcRenderer.send('close-countdown')
});
