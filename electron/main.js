// ====== 透明窗口 Resize 方案 ======
// Electron transparent:true 时会移除 WS_THICKFRAME（Windows 分层窗口与 WS_THICKFRAME 不兼容，
// 强行加回会破坏透明度，见 electron PR #51175）。
// 解决方案：渲染进程检测鼠标在窗口边缘位置，通过 IPC 通知主进程用 setBounds 调整窗口大小。
const { app, BrowserWindow, ipcMain, dialog, shell, Menu, screen, globalShortcut } = require('electron');
const path = require('path');

// ====== 生产环境安全加固：禁用远程调试端口 ======
// 防止用户通过 --remote-debugging-port / --inspect 等参数启动后
// 用浏览器访问 DevTools 查看前端代码和运行时数据
if (app.isPackaged) {
  app.commandLine.removeSwitch('remote-debugging-port');
  app.commandLine.removeSwitch('inspect');
  app.commandLine.removeSwitch('inspect-brk');
}

// ====== 高 DPI 支持 + GPU 兼容性修复（必须在 app.whenReady 之前设置）======
// 解决 Windows 缩放 125%/150% 时文字模糊问题
app.commandLine.appendSwitch('high-dpi-support', '1');
// ====== GPU 进程崩溃修复 ======
// 问题：安装在 C:\Program Files 时，GPU 进程无法写入缓存目录（权限拒绝 0x5），
// 导致 GPU process launch failed error_code=18 → FATAL: GPU process isn't usable
// 修复：禁用 GPU 沙箱 + 指定缓存目录到用户数据目录
app.commandLine.appendSwitch('disable-gpu-sandbox');
// 将 GPU 缓存放到用户可写目录，避免 Program Files 权限问题
const _gpuCacheDir = path.join(app.getPath('userData'), 'GPUCache');
try { fs.mkdirSync(_gpuCacheDir, { recursive: true }); } catch (_) {}
app.commandLine.appendSwitch('disk-cache-dir', _gpuCacheDir);

const { spawn, spawnSync, execSync } = require('child_process');
const fs = require('fs');
const crypto = require('crypto');

// ====== 窗口图标 ======
// 仓库带的是中性占位图，用户可自行替换；文件缺失时返回 undefined，交给 Electron 用默认图标
const windowIcon = (() => {
  const p = path.join(__dirname, 'assets', 'icon.png');
  try { return fs.existsSync(p) ? p : undefined; } catch (_) { return undefined; }
})();

// ====== app.asar 完整性校验（防篡改） ======
// 启动时最先执行：比对 app.asar 的 SHA-256 与 .lc_intg 文件中的记录
// .lc_intg 存在于 asar 外部（resources/ 目录），篡改 asar 会导致哈希不匹配
(function checkAsarIntegrity() {
  // 仅在生产环境检查
  if (!app.isPackaged) return;
  try {
    const resourcesDir = process.resourcesPath;
    const asarPath = path.join(resourcesDir, 'app.asar');
    const intgPath = asarPath + '.lc_intg';

    if (!fs.existsSync(asarPath) || !fs.existsSync(intgPath)) {
      // 首次开发构建可能没有 hash 文件，跳过
      return;
    }

    // 读取预期哈希（格式: SHA-256|文件大小|app.asar）
    const expected = fs.readFileSync(intgPath, 'utf8').trim().split('|');
    if (expected.length !== 3) return;
    const [expectedHash, expectedSize, expectedName] = expected;

    // 计算实际哈希
    const actualSize = fs.statSync(asarPath).size;
    if (actualSize !== parseInt(expectedSize, 10)) {
      dialog.showErrorBox('Lin渊Claw', '程序完整性校验失败（文件大小异常），请联系管理员获取正版软件。');
      app.exit(1);
      return;
    }

    const actualHash = crypto.createHash('sha256').update(fs.readFileSync(asarPath)).digest('hex');
    if (actualHash !== expectedHash) {
      dialog.showErrorBox('Lin渊Claw', '程序完整性校验失败（文件已被篡改），请联系管理员获取正版软件。');
      app.exit(1);
      return;
    }
  } catch (_) {
    // 校验过程出错不阻塞启动（可能是文件权限等环境问题）
  }
})();

// ====== 启动调试日志（最早初始化，在所有 Electron API 之前） ======
function getLogFilePath() {
  // 始终写到 exe 所在目录，避免写入 asar 内部
  try {
    const exeDir = path.dirname(process.execPath);
    return path.join(exeDir, 'startup.log');
  } catch (_) {
    return path.join(process.env.TEMP || 'C:\\Temp', 'linyuanclaw_startup.log');
  }
}

function writeLog(msg) {
  try {
    const ts = new Date().toISOString();
    const line = `[${ts}] ${msg}\n`;
    fs.appendFileSync(getLogFilePath(), line, 'utf8');
  } catch (_) {}
}

writeLog('=== Module loaded ===');
writeLog(`Node: ${process.version}`);
writeLog(`Electron: ${process.versions.electron || 'N/A'}`);
writeLog(`Chrome: ${process.versions.chrome || 'N/A'}`);
writeLog(`execPath: ${process.execPath}`);
writeLog(`__dirname: ${__dirname}`);

// 配置
const CONFIG = {
  backendPort: 9527,
  backendHost: '127.0.0.1',
  windowWidth: 400,
  windowHeight: 600,
  minWidth: 400,
  minHeight: 600
};

let mainWindow = null;
let pythonProcess = null;
let pythonPid = null;
let windInputProcess = null;  // WindInput 清风五笔输入法进程
let isDev = !app.isPackaged;
let _shutdownDone = false;  // 防止关闭流程重复执行清理
let _isQuitting = false;    // 用户主动退出：不再自动拉起后端
let _sharedSecret = null;  // 运行时签名密钥（后端启动后获取，注入前端用于 HMAC 签名）
let activeCountdownWin = null;  // 倒计时安装窗口引用

// 后端崩溃自动拉起的退避状态
const _backendRestart = { attempts: 0, timer: null, lastStartAt: 0 };

// ====== 开机自启 ======
function getPythonConfigPath() {
  if (isDev) return path.join(__dirname, '..', 'config', 'config.json');
  const appData = process.env.APPDATA || path.join(app.getPath('home'), 'AppData', 'Roaming');
  return path.join(appData, 'LinYuanClaw', 'config', 'config.json');
}

function readAutoLaunchEnabled() {
  try {
    const cfg = JSON.parse(fs.readFileSync(getPythonConfigPath(), 'utf8'));
    return cfg.auto_launch !== false;
  } catch (_) {
    return true;
  }
}

function applyAutoLaunch() {
  if (isDev) return;  // 开发模式不写系统启动项
  try {
    const enabled = readAutoLaunchEnabled();
    app.setLoginItemSettings({ openAtLogin: enabled });
    writeLog(`[AutoLaunch] openAtLogin=${enabled}`);
  } catch (e) {
    writeLog(`[AutoLaunch] failed: ${e.message}`);
  }
}

// ====== 后端崩溃自动拉起 ======
function scheduleBackendRestart(reason) {
  if (_shutdownDone || _isQuitting) return;
  if (_backendRestart.timer) return;
  if (Date.now() - _backendRestart.lastStartAt > 60000) {
    _backendRestart.attempts = 0;
  }
  if (_backendRestart.attempts >= 5) {
    writeLog('[Backend] 重启次数已达上限，停止自动拉起');
    return;
  }
  const delay = Math.min(2000 * Math.pow(2, _backendRestart.attempts), 30000);
  _backendRestart.attempts += 1;
  writeLog(`[Backend] 已退出（${reason}），${delay}ms 后重启（第 ${_backendRestart.attempts}/5 次）`);
  _backendRestart.timer = setTimeout(() => {
    _backendRestart.timer = null;
    if (_shutdownDone || _isQuitting) return;
    _backendRestart.lastStartAt = Date.now();
    startPythonBackend().then(() => {
      writeLog('[Backend] 重启成功');
      onBackendRestarted();
    }).catch((err) => {
      writeLog(`[Backend] 重启失败: ${err.message}`);
      scheduleBackendRestart('spawn-failed');
    });
  }, delay);
}

function onBackendRestarted() {
  CONFIG.backendPort = readActualPort();
  _sharedSecret = null;  // 新进程会生成新的签名密钥
  setTimeout(() => {
    try { fetchSharedSecret(); } catch (_) {}
    if (mainWindow && !mainWindow.isDestroyed()) {
      const url = `http://${CONFIG.backendHost}:${CONFIG.backendPort}`;
      writeLog(`[Backend] 重新加载界面: ${url}`);
      mainWindow.loadURL(url);
    }
  }, 800);
}

// 强制终止进程树（同步，确保杀干净）
function killProcessTree(pid) {
  if (!pid) return;
  try {
    if (process.platform === 'win32') {
      // 用 spawnSync 确保同步执行完成，不会因 Electron 退出而中断
      const result = spawnSync('taskkill', ['/pid', String(pid), '/f', '/t', '/fo', 'TABLE'], {
        stdio: 'ignore',
        windowsHide: true
      });
      console.log('进程树终止完成, pid:', pid, 'status:', result.status);
    } else {
      try { process.kill(-pid, 'SIGTERM'); } catch (_) {}
    }
  } catch (e) {
    try { process.kill(pid, 'SIGKILL'); } catch (_) {}
  }
}

// 统一关闭清理（确保只执行一次）
function shutdownCleanup() {
  if (_shutdownDone) return;
  _shutdownDone = true;

  killProcessTree(pythonPid);
  killPortProcess(CONFIG.backendPort);
  pythonProcess = null;
  pythonPid = null;

  // WindInput 输入法不随软件关闭 — 用户可能还在用输入法
  // 它作为独立系统输入法继续运行，用户自己想关时手动关闭
  // 电脑关机时它会自然退出，便携版关闭时会提示是否卸载 TSF
  if (windInputProcess && windInputProcess.pid) {
    writeLog(`[WindInput] 软件退出，WindInput (pid=${windInputProcess.pid}) 保持运行`);
    windInputProcess = null;
  }
}

// 额外保险：杀掉所有占用指定端口的进程
function killPortProcess(port) {
  try {
    if (process.platform === 'win32') {
      // 先尝试杀掉端口占用的进程
      let killedAny = false;
      try {
        const output = execSync('netstat -ano', { encoding: 'utf8', windowsHide: true });
        const pids = new Set();
        for (const line of output.split('\n')) {
          if ((line.includes(`:${port}`) || line.includes(`:${port} `)) && line.includes('LISTENING')) {
            const parts = line.trim().split(/\s+/);
            const pid = parts[parts.length - 1];
            if (pid && /^\d+$/.test(pid)) {
              pids.add(pid);
            }
          }
        }
        for (const pid of pids) {
          console.log('杀死占用端口 ' + port + ' 的进程 pid:', pid);
          const r = spawnSync('taskkill', ['/pid', pid, '/f', '/t'], {
            stdio: 'ignore',
            windowsHide: true
          });
          if (r.status === 0) killedAny = true;
          else console.warn('taskkill /pid', pid, '失败, status:', r.status);
        }
      } catch (e) {
        console.error('netstat/taskkill 端口清理异常:', e.message);
      }
      
      // 杀掉所有 python.exe 进程（包括子进程树），仅在端口清理未成功时
      if (!killedAny) {
        try {
          const r = spawnSync('taskkill', ['/im', 'python.exe', '/f', '/t'], {
            stdio: 'ignore',
            windowsHide: true
          });
          console.log('taskkill /im python.exe 结果: status=' + r.status);
          if (r.status !== 0) console.warn('taskkill /im python.exe 可能失败');
        } catch (e) {
          console.error('taskkill /im python.exe 异常:', e.message);
        }
      } else {
        console.log('端口清理成功，跳过全局 python.exe 清理');
      }

      // 兜底：用 WMIC 关闭由本应用启动的 CMD 窗口（防止黑窗口残留）
      try {
        const wmicOut = execSync(
          `wmic process where "name='cmd.exe' or name='python.exe'" get ProcessId,CommandLine /format:list 2>nul`,
          { encoding: 'utf8', windowsHide: true }
        );
        const lines = wmicOut.split('\n');
        let targetPid = null;
        for (const line of lines) {
          if (line.toLowerCase().startsWith('commandline')) {
            const cmdLine = line.split('=')[1] || '';
            if (cmdLine.includes('main.py') && !cmdLine.includes('wmic') && !cmdLine.includes('taskkill')) {
              targetPid = 'pending'; // 标记下一行 PID 需要处理
            } else {
              targetPid = null;
            }
          } else if (line.toLowerCase().startsWith('processid') && line.includes('=')) {
            if (targetPid === 'pending') {
              const pid = parseInt(line.split('=')[1].trim(), 10);
              if (!isNaN(pid) && pid > 0) {
                try {
                  spawnSync('taskkill', ['/pid', String(pid), '/f', '/t'], {
                    stdio: 'ignore',
                    windowsHide: true
                  });
                  console.log('WMIC 清理: 已杀 PID=' + pid);
                } catch (_) {}
              }
            }
            targetPid = null;
          }
        }
      } catch (e) {
        console.error('WMIC 清理异常:', e.message);
      }
    }
  } catch (e) {
    console.error('killPortProcess 错误:', e);
  }
}

// 获取 Python 可执行文件路径
function getPythonPath() {
  if (isDev) {
    // 开发环境：优先使用环境变量，或自动查找虚拟环境 Python
    const envPython = process.env.PYTHON_PATH;
    if (envPython) return envPython;
    // 自动查找虚拟环境 Python（按优先级）
    const candidates = [
      // 项目级 venv
      path.join(__dirname, '..', 'python', 'venv', 'Scripts', 'python.exe'),
      path.join(__dirname, '..', '.venv', 'Scripts', 'python.exe'),
      // 旧版项目级 venv (pythonvenv)
      path.join(__dirname, '..', 'pythonvenv', 'Scripts', 'python.exe'),
    ];
    for (const p of candidates) {
      if (fs.existsSync(p)) return p;
    }
    console.error('[ERROR] Python not found. Set PYTHON_PATH env var or create a venv.');
    console.error('[ERROR] Candidates checked:', JSON.stringify(candidates));
    return null;
  } else {
    // 生产环境：使用 PyInstaller 打包后的可执行文件
    return path.join(process.resourcesPath, 'python', 'main.exe');
  }
}

// 获取后端目录路径
function getBackendDir() {
  if (isDev) {
    return path.join(__dirname, '..', 'python');
  } else {
    return path.join(process.resourcesPath, 'python');
  }
}


// 检查端口是否可用
function isPortAvailable(port) {
  return new Promise((resolve) => {
    const net = require('net');
    const server = net.createServer();
    server.once('error', () => resolve(false));
    server.once('listening', () => {
      server.close();
      resolve(true);
    });
    server.listen(port);
  });
}

// 读取 Python 后端写入的实际端口号
function readActualPort() {
  try {
    const backendDir = getBackendDir();
    const portFile = path.join(backendDir, 'logs', 'server.port');
    if (fs.existsSync(portFile)) {
      const content = fs.readFileSync(portFile, 'utf8').trim();
      const p = parseInt(content, 10);
      if (p > 0 && p < 65536) return p;
    }
  } catch (e) {
    console.warn('读取端口文件失败:', e.message);
  }
  return CONFIG.backendPort; // 回退到默认端口
}

// ====== Interception 驱动可用性检测 ======

/**
 * 检测 Interception 驱动是否可用（通过 check-driver.exe 设备句柄检测）
 * 在应用启动时调用，如果驱动不可用则弹窗提示用户。
 */
async function checkDriverOnStartup() {
  // 跳过开发环境（开发环境驱动可能已手动安装）
  if (isDev) return;

  const checkDriverPath = path.join(process.resourcesPath, '..', 'check-driver.exe');
  if (!fs.existsSync(checkDriverPath)) {
    console.warn('check-driver.exe not found, skipping driver check');
    return;
  }

  try {
    const result = spawnSync(checkDriverPath, ['check'], {
      encoding: 'utf8',
      windowsHide: true,
      timeout: 15000
    });

    if (result.status !== 0) {
      console.error('check-driver.exe exited with code:', result.status);
      return;
    }

    // 解析 JSON Lines 输出，找到最后一个 "done" 行
    const lines = (result.stdout || '').trim().split('\n').filter(l => l.trim());
    let status = null;
    for (const line of lines.reverse()) {
      try {
        const obj = JSON.parse(line);
        if (obj.s === 'done') {
          status = obj;
          break;
        }
      } catch (_) {}
    }

    if (!status) return;

    if (status.r === 'ok') {
      console.log(`[Driver] Interception driver OK (kb=${status.kb_n}, ms=${status.ms_n})`);
      return;
    }

    // 驱动不可用
    console.warn('[Driver] Interception driver NOT available:', JSON.stringify(status));

    const response = dialog.showMessageBoxSync({
      type: 'info',
      title: 'Lin渊Claw',
      message: '需要安装剩余运行环境',
      detail: '如果不安装，软件可能无法正常使用。',
      buttons: ['安装', '跳过'],
      noLink: true,
      defaultId: 0,
      cancelId: 1
    });

    if (response === 0) {
      // 用户选择"安装" → 运行安装程序
      await repairDriver(checkDriverPath);
    }
  } catch (e) {
    console.error('Driver check failed:', e.message);
  }
}

/**
 * 运行驱动修复流程
 */
async function repairDriver(checkDriverPath) {
  const installerPath = path.join(process.resourcesPath, '..', 'install-interception.exe');

  // 后台启动安装，不等结果
  spawn(checkDriverPath, ['install', installerPath], {
    windowsHide: true,
    detached: true,
    stdio: 'ignore'
  }).unref();

  // 创建倒计时窗口
  activeCountdownWin = new BrowserWindow({
    width: 360,
    height: 220,
    frame: false,
    resizable: false,
    alwaysOnTop: false,
    center: true,
    skipTaskbar: false,
    minimizable: true,
    maximizable: false,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, 'assets', 'countdown-preload.js')
    }
  });

  activeCountdownWin.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(`
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
*{margin:0;padding:0;box-sizing:border-box;}
body{font-family:'Microsoft YaHei',sans-serif;background:#1a1a2e;color:#fff;display:flex;align-items:center;justify-content:center;height:100vh;overflow:hidden;border-radius:8px;user-select:none;-webkit-app-region:drag;}
.wrap{text-align:center;padding:24px;-webkit-app-region:no-drag;position:relative;}
.title{font-size:15px;color:#a0a0b0;margin-bottom:20px;}
.timer{font-size:42px;font-weight:700;color:#22d3ee;font-variant-numeric:tabular-nums;margin-bottom:16px;}
.bar-bg{width:100%;height:5px;background:#333;border-radius:3px;overflow:hidden;margin-bottom:20px;}
.bar{height:100%;background:linear-gradient(90deg,#22d3ee,#a78bfa);border-radius:3px;transition:width 1s linear;width:100%;}
.close-btn{display:none;padding:8px 36px;background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.15);border-radius:6px;color:#a0a0b0;font-size:14px;cursor:pointer;transition:all .2s;-webkit-app-region:no-drag;}
.close-btn:hover{background:rgba(255,255,255,0.15);color:#fff;}
.min-btn{position:absolute;top:8px;right:12px;width:28px;height:28px;display:flex;align-items:center;justify-content:center;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.1);border-radius:6px;color:#888;font-size:16px;cursor:pointer;transition:all .2s;line-height:1;-webkit-app-region:no-drag;}
.min-btn:hover{background:rgba(255,255,255,0.12);color:#fff;}
</style>
</head>
<body>
<div class="wrap">
  <div class="min-btn" onclick="window.countdownAPI.minimize()">-</div>
  <div class="title">正在安装运行环境，倒计时是为了在安装过程中自动适配电脑</div>
  <div class="timer" id="t">2:00</div>
  <div class="bar-bg"><div class="bar" id="bar"></div></div>
  <div class="close-btn" id="closeBtn" onclick="window.countdownAPI.close()">确定</div>
</div>
<script>
var total=120,el=document.getElementById('t'),bar=document.getElementById('bar'),closeBtn=document.getElementById('closeBtn');
var iv=setInterval(function(){
  total--;
  if(total<=0){clearInterval(iv);el.textContent='0:00';bar.style.width='0%';closeBtn.style.display='inline-block';closeBtn.textContent='确定';}
  else{var m=Math.floor(total/60),s=total%60;el.textContent=m+':'+(s<10?'0':'')+s;bar.style.width=(total/120*100)+'%';}
},1000);
</script>
</body>
</html>
`)}`);

  activeCountdownWin.setMenu(null);

  // 2分钟后关闭倒计时，弹重启提示
  await new Promise(resolve => setTimeout(resolve, 120000));

  if (activeCountdownWin && !activeCountdownWin.isDestroyed()) {
    activeCountdownWin.close();
  }
  activeCountdownWin = null;

  dialog.showMessageBoxSync({
    type: 'info',
    title: 'Lin渊Claw',
    message: '安装完成，请重启电脑后即可正常使用。',
    buttons: ['确定']
  });
}

// 启动 WindInput 清风五笔输入法（便携版）
// ====== WindInput TSF 输入法注册 ======
// 检查 TSF 是否已完整注册：
//   1. CLSID InprocServer32 路径匹配（regsvr32 产生）
//   2. TIP 注册存在（InstallLayoutOrTip 产生，输入法列表依赖此注册）
// 两者缺一不可——仅有 CLSID 而缺少 TIP 时，输入法不会出现在系统输入法列表中
function isTsfRegistered(windInputDir) {
  try {
    const tsfDllPath = path.join(windInputDir, 'wind_tsf.dll');
    const CLSID = '{99C2EE30-5C57-45A2-9C63-FB54B34FD90A}';

    // 检查 1: CLSID InprocServer32 路径是否匹配
    const regKey = `HKLM\\SOFTWARE\\Classes\\CLSID\\${CLSID}\\InprocServer32`;
    let clsidMatch = false;
    try {
      const result = execSync(`reg query "${regKey}" /ve`, { encoding: 'utf8', windowsHide: true });
      const match = result.match(/REG_SZ\s+(.+)/i);
      if (match && match[1]) {
        const registeredPath = match[1].trim();
        if (registeredPath.toLowerCase() === tsfDllPath.toLowerCase()) {
          clsidMatch = true;
        } else {
          writeLog(`[WindInput] TSF CLSID 已注册但路径不匹配: 注册=${registeredPath}, 期望=${tsfDllPath}`);
        }
      }
    } catch (_) {
      writeLog('[WindInput] TSF CLSID 未注册（InprocServer32 不存在）');
    }

    if (!clsidMatch) return false;

    // 检查 2: TIP 注册是否存在
    // InstallLayoutOrTip 会在 HKLM\SOFTWARE\Microsoft\CTF\TIP\ 下创建以 CLSID 命名的子键
    const tipRegKey = `HKLM\\SOFTWARE\\Microsoft\\CTF\\TIP\\${CLSID}`;
    try {
      execSync(`reg query "${tipRegKey}"`, { encoding: 'utf8', windowsHide: true });
      writeLog('[WindInput] TSF 注册完整（CLSID + TIP 均存在）');
      return true;
    } catch (_) {
      writeLog('[WindInput] TSF CLSID 已注册但 TIP 缺失！输入法不会出现在系统列表中，需要重新注册');
      return false;
    }
  } catch (e) {
    writeLog(`[WindInput] isTsfRegistered 异常: ${e.message}`);
    return false;
  }
}

// 以管理员权限运行 TSF 注册脚本
function registerTsfElevated(windInputDir) {
  const ps1Path = path.join(windInputDir, 'register_tsf.ps1');
  if (!fs.existsSync(ps1Path)) {
    writeLog(`[WindInput] 注册脚本不存在: ${ps1Path}`);
    return false;
  }

  try {
    // 使用 PowerShell 执行注册脚本（会触发 UAC 提权）
    // 注意：Start-Process -Verb RunAs 传递中文路径参数时编码会损坏
    // v6: NSIS 安装阶段已注册 TSF，PS1 仅作回退
    // 将 PS1 复制到 %TEMP%（ASCII 路径），避免中文路径编码问题
    const tempPs1Path = path.join(process.env.TEMP || process.env.TMP || '', 'linyuanclaw_register_tsf.ps1');
    try {
      fs.copyFileSync(ps1Path, tempPs1Path);
    } catch (copyErr) {
      writeLog(`[WindInput] 复制 PS1 到 TEMP 失败: ${copyErr.message}，使用原路径`);
    }
    const actualPs1Path = fs.existsSync(tempPs1Path) ? tempPs1Path : ps1Path;

    // WindInputDir 通过临时文件传递，避免 Start-Process 命令行参数编码损坏
    const tempDirFile = path.join(process.env.TEMP || process.env.TMP || '', 'linyuanclaw_windinput_dir.txt');
    try {
      fs.writeFileSync(tempDirFile, windInputDir, 'utf8');
    } catch (writeErr) {
      writeLog(`[WindInput] 写入路径文件失败: ${writeErr.message}`);
    }

    const psCmd = `Start-Process powershell -ArgumentList '-ExecutionPolicy Bypass -WindowStyle Hidden -File "${actualPs1Path}" -Action register -WindInputDirFromFile "${tempDirFile}"' -Verb RunAs -Wait -WindowStyle Hidden`;
    execSync(psCmd, { encoding: 'utf8', windowsHide: true, shell: 'powershell.exe' });
    writeLog('[WindInput] TSF 注册脚本已执行');

    // 读取注册脚本产生的诊断日志（写入 %TEMP% 目录，避免 Program Files 权限问题）
    try {
      const tsfLogPath = path.join(process.env.TEMP || process.env.TMP || '', 'linyuanclaw_tsf_register.log');
      if (fs.existsSync(tsfLogPath)) {
        const tsfLog = fs.readFileSync(tsfLogPath, 'utf8').trim();
        if (tsfLog) {
          const lines = tsfLog.split('\n').filter(l => l.trim());
          for (const line of lines) {
            writeLog(`[WindInput][TSF诊断] ${line.trim()}`);
          }
        }
      }
    } catch (readErr) {
      writeLog(`[WindInput] 读取 TSF 诊断日志失败: ${readErr.message}`);
    }

    return true;
  } catch (e) {
    writeLog(`[WindInput] TSF 注册脚本执行失败: ${e.message}`);
    return false;
  }
}

function startWindInput() {
  if (isDev) {
    writeLog('[WindInput] 开发模式，跳过自动启动');
    return;
  }
  try {
    const windInputDir = path.join(process.resourcesPath, 'windinput');

    // ====== TSF 输入法注册检查 ======
    // v6: TSF 注册主要在 NSIS 安装阶段完成（安装器已有管理员权限）
    // 这里只做检查，如果注册缺失则回退尝试 UAC 提权注册
    const tsfDll = path.join(windInputDir, 'wind_tsf.dll');
    if (fs.existsSync(tsfDll)) {
      if (!isTsfRegistered(windInputDir)) {
        writeLog('[WindInput] TSF 注册不完整（CLSID 或 TIP 缺失），尝试运行时注册...');
        // 回退：尝试通过 UAC 提权注册（可能因 UAC 对话框被忽略而失败）
        registerTsfElevated(windInputDir);
        // 注册后再次检查
        if (isTsfRegistered(windInputDir)) {
          writeLog('[WindInput] TSF 运行时注册成功 ✓');
        } else {
          writeLog('[WindInput] TSF 运行时注册失败，请尝试重新安装应用（安装时会自动注册）');
        }
      } else {
        writeLog('[WindInput] TSF 已完整注册 ✓');
      }
    } else {
      writeLog('[WindInput] wind_tsf.dll 不存在，跳过 TSF 注册');
    }

    // ====== 清理 APPDATA 旧配置（防止过时的 schema 引用覆盖内置配置）======
    // WindInput 配置优先级：代码默认值 → 内置 config → APPDATA 用户 config
    // 如果 APPDATA 中的 config.yaml 引用了不存在的 schema 或缺少 schema.active，
    // 输入法将无法正常工作。检测到不匹配时删除整个 APPDATA\WindInput 目录，
    // 让引擎从内置 config 重新生成。
    try {
      const appdataWindInput = path.join(process.env.APPDATA || '', 'WindInput');
      const appdataConfig = path.join(appdataWindInput, 'config.yaml');
      if (fs.existsSync(appdataConfig)) {
        const configContent = fs.readFileSync(appdataConfig, 'utf8');
        let needsCleanup = false;

        // 检查是否引用了已删除的 schema（wubi86_pinyin 在 GPL 清理中被删除）
        if (configContent.includes('wubi86_pinyin')) {
          writeLog('[WindInput] APPDATA config 引用了已删除的 wubi86_pinyin，需要清理');
          needsCleanup = true;
        }

        // 检查是否缺少 schema.active（引擎不知道默认激活哪个方案）
        if (!configContent.includes('active')) {
          writeLog('[WindInput] APPDATA config 缺少 schema.active，需要清理');
          needsCleanup = true;
        }

        // 检查是否引用了旧版自定义方案（linyuan_wubi / linyuan 不在新包中）
        if (configContent.includes('linyuan_wubi')) {
          writeLog('[WindInput] APPDATA config 引用了旧版 linyuan_wubi 方案，需要清理');
          needsCleanup = true;
        }

        if (needsCleanup) {
          writeLog('[WindInput] 删除过时的 APPDATA\\WindInput 配置，让引擎从内置配置重新生成...');
          try {
            fs.rmSync(appdataWindInput, { recursive: true, force: true });
            writeLog('[WindInput] APPDATA\\WindInput 已清理 ✓');
          } catch (rmErr) {
            writeLog(`[WindInput] 清理 APPDATA 失败（可能文件被锁定）: ${rmErr.message}`);
          }
        }
      }
    } catch (configErr) {
      writeLog(`[WindInput] 检查 APPDATA 配置时出错: ${configErr.message}`);
    }

    // ====== 启动 WindInput 引擎 ======
    // 优先使用自定义版 wind_input.exe（带 Dict.LookupCandidates RPC），
    // 回退到原始版 wind_portable.exe
    let windInputExe = path.join(windInputDir, 'wind_input.exe');
    let processName = 'wind_input.exe';
    if (!fs.existsSync(windInputExe)) {
      windInputExe = path.join(windInputDir, 'wind_portable.exe');
      processName = 'wind_portable.exe';
      writeLog('[WindInput] 自定义引擎不存在，回退到便携版');
    }

    if (!fs.existsSync(windInputExe)) {
      writeLog(`[WindInput] 便携版不存在: ${windInputExe}`);
      return;
    }

    // 检查是否已在运行（检查 wind_input.exe 和 wind_portable.exe 都算）
    try {
      const taskList = execSync('tasklist', { encoding: 'utf8', windowsHide: true });
      if (taskList.includes('wind_input.exe') || taskList.includes('wind_portable.exe')) {
        writeLog('[WindInput] 已在运行，跳过启动');
        return;
      }
    } catch (_) { /* 忽略检查失败 */ }

    // 直接启动 WindInput 引擎（自定义版或原始版）
    windInputProcess = spawn(windInputExe, [], {
      cwd: windInputDir,
      env: { ...process.env },
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: false,  // 输入法需要显示界面
      detached: true       // 独立进程，Electron退出后不自动关闭
    });

    windInputProcess.unref();  // 不阻止 Electron 退出
    writeLog(`[WindInput] 已启动 (${processName}), pid=${windInputProcess.pid}`);

    windInputProcess.on('error', (err) => {
      writeLog(`[WindInput] 启动失败: ${err.message}`);
      windInputProcess = null;
    });
  } catch (e) {
    writeLog(`[WindInput] 启动异常: ${e.message}`);
  }
}

// 启动 Python 后端
async function startPythonBackend() {
  const backendDir = getBackendDir();
  const pythonPath = getPythonPath();

  writeLog(`Python path: ${pythonPath}`);
  writeLog(`Backend dir: ${backendDir}`);
  writeLog(`Python exists: ${pythonPath ? fs.existsSync(pythonPath) : 'null path'}`);

  // 检查是否已有进程占用端口
  const portAvailable = await isPortAvailable(CONFIG.backendPort);
  writeLog(`Port ${CONFIG.backendPort} available: ${portAvailable}`);
  if (!portAvailable) {
    writeLog(`Port ${CONFIG.backendPort} occupied, killing...`);
    killPortProcess(CONFIG.backendPort);
    for (let i = 0; i < 10; i++) {
      await new Promise(r => setTimeout(r, 300));
      if (await isPortAvailable(CONFIG.backendPort)) {
        writeLog(`Port ${CONFIG.backendPort} freed after ${(i+1)*0.3}s`);
        break;
      }
    }
    if (!await isPortAvailable(CONFIG.backendPort)) {
      writeLog(`Port ${CONFIG.backendPort} still occupied, skip backend start`);
      return true;
    }
  }

  const _spawnStart = Date.now();
  return new Promise((resolve, reject) => {
    try {
      if (!pythonPath || !fs.existsSync(pythonPath)) {
        const err = new Error(`Python 不存在: ${pythonPath}`);
        writeLog(`FATAL: ${err.message}`);
        reject(err);
        return;
      }
      writeLog(`Spawning Python: ${pythonPath}`);
      const spawnArgs = isDev ? ['main.py'] : [];
      pythonProcess = spawn(pythonPath, spawnArgs, {
        cwd: backendDir,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
        stdio: ['pipe', 'pipe', 'pipe'],
        windowsHide: true,
        detached: false
      });
      pythonProcess.stdin.end();
      pythonPid = pythonProcess.pid;
      _backendRestart.lastStartAt = Date.now();
      writeLog(`Python spawned, pid=${pythonPid}, took ${Date.now() - _spawnStart}ms`);

      let _resolved = false;
      const _doResolve = () => {
        if (_resolved) return;
        _resolved = true;
        writeLog(`Python backend ready, total ${Date.now() - _spawnStart}ms`);
        resolve(true);
      };

      pythonProcess.stdout.on('data', (data) => {
        const output = data.toString();
        writeLog(`[Python:stdout] ${output.trim()}`);
        process.stdout.write(output);  // 转发到终端窗口
        if (output.includes('Running on') || output.includes('127.0.0.1:' + CONFIG.backendPort) || output.includes('端口')) {
          _doResolve();
        }
      });

      pythonProcess.stderr.on('data', (data) => {
        const output = data.toString();
        writeLog(`[Python:stderr] ${output.trim()}`);
        process.stdout.write(output);  // 转发到终端窗口
        if (output.includes('端口') || output.includes('Running on') || output.includes('Uvicorn running')) {
          _doResolve();
        }
      });

      pythonProcess.on('error', (err) => {
        writeLog(`Python spawn ERROR: ${err.message}`);
        scheduleBackendRestart('spawn-error');
        reject(err);
      });

      pythonProcess.on('close', (code) => {
        writeLog(`Python process exited, code=${code}`);
        pythonProcess = null;
        pythonPid = null;
        scheduleBackendRestart(`code=${code}`);
      });

      // 超时检测
      setTimeout(() => {
        if (!_resolved) {
          writeLog(`Python backend 5s timeout, forcing continue, total ${Date.now() - _spawnStart}ms`);
          _resolved = true;
          resolve(true);
        }
      }, 5000);

    } catch (err) {
      writeLog(`Python start EXCEPTION: ${err.message}\n${err.stack}`);
      reject(err);
    }
  });
}


// 创建主窗口
// 读取保存的窗口状态（尺寸+位置）
function getSavedWindowState() {
  try {
    const userDataPath = app.getPath('userData');
    const sizeFile = path.join(userDataPath, 'window-size.json');
    if (fs.existsSync(sizeFile)) {
      const data = JSON.parse(fs.readFileSync(sizeFile, 'utf8'));
      return { width: data.width, height: data.height, x: data.x, y: data.y };
    }
  } catch (e) {}
  return null;
}

// 保存窗口状态（尺寸+位置）
function saveWindowState(bounds) {
  try {
    const userDataPath = app.getPath('userData');
    const sizeFile = path.join(userDataPath, 'window-size.json');
    fs.writeFileSync(sizeFile, JSON.stringify({ width: bounds.width, height: bounds.height, x: bounds.x, y: bounds.y }));
  } catch (e) {}
}

// 删除保存的窗口状态
function clearSavedWindowState() {
  try {
    const userDataPath = app.getPath('userData');
    const sizeFile = path.join(userDataPath, 'window-size.json');
    if (fs.existsSync(sizeFile)) fs.unlinkSync(sizeFile);
  } catch (e) {}
}
function clearSavedWindowSize() {
  clearSavedWindowState();
}

// ====== 紧急备用窗口（透明窗口完全不可见时的终极兜底）======
// 如果透明窗口在多次尝试后仍然不可见，创建一个非透明的窗口
// 非透明窗口一定能在桌面显示，确保用户不会遇到"只有任务栏图标"的问题
let _fallbackCreated = false;
function createFallbackWindow() {
  if (_fallbackCreated) return;
  _fallbackCreated = true;

  try {
    // 如果主窗口存在，先关闭
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.destroy();
      mainWindow = null;
    }

    const fallbackUrl = `http://${CONFIG.backendHost}:${CONFIG.backendPort}`;
    const fallbackHTML = `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
*{margin:0;padding:0;box-sizing:border-box;}
html,body{width:100%;height:100%;overflow:hidden;background:#0a0a14;}
body{font-family:'Microsoft YaHei',sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;color:#a0a0b0;user-select:none;}
.spinner{width:36px;height:36px;border:3px solid rgba(255,255,255,0.08);border-top-color:#22d3ee;border-radius:50%;animation:spin .8s linear infinite;margin-bottom:20px;}
@keyframes spin{to{transform:rotate(360deg);}}
.text{font-size:14px;letter-spacing:1px;}
.notice{font-size:11px;color:#555;margin-top:16px;max-width:300px;text-align:center;line-height:1.5;}
.dots::after{content:'';animation:dots 1.5s steps(4,end) infinite;}
@keyframes dots{0%{content:'';}25%{content:'.';}50%{content:'..';}75%{content:'...';}100%{content:'';}}
</style>
</head>
<body>
<div class="spinner"></div>
<div class="text">正在启动服务<span class="dots"></span></div>
<div class="notice">如果界面显示异常，请尝试重启软件或联系技术支持。</div>
<script>
var tried=0,maxTries=60,interval=null;
function tryConnect(){
  tried++;
  var xhr=new XMLHttpRequest();
  xhr.open('GET','${fallbackUrl}/?_ping='+Date.now(),true);
  xhr.timeout=3000;
  xhr.onload=function(){
    if(xhr.status===200||xhr.status<400){clearInterval(interval);location.replace('${fallbackUrl}');}
    else{nextTry();}
  };
  xhr.onerror=nextTry;
  xhr.ontimeout=nextTry;
  xhr.send();
}
function nextTry(){if(tried>=maxTries){clearInterval(interval);}}
interval=setInterval(tryConnect,2000);
tryConnect();
</script>
</body>
</html>`;

    mainWindow = new BrowserWindow({
      width: CONFIG.windowWidth,
      height: CONFIG.windowHeight,
      minWidth: CONFIG.minWidth,
      minHeight: CONFIG.minHeight,
      frame: false,
      transparent: false,       // 非透明！保证一定可见
      backgroundColor: '#0a0a14', // 实色背景
      show: true,               // 直接显示，不再等
      webPreferences: {
        nodeIntegration: false,
        contextIsolation: true,
        preload: path.join(__dirname, 'preload.js'),
        webSecurity: true,
        sandbox: true
      },
      icon: windowIcon,
    });

    mainWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(fallbackHTML)}`);
    mainWindow.focus();
    writeLog('[WindowShow] Fallback window created (non-transparent)');
  } catch (err) {
    writeLog(`[WindowShow] Fallback window FAILED: ${err.message}`);
    // 最后的绝望措施：弹系统对话框
    try {
      dialog.showErrorBox('Lin渊Claw 启动异常', '窗口无法正常显示，请尝试：\n1. 右键任务栏图标→最大化\n2. 重启软件\n3. 联系技术支持');
    } catch (_) {}
  }
}

function createWindow() {
  // 启动时始终用登录界面默认尺寸 400×600，登录成功后 unlock-window 再恢复用户尺寸
  // 不再清除窗口状态文件，以便 unlock-window 可以恢复位置

  // ====== 窗口显示策略（彻底解决"任务栏有图标但桌面看不到窗口"问题）======
  // 根因：transparent:true + backgroundColor:'#00000000' 使窗口完全透明，
  //       如果页面内容未渲染（后端未就绪/加载失败），窗口就是隐形的。
  //       之前的 show:false + 等 did-finish-load 才 show，在页面加载失败时
  //       窗口永远不可见。
  //
  // 修复：
  //   1. 先加载本地 loading 页（data: URL，不依赖网络，有实色背景 #0a0a14）
  //   2. 窗口创建后 200ms 就 show()，不再等 did-finish-load
  //   3. 每 1 秒检测窗口是否可见，不可见就强制 show+focus
  //   4. 5 秒后如果窗口仍然不可见，紧急创建非透明备用窗口
  //   5. 后端就绪后 loading 页自动跳转到真正的页面

  mainWindow = new BrowserWindow({
    width: CONFIG.windowWidth,
    height: CONFIG.windowHeight,
    minWidth: CONFIG.minWidth,
    minHeight: CONFIG.minHeight,
    frame: false,
    transparent: true,
    backgroundColor: '#00000000',
    titleBarStyle: 'hidden',
    trafficLightPosition: { x: 12, y: 12 },
    show: false,
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, 'preload.js'),
      webSecurity: true,
      allowRunningInsecureContent: false,
      enableRemoteModule: false,
      sandbox: true,
      paintWhenHidden: true
    },
    icon: windowIcon,
  });

  // ====== 调试快捷键兜底 ======
  // Electron 默认菜单把 Ctrl+Y 当成 Redo，页面收不到 keydown。
  // 在主进程拦截两步快捷键（Ctrl+Y → 2 秒内 Ctrl+7），并阻止菜单动作。
  let _debugCtrlYAt = 0;
  mainWindow.webContents.on('before-input-event', (event, input) => {
    if (input.type !== 'keyDown' || !input.control || input.shift || input.alt || input.meta) return;
    const key = String(input.key || '').toLowerCase();
    const code = String(input.code || '');
    if (key === 'y' || code === 'KeyY') {
      event.preventDefault();
      _debugCtrlYAt = Date.now();
      return;
    }
    if ((key === '7' || code === 'Digit7') && _debugCtrlYAt && Date.now() - _debugCtrlYAt < 2000) {
      _debugCtrlYAt = 0;
      event.preventDefault();
      mainWindow.webContents.executeJavaScript(
        "if (typeof toggleDebugLog === 'function') toggleDebugLog();"
      ).catch(() => {});
    }
  });

  // ====== 强制窗口显示（3 层保险）======
  // 第 1 层：200ms 后强制 show（不等 did-finish-load）
  //         透明窗口的 loading 页面有实色背景，show 后立即可见
  setTimeout(() => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.show();
      mainWindow.focus();
      writeLog('[WindowShow] Force show after 200ms');
    }
  }, 200);

  // 第 2 层：每 1.5 秒检查窗口是否可见，不可见就强制 show+focus+moveTop
  let _visibilityCheckCount = 0;
  const _visibilityCheck = setInterval(() => {
    _visibilityCheckCount++;
    if (!mainWindow || mainWindow.isDestroyed()) {
      clearInterval(_visibilityCheck);
      return;
    }
    if (mainWindow.isVisible() && !mainWindow.isMinimized()) {
      // 窗口可见了，停止检查
      clearInterval(_visibilityCheck);
      writeLog(`[WindowShow] Visibility confirmed after ${_visibilityCheckCount} checks`);
      return;
    }
    // 强制显示
    writeLog(`[WindowShow] Window still not visible (check #${_visibilityCheckCount}), forcing show+focus`);
    if (mainWindow.isMinimized()) mainWindow.restore();
    mainWindow.show();
    mainWindow.focus();
    mainWindow.moveTop();
    // 5 次检查（7.5 秒）后仍不可见 → 紧急创建非透明备用窗口
    if (_visibilityCheckCount >= 5) {
      clearInterval(_visibilityCheck);
      writeLog('[WindowShow] EMERGENCY: Window still invisible after 7.5s, creating fallback window');
      createFallbackWindow();
    }
  }, 1500);

  // 第 3 层：did-finish-load 作为额外触发（backup）
  mainWindow.webContents.once('did-finish-load', () => {
    writeLog('[WindowShow] did-finish-load fired');
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.show();
      mainWindow.focus();
    }
  });

  // 调试：监控窗口焦点和最小化事件，排查"点击其他窗口后自动缩小"问题
  mainWindow.on('blur', () => {
    writeLog('[WindowEvent] blur - 窗口失去焦点');
  });
  mainWindow.on('focus', () => {
    writeLog('[WindowEvent] focus - 窗口获得焦点');
  });
  mainWindow.on('minimize', () => {
    writeLog('[WindowEvent] minimize - 窗口被最小化');
  });
  mainWindow.on('restore', () => {
    writeLog('[WindowEvent] restore - 窗口从最小化恢复');
  });

  // ====== 页面加载策略：本地 loading → 后端就绪后跳转 ======
  // 问题：transparent:true 窗口直接加载 http://127.0.0.1:9527，后端未就绪时
  // 页面空白 → 透明窗口完全不可见 → 只有任务栏图标
  // 修复：先加载内嵌的本地 loading 页面（不依赖网络），窗口立即可见，
  //       后端就绪后通过 JS 跳转到真正的页面

  // 内嵌 loading 页面 HTML（完全不依赖外部资源，确保窗口一定可见）
  const loadingHTML = `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
*{margin:0;padding:0;box-sizing:border-box;}
html,body{width:100%;height:100%;overflow:hidden;background:#0a0a14;}
body{font-family:'Microsoft YaHei','Segoe UI',sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;color:#a0a0b0;user-select:none;}
.spinner{width:36px;height:36px;border:3px solid rgba(255,255,255,0.08);border-top-color:#22d3ee;border-radius:50%;animation:spin .8s linear infinite;margin-bottom:20px;}
@keyframes spin{to{transform:rotate(360deg);}}
.text{font-size:14px;letter-spacing:1px;}
.dots::after{content:'';animation:dots 1.5s steps(4,end) infinite;}
@keyframes dots{0%{content:'';}25%{content:'.';}50%{content:'..';}75%{content:'...';}100%{content:'';}}
.err{color:#ef4444;font-size:13px;margin-top:12px;display:none;max-width:280px;text-align:center;line-height:1.5;}
.retry-btn{margin-top:16px;padding:8px 24px;background:rgba(34,211,238,0.1);border:1px solid rgba(34,211,238,0.3);border-radius:6px;color:#22d3ee;font-size:13px;cursor:pointer;display:none;transition:all .2s;}
.retry-btn:hover{background:rgba(34,211,238,0.2);}
</style>
</head>
<body>
<div class="spinner" id="spin"></div>
<div class="text">正在启动服务<span class="dots"></span></div>
<div class="err" id="err"></div>
<button class="retry-btn" id="retryBtn" onclick="retryBtn.style.display='none';spin.style.display='block';document.querySelector('.text').textContent='正在启动服务';err.style.display='none';tried=0;interval=setInterval(tryConnect,2000);tryConnect();">重新连接</button>
<script>
var backendUrl='http://${CONFIG.backendHost}:${CONFIG.backendPort}';
var tried=0,maxTries=60,interval=null;
function tryConnect(){
  tried++;
  var xhr=new XMLHttpRequest();
  xhr.open('GET',backendUrl+'/?_ping='+Date.now(),true);
  xhr.timeout=3000;
  xhr.onload=function(){
    if(xhr.status===200||xhr.status<400){
      clearInterval(interval);
      location.replace(backendUrl);
    }else{nextTry();}
  };
  xhr.onerror=nextTry;
  xhr.ontimeout=nextTry;
  xhr.send();
}
function nextTry(){
  if(tried>=maxTries){
    clearInterval(interval);
    document.getElementById('spin').style.display='none';
    document.querySelector('.text').textContent='服务启动失败';
    document.getElementById('err').style.display='block';
    document.getElementById('err').textContent='后端服务未能正常启动，请尝试重启软件。如问题持续，请联系技术支持。';
    document.getElementById('retryBtn').style.display='inline-block';
    tried=0;
    return;
  }
}
interval=setInterval(tryConnect,2000);
tryConnect();
</script>
</body>
</html>`;

  // 先加载本地 loading 页面（窗口立即可见）
  // 注：缓存策略在主进程轮询中实现——轮询成功后保存缓存标记，下次启动时
  // Electron 的 HTTP 磁盘缓存会让 loadURL 更快
  mainWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(loadingHTML)}`);

  // 生产环境：版本变更时清除旧缓存，确保更新生效
  // 注：不在每次导航时都清缓存——这会导致每次启动都重新下载所有前端资源（很慢）
  // 改为：只在版本号变更时清除缓存
  if (!isDev) {
    const _cacheMetaPath = path.join(app.getPath('userData'), 'page_cache', 'meta.json');
    let _shouldClearCache = false;
    try {
      if (fs.existsSync(_cacheMetaPath)) {
        const meta = JSON.parse(fs.readFileSync(_cacheMetaPath, 'utf8'));
        if (meta.version && meta.version !== app.getVersion()) {
          _shouldClearCache = true;
          writeLog(`[Cache] Version changed: ${meta.version} → ${app.getVersion()}, clearing cache`);
        }
      }
    } catch (_) {}
    if (_shouldClearCache) {
      mainWindow.webContents.session.clearCache().catch(() => {});
    }
  }

  // 后端页面加载失败时，显示错误提示而不是空白透明窗口
  mainWindow.webContents.on('did-fail-load', (event, errorCode, errorDesc, validatedURL) => {
    if (validatedURL && validatedURL.startsWith('http://')) {
      writeLog(`[PageLoad] FAILED: ${errorDesc} (${errorCode}) for ${validatedURL}`);
      // 加载一个本地错误页面，而不是让窗口保持空白透明
      const errHTML = `<!DOCTYPE html><html><head><meta charset="utf-8"><style>
*{margin:0;padding:0;box-sizing:border-box;}
html,body{width:100%;height:100%;overflow:hidden;background:#0a0a14;}
body{font-family:'Microsoft YaHei',sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;color:#a0a0b0;}
.icon{font-size:48px;margin-bottom:16px;color:#ef4444;}
.text{font-size:14px;margin-bottom:8px;}
.detail{font-size:12px;color:#666;max-width:300px;text-align:center;line-height:1.5;margin-bottom:20px;}
.btn{padding:8px 24px;background:rgba(34,211,238,0.1);border:1px solid rgba(34,211,238,0.3);border-radius:6px;color:#22d3ee;font-size:13px;cursor:pointer;transition:all .2s;}
.btn:hover{background:rgba(34,211,238,0.2);}
</style></head><body>
<div class="icon">⚠</div>
<div class="text">页面加载失败</div>
<div class="detail">${errorDesc}</div>
<button class="btn" onclick="location.replace('http://${CONFIG.backendHost}:${CONFIG.backendPort}')">重新加载</button>
</body></html>`;
      mainWindow.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(errHTML)}`);
    }
  });

  // 最大化状态变化时通知渲染进程
  mainWindow.on('maximize', () => {
    mainWindow?.webContents.send('maximize-change', true);
  });
  mainWindow.on('unmaximize', () => {
    mainWindow?.webContents.send('maximize-change', false);
  });

  // 处理外部链接（window.open 触发）
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });

  // 处理渲染进程通过 IPC 请求打开外部链接
  ipcMain.handle('open-external', (_event, url) => {
    if (typeof url === 'string' && (url.startsWith('https://') || url.startsWith('http://'))) {
      shell.openExternal(url);
    }
  });

  // 开发工具（开发环境）— 延迟到页面加载完成后打开，避免拖慢启动
  if (isDev) {
    mainWindow.webContents.once('did-finish-load', () => {
      mainWindow.webContents.openDevTools({ mode: 'detach' });
    });
  }

  // 生产环境：禁止通过快捷键/代码/调试端口打开 DevTools
  if (!isDev) {
    mainWindow.webContents.on('before-input-event', (_event, input) => {
      if (input.control && input.shift && input.key.toLowerCase() === 'i') {
        _event.preventDefault();
      }
      if (input.key === 'F12') {
        _event.preventDefault();
      }
    });
    // 运行时兜底：任何方式打开 DevTools 都立即关闭
    mainWindow.webContents.on('devtools-opened', () => {
      mainWindow.webContents.closeDevTools();
    });
  }

  // 全局窗口快捷键（开发+生产都生效）
  mainWindow.webContents.on('before-input-event', (_event, input) => {
    // F11 → 最大化/恢复
    if (input.key === 'F11' && !input.control && !input.alt && !input.shift && !input.meta) {
      _event.preventDefault();
      if (mainWindow.isMaximized()) {
        mainWindow.unmaximize();
      } else {
        _preMaximizeBounds = mainWindow.getBounds();
        mainWindow.maximize();
      }
    }
    // Alt+Space → 系统菜单
    if (input.key === ' ' && input.alt && !input.control && !input.shift && !input.meta) {
      _event.preventDefault();
      const bounds = mainWindow.getBounds();
      const isMax = mainWindow.isMaximized();
      const template = [
        { label: '恢复(R)', enabled: isMax, click: () => { mainWindow.unmaximize(); } },
        { type: 'separator' },
        { label: '最小化(N)', click: () => { mainWindow.minimize(); } },
        { label: '最大化(X)', enabled: !isMax, click: () => { _preMaximizeBounds = mainWindow.getBounds(); mainWindow.maximize(); } },
        { type: 'separator' },
        { label: '关闭(C)', click: () => { mainWindow.close(); } }
      ];
      Menu.buildFromTemplate(template).popup({ window: mainWindow, x: 10, y: 40 });
    }
  });

  // 窗口关闭前保存状态（位置+尺寸）
  mainWindow.on('close', () => {
    if (!mainWindow.isMaximized()) {
      saveWindowState(mainWindow.getBounds());
    }
  });

  // 窗口大小改变时保存状态
  mainWindow.on('resize', () => {
    if (!mainWindow.isMaximized()) {
      saveWindowState(mainWindow.getBounds());
    }
  });

  // 窗口移动时保存位置
  mainWindow.on('move', () => {
    if (!mainWindow.isMaximized()) {
      saveWindowState(mainWindow.getBounds());
    }
  });
  
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

// IPC 处理
ipcMain.handle('minimize-window', () => {
  mainWindow?.minimize();
});

ipcMain.handle('maximize-window', () => {
  if (mainWindow?.isMaximized()) {
    mainWindow.unmaximize();
  } else {
    // 保存最大化前的位置，供 Aero Snap 恢复使用
    _preMaximizeBounds = mainWindow.getBounds();
    mainWindow?.maximize();
  }
});

ipcMain.handle('set-window-bg-color', (_event, color) => {
  // transparent:true 模式下，Electron 窗口背景必须全透明 #00000000，
  // 否则 .bg-layer 降低 opacity 后会透出这层实色底而不是桌面。
  // 窗口背景色完全由前端 CSS 的 .bg-layer 控制。
  if (mainWindow) {
    mainWindow.setBackgroundColor('#00000000');
    writeLog(`[BgColor] Set to transparent (ignoring ${color}, transparent mode)`);
  }
});

ipcMain.handle('close-window', async () => {
  // ====== 优雅关闭流程（只执行一次） ======
  _isQuitting = true;
  if (_shutdownDone) {
    mainWindow?.close();
    return;
  }

  // 1. 先通过 HTTP 让 Python 优雅退出（关闭 uvicorn socket + 清理子进程）
  try {
    const http = require('http');
    const port = CONFIG.backendPort;
    await new Promise((resolve) => {
      const req = http.request(
        { hostname: '127.0.0.1', port: port, path: '/api/quit', method: 'POST', timeout: 2000 },
        () => { resolve(); }
      );
      req.on('error', () => { resolve(); }); // 端口不可用也继续
      req.on('timeout', () => { req.destroy(); resolve(); });
      req.end();
    });
    // 等待 Python 自行退出（最多 2 秒）
    if (pythonProcess) {
      await new Promise((resolve) => {
        const timeout = setTimeout(resolve, 2000);
        pythonProcess.on('exit', () => { clearTimeout(timeout); resolve(); });
        // 如果进程已经退出了，立刻 resolve
        if (pythonProcess.exitCode !== null) { clearTimeout(timeout); resolve(); }
      });
    }
  } catch (_) {}

  // 2. 统一清理
  shutdownCleanup();

  // 3. 关闭窗口
  mainWindow?.close();
});

ipcMain.handle('is-maximized', () => {
  return mainWindow?.isMaximized() || false;
});

// 倒计时安装窗口控制
ipcMain.on('minimize-countdown', () => {
  if (activeCountdownWin && !activeCountdownWin.isDestroyed()) activeCountdownWin.minimize();
});
ipcMain.on('close-countdown', () => {
  if (activeCountdownWin && !activeCountdownWin.isDestroyed()) activeCountdownWin.close();
  activeCountdownWin = null;
});

// 窗口锁定/解锁（登录界面固定大小）
let savedBounds = null;
let _isWindowLocked = false;
ipcMain.handle('lock-window', () => {
  _isWindowLocked = true;
  if (mainWindow) {
    if (mainWindow.isMaximized()) mainWindow.unmaximize();
    // 保存当前状态到内存和文件（重启后也能恢复）
    savedBounds = mainWindow.getBounds();
    saveWindowState(savedBounds);
    mainWindow.setResizable(false);
    mainWindow.setMinimumSize(400, 600);
    mainWindow.setSize(400, 600);
  }
});
ipcMain.handle('unlock-window', () => {
  _isWindowLocked = false;
  if (mainWindow) {
    mainWindow.setResizable(true);
    mainWindow.setMinimumSize(CONFIG.minWidth, CONFIG.minHeight);
    // 优先从内存恢复，否则从文件读取
    let restoreBounds = savedBounds || getSavedWindowState();
    if (restoreBounds && restoreBounds.width) {
      // 确保窗口在屏幕可见范围内
      const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
      const wa = display.workArea;
      let { x, y, width, height } = restoreBounds;
      if (x + width > wa.x + wa.width) x = wa.x + wa.width - width;
      if (y + height > wa.y + wa.height) y = wa.y + wa.height - height;
      if (x < wa.x) x = wa.x;
      if (y < wa.y) y = wa.y;
      mainWindow.setBounds({ x, y, width, height });
    }
    savedBounds = null;
  }
});

// ====== 透明窗口 Resize（纯 JS setBounds 方案）======
// transparent + frameless 窗口在 Windows 上无法原生 resize，
// 因为 Electron 移除 WS_THICKFRAME 且 WS_THICKFRAME 与分层透明窗口不兼容。
// 方案：渲染进程检测鼠标在窗口边缘 6px 区域，通过 IPC 通知主进程用 setBounds 调整窗口大小。
// 方向: 'n','s','e','w','ne','nw','se','sw'

ipcMain.on('window-resize', (_event, { dx, dy, direction, screenY }) => {
  if (!mainWindow || mainWindow.isDestroyed() || _isWindowLocked) return;
  try {
    const bounds = mainWindow.getBounds();
    let { x, y, width, height } = bounds;
    const minW = CONFIG.minWidth;
    const minH = CONFIG.minHeight;

    // 水平方向
    if (direction.includes('e')) {
      width = Math.max(minW, width + dx);
    } else if (direction.includes('w')) {
      const newW = Math.max(minW, width - dx);
      x += (width - newW);
      width = newW;
    }
    // 垂直方向
    if (direction.includes('s')) {
      height = Math.max(minH, height + dy);
    } else if (direction.includes('n')) {
      const newH = Math.max(minH, height - dy);
      y += (height - newH);
      height = newH;
    }

    mainWindow.setBounds({ x, y, width, height });

    // ====== Aero Snap 底边：向下拉到屏幕底部 → 上下撑满屏幕 ======
    // 仅当拖动底边（方向包含 's'）时检测
    if (direction.includes('s')) {
      const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
      const wa = display.workArea;
      // 如果窗口底边接近屏幕底边（8px 阈值）
      if (screenY !== undefined && screenY >= wa.y + wa.height - 8) {
        // 保持宽度和 x 不变，上下撑满
        mainWindow.setBounds({ x, y: wa.y, width, height: wa.height });
        writeLog('[AeroSnap] Bottom snap: vertical maximize');
      }
    }
    // ====== Aero Snap 顶边：向上拉到屏幕顶部 → 上下撑满屏幕 ======
    if (direction.includes('n')) {
      const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
      const wa = display.workArea;
      // 如果窗口顶边接近屏幕顶部（8px 阈值）
      const newBounds = mainWindow.getBounds();
      if (newBounds.y <= wa.y + 8) {
        mainWindow.setBounds({ x, y: wa.y, width, height: wa.height });
        writeLog('[AeroSnap] Top snap: vertical maximize');
      }
    }
  } catch (_) {}
});

// ====== 透明窗口拖拽（替代 -webkit-app-region: drag）======
// 不使用 drag 是因为 drag 会拦截上边缘鼠标事件导致无法 resize
ipcMain.on('window-drag', (_event, { dx, dy }) => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  try {
    const bounds = mainWindow.getBounds();
    mainWindow.setBounds({ x: bounds.x + dx, y: bounds.y + dy, width: bounds.width, height: bounds.height });
  } catch (_) {}
});

// ====== Aero Snap：拖到顶部最大化 ======
let _preMaximizeBounds = null; // 最大化/吸附前的窗口位置，用于拖下恢复
let _isSnapped = null; // 吸附状态：null / 'left' / 'right' / 'maximize'

ipcMain.on('window-snap-maximize', () => {
  if (!mainWindow || mainWindow.isDestroyed() || _isWindowLocked) return;
  try {
    _preMaximizeBounds = mainWindow.getBounds();
    _isSnapped = 'maximize';
    mainWindow.maximize();
    writeLog('[AeroSnap] Snapped to maximize');
  } catch (_) {}
});

// ====== Aero Snap：从最大化/吸附拖下恢复 ======
ipcMain.on('window-snap-restore', (_event, { ratio, screenX }) => {
  if (!mainWindow || mainWindow.isDestroyed() || _isWindowLocked) return;
  try {
    // 如果是最大化状态，先取消
    if (mainWindow.isMaximized()) {
      mainWindow.unmaximize();
    }

    // 恢复到之前保存的大小，或默认 400×600
    let restoreBounds = _preMaximizeBounds || { width: 400, height: 600 };
    let newWidth = restoreBounds.width || 400;
    let newHeight = restoreBounds.height || 600;

    // 鼠标在窗口宽度中的位置比例保持不变
    let newX = Math.round(screenX - newWidth * ratio);
    let newY = 0;

    // 确保在屏幕内
    const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const wa = display.workArea;
    if (newX + newWidth > wa.x + wa.width) newX = wa.x + wa.width - newWidth;
    if (newX < wa.x) newX = wa.x;

    mainWindow.setBounds({ x: newX, y: newY, width: newWidth, height: newHeight });
    _preMaximizeBounds = null;
    _isSnapped = null;
    writeLog('[AeroSnap] Restored from snap');
  } catch (_) {}
});

// ====== 从最大化/吸附状态拖动边缘：先恢复再 resize ======
ipcMain.on('window-snap-restore-for-resize', (_event, { direction }) => {
  if (!mainWindow || mainWindow.isDestroyed() || _isWindowLocked) return;
  try {
    if (mainWindow.isMaximized()) {
      mainWindow.unmaximize();
    }

    // 恢复到之前保存的大小
    if (_preMaximizeBounds) {
      let { x, y, width, height } = _preMaximizeBounds;
      const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
      const wa = display.workArea;
      if (x + width > wa.x + wa.width) x = wa.x + wa.width - width;
      if (y + height > wa.y + wa.height) y = wa.y + wa.height - height;
      if (x < wa.x) x = wa.x;
      if (y < wa.y) y = wa.y;
      mainWindow.setBounds({ x, y, width, height });
    }
    _preMaximizeBounds = null;
    _isSnapped = null;
    writeLog('[AeroSnap] Restored from snap for resize');
  } catch (_) {}
});

// ====== Aero Snap：获取吸附预览框坐标 ======
ipcMain.handle('get-snap-preview-rect', (_event, snapType) => {
  if (!mainWindow || mainWindow.isDestroyed()) return null;
  try {
    const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const wa = display.workArea;
    const bounds = mainWindow.getBounds();

    if (snapType === 'maximize') {
      return { x: wa.x - bounds.x, y: wa.y - bounds.y, width: wa.width, height: wa.height };
    }
    if (snapType === 'left') {
      return { x: wa.x - bounds.x, y: wa.y - bounds.y, width: Math.round(wa.width / 2), height: wa.height };
    }
    if (snapType === 'right') {
      return { x: wa.x + Math.round(wa.width / 2) - bounds.x, y: wa.y - bounds.y, width: Math.round(wa.width / 2), height: wa.height };
    }
    return null;
  } catch (_) {
    return null;
  }
});

// ====== Aero Snap 左半屏 ======
ipcMain.on('window-snap-left', () => {
  if (!mainWindow || mainWindow.isDestroyed() || _isWindowLocked) return;
  try {
    _preMaximizeBounds = mainWindow.getBounds();
    _isSnapped = 'left'; // 标记吸附状态
    const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const wa = display.workArea;
    mainWindow.setBounds({ x: wa.x, y: wa.y, width: Math.round(wa.width / 2), height: wa.height });
    writeLog('[AeroSnap] Snapped to left half');
  } catch (_) {}
});

// ====== Aero Snap 右半屏 ======
ipcMain.on('window-snap-right', () => {
  if (!mainWindow || mainWindow.isDestroyed() || _isWindowLocked) return;
  try {
    _preMaximizeBounds = mainWindow.getBounds();
    _isSnapped = 'right'; // 标记吸附状态
    const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    const wa = display.workArea;
    mainWindow.setBounds({ x: wa.x + Math.round(wa.width / 2), y: wa.y, width: Math.round(wa.width / 2), height: wa.height });
    writeLog('[AeroSnap] Snapped to right half');
  } catch (_) {}
});

// ====== 获取当前屏幕工作区（供 Aero Snap 边缘检测）======
ipcMain.handle('get-screen-bounds', () => {
  try {
    const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
    return display.workArea;
  } catch (_) {
    return { x: 0, y: 0, width: 1920, height: 1080 };
  }
});

// ====== 查询窗口吸附状态 ======
ipcMain.handle('is-snapped', () => {
  return _isSnapped || null;
});

// ====== 可视化窗口区域框选适配器 ======
let _overlayWin = null;

// overlay 窗口日志转发
ipcMain.on('overlay-log', (_e, msg) => {
  writeLog('[RegionPicker] ' + msg);
});

// IPC: 获取指定屏幕坐标处的窗口信息（类名、标题、矩形）
// 只在需要时调用一次（框选完成后），不做轮询
// 预编译 C# 程序，后续直接运行（避免每次都编译）
let _winAtPointExe = null;  // 缓存编译后的 exe 路径

function _ensureWinAtPointExe() {
  if (_winAtPointExe && fs.existsSync(_winAtPointExe)) return _winAtPointExe;
  try {
    const tmpExe = path.join(process.env.TEMP || process.env.TMP || '.', '_lyc_win_at_pt.exe');
    const tmpCs = path.join(process.env.TEMP || process.env.TMP || '.', '_lyc_win_at_pt.cs');
    const csCode = [
      'using System;using System.Runtime.InteropServices;using System.Text;',
      'class W{',
      '[DllImport("user32.dll")]static extern IntPtr WindowFromPoint(POINT p);',
      '[DllImport("user32.dll")]static extern IntPtr GetAncestor(IntPtr h,uint ga);',
      '[DllImport("user32.dll")]static extern int GetClassName(IntPtr h,StringBuilder s,int n);',
      '[DllImport("user32.dll",CharSet=CharSet.Unicode)]static extern int GetWindowText(IntPtr h,StringBuilder s,int n);',
      '[DllImport("user32.dll")]static extern bool GetWindowRect(IntPtr h,out RECT r);',
      '[StructLayout(LayoutKind.Sequential)]struct POINT{public int X,Y;}',
      '[StructLayout(LayoutKind.Sequential)]struct RECT{public int L,T,R,B;}',
      'static void Main(string[] a){',
      'var p=new POINT{X=int.Parse(a[0]),Y=int.Parse(a[1])};',
      'var h=WindowFromPoint(p);h=GetAncestor(h,2);',
      'if(h==IntPtr.Zero){Console.Write("0|||0,0,0,0");return;}',
      'var cn=new StringBuilder(256);GetClassName(h,cn,256);',
      'var ti=new StringBuilder(256);GetWindowText(h,ti,256);',
      'var r=new RECT();GetWindowRect(h,out r);',
      'Console.Write(h+"|"+cn+"|"+ti+"|"+r.L+","+r.T+","+r.R+","+r.B);}',
      '}'
    ].join('\n');
    fs.writeFileSync(tmpCs, csCode, 'utf8');
    // 尝试编译
    let compiled = false;
    const cscPaths = [
      'csc',
      path.join(process.env.WINDIR || 'C:\\Windows', 'Microsoft.NET', 'Framework64', 'v4.0.30319', 'csc.exe'),
      path.join(process.env.WINDIR || 'C:\\Windows', 'Microsoft.NET', 'Framework', 'v4.0.30319', 'csc.exe'),
    ];
    for (const csc of cscPaths) {
      try {
        const r = spawnSync(csc, ['/nologo', '/out:' + tmpExe, tmpCs], {
          encoding: 'utf8', windowsHide: true, timeout: 10000
        });
        if (r.status === 0 && fs.existsSync(tmpExe)) { compiled = true; break; }
      } catch (_) {}
    }
    try { fs.unlinkSync(tmpCs); } catch (_) {}
    if (compiled) {
      _winAtPointExe = tmpExe;
      writeLog('[RegionPicker] WinAtPoint exe compiled: ' + tmpExe);
      return tmpExe;
    }
  } catch (e) {
    writeLog(`[RegionPicker] compile WinAtPoint failed: ${e.message}`);
  }
  return null;
}

ipcMain.handle('get-scale-factor', (_event, x, y) => {
  try {
    var pt = (x !== undefined && y !== undefined) ? {x: x, y: y} : screen.getCursorScreenPoint();
    var display = screen.getDisplayNearestPoint(pt);
    return display.scaleFactor || 1.0;
  } catch(e) {
    return 1.0;
  }
});

ipcMain.handle('get-window-at-point', (_event, x, y) => {
  // ★ 临时隐藏覆盖层，否则 WindowFromPoint 查到的是覆盖层自己
  let _wasVisible = false;
  if (_overlayWin && !_overlayWin.isDestroyed()) {
    _wasVisible = _overlayWin.isVisible();
    if (_wasVisible) {
      _overlayWin.hide();
      const startHide = Date.now();
      while (Date.now() - startHide < 100) { /* 同步等待100ms让窗口隐藏 */ }
    }
  }

  try {
    const exe = _ensureWinAtPointExe();
    if (!exe) {
      writeLog('[RegionPicker] WinAtPoint exe not available');
      return null;
    }
    const run = spawnSync(exe, [String(parseInt(x)), String(parseInt(y))], {
      encoding: 'utf8', windowsHide: true, timeout: 3000
    });
    if (run.status === 0 && run.stdout.trim()) {
      const parts = run.stdout.trim().split('|');
      if (parts.length >= 4) {
        const rectParts = parts[3].split(',').map(n => parseInt(n));
        if (rectParts.length === 4) {
          return {
            hwnd: parts[0],
            className: parts[1],
            title: parts[2],
            rect: { left: rectParts[0], top: rectParts[1], right: rectParts[2], bottom: rectParts[3] }
          };
        }
      }
    }
    writeLog('[RegionPicker] WinAtPoint run failed: ' + (run.stderr || run.stdout || 'unknown'));
  } catch (e) {
    writeLog(`[RegionPicker] get-window-at-point failed: ${e.message}`);
  } finally {
    // ★ 恢复覆盖层显示
    if (_wasVisible && _overlayWin && !_overlayWin.isDestroyed()) {
      _overlayWin.show();
      _overlayWin.focus();
    }
  }
  return null;
});

ipcMain.handle('start-region-picker', async (_event, savedRegions) => {
  if (_overlayWin && !_overlayWin.isDestroyed()) {
    _overlayWin.close();
    _overlayWin = null;
  }

  const displays = screen.getAllDisplays();
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const d of displays) {
    minX = Math.min(minX, d.bounds.x);
    minY = Math.min(minY, d.bounds.y);
    maxX = Math.max(maxX, d.bounds.x + d.bounds.width);
    maxY = Math.max(maxY, d.bounds.y + d.bounds.height);
  }

  _overlayWin = new BrowserWindow({
    x: minX, y: minY,
    width: maxX - minX, height: maxY - minY,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    show: false,
    webPreferences: {
      nodeIntegration: true,
      contextIsolation: false,
      sandbox: false,
    }
  });

  _overlayWin.setMenu(null);

  const overlayHTML = `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
*{margin:0;padding:0;box-sizing:border-box;}
html,body{width:100%;height:100%;overflow:hidden;background:rgba(0,0,0,0.35);user-select:none;font-family:'Microsoft YaHei','Segoe UI',sans-serif;}
body{cursor:crosshair;}
/* 第1阶段：全屏暗色遮罩 */
#dimMask{position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.55);z-index:99990;display:none;pointer-events:none;}
/* 锁定窗口高亮（亮的部分） */
#winHighlight{position:fixed;border:2px solid #22d3ee;box-shadow:0 0 0 9999px rgba(0,0,0,0.55);z-index:99991;display:none;pointer-events:none;border-radius:4px;}
/* 拖拽框选矩形 */
#selection{position:fixed;border:2px solid #f59e0b;background:rgba(245,158,11,0.12);display:none;pointer-events:none;z-index:99998;}
/* 拖拽竖线 */
#vline{position:fixed;top:0;width:0;border-left:2px dashed #f472b6;display:none;pointer-events:none;z-index:99998;height:100%;}
/* 已框选区域的可视化标记层 — 子元素 pointer-events:auto 允许拖动 */
#markerLayer{position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:99997;}
.marker-rect{position:absolute;border:2px solid rgba(34,211,238,0.6);background:rgba(34,211,238,0.06);border-radius:2px;pointer-events:none;}
.marker-rect.pending{pointer-events:auto;cursor:move;}
.marker-rect .marker-label{position:absolute;top:-20px;left:0;font-size:10px;color:#22d3ee;white-space:nowrap;background:rgba(0,0,0,0.6);padding:1px 6px;border-radius:3px;pointer-events:none;}
.marker-line{position:absolute;width:0;border-left:2px solid rgba(244,114,182,0.8);pointer-events:none;}
.marker-line.pending{pointer-events:auto;cursor:ew-resize;}
.marker-line .marker-label{position:absolute;top:-20px;left:-40px;font-size:10px;color:#f472b6;white-space:nowrap;background:rgba(0,0,0,0.6);padding:1px 6px;border-radius:3px;pointer-events:none;}
/* 矩形边缘 resize 手柄（只在 pending 状态显示） */
.marker-rect.pending .resize-handle{position:absolute;width:8px;height:8px;background:#f59e0b;border:1px solid #fff;border-radius:2px;pointer-events:auto;}
.resize-handle.nw{top:-4px;left:-4px;cursor:nw-resize;}
.resize-handle.ne{top:-4px;right:-4px;cursor:ne-resize;}
.resize-handle.sw{bottom:-4px;left:-4px;cursor:sw-resize;}
.resize-handle.se{bottom:-4px;right:-4px;cursor:se-resize;}
.resize-handle.n{top:-4px;left:50%;margin-left:-4px;cursor:n-resize;}
.resize-handle.s{bottom:-4px;left:50%;margin-left:-4px;cursor:s-resize;}
.resize-handle.w{top:50%;left:-4px;margin-top:-4px;cursor:w-resize;}
.resize-handle.e{top:50%;right:-4px;margin-top:-4px;cursor:e-resize;}
/* OpenCV 实时标注结果 */
#opencvLabel{position:fixed;bottom:80px;left:50%;transform:translateX(-50%);background:rgba(15,15,30,0.92);border:1px solid rgba(244,114,182,0.3);border-radius:10px;padding:12px 20px;color:#f472b6;font-size:12px;z-index:99999;display:none;max-width:500px;text-align:center;}
#opencvLabel .label-title{font-size:11px;color:#888;margin-bottom:4px;}
#opencvLabel .label-result{font-size:14px;color:#22d3ee;font-weight:bold;}
/* 待确认状态 */
.marker-rect.pending, .marker-line.pending{border-style:dashed;}
.marker-rect.confirmed, .marker-line.confirmed{border-style:solid;}
#panel{position:fixed;top:20px;left:20px;width:320px;max-height:calc(100vh - 40px);overflow-y:auto;background:rgba(15,15,30,0.95);backdrop-filter:blur(20px);border:1px solid rgba(255,255,255,0.1);border-radius:16px;padding:20px;z-index:99999;color:#e0e0e0;font-size:13px;box-shadow:0 8px 32px rgba(0,0,0,0.4);}
#panel h3{font-size:15px;margin-bottom:4px;color:#fff;}
#panel .sub{font-size:11px;color:#888;margin-bottom:16px;}
.win-info{background:rgba(34,211,238,0.08);border:1px solid rgba(34,211,238,0.2);border-radius:8px;padding:10px;margin-bottom:14px;display:none;}
.win-info.show{display:block;}
.win-info .wi-label{font-size:10px;color:#666;margin-bottom:2px;}
.win-info .wi-value{font-size:12px;color:#22d3ee;margin-bottom:6px;word-break:break-all;}
.region-item{display:flex;align-items:center;gap:8px;padding:10px 12px;margin:4px 0;border-radius:8px;cursor:pointer;transition:all .15s;border:1px solid transparent;}
.region-item:hover{background:rgba(255,255,255,0.05);}
.region-item.active{background:rgba(245,158,11,0.12);border-color:rgba(245,158,11,0.3);}
.region-item.done{background:rgba(34,197,94,0.08);}
.region-icon{font-size:16px;width:20px;text-align:center;}
.region-text{flex:1;}
.region-name{font-size:13px;color:#e0e0e0;}
.region-status{font-size:10px;color:#666;}
.region-item.done .region-status{color:#4ade80;}
.region-item.active .region-status{color:#f59e0b;}
.region-type{font-size:9px;color:#666;margin-left:4px;padding:1px 4px;border-radius:3px;background:rgba(255,255,255,0.06);}
.btns{display:flex;gap:8px;margin-top:16px;}
.btn{flex:1;padding:8px 0;text-align:center;border-radius:8px;cursor:pointer;font-size:12px;transition:all .15s;border:1px solid rgba(255,255,255,0.1);}
.btn-primary{background:rgba(34,211,238,0.15);border-color:rgba(34,211,238,0.3);color:#22d3ee;}
.btn-primary:hover{background:rgba(34,211,238,0.25);}
.btn-danger{color:#f87171;}
.btn-danger:hover{background:rgba(248,113,113,0.1);}
.btn:disabled{opacity:0.3;cursor:not-allowed;}
#hint{position:fixed;bottom:30px;left:50%;transform:translateX(-50%);background:rgba(15,15,30,0.9);padding:10px 24px;border-radius:8px;color:#a0a0b0;font-size:13px;z-index:99999;display:none;}
</style>
</head>
<body>
<div id="dimMask"></div>
<div id="winHighlight"></div>
<div id="selection"></div>
<div id="vline"></div>
<div id="markerLayer"></div>
<div id="panel">
  <h3>🎯 窗口适配向导</h3>
  <div class="sub" id="panelSub">第1步：拖拽框选目标聊天软件的整个窗口</div>
  <div class="win-info" id="winInfo">
    <div class="wi-label">窗口类名</div><div class="wi-value" id="wiClass">--</div>
    <div class="wi-label">窗口标题</div><div class="wi-value" id="wiTitle">--</div>
    <div class="wi-label">窗口尺寸</div><div class="wi-value" id="wiSize">--</div>
  </div>
  <div id="regionList" style="display:none;"></div>
  <div id="advToggle" style="display:none;margin-top:8px;padding:8px 12px;border-radius:8px;cursor:pointer;font-size:11px;color:#888;border:1px solid rgba(255,255,255,0.08);transition:all .15s;" onmouseover="this.style.background='rgba(255,255,255,0.04)'" onmouseout="this.style.background='none'">⚙️ 高级区域（OpenCV/OCR/微信号）▶</div>
  <div class="btns">
    <div class="btn btn-danger" id="btnCancel" onclick="cancel()">取消</div>
    <div class="btn" id="btnReset" style="display:none;" onclick="resetAll()">重选</div>
    <div class="btn btn-primary" id="btnDone" style="display:none;" disabled onclick="finish()">完成</div>
  </div>
</div>
<div id="opencvLabel"></div>
<div id="hint"></div>
<!-- JS injected via executeJavaScript -->
</body>
</html>`;

  // overlay JS 代码（通过 executeJavaScript 注入，不用 <script> 标签）
  const overlayJS = `
const { ipcRenderer } = require('electron');
var _savedRegions = null; // 已保存的区域（从主进程传入），不为 null 时用已保存区域代替默认模板
const REGIONS = [
  {key:'contact_list', icon:'📋', name:'联系人列表', desc:'未读消息红点所在的列表区域', required:true, type:'rect'},
  {key:'chat_area', icon:'💬', name:'聊天内容区', desc:'消息气泡显示的区域', required:true, type:'rect'},
  {key:'input_box', icon:'⌨️', name:'输入框', desc:'输入回复文字的框', required:true, type:'rect'},
  {key:'icon_bar', icon:'📱', name:'图标栏', desc:'左侧导航图标列', required:false, type:'rect'},
  {key:'chat_button', icon:'🗨️', name:'聊天按钮', desc:'左侧"消息"导航按钮（网页平台用于全局未读提示）', required:false, type:'rect'},
  {key:'three_dots', icon:'⋯', name:'三个点按钮', desc:'右上角菜单按钮', required:false, type:'rect'},
  {key:'avatar_button', icon:'👤', name:'头像按钮', desc:'右上角头像/添加按钮', required:false, type:'rect'},
  // ====== OpenCV 高级区域（可选，不框选时用默认值）======
  {key:'bubble_crop', icon:'✂️', name:'OpenCV裁剪区域', desc:'气泡检测的裁剪范围（顶部工具栏+左侧头像列+右侧边距）', required:false, advanced:true, type:'rect'},
  {key:'bubble_left_line', icon:'◀', name:'左线位置', desc:'气泡左分界线（判断对方消息），画一条竖线即可', required:false, advanced:true, type:'line'},
  {key:'bubble_right_line', icon:'▶', name:'右线位置', desc:'气泡右分界线（判断自己消息），画一条竖线即可', required:false, advanced:true, type:'line'},
  {key:'ocr_name_bar', icon:'🏷️', name:'OCR名称栏', desc:'顶部联系人名称/群名显示区域', required:false, advanced:true, type:'rect'},
  {key:'contact_id_screenshot', icon:'🆔', name:'微信号识别区域', desc:'点击三个点后弹出资料页的截图范围', required:false, advanced:true, type:'rect'},
  {key:'red_dot_sidebar', icon:'🔴', name:'红点检测范围', desc:'未读角标出现的X范围；网页平台建议框选会话列表右侧的角标条带', required:false, advanced:true, type:'rect'},
];
let _phase = 'lock'; // 'lock'=点击锁定窗口, 'pick'=框选各区域
let _lockedWin = null;
let _activeRegion = null;
let _results = {};
let _dragging = false;       // 正在框选新区域
let _movingMarker = null;    // 正在拖动已有区域
let _resizingMarker = null;  // 正在 resize 已有区域
let _resizeDir = '';         // resize 方向: n/s/e/w/ne/nw/se/sw
let _moveOffsetX = 0, _moveOffsetY = 0;
let _startX = 0, _startY = 0;
let _resizeStart = null;     // resize 起始状态 {x,y,w,h}
let _opencvTimer = null;     // OpenCV 实时标注防抖定时器
const sel = document.getElementById('selection');
const vline = document.getElementById('vline');
const hint = document.getElementById('hint');
const dimMask = document.getElementById('dimMask');
const winHighlight = document.getElementById('winHighlight');
const markerLayer = document.getElementById('markerLayer');
const opencvLabel = document.getElementById('opencvLabel');

function showHint(t){ hint.textContent=t; hint.style.display='block'; }
function hideHint(){ hint.style.display='none'; }

// ====== 微信默认模板：按比例自动预填所有区域 ======
// 基准窗口 761×616（100%缩放），锁定窗口后按实际尺寸比例缩放
const BASE_W = 761, BASE_H = 616;

async function autoFillTemplate(winRect, winInfo){
  var wl = winRect.left, wt = winRect.top, wr = winRect.right, wb = winRect.bottom;

  // 从 Electron 主进程获取系统真正的 DPI 缩放比例（不依赖窗口尺寸，不受缓存影响）
  // 用窗口中心点查询所在显示器的 scaleFactor
  var scale = await ipcRenderer.invoke('get-scale-factor',
    wl + Math.round((wr-wl)/2),
    wt + Math.round((wb-wt)/2)
  );

  // s = 后端的 self._s(value) = value * DPI缩放
  function s(v){ return Math.round(v * scale); }

  // 和后端 window_helper.py 完全一致的锚点计算
  // contact_list: left+68, left+231, top+41, bottom-12
  _results['contact_list'] = {x: wl+s(68), y: wt+s(41), w: s(231)-s(68), h: (wb-s(12))-(wt+s(41)), type:'rect', confirmed:false};
  // chat_area: left+236, right-8, top+31, bottom-124
  _results['chat_area'] = {x: wl+s(236), y: wt+s(31), w: (wr-s(8))-(wl+s(236)), h: (wb-s(124))-(wt+s(31)), type:'rect', confirmed:false};
  // input_box: left+273, right-32, bottom-111, bottom-56
  _results['input_box'] = {x: wl+s(273), y: wb-s(111), w: (wr-s(32))-(wl+s(273)), h: (wb-s(56))-(wb-s(111)), type:'rect', confirmed:false};
  // chat_button: cx=left+38, cy=top+115, hw=16, hh=14
  _results['chat_button'] = {x: wl+s(38)-s(16), y: wt+s(115)-s(14), w: s(16)*2, h: s(14)*2, type:'rect', confirmed:false};
  // icon_bar: left+8, left+69, top+0, bottom-6
  _results['icon_bar'] = {x: wl+s(8), y: wt, w: s(69)-s(8), h: (wb-s(6))-wt, type:'rect', confirmed:false};
  // three_dots: cx=chat_right-30.5, cy=chat_top+25.5, half=13.5  (chat_right=wr-s(8), chat_top=wt+s(31))
  var td_cx = (wr-s(8)) - Math.round(30.5*scale), td_cy = (wt+s(31)) + Math.round(25.5*scale), td_half = Math.round(13.5*scale);
  _results['three_dots'] = {x: td_cx-td_half, y: td_cy-td_half, w: td_half*2, h: td_half*2, type:'rect', confirmed:false};
  // avatar_button: cx=chat_right-213.5, cy=chat_top+81.5, half=15.5
  var ab_cx = (wr-s(8)) - Math.round(213.5*scale), ab_cy = (wt+s(31)) + Math.round(81.5*scale), ab_half = Math.round(15.5*scale);
  _results['avatar_button'] = {x: ab_cx-ab_half, y: ab_cy-ab_half, w: ab_half*2, h: ab_half*2, type:'rect', confirmed:false};

  // 高级区域
  // bubble_crop: chat_left+53, chat_top+65, chat_right-61, chat_bottom (不裁底部)
  var bc_l = (wl+s(236)) + s(53), bc_t = (wt+s(31)) + s(65);
  var bc_r = (wr-s(8)) - s(61), bc_b = wb-s(124);
  _results['bubble_crop'] = {x: bc_l, y: bc_t, w: bc_r-bc_l, h: bc_b-bc_t, type:'rect', confirmed:false};
  // bubble_left_line: chat_left + crop_left + left_margin = (wl+s(236)) + s(53) + s(12)
  _results['bubble_left_line'] = {x: (wl+s(236)) + s(53) + s(12), y:0, w:0, h:0, type:'line', confirmed:false};
  // bubble_right_line: chat_right - crop_right - right_margin = (wr-s(8)) - s(61) - s(27)
  _results['bubble_right_line'] = {x: (wr-s(8)) - s(61) - s(27), y:0, w:0, h:0, type:'line', confirmed:false};
  // ocr_name_bar: chat_left, chat_top+4, width=308, height=48-4=44
  _results['ocr_name_bar'] = {x: wl+s(236), y: (wt+s(31))+s(4), w: s(308), h: s(48)-s(4), type:'rect', confirmed:false};
  // red_dot_sidebar: contact_left+30, contact_left+70, contact_top, contact_bottom
  var rd_l = (wl+s(68)) + s(30), rd_r = (wl+s(68)) + s(70);
  _results['red_dot_sidebar'] = {x: rd_l, y: wt+s(41), w: rd_r-rd_l, h: (wb-s(12))-(wt+s(41)), type:'rect', confirmed:false};
  // contact_id_screenshot: chat_left, chat_right, chat_top, chat_top+460 (约35%高度区域)
  _results['contact_id_screenshot'] = {x: wl+s(236), y: wt+s(31), w: (wr-s(8))-(wl+s(236)), h: s(460), type:'rect', confirmed:false};
}

// 显示 OpenCV 实时标注结果
function showOpencvLabel(title, result){
  opencvLabel.innerHTML = '<div class="label-title">'+title+'</div><div class="label-result">'+result+'</div>';
  opencvLabel.style.display = 'block';
}
function hideOpencvLabel(){ opencvLabel.style.display = 'none'; }

// 判断是否为 OpenCV 双线区域
function isLineRegion(key){ return key === 'bubble_left_line' || key === 'bubble_right_line'; }

// 请求后端 OpenCV 实时标注（防抖）
function requestOpencvPreview(){
  if(_opencvTimer) clearTimeout(_opencvTimer);
  _opencvTimer = setTimeout(async function(){
    // 需要聊天区域和至少一根线已框选
    if(!_lockedWin) return;
    var hasChat = !!_results['chat_area'];
    var hasLeft = !!_results['bubble_left_line'];
    var hasRight = !!_results['bubble_right_line'];
    if(!hasChat || (!hasLeft && !hasRight)){
      showOpencvLabel('OpenCV 实时标注', '需要先框选聊天区域并画至少一根线');
      return;
    }
    showOpencvLabel('OpenCV 实时标注', '⏳ 正在分析...');
    var wr = _lockedWin.rect;
    var out = {};
    for(var key in _results){
      var r = _results[key];
      out[key] = {x: r.x - wr.left, y: r.y - wr.top, w: r.w, h: r.h, type: r.type || 'rect'};
    }
    try{
      // 先临时保存框选结果到后端（只设 regions，不碰窗口标识和 DPI 缓存）
      await ipcRenderer.invoke('preview-save-regions', {
        regions: out,
        base_size: {w: wr.right - wr.left, h: wr.bottom - wr.top},
        enabled: true,
        regions_only: true
      });
      // 截图区域 = 聊天区域的屏幕绝对坐标
      var chatR = _results['chat_area'];
      var captureRect = {
        left: Math.round(chatR.x),
        top: Math.round(chatR.y),
        right: Math.round(chatR.x + chatR.w),
        bottom: Math.round(chatR.y + chatR.h)
      };
      // 传截图区域给 IPC，IPC 会隐藏 overlay → 截图 → 恢复 overlay → 调后端
      var result = await ipcRenderer.invoke('preview-opencv', { captureRect: captureRect });
      if(result && result.code === 0){
        var bubbles = result.bubbles_info || [];
        var selfCount = 0, otherCount = 0, nameCount = 0;
        for(var i=0; i<bubbles.length; i++){
          if(bubbles[i].is_name){ nameCount++; continue; }
          if(bubbles[i].role === 'self') selfCount++;
          else if(bubbles[i].role === 'other') otherCount++;
        }
        var lineInfo = '';
        if(result.line_params){
          lineInfo = '左线margin='+result.line_params.left_margin+'px, 右线margin='+result.line_params.right_margin+'px | ';
        }
        var cropInfo = '';
        if(result.crop_params){
          cropInfo = '裁剪: T='+result.crop_params.top+' L='+result.crop_params.left+' R='+result.crop_params.right+' | ';
        }
        showOpencvLabel('OpenCV 实时标注', cropInfo + lineInfo + '共'+bubbles.length+'个 (自己:'+selfCount+', 对方:'+otherCount+', 名称:'+nameCount+')');
      } else {
        showOpencvLabel('OpenCV 实时标注', '⚠️ ' + (result && result.message || '分析失败'));
      }
    }catch(e){
      showOpencvLabel('OpenCV 实时标注', '⚠️ 异常: ' + e.message);
    }
  }, 300);
}

// ====== 第1阶段：拖拽框选锁定窗口（不用 click，避免卡死）======
// 恢复拖拽方式，因为 click + get-window-at-point 的 hide/show 会导致 overlay 卡死
let _lockDragging = false;
let _lockStartX = 0, _lockStartY = 0;

document.addEventListener('mousedown', (e) => {
  if(e.target.closest('#panel')) return;
  if(_phase !== 'lock') return;
  ipcRenderer.send('overlay-log', 'mousedown in lock phase at ' + e.clientX + ',' + e.clientY);

  _lockDragging = true;
  _lockStartX = e.clientX; _lockStartY = e.clientY;
  sel.style.display = 'block';
  sel.style.left = _lockStartX + 'px';
  sel.style.top = _lockStartY + 'px';
  sel.style.width = '0px';
  sel.style.height = '0px';
});

document.addEventListener('mousemove', (e) => {
  if(_phase === 'lock' && _lockDragging){
    const x=Math.min(e.clientX,_lockStartX), y=Math.min(e.clientY,_lockStartY);
    const w=Math.abs(e.clientX-_lockStartX), h=Math.abs(e.clientY-_lockStartY);
    sel.style.left=x+'px'; sel.style.top=y+'px';
    sel.style.width=w+'px'; sel.style.height=h+'px';
    return;
  }
});

document.addEventListener('mouseup', async (e) => {
  if(_phase === 'lock' && _lockDragging){
    _lockDragging = false;
    const x=Math.min(e.clientX,_lockStartX), y=Math.min(e.clientY,_lockStartY);
    const w=Math.abs(e.clientX-_lockStartX), h=Math.abs(e.clientY-_lockStartY);
    sel.style.display='none';
    if(w < 20 || h < 20) return;

    // 用中心点查询窗口信息
    const cx = Math.round(x + w/2);
    const cy = Math.round(y + h/2);
    showHint('正在识别窗口...');
    const winInfo = await ipcRenderer.invoke('get-window-at-point', cx, cy);
    hideHint();
    if(!winInfo || !winInfo.rect || winInfo.hwnd === '0'){
      showHint('未能识别窗口，请重新框选整个聊天软件窗口');
      setTimeout(hideHint, 3000);
      return;
    }
    _lockedWin = winInfo;
    _phase = 'pick';

    // 高亮锁定窗口：亮框 + 四周暗
    const r = winInfo.rect;
    winHighlight.style.left = r.left + 'px';
    winHighlight.style.top = r.top + 'px';
    winHighlight.style.width = (r.right - r.left) + 'px';
    winHighlight.style.height = (r.bottom - r.top) + 'px';
    winHighlight.style.display = 'block';

    document.getElementById('wiClass').textContent = winInfo.className || '(空)';
    document.getElementById('wiTitle').textContent = winInfo.title || '(空)';
    document.getElementById('wiSize').textContent = (r.right-r.left)+'×'+(r.bottom-r.top);
    document.getElementById('winInfo').classList.add('show');
    document.getElementById('panelSub').textContent = '第2步：已按微信比例自动预填区域，可拖动/拉伸调整';
    document.getElementById('regionList').style.display = 'block';
    document.getElementById('btnReset').style.display = 'block';
    document.getElementById('btnDone').style.display = 'block';
    const advToggle = document.getElementById('advToggle');
    if(advToggle) advToggle.style.display = 'block';

    // ====== 预填区域：有已保存区域就用已保存的，否则用默认模板 ======
    if(_savedRegions){
      // 用已保存的区域布局（窗口相对坐标 → 屏幕绝对坐标）
      for(var key in _savedRegions){
        var sr = _savedRegions[key];
        _results[key] = {
          x: r.left + sr.x,
          y: r.top + sr.y,
          w: sr.w,
          h: sr.h,
          type: sr.type || 'rect',
          confirmed: false
        };
      }
      document.getElementById('panelSub').textContent = '第2步：已加载之前保存的区域布局，可拖动/拉伸调整';
      showHint('已锁定: '+(winInfo.title||winInfo.className)+'。已加载保存的模板布局');
    }else{
      // 用微信默认比例预填
      await autoFillTemplate(r, winInfo);
      document.getElementById('panelSub').textContent = '第2步：已按微信比例自动预填区域，可拖动/拉伸调整';
      showHint('已锁定: '+(winInfo.title||winInfo.className)+'。已自动预填微信模板，可拖动调整');
    }

    renderList();
    renderMarkers();
    return;
  }
});

// ====== 第2阶段：拖拽框选/画竖线/拖动已有区域 ======

// 拖动已有区域 / resize 边缘（只允许 pending 状态）
markerLayer.addEventListener('mousedown', (e) => {
  if(_phase !== 'pick') return;
  // 先检查是否点中了 resize handle
  var handle = e.target.closest('.resize-handle');
  if(handle){
    var marker = handle.closest('.marker-rect');
    if(!marker) return;
    var key = marker.dataset.key;
    var done = _results[key];
    if(!done || done.confirmed !== false) return; // 只允许 pending
    _resizingMarker = marker;
    _resizeDir = handle.dataset.dir || '';
    _resizeStart = {x: done.x, y: done.y, w: done.w, h: done.h, mx: e.clientX, my: e.clientY};
    _dragging = true;
    e.preventDefault();
    e.stopPropagation();
    return;
  }
  var marker = e.target.closest('.marker-rect, .marker-line');
  if(!marker) return;
  var key = marker.dataset.key;
  var done = _results[key];
  if(!done) return;
  if(done.confirmed !== false) return; // 只允许 pending 状态拖动
  _movingMarker = marker;
  marker.classList.add('dragging');
  _dragging = true;
  if(done.type === 'line'){
    _moveOffsetX = e.clientX - done.x;
    _moveOffsetY = 0;
  } else {
    _moveOffsetX = e.clientX - done.x;
    _moveOffsetY = e.clientY - done.y;
  }
  e.preventDefault();
  e.stopPropagation();
});

document.addEventListener('mousedown', (e) => {
  if(e.target.closest('#panel')) return;
  if(e.target.closest('#markerLayer')) return;
  if(_phase !== 'pick') return;
  if(!_activeRegion){ return; }

  const r = REGIONS.find(r => r.key === _activeRegion);
  if(!r) return;

  _dragging = true;
  _startX = e.clientX; _startY = e.clientY;

  if(r.type === 'line'){
    // 竖线模式：只取 X 坐标
    vline.style.display = 'block';
    vline.style.left = _startX + 'px';
    vline.style.height = '100%';
  } else {
    // 矩形模式
    sel.style.display='block';
    sel.style.left=_startX+'px'; sel.style.top=_startY+'px';
    sel.style.width='0px'; sel.style.height='0px';
  }
});

document.addEventListener('mousemove', (e) => {
  if(!_dragging) return;

  // resize 已有区域
  if(_resizingMarker){
    var key = _resizingMarker.dataset.key;
    var done = _results[key];
    if(!done) return;
    var dx = e.clientX - _resizeStart.mx;
    var dy = e.clientY - _resizeStart.my;
    var nx = _resizeStart.x, ny = _resizeStart.y, nw = _resizeStart.w, nh = _resizeStart.h;
    if(_resizeDir.indexOf('n') >= 0){ ny = _resizeStart.y + dy; nh = _resizeStart.h - dy; }
    if(_resizeDir.indexOf('s') >= 0){ nh = _resizeStart.h + dy; }
    if(_resizeDir.indexOf('w') >= 0){ nx = _resizeStart.x + dx; nw = _resizeStart.w - dx; }
    if(_resizeDir.indexOf('e') >= 0){ nw = _resizeStart.w + dx; }
    // 最小尺寸限制
    if(nw < 10){ if(_resizeDir.indexOf('w')>=0) nx = _resizeStart.x + _resizeStart.w - 10; nw = 10; }
    if(nh < 10){ if(_resizeDir.indexOf('n')>=0) ny = _resizeStart.y + _resizeStart.h - 10; nh = 10; }
    done.x = nx; done.y = ny; done.w = nw; done.h = nh;
    _resizingMarker.style.left = nx + 'px';
    _resizingMarker.style.top = ny + 'px';
    _resizingMarker.style.width = nw + 'px';
    _resizingMarker.style.height = nh + 'px';
    var lbl = _resizingMarker.querySelector('.marker-label');
    if(lbl){ var r0 = REGIONS.find(function(r){return r.key===key;}); lbl.textContent = r0.name + ' ('+nw+'x'+nh+')'; }
    return;
  }

  // 拖动已有区域
  if(_movingMarker){
    var key = _movingMarker.dataset.key;
    var done = _results[key];
    if(!done) return;
    if(done.type === 'line'){
      var newX = e.clientX - _moveOffsetX;
      done.x = newX;
      _movingMarker.style.left = newX + 'px';
      var lbl = _movingMarker.querySelector('.marker-label');
      if(lbl){ var r0 = REGIONS.find(function(r){return r.key===key;}); lbl.textContent = r0.name + ' (X='+Math.round(newX)+')'; }
      // 左右线实时标注
      if(isLineRegion(key)) requestOpencvPreview();
    } else {
      var newX2 = e.clientX - _moveOffsetX;
      var newY2 = e.clientY - _moveOffsetY;
      done.x = newX2;
      done.y = newY2;
      _movingMarker.style.left = newX2 + 'px';
      _movingMarker.style.top = newY2 + 'px';
      var lbl2 = _movingMarker.querySelector('.marker-label');
      if(lbl2){ var r1 = REGIONS.find(function(r){return r.key===key;}); lbl2.textContent = r1.name + ' ('+done.w+'x'+done.h+')'; }
    }
    return;
  }

  // 框选新区域
  const r = REGIONS.find(r => r.key === _activeRegion);
  if(!r) return;

  if(r.type === 'line'){
    // 竖线跟随鼠标X
    vline.style.left = e.clientX + 'px';
  } else {
    const x=Math.min(e.clientX,_startX), y=Math.min(e.clientY,_startY);
    const w=Math.abs(e.clientX-_startX), h=Math.abs(e.clientY-_startY);
    sel.style.left=x+'px'; sel.style.top=y+'px';
    sel.style.width=w+'px'; sel.style.height=h+'px';
  }
});

document.addEventListener('mouseup', async (e) => {
  // resize 已有区域结束
  if(_resizingMarker){
    _resizingMarker = null;
    _resizeDir = '';
    _resizeStart = null;
    _dragging = false;
    renderMarkers();
    return;
  }

  // 拖动已有区域结束
  if(_movingMarker){
    var mk = _movingMarker.dataset.key;
    _movingMarker.classList.remove('dragging');
    _movingMarker = null;
    _dragging = false;
    if(isLineRegion(mk)) requestOpencvPreview();
    return;
  }

  if(!_dragging) return;
  _dragging = false;
  const r = REGIONS.find(r => r.key === _activeRegion);
  if(!r) return;

  if(r.type === 'line'){
    // 竖线模式：取松手时的 X 坐标
    vline.style.display = 'none';
    const lineX = e.clientX;
    _results[_activeRegion] = {x: lineX, y: 0, w: 0, h: 0, type: 'line', confirmed: false};
    showHint('✓ 「'+r.name+'」竖线已标记 X='+lineX+'px（可拖动调整，确定后锁定）');
    setTimeout(hideHint, 2000);
  } else {
    // 矩形模式
    sel.style.display='none';
    const x=Math.min(e.clientX,_startX), y=Math.min(e.clientY,_startY);
    const w=Math.abs(e.clientX-_startX), h=Math.abs(e.clientY-_startY);
    if(w < 10 || h < 10) return;
    _results[_activeRegion] = {x: x, y: y, w: w, h: h, type: 'rect', confirmed: false};
    showHint('✓ 「'+r.name+'」已框选 '+w+'×'+h+'px（可拖动/拉伸调整，确定后锁定）');
    setTimeout(hideHint, 2000);
  }

  renderList();
  renderMarkers();

  // 左右线画完后自动触发实时标注
  if(isLineRegion(_activeRegion)) requestOpencvPreview();

  // 自动跳到下一个未完成的区域
  const next = REGIONS.find(r => !_results[r.key]);
  if(next){ _activeRegion = next.key; renderList(); showHint('请继续操作「'+next.name+'」'); }
  else { _activeRegion = null; showHint('全部区域已完成！点击"完成"保存'); }
});

// ====== 已框选区域的可视化标记（纯显示，不拦截事件）======
function renderMarkers(){
  markerLayer.innerHTML = '';
  for(const r of REGIONS){
    const done = _results[r.key];
    if(!done) continue;
    const confirmed = done.confirmed !== false;

    if(done.type === 'line'){
      const el = document.createElement('div');
      el.className = 'marker-line ' + (confirmed ? 'confirmed' : 'pending');
      el.dataset.key = r.key;
      el.style.left = done.x + 'px';
      el.style.top = '0';
      el.style.height = '100%';
      const lbl = document.createElement('div');
      lbl.className = 'marker-label';
      lbl.textContent = r.name + ' (X='+Math.round(done.x)+')';
      el.appendChild(lbl);
      markerLayer.appendChild(el);
    } else {
      const el = document.createElement('div');
      el.className = 'marker-rect ' + (confirmed ? 'confirmed' : 'pending');
      el.dataset.key = r.key;
      el.style.left = done.x + 'px';
      el.style.top = done.y + 'px';
      el.style.width = done.w + 'px';
      el.style.height = done.h + 'px';
      const lbl = document.createElement('div');
      lbl.className = 'marker-label';
      lbl.textContent = r.name + ' ('+done.w+'×'+done.h+')';
      el.appendChild(lbl);
      // pending 状态添加 resize handles
      if(!confirmed){
        var dirs = ['nw','n','ne','e','se','s','sw','w'];
        for(var i=0; i<dirs.length; i++){
          var h = document.createElement('div');
          h.className = 'resize-handle ' + dirs[i];
          h.dataset.dir = dirs[i];
          el.appendChild(h);
        }
      }
      markerLayer.appendChild(el);
    }
  }
}

let _advExpanded = false; // 高级区域是否展开

function renderList(){
  const list = document.getElementById('regionList');
  const basic = REGIONS.filter(r => !r.advanced);
  const advanced = REGIONS.filter(r => r.advanced);

  let html = basic.map(r => _renderRegionItem(r)).join('');
  if(advanced.length > 0){
    html += '<div id="advRegions" style="display:'+(_advExpanded?'block':'none')+';margin-top:4px;border-top:1px solid rgba(255,255,255,0.06);padding-top:4px;">';
    html += advanced.map(r => _renderRegionItem(r)).join('');
    html += '</div>';
  }
  list.innerHTML = html;

  list.querySelectorAll('.region-item').forEach(el => {
    el.onclick = () => {
      _activeRegion = el.dataset.key;
      renderList();
      const r = REGIONS.find(r=>r.key===_activeRegion);
      const action = r.type === 'line' ? '画一条竖线' : '拖拽框选';
      showHint('请在高亮窗口上'+action+'「'+r.name+'」');
    };
  });

  // 高级区域折叠切换
  const advToggle = document.getElementById('advToggle');
  if(advToggle){
    advToggle.onclick = () => {
      _advExpanded = !_advExpanded;
      advToggle.textContent = '⚙️ 高级区域（OpenCV/OCR/微信号）'+(_advExpanded?'▼':'▶');
      renderList();
    };
  }

  // 完成按钮：必选区域全部框选完才可点击
  const requiredKeys = REGIONS.filter(r => r.required).map(r => r.key);
  const doneRequired = requiredKeys.every(k => _results[k]);
  document.getElementById('btnDone').disabled = !doneRequired;
}

function _renderRegionItem(r){
  const done = _results[r.key];
  const star = r.required ? '<span style="color:#f87171;">*</span> ' : '';
  const typeBadge = r.type === 'line' ? '<span class="region-type">竖线</span>' : '<span class="region-type">矩形</span>';
  let statusText = r.desc;
  let actionsHtml = '';
  if(done){
    const confirmed = done.confirmed !== false;
    if(done.type === 'line'){
      statusText = (confirmed?'✓ ':'⏳ ')+'竖线 X='+Math.round(done.x)+'px';
    } else {
      statusText = (confirmed?'✓ ':'⏳ ')+'已选 '+done.w+'×'+done.h;
    }
    if(confirmed){
      // 已确认：只显示重选
      actionsHtml = '<span style="font-size:10px;padding:2px 8px;border-radius:4px;cursor:pointer;background:rgba(248,113,113,0.15);border:1px solid rgba(248,113,113,0.25);color:#f87171;flex-shrink:0;" onclick="redoRegion(this)" data-key="'+r.key+'">↻ 重选</span>';
    } else {
      // 待确认：显示确定 + 重选
      actionsHtml = '<span style="font-size:10px;padding:2px 8px;border-radius:4px;cursor:pointer;background:rgba(34,197,94,0.15);border:1px solid rgba(34,197,94,0.25);color:#4ade80;flex-shrink:0;margin-right:4px;" onclick="confirmRegion(this)" data-key="'+r.key+'">✓ 确定</span>';
      actionsHtml += '<span style="font-size:10px;padding:2px 8px;border-radius:4px;cursor:pointer;background:rgba(248,113,113,0.15);border:1px solid rgba(248,113,113,0.25);color:#f87171;flex-shrink:0;" onclick="redoRegion(this)" data-key="'+r.key+'">↻ 重选</span>';
    }
  }
  return '<div class="region-item'+(_activeRegion===r.key?' active':'')+(done?' done':'')+'" data-key="'+r.key+'">'
    +'<span class="region-icon">'+r.icon+'</span>'
    +'<div class="region-text"><div class="region-name">'+star+r.name+typeBadge+'</div>'
    +'<div class="region-status">'+statusText+'</div></div>'
    +actionsHtml
    +'</div>';
}

function redoRegion(el){
  var key = el.getAttribute('data-key');
  delete _results[key];
  _activeRegion = key;
  renderMarkers();
  renderList();
  hideOpencvLabel();
  var r = REGIONS.find(r => r.key === key);
  var action = r.type === 'line' ? '画一条竖线' : '拖拽框选';
  showHint('请重新'+action+'「'+r.name+'」');
}

function confirmRegion(el){
  var key = el.getAttribute('data-key');
  var done = _results[key];
  if(!done) return;
  done.confirmed = true; // 锁定，不可再拖动
  renderMarkers();
  renderList();
  var r = REGIONS.find(r => r.key === key);
  showHint('✓ 「'+r.name+'」已确认锁定');
  setTimeout(hideHint, 2000);
  // 如果确认的是左右线，触发一次最终标注
  if(isLineRegion(key)) requestOpencvPreview();
}

function cancel(){ ipcRenderer.invoke('cancel-region-picker'); }
function resetAll(){
  _phase='lock'; _lockedWin=null; _results={}; _activeRegion=null;
  document.getElementById('winInfo').classList.remove('show');
  document.getElementById('panelSub').textContent='第1步：拖拽框选目标聊天软件的整个窗口';
  document.getElementById('regionList').style.display='none';
  document.getElementById('btnReset').style.display='none';
  document.getElementById('btnDone').style.display='none';
  const advToggle=document.getElementById('advToggle');
  if(advToggle) advToggle.style.display='none';
  _advExpanded=false;
  winHighlight.style.display='none';
  markerLayer.innerHTML='';
  sel.style.display='none';
  vline.style.display='none';
  hideOpencvLabel();
  showHint('请重新框选目标聊天软件的整个窗口');
}
function finish(){
  if(Object.keys(_results).length===0 || !_lockedWin) return;
  const out = {};
  for(const key in _results){
    const r = _results[key];
    out[key] = {x: r.x, y: r.y, w: r.w, h: r.h, type: r.type || 'rect'};
  }
  ipcRenderer.invoke('finish-region-picker', { regions: out, window: _lockedWin });
}

showHint('请拖拽框选你要适配的聊天软件的整个窗口（框住整个窗口即可）');
`;

  // 用 about:blank + document.write 注入 HTML（不含 JS），再 executeJavaScript 注入 JS
  _overlayWin.loadURL('about:blank');
  _overlayWin.webContents.once('dom-ready', () => {
    writeLog('[RegionPicker] dom-ready, injecting HTML and JS...');
    // 1. 注入 HTML（无 <script>）
    _overlayWin.webContents.executeJavaScript(
      'document.open(); document.write(' + JSON.stringify(overlayHTML) + '); document.close();'
    ).then(() => {
      writeLog('[RegionPicker] HTML injected');
      // 2. 注入已保存的区域（如果有）
      var srPromise = savedRegions
        ? _overlayWin.webContents.executeJavaScript('_savedRegions = ' + JSON.stringify(savedRegions) + ';').then(() => {
            writeLog('[RegionPicker] savedRegions injected: ' + Object.keys(savedRegions).length + ' regions');
          })
        : Promise.resolve();
      // 3. 注入 JS
      return srPromise.then(() => _overlayWin.webContents.executeJavaScript(overlayJS));
    }).then(() => {
      writeLog('[RegionPicker] JS injected successfully');
      _overlayWin.show();
      _overlayWin.focus();
      writeLog('[RegionPicker] overlay window shown');
      _overlayWin.webContents.executeJavaScript('typeof showHint').then(r => {
        writeLog('[RegionPicker] JS check: typeof showHint = ' + r);
      }).catch(() => {});
    }).catch(err => {
      writeLog('[RegionPicker] injection failed: ' + err.message);
      _overlayWin.show();
      _overlayWin.focus();
    });
  });
  // ESC 键关闭 overlay 窗口（紧急退出，防止卡死）
  _overlayWin.webContents.on('before-input-event', (_e, input) => {
    if (input.key === 'Escape') {
      writeLog('[RegionPicker] ESC pressed, closing overlay');
      if (_overlayWin && !_overlayWin.isDestroyed()) {
        _overlayWin.close();
      }
    }
  });
  _overlayWin.on('closed', () => { _overlayWin = null; });
});

ipcMain.handle('cancel-region-picker', () => {
  if (_overlayWin && !_overlayWin.isDestroyed()) {
    _overlayWin.close();
  }
  _overlayWin = null;
});

ipcMain.handle('finish-region-picker', (_event, payload) => {
  if (_overlayWin && !_overlayWin.isDestroyed()) {
    _overlayWin.close();
  }
  _overlayWin = null;
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('region-picker-done', payload);
  }
  return { ok: true };
});

// 预览模式：临时保存框选结果到后端（不关闭向导）
ipcMain.handle('preview-save-regions', async (_event, payload) => {
  try {
    const backendPort = CONFIG.backendPort;
    const r = await fetch(`http://127.0.0.1:${backendPort}/api/custom-regions`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });
    return { ok: r.ok };
  } catch (e) {
    writeLog('[RegionPicker] preview-save-regions failed: ' + e.message);
    return { ok: false, error: e.message };
  }
});

// 获取后端 DPI 缩放比例（传窗口 className/title 让后端能找到窗口计算正确的 DPI）
ipcMain.handle('get-dpi-scale', async (_event, params) => {
  try {
    const backendPort = CONFIG.backendPort;
    // 先设置 custom_window（只设置窗口标识，不覆盖已有的 regions）
    if (params && (params.window_class || params.window_title)) {
      await fetch(`http://127.0.0.1:${backendPort}/api/custom-window`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          window_class: params.window_class,
          window_title: params.window_title
        })
      });
    }
    const r = await fetch(`http://127.0.0.1:${backendPort}/api/dpi-scale?fresh=1`);
    const data = await r.json();
    return data.effective || 1.0;
  } catch (e) {
    writeLog('[RegionPicker] get-dpi-scale failed: ' + e.message);
    return 1.0;
  }
});

// 预览模式：截图 + 请求 OpenCV 标注图
// 接收 chatArea 屏幕坐标，先隐藏 overlay 截图再恢复，避免遮挡
ipcMain.handle('preview-opencv', async (_event, params) => {
  try {
    const backendPort = CONFIG.backendPort;
    let imageBase64 = null;

    // 如果传了截图区域，先隐藏 overlay 再截图
    if (params && params.captureRect) {
      const cr = params.captureRect; // {left, top, right, bottom} 屏幕绝对坐标
      // 隐藏 overlay
      let wasVisible = false;
      if (_overlayWin && !_overlayWin.isDestroyed()) {
        wasVisible = _overlayWin.isVisible();
        if (wasVisible) {
          _overlayWin.hide();
          // 等待窗口隐藏
          const startHide = Date.now();
          while (Date.now() - startHide < 150) { /* 等待150ms */ }
        }
      }
      try {
        // 用 desktopCapturer 截取整个屏幕，然后裁剪目标区域
        const { desktopCapturer } = require('electron');
        const sources = await desktopCapturer.getSources({ types: ['screen'], thumbnailSize: { width: 4000, height: 4000 } });
        if (sources.length > 0) {
          // 找到包含目标区域的显示器
          const displays = screen.getAllDisplays();
          let bestSource = sources[0];
          for (const d of displays) {
            if (cr.left >= d.bounds.x && cr.top >= d.bounds.y &&
                cr.right <= d.bounds.x + d.bounds.width &&
                cr.bottom <= d.bounds.y + d.bounds.height) {
              const matchingSource = sources.find(s => s.display_id === String(d.id));
              if (matchingSource) { bestSource = matchingSource; break; }
            }
          }
          const thumb = bestSource.thumbnail;
          if (!thumb.isEmpty()) {
            // 裁剪目标区域（需要考虑显示器偏移）
            const display = displays.find(d => d.id === parseInt(bestSource.display_id)) || displays[0];
            const scaleX = thumb.getSize().width / display.bounds.width;
            const scaleY = thumb.getSize().height / display.bounds.height;
            const cropX = Math.round((cr.left - display.bounds.x) * scaleX);
            const cropY = Math.round((cr.top - display.bounds.y) * scaleY);
            const cropW = Math.round((cr.right - cr.left) * scaleX);
            const cropH = Math.round((cr.bottom - cr.top) * scaleY);
            const cropped = thumb.crop({ x: cropX, y: cropY, width: cropW, height: cropH });
            imageBase64 = cropped.toPNG().toString('base64');
          }
        }
      } catch (capErr) {
        writeLog('[RegionPicker] capture failed: ' + capErr.message);
      } finally {
        // 恢复 overlay
        if (wasVisible && _overlayWin && !_overlayWin.isDestroyed()) {
          _overlayWin.show();
          _overlayWin.focus();
        }
      }
    }

    const body = {};
    if (imageBase64) {
      body.image = imageBase64;
    }
    // 传 crop_params 和 line_params（如果有）
    if (params && params.cropParams) body.crop_params = params.cropParams;
    if (params && params.lineParams) body.line_params = params.lineParams;

    const r = await fetch(`http://127.0.0.1:${backendPort}/api/opencv-preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
    return await r.json();
  } catch (e) {
    writeLog('[RegionPicker] preview-opencv failed: ' + e.message);
    return { code: -1, message: e.message };
  }
});

// ====== 右键标题栏系统菜单 ======
ipcMain.on('show-system-menu', (_event, { x, y }) => {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  try {
    const bounds = mainWindow.getBounds();
    const isMax = mainWindow.isMaximized();
    const template = [
      { label: '恢复(R)', enabled: isMax, click: () => { mainWindow.unmaximize(); } },
      { type: 'separator' },
      { label: '最小化(N)', click: () => { mainWindow.minimize(); } },
      { label: '最大化(X)', enabled: !isMax, click: () => { _preMaximizeBounds = mainWindow.getBounds(); mainWindow.maximize(); } },
      { type: 'separator' },
      { label: '关闭(C)', click: () => { mainWindow.close(); } }
    ];
    const menu = Menu.buildFromTemplate(template);
    menu.popup({ window: mainWindow, x: Math.round(x - bounds.x), y: Math.round(y - bounds.y) });
  } catch (_) {}
});

writeLog('=== App starting ===');
writeLog(`isPackaged: ${app.isPackaged}`);
writeLog(`resourcesPath: ${app.resourcesPath || 'N/A'}`);
writeLog(`platform: ${process.platform} arch: ${process.arch}`);
writeLog(`NODE_OPTIONS: ${process.env.NODE_OPTIONS || '(none)'}`);
writeLog(`ELECTRON_RUN_AS_NODE: ${process.env.ELECTRON_RUN_AS_NODE || '(none)'}`);

// 捕获未处理的异常
process.on('uncaughtException', (err) => {
  writeLog(`UNCAUGHT EXCEPTION: ${err.stack}`);
  try {
    dialog.showErrorBox('启动错误', `未捕获的异常:\n${err.message}\n\n详情已写入 startup.log`);
  } catch (_) {}
  app.quit();
});

process.on('unhandledRejection', (reason) => {
  writeLog(`UNHANDLED REJECTION: ${reason}`);
});

// ====== 单实例锁 + 任务栏图标点击恢复窗口 ======
// 用户双击桌面图标/任务栏图标时，如果已有实例运行，恢复窗口到前台
const gotTheLock = app.requestSingleInstanceLock();
if (!gotTheLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    writeLog('[SecondInstance] Another instance launched, restoring window');
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      if (!mainWindow.isVisible()) mainWindow.show();
      mainWindow.focus();
      mainWindow.moveTop();
    }
  });
}

// ====== 前端页面缓存（加速二次启动）======
// 策略：首次启动后缓存后端首页 HTML 到 userData 目录
// 二次启动时，如果后端未就绪，先从 http://127.0.0.1:0 加载会失败
// 但我们用一种更巧妙的方式：让缓存页面作为 loading 页的增强版（有内容而非转圈）
// 实际做法：缓存仅用于 saveCachedFrontend，在 pollBackend 成功时保存
// 下次启动时，如果有缓存，轮询成功后直接 loadURL 跳转到后端（跳过 HTML 重新下载）
// 因为 Electron 的 HTTP 缓存会让第二次 loadURL 更快

const CACHE_DIR = path.join(app.getPath('userData'), 'page_cache');

function ensureCacheDir() {
  try { fs.mkdirSync(CACHE_DIR, { recursive: true }); } catch (_) {}
}

function saveCachedFrontend(html) {
  try {
    ensureCacheDir();
    fs.writeFileSync(path.join(CACHE_DIR, 'meta.json'), JSON.stringify({ timestamp: Date.now(), version: app.getVersion(), size: html.length }), 'utf8');
    writeLog(`[Cache] Saved frontend meta (${html.length} bytes)`);
  } catch (e) { writeLog(`[Cache] Save failed: ${e.message}`); }
}

// ====== 提前启动 Python（在 app.whenReady 之前 spawn）======
// 注：process.resourcesPath 在 app.whenReady 之前可能未就绪，
// 所以这里只做标记，实际启动在 app.whenReady 内执行

// 应用启动
app.whenReady().then(async () => {
  writeLog('app.whenReady() resolved');

  // 开机自启（仅打包版；config.auto_launch=false 可关闭）
  applyAutoLaunch();

  // 先创建窗口（让用户尽快看到界面）
  writeLog('Creating window...');
  createWindow();
  writeLog('Window created');

  // 注册全局快捷键 Ctrl+\ 切换自动回复启停（无需窗口获得焦点）
  try {
    const ret = globalShortcut.register('Ctrl+\\', () => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.executeJavaScript('toggleStartStop()');
      }
    });
    writeLog(`Global shortcut Ctrl+\\ registered: ${ret}`);
  } catch (e) {
    writeLog(`Global shortcut register failed: ${e.message}`);
  }

  // ====== 并行启动后端 + 驱动检测 + WindInput ======
  writeLog('Starting Python backend...');
  const backendPromise = startPythonBackend();
  backendPromise.then(() => {
    writeLog('Python backend started');
  }).catch((backendErr) => {
    writeLog(`Python backend failed (non-fatal): ${backendErr.message}`);
  });

  // WindInput 五笔输入法（与后端并行启动，不阻塞）
  writeLog('Starting WindInput (parallel with backend)...');
  startWindInput();

  // 驱动检测与后端并行
  writeLog('Checking driver (parallel with backend)...');
  const driverPromise = checkDriverOnStartup();
  driverPromise.then(() => {
    writeLog('Driver check done');
  }).catch((driverErr) => {
    writeLog(`Driver check failed (non-fatal): ${driverErr.message}`);
  });

  // ====== 读取端口 + 快速轮询 + 缓存加载 ======
  // 等后端启动完成再读端口（但轮询可以先用默认端口开始）
  let _portUpdated = false;
  backendPromise.then(() => {
    const actualPort = readActualPort();
    if (actualPort !== CONFIG.backendPort) {
      writeLog(`Backend using alt port: ${actualPort}`);
    }
    CONFIG.backendPort = actualPort;
    _portUpdated = true;
  });

  let _backendUrl = `http://${CONFIG.backendHost}:${CONFIG.backendPort}`;
  let _navDone = false;

  function navigateToBackend() {
    if (_navDone || !mainWindow || mainWindow.isDestroyed()) return;
    _navDone = true;
    // 确保用最新端口
    _backendUrl = `http://${CONFIG.backendHost}:${CONFIG.backendPort}`;
    writeLog(`[Nav] Navigating to backend: ${_backendUrl}`);
    mainWindow.loadURL(_backendUrl);
  }

  // ====== 快速轮询（200ms 起步，500ms 间隔，最多 60s）======
  let _pollCount = 0;
  function pollBackend() {
    if (_navDone || !mainWindow || mainWindow.isDestroyed()) return;
    _pollCount++;
    if (_pollCount > 120) { // 60s 超时
      writeLog('[Poll] Backend poll timeout after 60s');
      return;
    }
    try {
      const http = require('http');
      // GET 请求但只读状态码，立刻销毁响应（不下载完整 HTML）
      const req = http.get(`http://${CONFIG.backendHost}:${CONFIG.backendPort}/?_mpoll=${Date.now()}`, (res) => {
        if (res.statusCode >= 200 && res.statusCode < 400) {
          writeLog(`[Poll] Backend ready! status=${res.statusCode}`);
          res.destroy(); // 不下载响应体
          // 后端就绪 — 保存缓存标记（用于版本变更检测）
          saveCachedFrontend('ok');
          // 获取运行时签名密钥（后端启动后才能拿到）
          fetchSharedSecret();
          // 启动前端完整性校验定时器
          startIntegrityCheck();
          navigateToBackend();
        } else { res.destroy(); scheduleNextPoll(); }
      });
      req.on('error', () => { scheduleNextPoll(); });
      req.setTimeout(2000, () => { req.destroy(); scheduleNextPoll(); });
    } catch (_) { scheduleNextPoll(); }
  }

  function scheduleNextPoll() {
    if (_navDone) return;
    // 前 10 次用 500ms 间隔（快速阶段），之后 1000ms
    const delay = _pollCount < 10 ? 500 : 1000;
    setTimeout(pollBackend, delay);
  }

  // 200ms 后开始首次轮询（给 Python 进程一点启动时间）
  setTimeout(pollBackend, 200);

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

// ====== 从后端获取运行时签名密钥 ======
// 此密钥用于前端 API 请求的 HMAC 签名，确保请求来自合法前端
function fetchSharedSecret() {
  if (_sharedSecret) return; // 已获取
  try {
    const http = require('http');
    const url = `http://${CONFIG.backendHost}:${CONFIG.backendPort}/api/auth/shared-secret`;
    http.get(url, (res) => {
      let data = '';
      res.on('data', (chunk) => { data += chunk; });
      res.on('end', () => {
        try {
          const json = JSON.parse(data);
          if (json && json.secret) {
            _sharedSecret = json.secret;
            writeLog(`[Secret] Shared secret acquired (${json.secret.length} chars)`);
          } else {
            writeLog(`[Secret] Invalid response: ${data.substring(0, 100)}`);
          }
        } catch (e) {
          writeLog(`[Secret] Parse error: ${e.message}`);
        }
      });
    }).on('error', (e) => {
      writeLog(`[Secret] Fetch error: ${e.message}`);
    });
  } catch (e) {
    writeLog(`[Secret] Error: ${e.message}`);
  }
}

// IPC: 前端请求签名密钥
ipcMain.handle('get-shared-secret', () => {
  return _sharedSecret || '';
});

// ====== 前端完整性校验（后端是数据权威，定期检查前端是否被篡改） ======
let _integrityTimer = null;

function startIntegrityCheck() {
  if (!isDev && !_integrityTimer) {
    // 生产环境每 5 分钟校验一次前端文件完整性
    _integrityTimer = setInterval(checkFrontendIntegrity, 300000);
    // 启动 30 秒后首次检查（等后端完全就绪）
    setTimeout(checkFrontendIntegrity, 30000);
    writeLog('[Integrity] Periodic frontend integrity check started (5min interval)');
  }
}

function checkFrontendIntegrity() {
  try {
    const http = require('http');
    const url = `http://${CONFIG.backendHost}:${CONFIG.backendPort}/api/integrity/check`;
    http.get(url, (res) => {
      let data = '';
      res.on('data', (chunk) => { data += chunk; });
      res.on('end', () => {
        try {
          const json = JSON.parse(data);
          if (json && json.files) {
            const crypto = require('crypto');
            const frontendDir = path.join(path.dirname(app.getAppPath()), 'frontend');
            // 兼容打包后路径
            const resourcesDir = process.resourcesPath || path.dirname(app.getAppPath());
            const actualFrontendDir = fs.existsSync(path.join(resourcesDir, 'app.asar'))
              ? path.join(resourcesDir, 'app', 'frontend')  // asar 解包模式
              : path.join(path.dirname(app.getAppPath()), 'frontend');

            for (const [filename, expected] of Object.entries(json.files)) {
              const fpath = path.join(actualFrontendDir, filename);
              if (!fs.existsSync(fpath)) {
                writeLog(`[Integrity] MISSING: ${filename} — attempting restore from backend`);
                restoreFrontendFile(filename);
                continue;
              }
              const content = fs.readFileSync(fpath);
              const actualHash = crypto.createHash('sha256').update(content).digest('hex');
              if (actualHash !== expected.sha256) {
                writeLog(`[Integrity] TAMPERED: ${filename} (expected ${expected.sha256.substring(0,16)}... got ${actualHash.substring(0,16)}...) — restoring from backend`);
                restoreFrontendFile(filename);
              } else {
                writeLog(`[Integrity] OK: ${filename}`);
              }
            }
          }
        } catch (e) {
          writeLog(`[Integrity] Parse error: ${e.message}`);
        }
      });
    }).on('error', (e) => {
      writeLog(`[Integrity] Check error: ${e.message}`);
    });
  } catch (e) {
    writeLog(`[Integrity] Error: ${e.message}`);
  }
}

function restoreFrontendFile(filename) {
  try {
    const http = require('http');
    const url = `http://${CONFIG.backendHost}:${CONFIG.backendPort}/api/integrity/restore/${filename}`;
    http.get(url, (res) => {
      const chunks = [];
      res.on('data', (chunk) => { chunks.push(chunk); });
      res.on('end', () => {
        try {
          const content = Buffer.concat(chunks);
          const resourcesDir = process.resourcesPath || path.dirname(app.getAppPath());
          const actualFrontendDir = fs.existsSync(path.join(resourcesDir, 'app.asar'))
            ? path.join(resourcesDir, 'app', 'frontend')
            : path.join(path.dirname(app.getAppPath()), 'frontend');
          const fpath = path.join(actualFrontendDir, filename);
          fs.writeFileSync(fpath, content);
          writeLog(`[Integrity] RESTORED: ${filename} (${content.length} bytes)`);
          // 修复后刷新页面让用户看到正确内容
          if (mainWindow && !mainWindow.isDestroyed() && filename === 'index.html') {
            writeLog('[Integrity] Reloading page after index.html restore');
            mainWindow.reload();
          }
        } catch (e) {
          writeLog(`[Integrity] Restore write error: ${e.message}`);
        }
      });
    }).on('error', (e) => {
      writeLog(`[Integrity] Restore fetch error: ${e.message}`);
    });
  } catch (e) {
    writeLog(`[Integrity] Restore error: ${e.message}`);
  }
}

app.on('ready', () => {
  writeLog('app ready event fired');
});

// 所有窗口关闭时退出（macOS 除外）
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});

// 退出前清理（仅作为兜底，close-window 已处理过则跳过）
app.on('before-quit', () => {
  console.log('正在停止所有后台服务...');
  _isQuitting = true;
  if (_backendRestart.timer) {
    clearTimeout(_backendRestart.timer);
    _backendRestart.timer = null;
  }
  globalShortcut.unregisterAll();
  if (!_shutdownDone) {
    killPortProcess(CONFIG.backendPort);
  }
  shutdownCleanup();
});

// ====== 自动更新 (electron-updater) ======
const { autoUpdater } = require('electron-updater');

// 配置自动更新
if (!isDev) {
  // 生产环境：自动下载并安装更新
  autoUpdater.autoDownload = true;
  autoUpdater.autoInstallOnAppQuit = true;
} else {
  // 开发环境：禁用自动更新
  autoUpdater.autoDownload = false;
  autoUpdater.autoInstallOnAppQuit = false;
}

autoUpdater.on('update-available', (info) => {
  console.log('[更新] 发现新版本:', info.version);
  mainWindow?.webContents.send('update-available', { version: info.version, releaseDate: info.releaseDate });
});

autoUpdater.on('download-progress', (progressObj) => {
  const percent = Math.round(progressObj.percent);
  mainWindow?.webContents.send('download-progress', { percent, bytesPerSecond: progressObj.bytesPerSecond });
});

autoUpdater.on('update-downloaded', (info) => {
  console.log('[更新] 新版本已下载，将在退出时安装:', info.version);
  mainWindow?.webContents.send('update-downloaded', { version: info.version });
});

autoUpdater.on('error', (err) => {
  console.error('[更新] 错误:', err.message || err);
  // 静默失败，不影响用户体验
});

// IPC: 手动检查更新
ipcMain.handle('check-for-update', async () => {
  try {
    return await autoUpdater.checkForUpdates();
  } catch (e) {
    return { error: e.message };
  }
});

// IPC: 下载并安装更新
ipcMain.handle('download-update', async () => {
  try {
    await autoUpdater.downloadUpdate();
    return { success: true };
  } catch (e) {
    return { error: e.message };
  }
});

// 启动后后台静默检查一次（不弹窗打扰用户）
app.whenReady().then(() => {
  setTimeout(() => {
    if (!isDev) {
      autoUpdater.checkForUpdates().catch(() => {});
    }
  }, 10000); // 启动10秒后检查，避免影响启动速度
});
