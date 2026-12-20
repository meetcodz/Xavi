import { contextBridge, ipcRenderer, webUtils } from 'electron';

export interface OverlayState {
  isClickThrough: boolean;
  isContentProtected: boolean;
  isPrepProtected?: boolean;
  isVisible?: boolean;
}

export interface SidecarEndpoint {
  port: number;
  token: string;
}

contextBridge.exposeInMainWorld('copilotAPI', {
  getSidecarEndpoint: (): Promise<SidecarEndpoint | null> =>
    ipcRenderer.invoke('sidecar:get-endpoint'),
  onSidecarEndpoint: (cb: (ep: SidecarEndpoint) => void) => {
    const listener = (_e: unknown, ep: SidecarEndpoint) => cb(ep);
    ipcRenderer.on('sidecar:endpoint', listener);
    return () => ipcRenderer.removeListener('sidecar:endpoint', listener);
  },
  hasStoredGeminiKey: (): Promise<boolean> => ipcRenderer.invoke('secrets:has-gemini-key'),
  setStoredGeminiKey: (key: string): Promise<{ ok: boolean }> =>
    ipcRenderer.invoke('secrets:set-gemini-key', key),
  getOverlayState: (): Promise<OverlayState> => ipcRenderer.invoke('overlay:get-state'),
  setClickThrough: (enabled: boolean) => ipcRenderer.invoke('overlay:set-click-through', enabled),
  setContentProtection: (enabled: boolean) =>
    ipcRenderer.invoke('overlay:set-content-protection', enabled),
  setPrepProtection: (enabled: boolean) =>
    ipcRenderer.invoke('overlay:set-prep-protection', enabled),
  toggleOverlayVisibility: (): Promise<boolean> =>
    ipcRenderer.invoke('overlay:toggle-visibility'),
  selectDirectory: (): Promise<string | null> => ipcRenderer.invoke('dialog:select-directory'),
  importDocument: (): Promise<{ name: string; content: string } | null> =>
    ipcRenderer.invoke('dialog:import-document'),
  getPathForFile: (file: File): string => webUtils.getPathForFile(file),
  importDroppedPath: (
    targetPath: string
  ): Promise<
    | { kind: 'folder'; path: string }
    | { kind: 'file'; name: string; content: string }
    | null
  > => ipcRenderer.invoke('fs:import-dropped-path', targetPath),
  focusPrepWindow: (): Promise<void> => ipcRenderer.invoke('window:focus-prep'),
  getDisplays: () => ipcRenderer.invoke('overlay:get-displays'),
  setDisplay: (displayId: number) => ipcRenderer.invoke('overlay:set-display', displayId),
  captureScreenBase64: (): Promise<string | null> => ipcRenderer.invoke('screen:capture-base64'),
  onOverlayState: (cb: (state: OverlayState) => void) => {
    const listener = (_e: unknown, state: OverlayState) => cb(state);
    ipcRenderer.on('overlay:state', listener);
    return () => ipcRenderer.removeListener('overlay:state', listener);
  },
  onTriggerAnswer: (cb: () => void) => {
    const listener = () => cb();
    ipcRenderer.on('hotkey:trigger-answer', listener);
    return () => ipcRenderer.removeListener('hotkey:trigger-answer', listener);
  },
  onDeepAsk: (cb: () => void) => {
    const listener = () => cb();
    ipcRenderer.on('hotkey:deep-ask', listener);
    return () => ipcRenderer.removeListener('hotkey:deep-ask', listener);
  },
  onScreenAsk: (cb: () => void) => {
    const listener = () => cb();
    ipcRenderer.on('hotkey:screen-ask', listener);
    return () => ipcRenderer.removeListener('hotkey:screen-ask', listener);
  },
  onReset: (cb: () => void) => {
    const listener = () => cb();
    ipcRenderer.on('hotkey:reset', listener);
    return () => ipcRenderer.removeListener('hotkey:reset', listener);
  },
});
