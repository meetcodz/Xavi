import { contextBridge, ipcRenderer } from 'electron';

export interface OverlayState {
  isClickThrough: boolean;
  isContentProtected: boolean;
  isVisible?: boolean;
}

contextBridge.exposeInMainWorld('copilotAPI', {
  getOverlayState: (): Promise<OverlayState> => ipcRenderer.invoke('overlay:get-state'),
  setClickThrough: (enabled: boolean) => ipcRenderer.invoke('overlay:set-click-through', enabled),
  setContentProtection: (enabled: boolean) =>
    ipcRenderer.invoke('overlay:set-content-protection', enabled),
  toggleOverlayVisibility: (): Promise<boolean> =>
    ipcRenderer.invoke('overlay:toggle-visibility'),
  selectDirectory: (): Promise<string | null> => ipcRenderer.invoke('dialog:select-directory'),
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
