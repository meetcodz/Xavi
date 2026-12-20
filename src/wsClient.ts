import { useEffect, useRef, useState, useCallback } from 'react';
import { AIProvider, AnswerMode, AnswerState, MeetingProfile, TonePreset, TranscriptLine } from './types';

const WS_URL = 'ws://127.0.0.1:8765/ws';

export interface AudioDevice {
  index: number;
  name: string;
}

export interface BackendState {
  isListening: boolean;
  sttMode: string;
  hasGeminiKey: boolean;
  hasAntigravity: boolean;
  repoPath: string;
  tone: TonePreset;
  profile: MeetingProfile;
  provider: AIProvider;
  ollamaModel: string;
  ollamaModels: string[];
  defaultMode: AnswerMode;
  includeMic: boolean;
  skipFiller: boolean;
  speakerDeviceIndex: number | null;
  micDeviceIndex: number | null;
  audioDevices: AudioDevice[];
  micDevices: AudioDevice[];
}

export function useCopilotSocket() {
  const wsRef = useRef<WebSocket | null>(null);
  const [connected, setConnected] = useState(false);
  const [backendState, setBackendState] = useState<BackendState>({
    isListening: false,
    sttMode: 'local-whisper',
    hasGeminiKey: false,
    hasAntigravity: false,
    repoPath: '',
    tone: 'conversational',
    profile: 'general',
    provider: 'gemini',
    ollamaModel: 'llama3.2',
    ollamaModels: [],
    defaultMode: 'antigravity',
    includeMic: false,
    skipFiller: true,
    speakerDeviceIndex: null,
    micDeviceIndex: null,
    audioDevices: [],
    micDevices: [],
  });
  const [transcripts, setTranscripts] = useState<TranscriptLine[]>([]);
  const [answer, setAnswer] = useState<AnswerState>({
    question: '',
    howToSay: '',
    whatToSay: '',
    isStreaming: false,
    source: 'fast',
  });
  const [compiledBrief, setCompiledBrief] = useState<string>('');
  const [meetingSummary, setMeetingSummary] = useState<string>('');
  const [audioLevel, setAudioLevel] = useState<number>(0);
  const [statusLog, setStatusLog] = useState<string>('');

  useEffect(() => {
    let closed = false;
    let retryTimer: number | undefined;

    const connect = () => {
      if (closed) return;
      const ws = new WebSocket(WS_URL);
      wsRef.current = ws;

      ws.onopen = () => {
        setConnected(true);
      };

      ws.onclose = () => {
        setConnected(false);
        if (!closed) {
          retryTimer = window.setTimeout(connect, 1500);
        }
      };

      ws.onerror = () => {
        ws.close();
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          switch (msg.type) {
            case 'state':
              setBackendState({
                isListening: Boolean(msg.isListening),
                sttMode: msg.sttMode || 'local-whisper',
                hasGeminiKey: Boolean(msg.hasGeminiKey),
                hasAntigravity: Boolean(msg.hasAntigravity),
                repoPath: msg.repoPath || '',
                tone: msg.tone || 'conversational',
                profile: msg.profile || 'general',
                provider: msg.provider === 'ollama' ? 'ollama' : 'gemini',
                ollamaModel: msg.ollamaModel || 'llama3.2',
                ollamaModels: Array.isArray(msg.ollamaModels) ? msg.ollamaModels : [],
                defaultMode: msg.defaultMode === 'fast' ? 'fast' : 'antigravity',
                includeMic: Boolean(msg.includeMic),
                skipFiller: msg.skipFiller !== undefined ? Boolean(msg.skipFiller) : true,
                speakerDeviceIndex:
                  msg.speakerDeviceIndex !== undefined ? msg.speakerDeviceIndex : null,
                micDeviceIndex:
                  msg.micDeviceIndex !== undefined ? msg.micDeviceIndex : null,
                audioDevices: Array.isArray(msg.audioDevices) ? msg.audioDevices : [],
                micDevices: Array.isArray(msg.micDevices) ? msg.micDevices : [],
              });
              if (typeof msg.context === 'string') {
                setCompiledBrief(msg.context);
              }
              break;
            case 'transcript':
              setTranscripts((prev) => {
                const idx = prev.findIndex((t) => t.id === msg.id);
                const item: TranscriptLine = {
                  id: msg.id,
                  speaker: msg.speaker || 'Them',
                  text: msg.text,
                  isFinal: Boolean(msg.isFinal),
                  timestamp: msg.timestamp || '',
                };
                if (idx >= 0) {
                  const copy = [...prev];
                  copy[idx] = item;
                  return copy;
                }
                return [...prev.slice(-30), item];
              });
              break;
            case 'transcript_cleared':
              setTranscripts([]);
              setMeetingSummary('');
              setAnswer({
                question: '',
                howToSay: '',
                whatToSay: '',
                isStreaming: false,
                source: 'fast',
              });
              break;
            case 'summary_ready':
              setMeetingSummary(msg.summary || '');
              break;
            case 'answer_start':
              setAnswer({
                question: msg.question || '',
                howToSay: '',
                whatToSay: '',
                isStreaming: true,
                source:
                  msg.source === 'antigravity'
                    ? 'antigravity'
                    : msg.source === 'screen'
                    ? 'screen'
                    : 'fast',
              });
              break;
            case 'answer_delta':
              setAnswer((prev) => ({
                ...prev,
                howToSay: msg.howToSay !== undefined ? msg.howToSay : prev.howToSay,
                whatToSay: prev.whatToSay + (msg.whatToSayDelta || ''),
              }));
              break;
            case 'answer_done':
              setAnswer((prev) => ({ ...prev, isStreaming: false }));
              break;
            case 'brief_compiled':
              setCompiledBrief(msg.brief || '');
              setStatusLog(`Brief compiled (${msg.source || 'ready'})`);
              break;
            case 'status_log':
              setStatusLog(msg.message || '');
              break;
            case 'audio_level':
              setAudioLevel(typeof msg.level === 'number' ? msg.level : 0);
              break;
          }
        } catch {
          // ignore malformed messages
        }
      };
    };

    connect();
    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      wsRef.current?.close();
    };
  }, []);

  const send = useCallback((payload: Record<string, unknown>) => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(payload));
    }
  }, []);

  return {
    connected,
    backendState,
    transcripts,
    answer,
    compiledBrief,
    meetingSummary,
    audioLevel,
    statusLog,
    send,
  };
}
