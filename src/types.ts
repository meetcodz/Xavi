export interface OverlayState {
  isClickThrough: boolean;
  isContentProtected: boolean;
  isVisible?: boolean;
}

export interface DisplayInfo {
  id: number;
  label: string;
  width: number;
  height: number;
  isPrimary: boolean;
}

export interface CopilotAPI {
  getOverlayState: () => Promise<OverlayState>;
  setClickThrough: (enabled: boolean) => Promise<{ isClickThrough: boolean }>;
  setContentProtection: (enabled: boolean) => Promise<{ isContentProtected: boolean }>;
  toggleOverlayVisibility: () => Promise<boolean>;
  selectDirectory: () => Promise<string | null>;
  focusPrepWindow: () => Promise<void>;
  getDisplays: () => Promise<DisplayInfo[]>;
  setDisplay: (displayId: number) => Promise<void>;
  onOverlayState: (cb: (state: OverlayState) => void) => () => void;
  onTriggerAnswer: (cb: () => void) => () => void;
  onDeepAsk: (cb: () => void) => () => void;
}

declare global {
  interface Window {
    copilotAPI?: CopilotAPI;
  }
}

export interface TranscriptLine {
  id: string;
  speaker?: string;
  text: string;
  isFinal: boolean;
  timestamp: string;
}

export interface AnswerState {
  question: string;
  howToSay: string;
  whatToSay: string;
  isStreaming: boolean;
  source: 'fast' | 'antigravity';
}

export type TonePreset =
  | 'conversational'
  | 'confident'
  | 'technical'
  | 'collaborative';

export type AnswerMode = 'antigravity' | 'fast';
