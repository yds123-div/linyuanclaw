const { contextBridge, ipcRenderer } = require('electron');

// 暴露安全的 API 给渲染进程（页面主世界可访问）
contextBridge.exposeInMainWorld('electronAPI', {
  // 窗口控制
  minimizeWindow: () => ipcRenderer.invoke('minimize-window'),
  maximizeWindow: () => ipcRenderer.invoke('maximize-window'),
  closeWindow: () => ipcRenderer.invoke('close-window'),
  isMaximized: () => ipcRenderer.invoke('is-maximized'),
  onMaximizeChange: (callback) => {
    ipcRenderer.on('maximize-change', (_event, isMaximized) => callback(isMaximized));
  },

  // 窗口锁定/解锁（登录界面固定大小）
  lockWindow: () => ipcRenderer.invoke('lock-window'),
  unlockWindow: () => ipcRenderer.invoke('unlock-window'),

  // 平台信息
  platform: process.platform,
  isElectron: true,

  // 打开外部链接
  openExternal: (url) => ipcRenderer.invoke('open-external', url),

  // 同步窗口背景色
  setWindowBgColor: (color) => ipcRenderer.invoke('set-window-bg-color', color),

  // 获取运行时签名密钥（前端用于 API 请求 HMAC 签名）
  getSharedSecret: () => ipcRenderer.invoke('get-shared-secret'),

  // ====== 可视化窗口区域框选 ======
  startRegionPicker: (savedRegions) => ipcRenderer.invoke('start-region-picker', savedRegions),
  cancelRegionPicker: () => ipcRenderer.invoke('cancel-region-picker'),
  finishRegionPicker: (results) => ipcRenderer.invoke('finish-region-picker', results),
  onRegionPickerDone: (callback) => {
    ipcRenderer.on('region-picker-done', (_event, results) => callback(results));
  },
  getWindowUnderCursor: () => ipcRenderer.invoke('get-window-under-cursor'),
});

// ====== 透明窗口 Resize + Aero Snap 实现 ======
const EDGE_SIZE = 8;
const SNAP_THRESHOLD = 8;

let _active = null;        // { type: 'resize'|'drag', direction?, lastX, lastY, snapTriggered?, snapType? }
let _currentEdgeDir = null;
let _wasMaximized = false;
let _wasSnapped = null;    // 拖拽开始时的吸附状态：null / 'left' / 'right'
let _screenBounds = null;  // 缓存当前屏幕工作区

function getResizeDirection(clientX, clientY, w, h) {
  const onLeft = clientX < EDGE_SIZE;
  const onRight = clientX > w - EDGE_SIZE;
  const onTop = clientY < EDGE_SIZE;
  const onBottom = clientY > h - EDGE_SIZE;

  if (onTop && onLeft) return 'nw';
  if (onTop && onRight) return 'ne';
  if (onBottom && onLeft) return 'sw';
  if (onBottom && onRight) return 'se';
  if (onTop) return 'n';
  if (onBottom) return 's';
  if (onLeft) return 'w';
  if (onRight) return 'e';
  return null;
}

function isInTitlebar(el) {
  let node = el;
  while (node && node !== document.body) {
    if (node.classList && node.classList.contains('titlebar')) return true;
    node = node.parentElement;
  }
  return false;
}

function isInteractive(el) {
  if (!el) return false;
  const tag = el.tagName;
  if (tag === 'BUTTON' || tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'A') return true;
  if (el.id === 'techTitle' || el.id === 'tierIndicator') return true;
  if (el.classList && (el.classList.contains('titlebar-btn') || el.classList.contains('titlebar-controls'))) return true;
  return false;
}

window.addEventListener('DOMContentLoaded', () => {
  // 注入样式
  const style = document.createElement('style');
  style.textContent = `
    .titlebar { -webkit-app-region: no-drag; }
    body.edge-cursor-n, body.edge-cursor-n * { cursor: ns-resize !important; }
    body.edge-cursor-s, body.edge-cursor-s * { cursor: ns-resize !important; }
    body.edge-cursor-e, body.edge-cursor-e * { cursor: ew-resize !important; }
    body.edge-cursor-w, body.edge-cursor-w * { cursor: ew-resize !important; }
    body.edge-cursor-ne, body.edge-cursor-ne * { cursor: nesw-resize !important; }
    body.edge-cursor-sw, body.edge-cursor-sw * { cursor: nesw-resize !important; }
    body.edge-cursor-nw, body.edge-cursor-nw * { cursor: nwse-resize !important; }
    body.edge-cursor-se, body.edge-cursor-se * { cursor: nwse-resize !important; }
    .snap-preview {
      position: fixed; z-index: 99999; pointer-events: none;
      border: 2px solid rgba(34, 211, 238, 0.6);
      border-radius: 8px;
      background: rgba(34, 211, 238, 0.08);
      transition: all 0.15s ease;
      display: none;
    }
    .snap-preview.visible { display: block; }
    body { -webkit-user-select: none; }
    input, textarea { -webkit-user-select: text; }
  `;
  document.head.appendChild(style);

  // 吸附预览框
  const snapPreviewEl = document.createElement('div');
  snapPreviewEl.className = 'snap-preview';
  document.body.appendChild(snapPreviewEl);

  function showSnapPreview(rect) {
    snapPreviewEl.style.left = rect.x + 'px';
    snapPreviewEl.style.top = rect.y + 'px';
    snapPreviewEl.style.width = rect.width + 'px';
    snapPreviewEl.style.height = rect.height + 'px';
    snapPreviewEl.classList.add('visible');
  }
  function hideSnapPreview() {
    snapPreviewEl.classList.remove('visible');
  }

  // ====== 鼠标移动：更新边缘光标 ======
  document.addEventListener('mousemove', (e) => {
    if (_active) return;
    const dir = getResizeDirection(e.clientX, e.clientY, window.innerWidth, window.innerHeight);
    if (dir !== _currentEdgeDir) {
      if (_currentEdgeDir) document.body.classList.remove('edge-cursor-' + _currentEdgeDir);
      if (dir) document.body.classList.add('edge-cursor-' + dir);
      _currentEdgeDir = dir;
    }
  });

  // ====== 双击标题栏 → 最大化/恢复 ======
  document.addEventListener('dblclick', (e) => {
    if (!isInteractive(e.target) && isInTitlebar(e.target)) {
      ipcRenderer.invoke('maximize-window');
    }
  });

  // ====== 右键标题栏 → 系统菜单 ======
  document.addEventListener('contextmenu', (e) => {
    if (isInTitlebar(e.target)) {
      e.preventDefault();
      ipcRenderer.send('show-system-menu', { x: e.screenX, y: e.screenY });
    }
  });

  // ====== mousedown：开始 resize 或拖拽 ======
  document.addEventListener('mousedown', (e) => {
    if (_active) return;

    const dir = getResizeDirection(e.clientX, e.clientY, window.innerWidth, window.innerHeight);

    if (dir) {
      _active = { type: 'resize', direction: dir, lastX: e.screenX, lastY: e.screenY };
      e.preventDefault();
      e.stopPropagation();
      if (e.target && e.target.setPointerCapture) {
        try { e.target.setPointerCapture(e.pointerId); } catch(_) {}
      }
      // 最大化或吸附时拖边缘 → 先恢复窗口
      ipcRenderer.invoke('is-maximized').then(m => {
        if (m && _active && _active.type === 'resize') {
          ipcRenderer.send('window-snap-restore-for-resize', { direction: dir });
          return;
        }
        // 检查是否在吸附状态（左/右半屏）
        ipcRenderer.invoke('is-snapped').then(s => {
          if (s && _active && _active.type === 'resize') {
            ipcRenderer.send('window-snap-restore-for-resize', { direction: dir });
          }
        });
      });
      return;
    }

    if (!isInteractive(e.target) && isInTitlebar(e.target)) {
      _active = { type: 'drag', lastX: e.screenX, lastY: e.screenY };
      e.preventDefault();
      if (e.target && e.target.setPointerCapture) {
        try { e.target.setPointerCapture(e.pointerId); } catch(_) {}
      }
      // 异步查询状态
      ipcRenderer.invoke('is-maximized').then(m => { _wasMaximized = m; });
      ipcRenderer.invoke('is-snapped').then(s => { _wasSnapped = s; });
      ipcRenderer.invoke('get-screen-bounds').then(b => { _screenBounds = b; });
    }
  });

  // ====== pointermove：resize + 拖拽 + Aero Snap ======
  document.addEventListener('pointermove', (e) => {
    if (!_active) return;

    const dx = e.screenX - _active.lastX;
    const dy = e.screenY - _active.lastY;
    _active.lastX = e.screenX;
    _active.lastY = e.screenY;
    if (dx === 0 && dy === 0) return;

    if (_active.type === 'resize') {
      ipcRenderer.send('window-resize', { dx, dy, direction: _active.direction, screenY: e.screenY });

    } else if (_active.type === 'drag') {
      // 从最大化拖下来 → 先恢复
      if (_wasMaximized && dy > 0) {
        const ratio = e.clientX / window.innerWidth;
        ipcRenderer.send('window-snap-restore', { ratio, screenX: e.screenX });
        _wasMaximized = false;
        _wasSnapped = null;
        hideSnapPreview();
        _active.snapTriggered = false;
        return;
      }

      // 从左/右吸附拖开 → 先恢复（只要鼠标有移动就恢复）
      if (_wasSnapped && (dx !== 0 || dy !== 0)) {
        const ratio = e.clientX / window.innerWidth;
        ipcRenderer.send('window-snap-restore', { ratio, screenX: e.screenX });
        _wasSnapped = null;
        hideSnapPreview();
        _active.snapTriggered = false;
        return; // 这一帧只恢复，不继续拖
      }

      const sb = _screenBounds;
      let newSnap = null;

      if (e.screenY <= SNAP_THRESHOLD) {
        newSnap = 'maximize';
      } else if (sb && e.screenX <= sb.x + SNAP_THRESHOLD) {
        newSnap = 'left';
      } else if (sb && e.screenX >= sb.x + sb.width - SNAP_THRESHOLD) {
        newSnap = 'right';
      }

      if (newSnap) {
        if (!_active.snapTriggered || _active.snapType !== newSnap) {
          _active.snapTriggered = true;
          _active.snapType = newSnap;
          ipcRenderer.invoke('get-snap-preview-rect', newSnap).then(rect => {
            if (rect) showSnapPreview(rect);
          });
        }
      } else {
        if (_active.snapTriggered) {
          _active.snapTriggered = false;
          _active.snapType = null;
          hideSnapPreview();
        }
        ipcRenderer.send('window-drag', { dx, dy });
      }
    }
    e.preventDefault();
  });

  // ====== 结束：执行吸附 ======
  function finishAction() {
    if (_active && _active.type === 'drag' && _active.snapTriggered) {
      if (_active.snapType === 'maximize') ipcRenderer.send('window-snap-maximize');
      else if (_active.snapType === 'left') ipcRenderer.send('window-snap-left');
      else if (_active.snapType === 'right') ipcRenderer.send('window-snap-right');
      hideSnapPreview();
    }
    _active = null;
    _wasMaximized = false;
    _wasSnapped = null;
    hideSnapPreview();
  }
  document.addEventListener('pointerup', finishAction);
  document.addEventListener('mouseup', finishAction);
  window.addEventListener('blur', finishAction);
});
