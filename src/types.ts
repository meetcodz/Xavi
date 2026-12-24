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

export interface HotkeyMap {
  toggleOverlay: string;
  toggleLock: string;
  fastReply: string;
  contextReply: string;
  screenReply: string;
  reset: string;
}

export interface DisplayInfo {
  id: number;
  label: string;
  width: number;
  height: number;
  isPrimary: boolean;
}

export interface CopilotAPI {
  getSidecarEndpoint: () => Promise<SidecarEndpoint | null>;
  onSidecarEndpoint: (cb: (ep: SidecarEndpoint) => void) => () => void;
  hasStoredGeminiKey: () => Promise<boolean>;
  setStoredGeminiKey: (key: string) => Promise<{ ok: boolean }>;
  hasStoredOpenaiKey: () => Promise<boolean>;
  setStoredOpenaiKey: (key: string) => Promise<{ ok: boolean }>;
  getHotkeys: () => Promise<HotkeyMap>;
  setHotkeys: (map: Partial<HotkeyMap>) => Promise<{ ok: boolean; hotkeys: HotkeyMap; failed?: string[] }>;
  resetHotkeys: () => Promise<{ ok: boolean; hotkeys: HotkeyMap }>;
  checkActiveMeeting: () => Promise<{ detected: boolean; app: string; title: string }>;
  getOverlayState: () => Promise<OverlayState>;
  setClickThrough: (enabled: boolean) => Promise<{ isClickThrough: boolean }>;
  setContentProtection: (enabled: boolean) => Promise<{ isContentProtected: boolean }>;
  setPrepProtection: (enabled: boolean) => Promise<{ isPrepProtected: boolean }>;
  toggleOverlayVisibility: () => Promise<boolean>;
  selectDirectory: () => Promise<string | null>;
  importDocument: () => Promise<{ name: string; content: string; filePath?: string } | null>;
  importCalendar: () => Promise<{ name: string; content: string } | null>;
  getPathForFile: (file: File) => string;
  importDroppedPath: (
    targetPath: string
  ) => Promise<
    | { kind: 'folder'; path: string }
    | { kind: 'file'; name: string; content: string; filePath?: string }
    | null
  >;
  focusPrepWindow: () => Promise<void>;
  getDisplays: () => Promise<DisplayInfo[]>;
  setDisplay: (displayId: number) => Promise<void>;
  captureScreenBase64: () => Promise<string | null>;
  onOverlayState: (cb: (state: OverlayState) => void) => () => void;
  onTriggerAnswer: (cb: () => void) => () => void;
  onDeepAsk: (cb: () => void) => () => void;
  onScreenAsk: (cb: () => void) => () => void;
  onReset: (cb: () => void) => () => void;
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
  id: number;
  question: string;
  howToSay: string;
  whatToSay: string;
  isStreaming: boolean;
  source: 'fast' | 'context' | 'screen' | 'general';
  citations: string[];
  ttftMs?: number | null;
}

export interface IndexedSource {
  id: string;
  name: string;
  kind: string;
  origin: string;
  chunk_count: number;
  updated_at: string;
}

export interface PrepProfile {
  id: string;
  name: string;
  context: string;
  repo_path: string;
  tone: TonePreset;
  profile: MeetingProfile;
  provider: AIProvider;
  ollama_model: string;
  openai_base_url: string;
  openai_model: string;
  default_mode: AnswerMode;
  auto_trigger_mode: AutoTriggerMode;
  updated_at: string;
}

export interface SavedSuggestion {
  id: string;
  question: string;
  how_to_say: string;
  what_to_say: string;
  source: string;
  citations: string[];
  ttft_ms: number | null;
  created_at: string;
}

export interface MeetingListItem {
  id: string;
  title: string;
  profile: string;
  started_at: string;
  ended_at: string | null;
  has_summary: number | boolean;
  turn_count: number;
  suggestion_count?: number;
}

export interface MeetingDetail {
  id: string;
  title: string;
  profile: string;
  context: string;
  summary_md: string;
  follow_up_md: string;
  live_insights?: string;
  started_at: string;
  ended_at: string | null;
  utterances: { id: string; speaker: string; text: string; created_at: string }[];
  suggestions?: SavedSuggestion[];
}

export type TonePreset =
  | 'conversational'
  | 'confident'
  | 'technical'
  | 'collaborative';

export type MeetingProfile =
  | 'general'
  | 'standup'
  | 'pr_review'
  | 'client'
  | 'interview';

export type AIProvider = 'gemini' | 'ollama' | 'openai';

export type AnswerMode = 'fast' | 'context';

export type AutoTriggerMode = 'questions' | 'always' | 'manual';
