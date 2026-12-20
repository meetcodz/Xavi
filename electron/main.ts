import { app, BrowserWindow, globalShortcut, ipcMain, dialog, screen, Menu, Tray, nativeImage, desktopCapturer } from 'electron';
import path from 'path';
import { spawn, execSync, ChildProcess } from 'child_process';
import fs from 'fs';

interface Win32Api {
  GetWindowLongPtrW: (hwnd: number, nIndex: number) => number | bigint;
  SetWindowLongPtrW: (hwnd: number, nIndex: number, dwNewLong: number) => number | bigint;
  SetWindowPos: (hwnd: number, after: number, x: number, y: number, cx: number, cy: number, flags: number) => boolean;
  DwmSetWindowAttribute: (hwnd: number, attr: number, pvAttr: number[], cbAttr: number) => number;
}

let cachedWin32: Win32Api | null = null;

function getWin32Api(): Win32Api | null {
  if (process.platform !== 'win32') return null;
  if (cachedWin32) return cachedWin32;
  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const koffi = require('koffi');
    const user32 = koffi.load('user32.dll');
    const dwmapi = koffi.load('dwmapi.dll');
    cachedWin32 = {
      GetWindowLongPtrW: user32.func('intptr __stdcall GetWindowLongPtrW(uintptr hWnd, int nIndex)'),
      SetWindowLongPtrW: user32.func('intptr __stdcall SetWindowLongPtrW(uintptr hWnd, int nIndex, intptr dwNewLong)'),
      SetWindowPos: user32.func('bool __stdcall SetWindowPos(uintptr hWnd, uintptr hWndInsertAfter, int X, int Y, int cx, int cy, uint uFlags)'),
      DwmSetWindowAttribute: dwmapi.func('long __stdcall DwmSetWindowAttribute(uintptr hwnd, uint dwAttribute, _In_ uint *pvAttribute, uint cbAttribute)'),
    };
    return cachedWin32;
  } catch (err) {
    console.warn('[Win32Frame] koffi unavailable:', err);
    return null;
  }
}

function stripWin32NonClientFrame(win: BrowserWindow, clickThrough = isClickThrough) {
  if (process.platform !== 'win32' || win.isDestroyed()) return;
  const api = getWin32Api();
  if (!api) return;
  try {
    const hwndBuf = win.getNativeWindowHandle();
    const hwnd =
      process.arch === 'x64'
        ? Number(hwndBuf.readBigUInt64LE(0))
        : hwndBuf.readUInt32LE(0);

    // Strip WS_CAPTION | WS_THICKFRAME | WS_BORDER | WS_DLGFRAME | WS_SYSMENU, enforce WS_POPUP
    const style = BigInt(api.GetWindowLongPtrW(hwnd, -16));
    const removeMask = 0x00C00000n | 0x00040000n | 0x00800000n | 0x00400000n | 0x00080000n;
    const newStyle = Number(((style & ~removeMask) | 0x80000000n) & 0xFFFFFFFFn);
    api.SetWindowLongPtrW(hwnd, -16, newStyle);

    // Mark as WS_EX_TOOLWINDOW (+ WS_EX_NOACTIVATE when locked) so DWM & window managers leave it undecorated
    const exStyle = BigInt(api.GetWindowLongPtrW(hwnd, -20));
    let newEx = exStyle | 0x00000080n;
    if (clickThrough) newEx |= 0x08000000n;
    else newEx &= ~0x08000000n;
    api.SetWindowLongPtrW(hwnd, -20, Number(newEx & 0xFFFFFFFFn));

    // Disable DWM non-client rendering, corner rounding, and border color
    api.DwmSetWindowAttribute(hwnd, 2, [1], 4);
    api.DwmSetWindowAttribute(hwnd, 33, [1], 4);
    api.DwmSetWindowAttribute(hwnd, 35, [0xFFFFFFFE], 4);
    api.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0027);
  } catch {
    // ignore
  }
}

let prepWindow: BrowserWindow | null = null;
let overlayWindow: BrowserWindow | null = null;
let tray: Tray | null = null;
let pythonProc: ChildProcess | null = null;
let isQuitting = false;
let isClickThrough = true;
let isContentProtected = true;

const isDev = !app.isPackaged;

function getWindowUrl(route: 'prep' | 'overlay'): string {
  if (isDev) {
    return `http://localhost:5173/#/${route}`;
  }
  return `file://${path.join(__dirname, '../dist/index.html')}#/${route}`;
}

function startPythonSidecar() {
  const projectRoot = isDev ? process.cwd() : path.join(process.resourcesPath);
  const venvPython = path.join(projectRoot, 'backend', '.venv', 'Scripts', 'python.exe');
  const pythonExec = fs.existsSync(venvPython) ? venvPython : 'python';
  const serverScript = path.join(projectRoot, 'backend', 'server.py');

  if (!fs.existsSync(serverScript)) {
    console.warn('[Sidecar] backend/server.py not found at:', serverScript);
    return;
  }

  // Clear any stale sidecar holding port 8765 on Windows
  if (process.platform === 'win32') {
    try {
      execSync(
        'powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }"',
        { stdio: 'ignore' }
      );
    } catch {
      // ignore
    }
  }

  pythonProc = spawn(pythonExec, [serverScript], {
    cwd: path.join(projectRoot, 'backend'),
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });

  pythonProc.stdout?.on('data', (data) => {
    console.log(`[Sidecar] ${data.toString().trim()}`);
  });

  pythonProc.stderr?.on('data', (data) => {
    console.error(`[Sidecar ERR] ${data.toString().trim()}`);
  });

  pythonProc.on('exit', (code) => {
    console.log(`[Sidecar] exited with code ${code}`);
    pythonProc = null;
    if (!isQuitting && code !== 0) {
      setTimeout(() => {
        if (!isQuitting && !pythonProc) {
          startPythonSidecar();
        }
      }, 1500);
    }
  });
}

function getIconPath(ext: 'ico' | 'png' = 'ico'): string {
  const base = isDev ? process.cwd() : process.resourcesPath;
  const candidate = path.join(base, 'assets', `xavi-icon.${ext}`);
  if (fs.existsSync(candidate)) return candidate;
  return path.join(process.cwd(), 'assets', `xavi-icon.${ext}`);
}

function createTray() {
  if (tray) return;
  const icon = nativeImage.createFromPath(getIconPath('png')).resize({ width: 16, height: 16 });
  tray = new Tray(icon);
  tray.setToolTip('Xavi — AI Meeting Assistant');
  const contextMenu = Menu.buildFromTemplate([
    {
      label: 'Open Xavi Prep & Controls',
      click: () => {
        if (prepWindow && !prepWindow.isDestroyed()) {
          if (prepWindow.isMinimized()) prepWindow.restore();
          prepWindow.show();
          prepWindow.focus();
        }
      },
    },
    {
      label: 'Show / Hide Overlay (Ctrl+Shift+H)',
      click: () => {
        if (!overlayWindow) return;
        if (overlayWindow.isVisible()) overlayWindow.hide();
        else {
          overlayWindow.showInactive();
          stripWin32NonClientFrame(overlayWindow, isClickThrough);
        }
      },
    },
    {
      label: 'Toggle Lock / Move (Ctrl+Shift+L)',
      click: () => {
        if (!overlayWindow) return;
        isClickThrough = !isClickThrough;
        overlayWindow.setIgnoreMouseEvents(isClickThrough);
        stripWin32NonClientFrame(overlayWindow, isClickThrough);
        broadcastState();
      },
    },
    { type: 'separator' },
    {
      label: 'Quit Xavi',
      click: () => app.quit(),
    },
  ]);
  tray.setContextMenu(contextMenu);
  tray.on('double-click', () => {
    if (prepWindow && !prepWindow.isDestroyed()) {
      if (prepWindow.isMinimized()) prepWindow.restore();
      prepWindow.show();
      prepWindow.focus();
    }
  });
}

function createPrepWindow() {
  prepWindow = new BrowserWindow({
    width: 860,
    height: 800,
    minWidth: 660,
    minHeight: 560,
    title: 'Xavi — AI Meeting Assistant',
    icon: getIconPath(),
    backgroundColor: '#090d16',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  prepWindow.loadURL(getWindowUrl('prep'));
  prepWindow.on('closed', () => {
    prepWindow = null;
    if (overlayWindow && !overlayWindow.isDestroyed()) {
      overlayWindow.close();
    }
  });
}

function createOverlayWindow() {
  const primaryDisplay = screen.getPrimaryDisplay();
  const { width: screenW } = primaryDisplay.workAreaSize;
  const overlayW = 680;
  const overlayH = 310;

  overlayWindow = new BrowserWindow({
    width: overlayW,
    height: overlayH,
    x: Math.round((screenW - overlayW) / 2),
    y: 28,
    frame: false,
    thickFrame: false,
    autoHideMenuBar: true,
    transparent: true,
    backgroundColor: '#00000000',
    alwaysOnTop: true,
    skipTaskbar: true,
    hasShadow: false,
    resizable: false,
    roundedCorners: false,
    useContentSize: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  overlayWindow.setMenu(null);
  overlayWindow.setMenuBarVisibility(false);
  overlayWindow.setAlwaysOnTop(true, 'screen-saver');
  overlayWindow.setContentProtection(isContentProtected);
  overlayWindow.setIgnoreMouseEvents(isClickThrough);
  stripWin32NonClientFrame(overlayWindow, isClickThrough);

  const reStrip = () => {
    if (overlayWindow) stripWin32NonClientFrame(overlayWindow, isClickThrough);
  };
  overlayWindow.once('ready-to-show', () => {
    reStrip();
    setTimeout(reStrip, 80);
  });
  overlayWindow.on('show', reStrip);
  overlayWindow.on('restore', reStrip);
  overlayWindow.on('focus', reStrip);
  overlayWindow.on('blur', reStrip);
  overlayWindow.on('move', reStrip);
  overlayWindow.on('always-on-top-changed', reStrip);

  overlayWindow.loadURL(getWindowUrl('overlay'));
  overlayWindow.on('closed', () => {
    overlayWindow = null;
  });
}

function broadcastState() {
  const state = { isClickThrough, isContentProtected };
  prepWindow?.webContents.send('overlay:state', state);
  overlayWindow?.webContents.send('overlay:state', state);
}

function registerShortcuts() {
  // Hide/Show overlay
  globalShortcut.register('CommandOrControl+Shift+H', () => {
    if (!overlayWindow) return;
    if (overlayWindow.isVisible()) {
      overlayWindow.hide();
    } else {
      overlayWindow.showInactive();
      stripWin32NonClientFrame(overlayWindow, isClickThrough);
    }
  });

  // Toggle click-through lock (so user can move/resize overlay, then lock it again)
  globalShortcut.register('CommandOrControl+Shift+L', () => {
    if (!overlayWindow) return;
    isClickThrough = !isClickThrough;
    overlayWindow.setIgnoreMouseEvents(isClickThrough);
    stripWin32NonClientFrame(overlayWindow, isClickThrough);
    broadcastState();
  });

  // Manual trigger: answer now based on latest transcript
  globalShortcut.register('CommandOrControl+Shift+Space', () => {
    overlayWindow?.webContents.send('hotkey:trigger-answer');
    prepWindow?.webContents.send('hotkey:trigger-answer');
  });

  // Deep PR / codebase query
  globalShortcut.register('CommandOrControl+Shift+D', () => {
    overlayWindow?.webContents.send('hotkey:deep-ask');
    prepWindow?.webContents.send('hotkey:deep-ask');
  });

  // Screen-aware reply (captures screen excluding Xavi + latest transcript)
  globalShortcut.register('CommandOrControl+Shift+S', () => {
    overlayWindow?.webContents.send('hotkey:screen-ask');
    prepWindow?.webContents.send('hotkey:screen-ask');
  });

  // Cancel active reply & reset overlay
  globalShortcut.register('CommandOrControl+Shift+R', () => {
    overlayWindow?.webContents.send('hotkey:reset');
    prepWindow?.webContents.send('hotkey:reset');
  });

  // Nudge overlay position without unlocking or dragging
  const nudgeOverlay = (dx: number, dy: number) => {
    if (!overlayWindow || overlayWindow.isDestroyed()) return;
    const [x, y] = overlayWindow.getPosition();
    const display = screen.getDisplayMatching(overlayWindow.getBounds());
    const { x: ax, y: ay, width: aw, height: ah } = display.workArea;
    const bounds = overlayWindow.getBounds();
    const nextX = Math.max(ax, Math.min(ax + aw - bounds.width, x + dx));
    const nextY = Math.max(ay, Math.min(ay + ah - bounds.height, y + dy));
    overlayWindow.setPosition(nextX, nextY);
    stripWin32NonClientFrame(overlayWindow, isClickThrough);
  };
  globalShortcut.register('CommandOrControl+Shift+Left', () => nudgeOverlay(-48, 0));
  globalShortcut.register('CommandOrControl+Shift+Right', () => nudgeOverlay(48, 0));
  globalShortcut.register('CommandOrControl+Shift+Up', () => nudgeOverlay(0, -48));
  globalShortcut.register('CommandOrControl+Shift+Down', () => nudgeOverlay(0, 48));
}

app.whenReady().then(() => {
  if (process.platform === 'win32') {
    app.setAppUserModelId('com.xavi.meetingcopilot');
  }
  Menu.setApplicationMenu(null);
  startPythonSidecar();
  createPrepWindow();
  createOverlayWindow();
  createTray();
  registerShortcuts();

  ipcMain.handle('overlay:get-state', () => ({
    isClickThrough,
    isContentProtected,
    isVisible: overlayWindow?.isVisible() ?? false,
  }));

  ipcMain.handle('overlay:set-click-through', (_e, enabled: boolean) => {
    isClickThrough = enabled;
    if (overlayWindow) {
      overlayWindow.setIgnoreMouseEvents(enabled);
      stripWin32NonClientFrame(overlayWindow, enabled);
    }
    broadcastState();
    return { isClickThrough };
  });

  ipcMain.handle('overlay:set-content-protection', (_e, enabled: boolean) => {
    isContentProtected = enabled;
    if (overlayWindow) {
      overlayWindow.setContentProtection(enabled);
      stripWin32NonClientFrame(overlayWindow, isClickThrough);
    }
    broadcastState();
    return { isContentProtected };
  });

  ipcMain.handle('overlay:toggle-visibility', () => {
    if (!overlayWindow) return false;
    if (overlayWindow.isVisible()) {
      overlayWindow.hide();
      return false;
    } else {
      overlayWindow.showInactive();
      stripWin32NonClientFrame(overlayWindow, isClickThrough);
      return true;
    }
  });

  ipcMain.handle('dialog:select-directory', async () => {
    if (!prepWindow) return null;
    const res = await dialog.showOpenDialog(prepWindow, {
      properties: ['openDirectory'],
      title: 'Select your PR / Project Repository',
    });
    if (res.canceled || res.filePaths.length === 0) return null;
    return res.filePaths[0];
  });

  ipcMain.handle('window:focus-prep', () => {
    if (prepWindow && !prepWindow.isDestroyed()) {
      if (prepWindow.isMinimized()) prepWindow.restore();
      prepWindow.show();
      prepWindow.focus();
    }
  });

  ipcMain.handle('overlay:get-displays', () => {
    const primaryId = screen.getPrimaryDisplay().id;
    return screen.getAllDisplays().map((d, idx) => ({
      id: d.id,
      label: d.label || `Display ${idx + 1}`,
      width: d.workAreaSize.width,
      height: d.workAreaSize.height,
      isPrimary: d.id === primaryId,
    }));
  });

  ipcMain.handle('overlay:set-display', (_e, displayId: number) => {
    if (!overlayWindow) return;
    const target = screen.getAllDisplays().find((d) => d.id === displayId);
    if (!target) return;
    const bounds = overlayWindow.getBounds();
    const x = target.workArea.x + Math.round((target.workArea.width - bounds.width) / 2);
    const y = target.workArea.y + 24;
    overlayWindow.setPosition(x, y);
  });

  ipcMain.handle('screen:capture-base64', async () => {
    try {
      const sources = await desktopCapturer.getSources({
        types: ['screen'],
        thumbnailSize: { width: 1280, height: 720 },
      });
      const primary = sources[0];
      if (!primary) return null;
      const jpeg = primary.thumbnail.toJPEG(75);
      return jpeg.toString('base64');
    } catch {
      return null;
    }
  });
});

app.on('will-quit', () => {
  isQuitting = true;
  globalShortcut.unregisterAll();
  if (pythonProc && pythonProc.pid) {
    if (process.platform === 'win32') {
      try {
        execSync(`taskkill /PID ${pythonProc.pid} /T /F`, { stdio: 'ignore' });
      } catch {
        // ignore
      }
    } else if (!pythonProc.killed) {
      pythonProc.kill();
    }
  }
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});
