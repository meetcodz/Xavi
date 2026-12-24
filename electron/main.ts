import {
  app,
  BrowserWindow,
  globalShortcut,
  ipcMain,
  dialog,
  screen,
  Menu,
  Tray,
  nativeImage,
  desktopCapturer,
  safeStorage,
} from 'electron';
import crypto from 'crypto';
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
  if (process.platform !== 'win32' || win.isDestroyed() || isDialogOpen) return;
  const api = getWin32Api();
  if (!api) return;
  try {
    const hwndBuf = win.getNativeWindowHandle();
    const hwnd =
      process.arch === 'x64'
        ? Number(hwndBuf.readBigUInt64LE(0))
        : hwndBuf.readUInt32LE(0);

    const style = BigInt(api.GetWindowLongPtrW(hwnd, -16));
    const removeMask = 0x00C00000n | 0x00040000n | 0x00800000n | 0x00400000n | 0x00080000n;
    const newStyle = Number(((style & ~removeMask) | 0x80000000n) & 0xFFFFFFFFn);
    api.SetWindowLongPtrW(hwnd, -16, newStyle);

    const exStyle = BigInt(api.GetWindowLongPtrW(hwnd, -20));
    let newEx = exStyle | 0x00000080n; // WS_EX_TOOLWINDOW
    if (clickThrough) newEx |= 0x08000000n; // WS_EX_NOACTIVATE
    else newEx &= ~0x08000000n;
    api.SetWindowLongPtrW(hwnd, -20, Number(newEx & 0xFFFFFFFFn));

    api.DwmSetWindowAttribute(hwnd, 2, [1], 4); // DWMWA_NCRENDERING_POLICY = DISABLED
    api.DwmSetWindowAttribute(hwnd, 33, [1], 4); // DWMWA_WINDOW_CORNER_PREFERENCE = DONOTROUND
    api.DwmSetWindowAttribute(hwnd, 35, [0xFFFFFFFE], 4); // DWMWA_BORDER_COLOR = NONE
    api.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0037); // SWP_FRAMECHANGED | SWP_NOACTIVATE | SWP_NOZORDER | SWP_NOMOVE | SWP_NOSIZE
  } catch (err) {
    console.warn('[Win32Frame] strip failed:', err);
  }
}

let prepWindow: BrowserWindow | null = null;
let overlayWindow: BrowserWindow | null = null;
let tray: Tray | null = null;
let pythonProc: ChildProcess | null = null;
let isQuitting = false;
let isClickThrough = true;
let isContentProtected = true;
let isPrepProtected = false;
let isDialogOpen = false;
let selectedDisplayId: number | null = null;

const wsToken = crypto.randomBytes(32).toString('base64url');
let sidecarPort: number | null = null;
let restartAttempts = 0;
let healthyTimer: NodeJS.Timeout | null = null;
const MAX_RESTART_ATTEMPTS = 5;

const isDev = !app.isPackaged;

// Prevent duplicate overlapping instances
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (prepWindow && !prepWindow.isDestroyed()) {
      if (prepWindow.isMinimized()) prepWindow.restore();
      prepWindow.show();
      prepWindow.focus();
    }
  });
}

interface HotkeyMap {
  toggleOverlay: string;
  toggleLock: string;
  fastReply: string;
  contextReply: string;
  screenReply: string;
  reset: string;
}

const DEFAULT_HOTKEYS: HotkeyMap = {
  toggleOverlay: 'CommandOrControl+Shift+H',
  toggleLock: 'CommandOrControl+Shift+L',
  fastReply: 'CommandOrControl+Shift+Space',
  contextReply: 'CommandOrControl+Shift+D',
  screenReply: 'CommandOrControl+Shift+S',
  reset: 'CommandOrControl+Shift+R',
};

let activeHotkeys: HotkeyMap = { ...DEFAULT_HOTKEYS };

function getSecretPath(name: 'gemini-key.enc' | 'openai-key.enc' = 'gemini-key.enc'): string {
  return path.join(app.getPath('userData'), name);
}

function getHotkeysPath(): string {
  return path.join(app.getPath('userData'), 'hotkeys.json');
}

function loadStoredHotkeys(): HotkeyMap {
  try {
    const p = getHotkeysPath();
    if (!fs.existsSync(p)) return { ...DEFAULT_HOTKEYS };
    const parsed = JSON.parse(fs.readFileSync(p, 'utf-8'));
    return { ...DEFAULT_HOTKEYS, ...(parsed && typeof parsed === 'object' ? parsed : {}) };
  } catch {
    return { ...DEFAULT_HOTKEYS };
  }
}

function saveStoredHotkeys(map: HotkeyMap): void {
  try {
    const p = getHotkeysPath();
    fs.mkdirSync(path.dirname(p), { recursive: true });
    fs.writeFileSync(p, JSON.stringify(map, null, 2));
  } catch (err) {
    console.warn('[Hotkeys] Failed to save hotkeys:', err);
  }
}

function readStoredSecret(name: 'gemini-key.enc' | 'openai-key.enc'): string {
  try {
    const p = getSecretPath(name);
    if (!fs.existsSync(p) || !safeStorage.isEncryptionAvailable()) return '';
    return safeStorage.decryptString(fs.readFileSync(p)).trim();
  } catch (err) {
    console.warn(`[Secrets] Failed to read ${name}:`, err);
    return '';
  }
}

function writeStoredSecret(name: 'gemini-key.enc' | 'openai-key.enc', key: string): boolean {
  try {
    const p = getSecretPath(name);
    if (!key.trim()) {
      if (fs.existsSync(p)) fs.unlinkSync(p);
      return true;
    }
    if (!safeStorage.isEncryptionAvailable()) return false;
    fs.mkdirSync(path.dirname(p), { recursive: true });
    fs.writeFileSync(p, safeStorage.encryptString(key.trim()));
    return true;
  } catch (err) {
    console.warn(`[Secrets] Failed to save ${name}:`, err);
    return false;
  }
}

function getWindowUrl(route: 'prep' | 'overlay'): string {
  if (isDev) {
    return `http://localhost:5173/#/${route}`;
  }
  return `file://${path.join(__dirname, '../dist/index.html')}#/${route}`;
}

function lockDownNavigation(win: BrowserWindow) {
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-navigate', (event, url) => {
    const allowed =
      url.startsWith('http://localhost:5173') ||
      url.startsWith('file://');
    if (!allowed) {
      event.preventDefault();
    }
  });
}

function broadcastEndpoint() {
  if (!sidecarPort) return;
  const payload = { port: sidecarPort, token: wsToken };
  prepWindow?.webContents.send('sidecar:endpoint', payload);
  overlayWindow?.webContents.send('sidecar:endpoint', payload);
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

  const storedGeminiKey = readStoredSecret('gemini-key.enc');
  const storedOpenaiKey = readStoredSecret('openai-key.enc');
  const childEnv: NodeJS.ProcessEnv = {
    ...process.env,
    XAVI_WS_TOKEN: wsToken,
    XAVI_DATA_DIR: app.getPath('userData'),
    XAVI_PORT: '0',
    ...(storedGeminiKey ? { GEMINI_API_KEY: storedGeminiKey } : {}),
    ...(storedOpenaiKey ? { OPENAI_COMPAT_API_KEY: storedOpenaiKey } : {}),
  };

  pythonProc = spawn(pythonExec, [serverScript, '--host', '127.0.0.1', '--port', '0'], {
    cwd: path.join(projectRoot, 'backend'),
    env: childEnv,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });

  let stdoutBuf = '';
  pythonProc.stdout?.on('data', (data) => {
    stdoutBuf += data.toString();
    const lines = stdoutBuf.split(/\r?\n/);
    stdoutBuf = lines.pop() ?? '';
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      try {
        const parsed = JSON.parse(trimmed);
        if (parsed.event === 'ready' && typeof parsed.port === 'number') {
          sidecarPort = parsed.port;
          console.log(`[Sidecar] Ready on 127.0.0.1:${sidecarPort}`);
          if (healthyTimer) clearTimeout(healthyTimer);
          healthyTimer = setTimeout(() => {
            restartAttempts = 0;
          }, 10000);
          broadcastEndpoint();
          continue;
        }
      } catch {
        // non-JSON log line
      }
      console.log(`[Sidecar] ${trimmed}`);
    }
  });

  pythonProc.stderr?.on('data', (data) => {
    console.error(`[Sidecar ERR] ${data.toString().trim()}`);
  });

  pythonProc.on('exit', (code) => {
    console.log(`[Sidecar] exited with code ${code}`);
    if (healthyTimer) {
      clearTimeout(healthyTimer);
      healthyTimer = null;
    }
    pythonProc = null;
    sidecarPort = null;
    if (!isQuitting && code !== 0 && restartAttempts < MAX_RESTART_ATTEMPTS) {
      restartAttempts += 1;
      const delay = Math.min(10000, 1000 * Math.pow(2, restartAttempts - 1));
      console.log(`[Sidecar] Restarting in ${delay}ms (attempt ${restartAttempts}/${MAX_RESTART_ATTEMPTS})`);
      setTimeout(() => {
        if (!isQuitting && !pythonProc) {
          startPythonSidecar();
        }
      }, delay);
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
    width: 900,
    height: 780,
    minWidth: 680,
    minHeight: 560,
    title: 'Xavi — AI Meeting Assistant',
    icon: getIconPath(),
    backgroundColor: '#0e0e10',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  lockDownNavigation(prepWindow);
  prepWindow.setContentProtection(isPrepProtected);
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
  selectedDisplayId = primaryDisplay.id;
  const { width: screenW } = primaryDisplay.workAreaSize;
  const overlayW = 680;
  const overlayH = 310;

  overlayWindow = new BrowserWindow({
    width: overlayW,
    height: overlayH,
    x: Math.round((screenW - overlayW) / 2),
    y: 28,
    show: false, // Prevent pre-WDA frame flash during screen share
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

  lockDownNavigation(overlayWindow);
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
    if (!overlayWindow) return;
    overlayWindow.setContentProtection(isContentProtected);
    reStrip();
    overlayWindow.showInactive();
    setTimeout(reStrip, 80);
  });
  overlayWindow.on('show', reStrip);
  overlayWindow.on('restore', reStrip);
  overlayWindow.on('focus', reStrip);
  overlayWindow.on('blur', reStrip);
  overlayWindow.on('always-on-top-changed', reStrip);

  overlayWindow.loadURL(getWindowUrl('overlay'));
  overlayWindow.on('closed', () => {
    overlayWindow = null;
  });
}

function broadcastState() {
  const state = { isClickThrough, isContentProtected, isPrepProtected };
  prepWindow?.webContents.send('overlay:state', state);
  overlayWindow?.webContents.send('overlay:state', state);
}

function registerShortcuts(map: HotkeyMap = activeHotkeys): string[] {
  globalShortcut.unregisterAll();
  const failed: string[] = [];

  const tryRegister = (label: string, accel: string, handler: () => void) => {
    try {
      if (!accel || !globalShortcut.register(accel, handler)) {
        failed.push(label);
      }
    } catch {
      failed.push(label);
    }
  };

  tryRegister('toggleOverlay', map.toggleOverlay, () => {
    if (!overlayWindow) return;
    if (overlayWindow.isVisible()) {
      overlayWindow.hide();
    } else {
      overlayWindow.showInactive();
      stripWin32NonClientFrame(overlayWindow, isClickThrough);
    }
  });

  tryRegister('toggleLock', map.toggleLock, () => {
    if (!overlayWindow) return;
    isClickThrough = !isClickThrough;
    overlayWindow.setIgnoreMouseEvents(isClickThrough);
    stripWin32NonClientFrame(overlayWindow, isClickThrough);
    broadcastState();
  });

  tryRegister('fastReply', map.fastReply, () => {
    overlayWindow?.webContents.send('hotkey:trigger-answer');
    prepWindow?.webContents.send('hotkey:trigger-answer');
  });

  tryRegister('contextReply', map.contextReply, () => {
    overlayWindow?.webContents.send('hotkey:deep-ask');
    prepWindow?.webContents.send('hotkey:deep-ask');
  });

  tryRegister('screenReply', map.screenReply, () => {
    overlayWindow?.webContents.send('hotkey:screen-ask');
    prepWindow?.webContents.send('hotkey:screen-ask');
  });

  tryRegister('reset', map.reset, () => {
    overlayWindow?.webContents.send('hotkey:reset');
    prepWindow?.webContents.send('hotkey:reset');
  });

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
  tryRegister('nudgeLeft', 'CommandOrControl+Shift+Left', () => nudgeOverlay(-48, 0));
  tryRegister('nudgeRight', 'CommandOrControl+Shift+Right', () => nudgeOverlay(48, 0));
  tryRegister('nudgeUp', 'CommandOrControl+Shift+Up', () => nudgeOverlay(0, -48));
  tryRegister('nudgeDown', 'CommandOrControl+Shift+Down', () => nudgeOverlay(0, 48));
  return failed;
}

app.whenReady().then(() => {
  if (!gotLock) return;
  if (process.platform === 'win32') {
    app.setAppUserModelId('com.xavi.meetingcopilot');
  }
  Menu.setApplicationMenu(null);
  activeHotkeys = loadStoredHotkeys();
  startPythonSidecar();
  createPrepWindow();
  createOverlayWindow();
  createTray();
  registerShortcuts(activeHotkeys);

  ipcMain.handle('sidecar:get-endpoint', () =>
    sidecarPort ? { port: sidecarPort, token: wsToken } : null
  );

  ipcMain.handle('secrets:has-gemini-key', () => Boolean(readStoredSecret('gemini-key.enc')));
  ipcMain.handle('secrets:set-gemini-key', (_e, key: string) => {
    const ok = writeStoredSecret('gemini-key.enc', key);
    return { ok };
  });

  ipcMain.handle('secrets:has-openai-key', () => Boolean(readStoredSecret('openai-key.enc')));
  ipcMain.handle('secrets:set-openai-key', (_e, key: string) => {
    const ok = writeStoredSecret('openai-key.enc', key);
    return { ok };
  });

  ipcMain.handle('hotkeys:get', () => activeHotkeys);
  ipcMain.handle('hotkeys:set', (_e, partial: Partial<HotkeyMap>) => {
    const next: HotkeyMap = { ...activeHotkeys, ...partial };
    const failed = registerShortcuts(next);
    if (failed.length === 0) {
      activeHotkeys = next;
      saveStoredHotkeys(activeHotkeys);
      return { ok: true, hotkeys: activeHotkeys, failed: [] };
    }
    // Revert cleanly if an accelerator was invalid or already taken
    registerShortcuts(activeHotkeys);
    return { ok: false, hotkeys: activeHotkeys, failed };
  });
  ipcMain.handle('hotkeys:reset', () => {
    activeHotkeys = { ...DEFAULT_HOTKEYS };
    registerShortcuts(activeHotkeys);
    saveStoredHotkeys(activeHotkeys);
    return { ok: true, hotkeys: activeHotkeys };
  });

  ipcMain.handle('meeting:check-active', async () => {
    if (process.platform !== 'win32') return { detected: false, app: '', title: '' };
    const ps = `
$hits = Get-Process | Where-Object { $_.MainWindowTitle -ne '' } | Select-Object -Property ProcessName, MainWindowTitle
foreach ($p in $hits) {
  $n = $p.ProcessName.ToLower()
  $t = $p.MainWindowTitle
  if ($n -match 'zoom|ms-teams|teams|webex') { [Console]::Out.Write("$($p.ProcessName)|||$t"); break }
  if ($t -match 'Google Meet|Meet - |Zoom Meeting|Microsoft Teams|Webex') { [Console]::Out.Write("$($p.ProcessName)|||$t"); break }
}
`;
    const encoded = Buffer.from(ps, 'utf16le').toString('base64');
    return new Promise((resolve) => {
      const child = spawn(
        'powershell',
        ['-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
        { windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] }
      );
      let out = '';
      const timer = setTimeout(() => {
        child.kill();
        resolve({ detected: false, app: '', title: '' });
      }, 3500);
      child.stdout?.on('data', (d) => { out += d.toString('utf8'); });
      child.on('error', () => {
        clearTimeout(timer);
        resolve({ detected: false, app: '', title: '' });
      });
      child.on('close', () => {
        clearTimeout(timer);
        const trimmed = out.trim();
        if (!trimmed || !trimmed.includes('|||')) {
          resolve({ detected: false, app: '', title: '' });
          return;
        }
        const [appName, title] = trimmed.split('|||', 2);
        resolve({ detected: true, app: appName, title: title || appName });
      });
    });
  });

  ipcMain.handle('overlay:get-state', () => ({
    isClickThrough,
    isContentProtected,
    isPrepProtected,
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

  ipcMain.handle('overlay:set-prep-protection', (_e, enabled: boolean) => {
    isPrepProtected = enabled;
    prepWindow?.setContentProtection(enabled);
    broadcastState();
    return { isPrepProtected };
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
    if (isDialogOpen) return null;
    isDialogOpen = true;
    try {
      if (process.platform === 'win32') {
        const psScript = `
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$dlg = New-Object System.Windows.Forms.FolderBrowserDialog
$dlg.Description = 'Select Repository or Context Folder'
$dlg.ShowNewFolderButton = $false
$res = $dlg.ShowDialog($owner)
$owner.Dispose()
if ($res -eq [System.Windows.Forms.DialogResult]::OK -and $dlg.SelectedPath) {
  [Console]::Out.Write($dlg.SelectedPath)
}
`;
        const encoded = Buffer.from(psScript, 'utf16le').toString('base64');
        const selectedPath = await new Promise<string | null>((resolve) => {
          const child = spawn(
            'powershell',
            ['-NoProfile', '-NonInteractive', '-STA', '-EncodedCommand', encoded],
            { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] }
          );
          let out = '';
          child.stdout?.on('data', (d) => { out += d.toString('utf8'); });
          child.on('error', (err) => {
            console.error('[Dialog] FolderBrowserDialog spawn error:', err);
            resolve(null);
          });
          child.on('close', () => {
            const trimmed = out.trim();
            resolve(trimmed || null);
          });
        });
        return selectedPath;
      }

      const opts: Electron.OpenDialogOptions = {
        properties: ['openDirectory'],
        title: 'Select Repository or Context Folder',
      };
      const res =
        prepWindow && !prepWindow.isDestroyed()
          ? await dialog.showOpenDialog(prepWindow, opts)
          : await dialog.showOpenDialog(opts);
      if (res.canceled || res.filePaths.length === 0) return null;
      return res.filePaths[0];
    } catch (err) {
      console.error('[Dialog] select-directory failed:', err);
      return null;
    } finally {
      isDialogOpen = false;
      if (overlayWindow && !overlayWindow.isDestroyed()) {
        stripWin32NonClientFrame(overlayWindow, isClickThrough);
      }
      if (prepWindow && !prepWindow.isDestroyed()) {
        if (prepWindow.isMinimized()) prepWindow.restore();
        prepWindow.show();
        prepWindow.focus();
        prepWindow.webContents.focus();
      }
    }
  });

  ipcMain.handle('dialog:import-document', async () => {
    if (isDialogOpen) return null;
    isDialogOpen = true;
    try {
      const opts: Electron.OpenDialogOptions = {
        properties: ['openFile'],
        title: 'Import Context Document',
        filters: [
          { name: 'Documents & Text', extensions: ['md', 'txt', 'pdf', 'docx', 'diff', 'json', 'yml', 'yaml'] },
        ],
      };
      const res =
        prepWindow && !prepWindow.isDestroyed()
          ? await dialog.showOpenDialog(prepWindow, opts)
          : await dialog.showOpenDialog(opts);
      if (res.canceled || res.filePaths.length === 0) return null;
      const filePath = res.filePaths[0];
      const ext = path.extname(filePath).toLowerCase();
      if (ext === '.pdf' || ext === '.docx') {
        return { name: path.basename(filePath), content: '', filePath };
      }
      const content = fs.readFileSync(filePath, 'utf-8').slice(0, 200_000);
      return { name: path.basename(filePath), content, filePath };
    } catch (err) {
      console.error('[Dialog] import-document failed:', err);
      return null;
    } finally {
      isDialogOpen = false;
      if (overlayWindow && !overlayWindow.isDestroyed()) {
        stripWin32NonClientFrame(overlayWindow, isClickThrough);
      }
    }
  });

  ipcMain.handle('dialog:import-calendar', async () => {
    if (isDialogOpen) return null;
    isDialogOpen = true;
    try {
      const opts: Electron.OpenDialogOptions = {
        properties: ['openFile'],
        title: 'Import Calendar Invite (.ics)',
        filters: [{ name: 'Calendar Files', extensions: ['ics'] }],
      };
      const res =
        prepWindow && !prepWindow.isDestroyed()
          ? await dialog.showOpenDialog(prepWindow, opts)
          : await dialog.showOpenDialog(opts);
      if (res.canceled || res.filePaths.length === 0) return null;
      const filePath = res.filePaths[0];
      const content = fs.readFileSync(filePath, 'utf-8').slice(0, 200_000);
      return { name: path.basename(filePath), content };
    } catch (err) {
      console.error('[Dialog] import-calendar failed:', err);
      return null;
    } finally {
      isDialogOpen = false;
      if (overlayWindow && !overlayWindow.isDestroyed()) {
        stripWin32NonClientFrame(overlayWindow, isClickThrough);
      }
    }
  });

  ipcMain.handle('fs:import-dropped-path', async (_e, targetPath: string) => {
    try {
      if (!targetPath || !fs.existsSync(targetPath)) return null;
      const stat = fs.statSync(targetPath);
      if (stat.isDirectory()) {
        return { kind: 'folder' as const, path: targetPath };
      }
      if (stat.isFile()) {
        const ext = path.extname(targetPath).toLowerCase();
        if (ext === '.pdf' || ext === '.docx') {
          return { kind: 'file' as const, name: path.basename(targetPath), content: '', filePath: targetPath };
        }
        const content = fs.readFileSync(targetPath, 'utf-8').slice(0, 200_000);
        return { kind: 'file' as const, name: path.basename(targetPath), content, filePath: targetPath };
      }
      return null;
    } catch (err) {
      console.error('[FS] import-dropped-path failed:', err);
      return null;
    }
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
    selectedDisplayId = displayId;
    const bounds = overlayWindow.getBounds();
    const x = target.workArea.x + Math.round((target.workArea.width - bounds.width) / 2);
    const y = target.workArea.y + 24;
    overlayWindow.setPosition(x, y);
    stripWin32NonClientFrame(overlayWindow, isClickThrough);
  });

  ipcMain.handle('screen:capture-base64', async () => {
    try {
      const sources = await desktopCapturer.getSources({
        types: ['screen'],
        thumbnailSize: { width: 1280, height: 720 },
      });
      if (sources.length === 0) return null;
      const target =
        selectedDisplayId !== null
          ? sources.find((s) => s.display_id === String(selectedDisplayId)) || sources[0]
          : sources[0];
      return target.thumbnail.toJPEG(75).toString('base64');
    } catch (err) {
      console.warn('[ScreenCapture] failed:', err);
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
        // process may already have exited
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
