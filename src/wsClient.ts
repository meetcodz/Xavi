import { useEffect, useRef, useState, useCallback } from 'react';
import {
  AIProvider,
  AnswerMode,
  AnswerState,
  AutoTriggerMode,
  MeetingDetail,
  MeetingListItem,
  MeetingProfile,
  SidecarEndpoint,
  TonePreset,
  TranscriptLine,
} from './types';

export interface AudioDevice {
  index: number;
  name: string;
}

export interface BackendState {
  isListening: boolean;
  meetingId: string | null;
  meetingTitle: string;
  sttMode: string;
  hasGeminiKey: boolean;
  aiReady: boolean;
  repoPath: string;
  tone: TonePreset;
  profile: MeetingProfile;
  provider: AIProvider;
  ollamaModel: string;
  ollamaModels: string[];
  defaultMode: AnswerMode;
  autoTriggerMode: AutoTriggerMode;
  includeMic: boolean;
  skipFiller: boolean;
  speakerDeviceIndex: number | null;
  micDeviceIndex: number | null;
  audioDevices: AudioDevice[];
  micDevices: AudioDevice[];
}

export function useCopilotSocket() {
  const wsRef = useRef<WebSocket | null>(null);
  const answerIdRef = useRef(0);
  const [endpoint, setEndpoint] = useState<SidecarEndpoint | null>(null);
  const [connected, setConnected] = useState(false);
  const [hydrated, setHydrated] = useState(false);
  const [backendState, setBackendState] = useState<BackendState>({
    isListening: false,
    meetingId: null,
    meetingTitle: '',
    sttMode: 'local-whisper',
    hasGeminiKey: false,
    aiReady: false,
    repoPath: '',
    tone: 'conversational',
    profile: 'general',
    provider: 'gemini',
    ollamaModel: 'llama3.2',
    ollamaModels: [],
    defaultMode: 'context',
    autoTriggerMode: 'questions',
    includeMic: false,
    skipFiller: true,
    speakerDeviceIndex: null,
    micDeviceIndex: null,
    audioDevices: [],
    micDevices: [],
  });
  const [transcripts, setTranscripts] = useState<TranscriptLine[]>([]);
  const [answer, setAnswer] = useState<AnswerState>({
    id: 0,
    question: '',
    howToSay: '',
    whatToSay: '',
    isStreaming: false,
    source: 'fast',
    citations: [],
  });
  const [compiledBrief, setCompiledBrief] = useState<string>('');
  const [meetingSummary, setMeetingSummary] = useState<string>('');
  const [followUpDraft, setFollowUpDraft] = useState<string>('');
  const [meetings, setMeetings] = useState<MeetingListItem[]>([]);
  const [selectedMeeting, setSelectedMeeting] = useState<MeetingDetail | null>(null);
  const [audioLevel, setAudioLevel] = useState<number>(0);
  const [statusLog, setStatusLog] = useState<string>('');

  // Discover authenticated ephemeral sidecar port + token via Electron IPC
  useEffect(() => {
    let active = true;
    window.copilotAPI?.getSidecarEndpoint().then((ep) => {
      if (active && ep) setEndpoint(ep);
    });
    const unsub = window.copilotAPI?.onSidecarEndpoint((ep) => {
      if (active && ep) setEndpoint(ep);
    });
    return () => {
      active = false;
      unsub?.();
    };
  }, []);

  useEffect(() => {
    if (!endpoint) return;
    let closed = false;
    let retryTimer: number | undefined;
    const url = `ws://127.0.0.1:${endpoint.port}/ws?token=${encodeURIComponent(endpoint.token)}`;

    const connect = () => {
      if (closed) return;
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => setConnected(true);

      ws.onclose = () => {
        setConnected(false);
        if (!closed) {
          retryTimer = window.setTimeout(connect, 1500);
        }
      };

      ws.onerror = () => ws.close();

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          switch (msg.type) {
            case 'state':
              setBackendState({
                isListening: Boolean(msg.isListening),
                meetingId: msg.meetingId || null,
                meetingTitle: msg.meetingTitle || '',
                sttMode: msg.sttMode || 'local-whisper',
                hasGeminiKey: Boolean(msg.hasGeminiKey),
                aiReady: Boolean(msg.aiReady),
                repoPath: msg.repoPath || '',
                tone: msg.tone || 'conversational',
                profile: msg.profile || 'general',
                provider: msg.provider === 'ollama' ? 'ollama' : 'gemini',
                ollamaModel: msg.ollamaModel || 'llama3.2',
                ollamaModels: Array.isArray(msg.ollamaModels) ? msg.ollamaModels : [],
                defaultMode: msg.defaultMode === 'fast' ? 'fast' : 'context',
                autoTriggerMode:
                  msg.autoTriggerMode === 'always' || msg.autoTriggerMode === 'manual'
                    ? msg.autoTriggerMode
                    : 'questions',
                includeMic: Boolean(msg.includeMic),
                skipFiller: msg.skipFiller !== undefined ? Boolean(msg.skipFiller) : true,
                speakerDeviceIndex:
                  msg.speakerDeviceIndex !== undefined ? msg.speakerDeviceIndex : null,
                micDeviceIndex:
                  msg.micDeviceIndex !== undefined ? msg.micDeviceIndex : null,
                audioDevices: Array.isArray(msg.audioDevices) ? msg.audioDevices : [],
                micDevices: Array.isArray(msg.micDevices) ? msg.micDevices : [],
              });
              if (typeof msg.context === 'string') setCompiledBrief(msg.context);
              if (typeof msg.summary === 'string' && msg.summary) setMeetingSummary(msg.summary);
              if (typeof msg.followUp === 'string' && msg.followUp) setFollowUpDraft(msg.followUp);
              setHydrated(true);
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
                return [...prev.slice(-40), item];
              });
              break;
            case 'transcript_cleared':
              answerIdRef.current += 1;
              setTranscripts([]);
              setMeetingSummary('');
              setFollowUpDraft('');
              setAnswer({
                id: answerIdRef.current,
                question: '',
                howToSay: '',
                whatToSay: '',
                isStreaming: false,
                source: 'fast',
                citations: [],
              });
              break;
            case 'summary_ready':
              setMeetingSummary(msg.summary || '');
              break;
            case 'follow_up_ready':
              setFollowUpDraft(msg.followUp || '');
              break;
            case 'meetings_list':
              setMeetings(Array.isArray(msg.meetings) ? msg.meetings : []);
              break;
            case 'meeting_detail':
              setSelectedMeeting(msg.meeting || null);
              break;
            case 'answer_start':
              answerIdRef.current += 1;
              setAnswer({
                id: answerIdRef.current,
                question: msg.question || '',
                howToSay: '',
                whatToSay: '',
                isStreaming: true,
                source:
                  msg.source === 'context'
                    ? 'context'
                    : msg.source === 'screen'
                    ? 'screen'
                    : msg.source === 'general'
                    ? 'general'
                    : 'fast',
                citations: Array.isArray(msg.citations) ? msg.citations : [],
              });
              break;
            case 'answer_delta':
              setAnswer((prev) => ({
                ...prev,
                howToSay: msg.howToSay !== undefined && msg.howToSay !== null ? msg.howToSay : prev.howToSay,
                whatToSay: prev.whatToSay + (msg.whatToSayDelta || ''),
              }));
              break;
            case 'answer_done':
              setAnswer((prev) => ({ ...prev, isStreaming: false }));
              break;
            case 'brief_compiled':
              setCompiledBrief(msg.brief || '');
              setStatusLog(`Brief updated (${msg.source || 'ready'})`);
              break;
            case 'status_log':
              setStatusLog(msg.message || '');
              break;
            case 'audio_level':
              setAudioLevel(typeof msg.level === 'number' ? msg.level : 0);
              break;
          }
        } catch {
          // ignore malformed frames
        }
      };
    };

    connect();
    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      wsRef.current?.close();
    };
  }, [endpoint]);

  const send = useCallback((payload: Record<string, unknown>) => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(payload));
    }
  }, []);

  return {
    connected,
    hydrated,
    backendState,
    transcripts,
    answer,
    compiledBrief,
    meetingSummary,
    followUpDraft,
    meetings,
    selectedMeeting,
    setSelectedMeeting,
    audioLevel,
    statusLog,
    send,
  };
}
