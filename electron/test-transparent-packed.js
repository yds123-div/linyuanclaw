const { app, BrowserWindow } = require('electron');
const path = require('path');
const fs = require('fs');

const LOG_FILE = path.join(app.getPath('userData'), 'transparency-test.log');
function log(msg) {
  const line = `[${new Date().toISOString()}] ${msg}\n`;
  fs.appendFileSync(LOG_FILE, line);
}

// Clear
try { fs.writeFileSync(LOG_FILE, ''); } catch(_) {}

log('=== PACKAGED ELECTRON TRANSPARENCY TEST ===');
log('Electron: ' + process.versions.electron);
log('Chrome: ' + process.versions.chrome);
log('isPackaged: ' + app.isPackaged);
log('resourcesPath: ' + (app.resourcesPath || 'N/A'));
log('userData: ' + app.getPath('userData'));

app.on('ready', () => {
  log('APP READY');
  
  // TEST 1: transparent window (same as LinYuanClaw main window)
  const win = new BrowserWindow({
    width: 400,
    height: 300,
    frame: false,
    transparent: true,
    backgroundColor: '#00000000',
    show: false,
    webPreferences: {
      nodeIntegration: true,
      contextIsolation: false,
      sandbox: true,
      preload: path.join(__dirname, 'preload.js'),
      webSecurity: true,
    }
  });
  
  log('Window created, ID: ' + win.id);
  log('Bounds: ' + JSON.stringify(win.getBounds()));
  
  const testHTML = `<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
*{margin:0;padding:0;box-sizing:border-box;}
html,body{width:100%;height:100%;overflow:hidden;background:#0a0a14;}
body{font-family:'Microsoft YaHei',sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;color:#22d3ee;}
.title{font-size:22px;font-weight:bold;margin-bottom:12px;}
.info{font-size:13px;color:#888;}
</style></head><body>
<div class="title">PACKAGED TEST</div>
<div class="info">If you see this dark window,<br>transparent mode works in packaged build!</div>
</body></html>`;
  
  win.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(testHTML)}`);
  
  win.once('ready-to-show', () => {
    log('ready-to-show fired');
    win.show();
    log('show() called, visible: ' + win.isVisible());
  });
  
  setTimeout(() => {
    win.show();
    win.focus();
    log('Force show 500ms, visible: ' + win.isVisible() + ', bounds: ' + JSON.stringify(win.getBounds()));
  }, 500);
  
  setTimeout(() => {
    log('3s check: visible=' + win.isVisible() + ' min=' + win.isMinimized() + ' dest=' + win.isDestroyed());
    log('3s bounds: ' + JSON.stringify(win.getBounds()));
    
    // Also try setBackgroundColor to match LinYuanClaw behavior
    log('Testing setBackgroundColor...');
    win.setBackgroundColor('#00000000');
    log('After setBackgroundColor(#00000000): visible=' + win.isVisible());
    
  }, 3000);
  
  setTimeout(() => {
    log('=== TEST COMPLETE ===');
    log('USER CHECK: Can you see a dark window with "PACKAGED TEST" text?');
  }, 5000);
  
  app.on('gpu-process-crashed', (event, killed) => {
    log('GPU CRASH! killed=' + killed);
  });
});
